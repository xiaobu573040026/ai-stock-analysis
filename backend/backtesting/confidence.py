"""
结论可信度 —— 把九项审计合成一个出口（DM-155）
=================================================

问题：跑了这么多审计（DSR / 安慰剂 / CI / PBO / 参数稳定性 / 独立性 /
      执行时点 / 可执行性 / 数据边界 / Embargo / CPCV），
      **用户到底该不该信这个结论？**

本模块把这些指标压成一个数字 + 一个等级 + 一句话，并列出所有"打折项"。

────────────────────────────────────────────────────────────────
评分设计（权重有依据，不是拍脑袋）

分层依据是「这一项能不能推翻结论」：

    P0 一票否决层（3 项）：安慰剂检验 / DSR / OOS 置信区间
        任一不过 → 结论本身不成立 → 等级直接压到"不可信"

    P1 削弱层（4 项）：PBO / 参数稳定性 / 样本独立性 / 执行时点
        影响可信度，但不单独否证结论

    P2 参考层（2 项）：可执行性 / 数据边界
        记录事实，不改变结论

评分公式：
    score = 100 × (0.60 × P0通过率 + 0.30 × P1通过率 + 0.10 × P2通过率)

    为什么 0.6/0.3/0.1：
    P0 是"结论能否成立"，占大头；P1 是"结论有多牢"，次之；
    P2 只影响"能不能落地执行"，权重最小。

分级（预先声明，不事后调整）：
    P0 有不过                 → unreliable（不可信）
    P0 全过 + P1通过率 ≥ 0.75 → high（高）
    P0 全过 + P1通过率 ≥ 0.50 → medium（中）
    其余                      → low（低）

⚠️ 关键设计：**分数不掩盖否决**
    P0 全过但 P1 全不过，score = 60，等级 low —— 分数看着不低但等级诚实。
    反之 P0 有一项不过，即使 score = 80（P1/P2 全过），等级仍是 unreliable。
    **等级优先于分数** —— 因为"能不能用"是二值问题，不是连续问题。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence

# 各层的权重（见模块头说明）
W_P0, W_P1, W_P2 = 0.60, 0.30, 0.10

# 等级判据（预先声明）
P1_HIGH = 0.75
P1_MEDIUM = 0.50

LEVEL_ORDER = {'unreliable': 0, 'low': 1, 'medium': 2, 'high': 3}
LEVEL_LABEL = {
    'unreliable': '🔴 不可信 —— 关键审计未通过，结论不成立',
    'low':        '🟠 低 —— 存在多项削弱项，只能当参考',
    'medium':     '🟡 中 —— 关键项通过，但有明显折扣',
    'high':       '🟢 高 —— 关键项与多数重要项均通过',
}

# ── 安慰剂置换次数 caveat 判据（T134 · 与 report_v2 共用同一份）──────────────
# 实测（T133，8/8 标的）：n_perm 60→1000 时 confidence.level / verdict_v2.level
# **零翻转** —— 置换次数只影响「分位/精确度」，不改变「显著/不显著」的二元判定，
# 除非 z 恰好落在显著性阈值附近（临界带），此时 60 次的 5% 分辨率才可能翻转。
# 所以「n_perm < 200 无条件警示」对 z 离阈值很远的标的是噪声 → 叠加临界带条件。
PLACEBO_Z_CRIT = 1.96          # 显著性判定阈值（z >= 1.96 才算"比随机强"，rigor_audit.placebo_audit）
PLACEBO_Z_BAND = 1.0           # 临界带半宽：判定阈值 ±1 → [0.96, 2.96]
PERM_MIN_RECOMMENDED = 200     # 置换次数建议下限


def perm_caveat_needed(placebo: Optional[Dict]) -> bool:
    """是否该提示「置换次数不足」—— 仅在次数不足 **且 z 落临界带** 时为真（T134）。

    判据：n_perm < 200 且 (PLACEBO_Z_CRIT - PLACEBO_Z_BAND) <= z <= (PLACEBO_Z_CRIT + PLACEBO_Z_BAND)。
    z 缺失（无法判断是否命中阈值）时返回 False —— 不产生无法核验的警示。
    """
    if not isinstance(placebo, dict):
        return False
    if (placebo.get('n_perm') or 0) >= PERM_MIN_RECOMMENDED:
        return False
    z = placebo.get('z')
    if z is None:
        return False
    try:
        z = float(z)
    except (TypeError, ValueError):
        return False
    return (PLACEBO_Z_CRIT - PLACEBO_Z_BAND) <= z <= (PLACEBO_Z_CRIT + PLACEBO_Z_BAND)


def assess_confidence(rigor: Optional[Dict],
                      verdict_v2: Optional[Dict] = None,
                      cpcv: Optional[Dict] = None,
                      walk_forward: Optional[Dict] = None) -> Dict:
    """合成结论可信度。

    参数
        rigor       : evolve report 里的 rigor 字典（含 pbo / placebo / dsr / ...）
        verdict_v2  : report_v2.build_verdict 的结果（可选，用于交叉核对）
        cpcv        : cpcv_validate 的结果（可选；没跑就不纳入，并标注）
        walk_forward: 逐折结果（可选；用于样本量提示）

    返回
        {level, score, p0_pass_rate, p1_pass_rate, p2_pass_rate,
         components[], caveats[], summary}
    """
    comps: List[Dict] = []
    caveats: List[str] = []

    ra = rigor or {}
    if not ra or ra.get('error'):
        return {
            'level': 'unreliable',
            'score': 0.0,
            'summary': '严谨性审计缺失或失败，无法评估可信度',
            'components': [],
            'caveats': [f'rigor 状态：{ra.get("error") or "缺失"}'],
        }

    # ══════════════════════════════════════════
    #  P0：一票否决层
    # ══════════════════════════════════════════
    # ① 安慰剂检验
    pl = ra.get('placebo')
    if isinstance(pl, dict) and pl.get('z') is not None:
        ok = bool(pl.get('significant'))
        comps.append({'name': '安慰剂检验', 'layer': 'P0', 'passed': ok,
                      'detail': f'z={pl.get("z"):.2f} 分位 {pl.get("percentile", 0):.0%}'
                                f'（n_perm={pl.get("n_perm", "?")}）'})
        if not ok:
            caveats.append('安慰剂未过：选中的组合与随机组合无法区分')
        if perm_caveat_needed(pl):
            caveats.append(f'⚠️ 安慰剂只换了 {pl.get("n_perm")} 次随机组合，'
                           f'且 z={float(pl.get("z")):.2f} 紧邻判定线 {PLACEBO_Z_CRIT}'
                           f'（临界带 {PLACEBO_Z_CRIT - PLACEBO_Z_BAND}~{PLACEBO_Z_CRIT + PLACEBO_Z_BAND}），'
                           f'分位数估计不稳（建议 ≥{PERM_MIN_RECOMMENDED}）')
    else:
        comps.append({'name': '安慰剂检验', 'layer': 'P0', 'passed': False,
                      'detail': '未测或数据缺失'})

    # ② DSR（多重比较）
    dsr = ra.get('dsr')
    if isinstance(dsr, dict) and 'dsr' in dsr and not dsr.get('error'):
        ok = bool(dsr.get('passes'))
        comps.append({'name': '多重比较惩罚(DSR)', 'layer': 'P0', 'passed': ok,
                      'detail': f'DSR={dsr["dsr"]:.3f}（阈值 0.95）'
                                f' 搜索 {dsr.get("n_trials", "?")} 次'})
        if not ok:
            caveats.append(f'DSR={dsr["dsr"]:.3f} < 0.95：'
                           f'无法排除"这是搜出来的最好运气"')
    else:
        comps.append({'name': '多重比较惩罚(DSR)', 'layer': 'P0', 'passed': False,
                      'detail': '未测'})

    # ③ OOS 超额置信区间
    ci = ra.get('excess_ci')
    if isinstance(ci, dict) and ci.get('lo') is not None:
        cross = bool(ci.get('crosses_zero'))
        n_fold = ci.get('n')
        too_few = isinstance(n_fold, (int, float)) and n_fold < 10
        ok = (not cross) and (not too_few)
        comps.append({'name': 'OOS 超额置信区间', 'layer': 'P0', 'passed': ok,
                      'detail': f'[{ci.get("lo"):+.2%}, {ci.get("hi"):+.2%}]'
                                f' n={n_fold} 折'
                                + ('（跨 0）' if cross else '')
                                + ('（样本过少）' if too_few else '')})
        if cross:
            caveats.append('OOS 置信区间跨 0：无法断定策略真的更优')
        if too_few:
            caveats.append(f'⚠️ OOS 只有 {n_fold} 折，置信区间宽得没有意义')
    else:
        comps.append({'name': 'OOS 超额置信区间', 'layer': 'P0', 'passed': False,
                      'detail': '未测'})

    # ══════════════════════════════════════════
    #  P1：削弱层
    # ══════════════════════════════════════════
    # ④ PBO（选择流程可信度）
    pbo = ra.get('pbo')
    if isinstance(pbo, dict) and 'pbo_median' in pbo:
        ok = pbo['pbo_median'] < 0.20
        comps.append({'name': '选择流程(PBO)', 'layer': 'P1', 'passed': ok,
                      'detail': f'PBO={pbo["pbo_median"]:.3f}'
                                f' [{pbo.get("pbo_min", 0):.2f},{pbo.get("pbo_max", 0):.2f}]'
                                f'（{pbo.get("n_resolutions", 0)} 分辨率）'})
        if pbo['pbo_median'] >= 0.5:
            caveats.append(f'PBO={pbo["pbo_median"]:.2f} ≥ 0.5：'
                           f'训练段越好的策略考试段反而越差，选择流程在选噪声')
        if not pbo.get('stable', True):
            caveats.append('⚠️ PBO 各分辨率结果不一致 —— 样本对切块方式敏感')
    else:
        comps.append({'name': '选择流程(PBO)', 'layer': 'P1', 'passed': False,
                      'detail': '未测'})

    # ⑤ 参数稳定性
    nb = ra.get('neighborhood')
    if isinstance(nb, dict) and not nb.get('error') and nb.get('grade'):
        grade = nb.get('grade')
        ok = grade == 'robust'
        gtxt = {'robust': '平台（稳）', 'moderate': '一般', 'fragile': '孤峰（脆）'}
        comps.append({'name': '参数稳定性', 'layer': 'P1', 'passed': ok,
                      'detail': f'{gtxt.get(grade, grade)}'
                                f' 变体 {nb.get("n_variants", "?")} 个'})
        if grade == 'fragile':
            caveats.append('参数像孤峰：一动就崩，是碰巧撞出来的配方')
        if nb.get('fragile_dims'):
            caveats.append(f'脆弱维度：{"、".join(nb["fragile_dims"])}')
    else:
        comps.append({'name': '参数稳定性', 'layer': 'P1', 'passed': False,
                      'detail': '未测'})

    # ⑥ 样本独立性
    ind = ra.get('independence')
    if isinstance(ind, dict) and 'rho1' in ind:
        ok = bool(ind.get('independent'))
        comps.append({'name': '样本独立性', 'layer': 'P1', 'passed': ok,
                      'detail': f'ρ₁={ind["rho1"]:+.3f}'
                                f' 有效样本 {ind.get("n_eff", 0):.0f}/{ind.get("n", 0)}'})
        if not ok:
            caveats.append('样本不独立：常规统计检验可能高估显著性')
    else:
        comps.append({'name': '样本独立性', 'layer': 'P1', 'passed': False,
                      'detail': '未测'})

    # ⑦ 执行时点（lag）—— 无 gate 的纯信息项，用启发式判定
    lag = ra.get('lag')
    if isinstance(lag, list) and lag:
        l0 = next((x for x in lag if x.get('lag') == 0), None)
        l1 = next((x for x in lag if x.get('lag') == 1), None)
        if l0 and l1 and l0.get('return') is not None and l1.get('return') is not None:
            # lag=1 后收益大幅下滑 → 赚的是"事后才知道"的钱
            # 口径（DM-179 S5）：lag 的 return 取自 optimizer.total_return，bars>12 时
            #   是**年化**值 → 下面 -0.01 固定阈值按「年化差 1 个百分点」理解。
            #   年化阈值与回测窗口长度无关，跨标的/跨窗口可直接比，故**刻意**不做区间换算；
            #   若将来改用区间收益标的，此阈值须按窗口年数重标（勿直接照搬 0.01）。
            drop = l1['return'] - l0['return']
            ok = drop > -0.01        # 年化收益下滑 < 1 个百分点算可接受
            comps.append({'name': '执行时点(lag)', 'layer': 'P1', 'passed': ok,
                          'detail': f'lag0 {l0["return"]:+.2%} → lag1 {l1["return"]:+.2%}'
                                    f'（年化，Δ{drop:+.2%}）'})
            if not ok:
                caveats.append(f'延迟 1 天后年化收益变化 {drop:+.2%}：'
                               f'回测在信号日成交对实盘偏乐观')
        else:
            comps.append({'name': '执行时点(lag)', 'layer': 'P1', 'passed': False,
                          'detail': '数据不全'})
    else:
        comps.append({'name': '执行时点(lag)', 'layer': 'P1', 'passed': False,
                      'detail': '未测'})

    # ══════════════════════════════════════════
    #  P2：参考层
    # ══════════════════════════════════════════
    ex = ra.get('exec')
    if isinstance(ex, dict) and 'delta_return' in ex:
        ok = abs(ex.get('delta_return') or 0) < 1e-9
        comps.append({'name': '可执行性(一字板)', 'layer': 'P2', 'passed': ok,
                      'detail': f'阻断 入{ex.get("blocked_entry", 0)}/'
                                f'出{ex.get("blocked_exit", 0)}'
                                f' 收益差 {ex.get("delta_return", 0):+.2%}'})
    else:
        comps.append({'name': '可执行性(一字板)', 'layer': 'P2', 'passed': False,
                      'detail': '未测'})

    bd = ra.get('boundary')
    if isinstance(bd, dict) and bd.get('adjust'):
        comps.append({'name': '数据边界', 'layer': 'P2', 'passed': True,
                      'detail': f'{bd.get("adjust")}；{str(bd.get("bias_scope", ""))[:36]}'})
    else:
        comps.append({'name': '数据边界', 'layer': 'P2', 'passed': False,
                      'detail': '未测'})

    # ══════════════════════════════════════════
    #  可选：CPCV 纳入
    # ══════════════════════════════════════════
    cpcv_used = False
    if isinstance(cpcv, dict) and 'stats' in cpcv:
        s = cpcv['stats']
        br = s.get('beat_rate')
        if br is not None:
            cpcv_used = True
            ok = br >= 0.60
            comps.append({'name': 'CPCV 路径分布', 'layer': 'P1', 'passed': ok,
                          'detail': f'{cpcv.get("n_paths", "?")} 条路径，'
                                    f'跑赢基准 {br:.1%}，'
                                    f'范围 [{s.get("oos_min", 0):+.1%}, '
                                    f'{s.get("oos_max", 0):+.1%}]'})
            if br < 0.40:
                caveats.append(f'CPCV：仅 {br:.0%} 的路径跑赢基准 —— '
                               f'表现依赖时段，不是稳定优势')
    if not cpcv_used:
        caveats.append('ℹ️ CPCV 未纳入本次评估（未跑或数据不足）—— '
                       '它衡量"换各种时间切法表现稳不稳"，建议补跑')

    # ══════════════════════════════════════════
    #  可选：逐折样本量提示
    # ══════════════════════════════════════════
    if isinstance(walk_forward, dict):
        folds = walk_forward.get('folds') or []
        if folds:
            n_trades = [f.get('trades') for f in folds if f.get('trades') is not None]
            if n_trades and max(n_trades) < 10:
                caveats.append(f'⚠️ 各折交易数最多 {max(n_trades)} 笔 —— '
                               f'样本量太小，统计结论不可靠')
            emb = walk_forward.get('embargo')
            if emb is not None:
                caveats.append(f'ℹ️ 训练段末尾保留 {emb} 根缓冲（Embargo），'
                               f'已避开"末尾强制平仓"抬高评分')

    # ══════════════════════════════════════════
    #  合成
    # ══════════════════════════════════════════
    def _rate(layer: str) -> float:
        sub = [c for c in comps if c['layer'] == layer]
        return (sum(1 for c in sub if c['passed']) / len(sub)) if sub else 0.0

    r0, r1, r2 = _rate('P0'), _rate('P1'), _rate('P2')
    score = 100.0 * (W_P0 * r0 + W_P1 * r1 + W_P2 * r2)

    if r0 < 1.0:
        level = 'unreliable'
    elif r1 >= P1_HIGH:
        level = 'high'
    elif r1 >= P1_MEDIUM:
        level = 'medium'
    else:
        level = 'low'

    failed_p0 = [c['name'] for c in comps if c['layer'] == 'P0' and not c['passed']]
    failed_p1 = [c['name'] for c in comps if c['layer'] == 'P1' and not c['passed']]

    if level == 'unreliable':
        summary = (f'不可信：{len(failed_p0)} 项关键审计未通过'
                   f'（{"、".join(failed_p0)}）—— 结论不成立')
    elif level == 'high':
        summary = f'可信度高：关键项全过，重要项通过 {r1:.0%}'
    elif level == 'medium':
        summary = (f'可信度中：关键项全过，但重要项仅通过 {r1:.0%}'
                   + (f'（未过：{"、".join(failed_p1)}）' if failed_p1 else ''))
    else:
        summary = (f'可信度低：关键项全过，但重要项只通过 {r1:.0%}'
                   f'（未过：{"、".join(failed_p1)}）')

    return {
        'level': level,
        'level_label': LEVEL_LABEL.get(level, level),
        'score': round(score, 1),
        'p0_pass_rate': round(r0, 3),
        'p1_pass_rate': round(r1, 3),
        'p2_pass_rate': round(r2, 3),
        'n_components': len(comps),
        'failed_p0': failed_p0,
        'failed_p1': failed_p1,
        'components': comps,
        'caveats': caveats,
        'cpcv_included': cpcv_used,
        'summary': summary,
    }


def format_confidence(conf: Dict) -> str:
    """把可信度评估渲染成给人看的文本。"""
    L: List[str] = []
    A = L.append
    A('━' * 62)
    A('  【结论可信度】九项审计的合成判定')
    A('━' * 62)
    A('')
    A(f'  等级：{conf.get("level_label", "")}')
    A(f'  评分：{conf.get("score", 0):.1f} / 100'
      f'（关键 {conf.get("p0_pass_rate", 0):.0%} · '
      f'重要 {conf.get("p1_pass_rate", 0):.0%} · '
      f'参考 {conf.get("p2_pass_rate", 0):.0%}）')
    A(f'  {conf.get("summary", "")}')
    A('')
    A('  逐项明细：')
    for c in conf.get('components', []):
        mark = '✅' if c['passed'] else '❌'
        A(f'    {mark} [{c["layer"]}] {c["name"]:18s} {c.get("detail", "")}')
    cv = conf.get('caveats') or []
    if cv:
        A('')
        A('  需要注意：')
        for x in cv:
            A(f'    · {x}')
    A('')
    return '\n'.join(L)

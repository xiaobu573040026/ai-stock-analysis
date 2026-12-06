# -*- coding: utf-8 -*-
"""报告可读性改版 —— DM-146。

**问题诊断（实测 600036 的 78 行报告后得出，非猜测）**

| # | 病灶 | 实例 | 后果 |
|---|---|---|---|
| 1 | 术语无解释 | `DSR` `ρ₁` `块自助` `分位 60%` `‱` | 非量化背景读不懂 |
| 2 | 结论被埋没 | 结论在第 5 行，后面 73 行是审计表 | "不要用"被冲走 |
| 3 | 数字无参照 | `年化 +1.32%` 是好是坏？无基准 | 无法判断严重性 |
| 4 | 审计平铺无排序 | 8 个审计块并列 | 看不出哪个要命 |
| 5 | 无行动指引 | 判"不要用"后不说怎么办 | 报告不闭环 |

**改版方案：三层结构**

    第 1 层  30 秒结论     —— 一句话 + 红黄绿灯 + 该不该用 + 下一步动作
    第 2 层  展开看证据     —— 按重要性排序的证据卡（先要命的）
    第 3 层  术语对照表     —— 所有缩写中文解释（可折叠）

**关键设计：审计项严重性排序**
把 8 个平铺的审计块按「是否致命」排序：
    P0 致命（结论作废）→ P1 重要（削弱可信度）→ P2 参考（信息但不改变结论）
读者只需看 P0；P0 全过再看 P1。

用法:
    from backend.backtesting.report_v2 import format_report_v2
    print(format_report_v2(rep))
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

# DM-174：改善候选结论文案的多态判定（与 component_audit 渲染共用一份，防 T19 式漂移）
from .component_audit import improve_verdict

# T134：安慰剂置换次数 caveat 判据（与 confidence.py 单一来源 —— 两处平行渲染 DM-258，防各自漂移）
from .confidence import perm_caveat_needed, PERM_MIN_RECOMMENDED

# ══════════════════════════════════════════════════════════════════
#  〇、判据常量（单一来源）—— T23
# ══════════════════════════════════════════════════════════════════
# 病灶：这些阈值原先以字面量散落在 classify_rigor 的 lambda / helper 里
# （`n_fold < 10` / `m < 0.20` / `med < 0.20` / 通过线 0.95），
# review_evolve_report.py 复核时只能各写一份副本去对齐 → 两处会各自漂移。
# 现抽出为命名常量：生产逻辑与复核脚本 import 同一份，改一处即两处同步。
DSR_PASS_LINE: float = 0.95    # DSR 通过线（Deflated Sharpe ≥ 此值算过）
PBO_PASS_LINE: float = 0.20    # PBO 通过线（中位数 < 此值算过）
CI_MIN_FOLDS: int = 10         # 置信区间最少折数（低于此值区间不足采信）
PLACEBO_ALPHA: float = 0.05    # 安慰剂名义显著性（对应 z=1.96；分位语义见 rigor_audit —— 分位越**高**越显著）

# ══════════════════════════════════════════════════════════════════
#  一、术语对照表 —— 每个缩写都给中文全称 + 一句话白话解释
# ══════════════════════════════════════════════════════════════════

GLOSSARY: Dict[str, str] = {
    'DSR': 'Deflated Sharpe Ratio 消水夏普比率。'
           '搜索了 N 个策略组合时，"最好的那个"天然会显得好；'
           'DSR 扣掉这份运气加成。低于 0.95 基本可判定为运气。',
    'OOS': 'Out Of Sample 样本外。没参与过策略挑选的那段历史数据，'
           '相当于考卷没被学生提前看过。它才是真实水平。',
    'IS': 'In Sample 样本内。用来找配方的那段数据，等于做过的习题。',
    'ρ₁ / rho1': '一阶自相关。今天的收益与昨天收益的相关程度。'
                 '绝对值 > 0.1 说明样本不独立，常规统计检验会高估显著性。',
    'n_eff': '有效样本量。有自相关时，实际相当于多少个独立样本。'
             '5753/5753 = 无自相关影响；3000/5753 = 只有一半信息量。',
    'MBB': 'Moving Block Bootstrap 移动块自助法。'
           '把连续若干天当成一块来重采样，保住块内的时间相关性。',
    '安慰剂检验': ' placebo test 安慰剂测试。随机造 N 个策略组合当对照组，'
                  '看真实选中的组合是不是明显更强。分位 <5% 才算真的强。',
    '分位': '真实结果在随机分布里的排名。0% = 比所有随机组合都强；'
            '50% = 一半随机组合比它强（等于没优势）。',
    'z 值': '标准差倍数。|z| > 1.96 意味着只有 5% 的概率纯属偶然（p<0.05）。'
            '看的是"距离均值几个标准差"，不是差多少。',
    '‱': '万分之几。佣金 2.5‱ = 0.025% = 每万元收 2.5 元。',
    '置信区间': '真实值大概落在的范围。'
                '本系统用 95% 区间（100 次里有 95 次会罩住真值）。'
                '**区间跨过 0 = 无法断定有优势**。',
    'lag / 执行时点': '信号当天收盘才发出，成交只能发生在之后。'
                      'lag=0 假设当天就能买到（乐观），lag=1/2/3 逼近真实。'
                      '若只有 lag=0 有收益，说明赚的是"事后才知道"的钱。',
    '一字板': '开盘即涨停/跌停全天封死。涨停买不进、跌停卖不掉。'
              '本系统已建模此约束。',
    'DSR 期望上限': '纯靠运气能拿到的最高夏普。实测的样本夏普若不超过它，'
                    '说明"找到好策略"这件事本身并不难。',
    '参数稳定性': '把所有参数微调一点再回测。'
                  '好策略应该像山丘（周围差不多），差策略像针尖（一动就崩）。',
    '交易次数': '完整买卖的次数。次数少则统计不可靠；'
                '收益/回撤也要配合次数看。',
    '最大回撤': '从最高点跌下来的幅度。-60% 表示中途亏掉六成本金。',
    '夏普': '收益 ÷ 波动。衡量"每承担一份风险换来多少收益"。'
            'A股长期夏普 > 0.5 算不错，> 1 优秀。',
    '买入持有': '买了就不动，一直持有。对照组。'
                '策略跑不赢它 = 不值得折腾。',
    '空仓不动': '什么都不做。对照组。'
                'A股常年"跑赢大盘"，所以策略常常只是"少亏"而非"赚到"。',
    '归因': '把超额拆成各部分贡献。'
            '买点贡献 + 止损贡献 + 空仓避险 = 全部超额。',
    '超额归因·买点': '选对买入时机的独立贡献。'
                    '扣掉风控与空仓后，选股/择时到底贡献了多少。',
}


def explain(term: str) -> str:
    """查术语解释；查不到返回空串。"""
    t = (term or '').strip()
    if t in GLOSSARY:
        return GLOSSARY[t]
    for k, v in GLOSSARY.items():
        if k in t:
            return v
    # 别名匹配：GLOSSARY 的 key 可能是 'lag / 执行时点'，而报告里用的是 '执行时点'
    for alias, key in TERM_ALIAS.items():
        if alias in t and key in GLOSSARY:
            return GLOSSARY[key]
    return ''


# 术语别名 → GLOSSARY key。_collect_terms 返回的是报告里实际用的短名，
# GLOSSARY 里为了可读性用了复合 key，两者靠这张表对齐（DM-147 真实数据测出）。
TERM_ALIAS = {
    '执行时点': 'lag / 执行时点',
    'lag': 'lag / 执行时点',
    '多重比较惩罚': 'DSR',
    '多重比较': 'DSR',
    '自相关': 'ρ₁ / rho1',
    '有效样本量': 'n_eff',
    '块自助': 'MBB',
    '分位': '分位',
}


# ── T137：成交口径披露（T135 方案 B · 单一来源）──
# 本回测撮合只建模「一字板不可成交」（能不能**以该价**成交），**没有**建模
# 「单日成交量上限」（能不能**成交这么多**）。T135 实证：低流动性票在 1000 万本金下
# Δ年化可达 −25~−32pp（结论级）→ 必须在报告里向用户明示这个口径。
# 做成**单一来源常量**，工程版「可执行性」卡与人话版摘要共用，防两处漂移（DM-147 教训）。
EXEC_DISCLOSURE = (
    '本回测假设任意时刻可全额成交（未建模单日成交量上限）；一字板不可成交已建模。'
)
EXEC_CAPACITY_HINT = (
    '若本金为 C、单日参与率上限为 X%，则该日最多可成交约 X%×（当日价×成交量），'
    '超过即当日成交不满（低流动性票请按此自行折价看待本结论）。'
)


# ══════════════════════════════════════════════════════════════════
#  二、严重性分级 —— 把平铺的审计块按「是否致命」排序
# ══════════════════════════════════════════════════════════════════
# level: P0=结论作废 / P1=削弱可信度 / P2=参考信息
# gate : 若 gate 为 True 且未通过 → 整体结论必须降级

SEVERITY_ORDER = ['P0', 'P1', 'P2']


def _mk(level: str, title: str, detail_fn, gate_fn=None) -> Dict:
    return {'level': level, 'title': title, '_d': detail_fn, '_g': gate_fn}


def cards_for_api(ra: Optional[Dict]) -> List[Dict]:
    """把审计卡片求值成【可 JSON 序列化】的形态。

    病灶：classify_rigor 返回的卡片带 _d/_g 两个 lambda，
    直接丢进 json.dump 会炸 `TypeError: Object of type function is
    not JSON serializable`，整个 evolve 任务 500 —— DM-147。
    这里把 detail 求值成字符串、gate 求值成 bool，只留纯数据。
    """
    out: List[Dict] = []
    for c in classify_rigor(ra):
        try:
            detail = c['_d']() if callable(c.get('_d')) else str(c.get('_d') or '')
        except Exception as e:                      # 单张卡片渲染失败不拖垮整份报告
            detail = f'(渲染失败：{type(e).__name__}: {e})'
        g = c.get('_g')
        try:
            gate = bool(g()) if callable(g) else (bool(g) if g is not None else None)
        except Exception:
            gate = None
        out.append({
            'level': c.get('level'),
            'title': c.get('title'),
            'detail': detail,
            'passed': gate,
        })
    return out


def classify_rigor(ra: Optional[Dict]) -> List[Dict]:
    """把 rigor 审计结果分成 P0/P1/P2 三档。"""
    if not ra or ra.get('error'):
        return []
    cards: List[Dict] = []

    # ── P0-1 安慰剂检验：唯一能证明"选中的比随机的强" ──
    pl = ra.get('placebo')
    if isinstance(pl, dict) and pl.get('z') is not None:
        sig = pl.get('significant')
        z = pl.get('z')
        cards.append(_mk(
            'P0', '安慰剂检验（最关键的一项）',
            lambda pl=pl, z=z: (
                f'  随机造 {pl.get("n_perm", 60)} 个策略组合当对照组，看真实选中的组合是否明显更强。\n'
                f'  选中组合超额 {pctv(pl.get("best_excess"))}  vs  随机组合平均 '
                f'{pctv(pl.get("placebo_mean"))}（波动 {pctv(pl.get("placebo_std"))}）\n'
                f'  z = {_num(z)}   分位 {pct_rank(pl.get("percentile"))}'
                f'（要 < 5% 才算真的强）\n'
                + (f'  ⚠️ 只换了 {pl.get("n_perm", 60)} 次随机组合，'
                   f'且 z={_num(z)} 紧邻判定线 1.96，'
                   f'至少要 {PERM_MIN_RECOMMENDED} 次这个百分位才稳\n'
                   if perm_caveat_needed(pl) else '')
                + f'  → {_v("比随机组合强很多，大概率是真本事", sig, "和随机组合差不多，优势可能只是运气")}'
            ),
            lambda pl=pl: bool(pl.get('significant')),
        ))

    # ── P0-2 DSR 多重比较 ──
    dsr = ra.get('dsr')
    if isinstance(dsr, dict) and 'dsr' in dsr and not dsr.get('error'):
        ps = dsr.get('passes')
        cards.append(_mk(
            'P0', '多重比较惩罚（搜索了多少个组合）',
            lambda d=dsr: (
                f'  这次一共试了 {d.get("n_trials", ra.get("n_trials", "?"))} 种策略配方。\n'
                f'  试得越多，越容易碰巧撞到一个看起来很牛的。DSR 扣掉这份运气。\n'
                f'  实测夏普 {d.get("sr_annual", 0):+.2f}  vs  纯运气期望上限 '
                f'{d.get("sr0_annual", 0):+.2f}\n'
                f'  Deflated Sharpe = {d["dsr"]:.3f}（通过线 {DSR_PASS_LINE:.2f}）\n'
                # T116：精度错觉治理 —— DSR 也是"点估计"（固定搜索种子 42 那条路径的结果），
                # T115 实测同一输入换一条搜索路径可漂 0.08~0.66 → 明示别把三位小数当精确值。
                f'  （点估计：换个随机起点重跑它可差 0.08~0.66，别把三位小数当精确值）\n'
                f'  → {_v("扣掉运气后仍然成立", ps, "扣掉运气后不成立 —— 找到好配方是运气不是能力")}'
            ),
            lambda d=dsr: bool(d.get('passes')),
        ))

    # ── P0-3 置信区间跨 0（真实字段：excess_ci，键为 lo/hi/alpha/crosses_zero）──
    ci = ra.get('excess_ci')
    if isinstance(ci, dict) and ci.get('lo') is not None and ci.get('hi') is not None:
        cross = bool(ci.get('crosses_zero'))
        n_fold = ci.get('n')
        # n<10 时区间宽度几乎由 bootstrap 噪声主导，"不跨0" 也不构成证据 ——
        # 实测 600036 的 n=3 就是这种情况，必须显式说清楚而不是让用户误读成统计显著。
        too_few = isinstance(n_fold, (int, float)) and n_fold < CI_MIN_FOLDS
        cards.append(_mk(
            'P0', 'OOS 超额置信区间',
            lambda c=ci, nf=n_fold: (
                f'  策略在没见过的数据上，平均比买入持有多赚 {pctv(c.get("mean"))}\n'
                f'  {_ci_label(c.get("alpha"))} 区间 '
                f'[{pctv(c.get("lo"))}, {pctv(c.get("hi"))}]'
                f'（样本 {nf} 折 / {c.get("n_boot", "?")} 次重采样）\n'
                + (f'  ⚠️⚠️ 只有 {nf} 个折！这么点样本算出的区间宽得没有意义，'
                   f'就算不跨 0 也不能当证据。要可信至少要 10 折以上。\n'
                   if too_few else '')
                # DM-173：这里必须是三态 —— 折数过少 / 跨 0 / 不跨 0 是三种不同的
                # 不通过（或通过）原因。旧版用二元 `_v`，当「折数少但区间不跨 0」时
                # 会落到 bad 文案「区间跨过 0」——与上一行「就算不跨 0」直接自相矛盾，
                # 且结论与字段 crosses_zero=False 相反（实测 002583 抓出）。
                + (('  → ⚠️  折数太少，这个区间不足以判定显著（要 ≥10 折才算数）\n'
                    if too_few else
                    ('  → ⚠️  区间跨过 0 —— 无法断定策略真的更优\n' if cross else
                     '  → ✅ 区间不跨 0，优势显著\n')))
            ),
            lambda: (not cross) and not too_few,
        ))

    # ── P1-1 执行时点前视 ──
    lag = ra.get('lag')
    if isinstance(lag, list) and lag:
        def _lag_ok(l=lag):
            """延迟 1 根后收益下滑超过 1 个百分点 → 该策略吃到了"当日极值红利"。"""
            l0 = next((x for x in l if x.get('lag') == 0), None)
            l1 = next((x for x in l if x.get('lag') == 1), None)
            if not l0 or not l1:
                return None
            r0, r1 = l0.get('return'), l1.get('return')
            if r0 is None or r1 is None:
                return None
            return (r1 - r0) > -0.01
        cards.append(_mk(
            'P1', '执行时点（信号当天真的能买到吗）',
            lambda l=lag: _lag_detail(l),
            _lag_ok,
        ))

    # ── P1-2 参数稳定性（真实键：base 是 dict{return,sharpe,trades}；return_median/delta_max/delta_min；
    #                worst_variant 是 dict{desc,dim,return,sharpe,trades,delta}）—— DM-147 ──
    nb = ra.get('neighborhood')
    if isinstance(nb, dict) and not nb.get('error'):
        cards.append(_mk(
            'P1', '参数稳定性（配方动一点会怎样）',
            lambda n=nb: (
                f'  把配方参数微调一遍再回测（{n.get("n_variants", "?")} 个变体）。\n'
                f'  基准收益 {pctv(_nb_base_ret(n))}   邻域中位 {pctv(n.get("return_median"))}\n'
                f'  扰动范围：最好 {pctv(n.get("delta_max"))}  最差 {pctv(n.get("delta_min"))}\n'
                + _nb_worst_line(n)
                + (f'  脆弱维度：{"、".join(n.get("fragile_dims") or [])}\n'
                   if n.get('fragile_dims') else '')
                # DM-174：grade 有三态（robust / moderate / fragile）。旧版用二元 `_v`，
                # 把 moderate 也硬安成「像针尖（一动就崩）」——与 confidence.py 的
                # 「moderate=一般」口径直接打架（与 DM-173 CI 卡同类）。
                + f'  → {_grade_arrow(n.get("grade"))}'
            ),
            # DM-156：原来这张卡【没有 gate】→ P1 统计显示"0 未过/4"，
            # 但文字里明明写着"孤峰（过拟合到特定参数）"，自相矛盾。
            # 加上判定：只有 robust（平台型）算通过。
            lambda n=nb: n.get('grade') == 'robust',
        ))

    # ── P1-3 样本独立性 ──
    ind = ra.get('independence')
    if isinstance(ind, dict) and not ind.get('error'):
        indep = ind.get('independent')
        cards.append(_mk(
            'P1', '样本独立性（统计检验靠得住吗）',
            lambda i=ind: (
                f'  每天的收益之间如果高度相关，就不能当成独立样本算显著性。\n'
                f'  自相关 ρ₁ = {i.get("rho1", 0):+.3f}（绝对值 <0.1 算独立）\n'
                f'  有效样本量 {i.get("n_eff", 0):.0f} / {i.get("n", 0)}\n'
                f'  普通自助区间宽 {pctv(i.get("naive_width"))} vs 块自助 {pctv(i.get("block_width"))}'
                f'（宽 {i.get("width_ratio", 1):.2f} 倍）\n'
                f'  → {_v("样本独立，统计结论可信", indep, "样本不独立，显著性可能被高估")}'
            ),
            # DM-156：补 gate —— 之前这张卡没有判定，导致 P1 统计显示"0 未过"，
            # 但文字里写着"样本不独立"，自相矛盾。
            lambda i=ind: bool(i.get('independent')),
        ))

    # ── P1-4 PBO：选择流程本身可不可信（DM-152）──
    # 与前几项的区别：前几项审"这一个组合"，PBO 审"从 N 个策略里挑组合"这个动作。
    pbo = ra.get('pbo')
    if isinstance(pbo, dict) and 'pbo_median' in pbo:
        med = pbo.get('pbo_median', 0.5)
        cards.append(_mk(
            'P1', '选择流程（PBO · 挑出来的冠军靠不靠得住）',
            lambda p=pbo, m=med: (
                f'  换遍所有「一半时间当训练、一半当考试」的分法，看训练段挑出的'
                f'冠军在考试段还排第几。\n'
                f'  PBO = {m:.3f}（0.5 = 等于抛硬币，越低越可信）\n'
                f'  {p.get("n_resolutions", 0)} 个分辨率下范围 '
                f'[{p.get("pbo_min", 0):.2f}, {p.get("pbo_max", 0):.2f}]'
                f'（{"一致" if p.get("stable") else "不一致，样本对切块方式敏感"}）\n'
                + (f'  ⚠️ PBO ≥ 0.5：训练段越好的策略，考试段反而越差 —— '
                   f'说明"挑冠军"这个动作本身在选噪声。\n' if m >= 0.5 else '')
                # DM-174：旧版二元 `_v(..., ok=med<0.20, verdict)` 丢掉 `stable` 态 ——
                # stable=False 且 med<0.20 时会打 ✅「可信」，与同一张卡上一行
                # 「不一致，样本对切块方式敏感」及上游 verdict 自相矛盾。改三态。
                + f'  → {_pbo_arrow(p, m)}'
            ),
            # DM-156：补 gate（同样之前缺判定）
            lambda m=med: m < PBO_PASS_LINE,
        ))

    # ── P2-1 可执行性（真实键：exec）──
    ex = ra.get('exec')
    if isinstance(ex, dict) and not ex.get('error'):
        wl = ex.get('with_limit') or {}
        nl = ex.get('no_limit') or {}
        cards.append(_mk(
            'P2', '可执行性（一字板买不进卖不掉）',
            lambda e=ex: (
                f'  涨停当天买不进、跌停当天卖不掉，是 A 股实盘的真实约束。\n'
                f'  假设能成交：收益 {pctv(nl.get("return"))} / 交易 {nl.get("trades", "?")} 次\n'
                f'  计入约束：收益 {pctv(wl.get("return"))} / 交易 {wl.get("trades", "?")} 次'
                f'（被阻断 入 {ex.get("blocked_entry", 0)} 次 / 出 {ex.get("blocked_exit", 0)} 次）\n'
                f'  差额 {pctv(e.get("delta_return"))}'
                + ('  → 约束未影响本次结果' if not ex.get('blocked_entry')
                   and not ex.get('blocked_exit') else '')
                # ── T137：成交口径披露（T135 方案 B）──
                # 上面两行只区分「一字板」这一维（能不能以该价成交）；本回测**没有**
                # 建模「单日成交量上限」（能不能成交这么多）。T135 实证：低流动性票
                # 1000 万本金下 Δ年化可达 −25~−32pp（结论级）→ 必须向用户明示这个口径。
                # 只加**文本**、不新增任何被前端 result.* 读取的字段（不触 DM-210 fixture 重算）。
                + f'\n  成交口径：{EXEC_DISCLOSURE}'
                + f'\n  {EXEC_CAPACITY_HINT}'
            ),
        ))

    # ── P2-2 数据边界（真实键：boundary）──
    db = ra.get('boundary')
    if isinstance(db, dict):
        cards.append(_mk(
            'P2', '数据边界（这个结论的可信范围）',
            lambda d=db: _db_detail(d),
        ))

    return cards


def _db_detail(d: Dict) -> str:
    """渲染数据边界卡。

    真实 schema 来自 `rigor_audit.data_boundary()`：
        {adjust, suspension, price_limit,
         pool:{available,pool_total,pool_with_data,delisted_total,delisted_with_data,updated},
         bias_scope, bars, quality, data_range}

    DM-173：本文件曾有**两个同名 `_db_detail`**，Python 取后者 → 实际生效的是
    读 `bias_note/pool_coverage` 的旧版（schema 对不上）→ 卡片只剩「复权口径」一行，
    把最关键的生存偏差声明(bias_scope)、股票池覆盖、停牌/涨跌停边界全丢了，
    与 confidence 的「数据边界」component 自相矛盾（实测 002583）。此处已删旧版 +
    对齐真实 pool 键名。
    """
    lines = []
    scope = d.get('bias_scope')
    if scope:
        lines.append(f'  {scope}')
    pool = d.get('pool') or {}
    if pool.get('available'):
        lines.append(f'  股票池：{pool.get("pool_with_data")}/{pool.get("pool_total")} 有缓存，'
                     f'退市股 {pool.get("delisted_with_data")}/{pool.get("delisted_total")}')
    for key, label in (('adjust', '复权口径'), ('bars', 'K线根数'),
                       ('data_range', '数据区间'), ('price_limit', '涨跌停'),
                       ('suspension', '停牌'), ('quality', '数据质量')):
        v = d.get(key)
        if isinstance(v, (list, tuple)):
            lines.append(f'  {label}：{" ~ ".join(str(x) for x in v)}')
        elif isinstance(v, dict):
            bits = [f'{k}={v[k]}' for k in list(v)[:3]]
            lines.append(f'  {label}：{" / ".join(bits)}')
        elif v:
            lines.append(f'  {label}：{v}')
    return '\n'.join(lines) if lines else '  （无数据边界信息）'


def _lag_detail(l: List[Dict]) -> str:
    lines = ['  信号当天收盘才发出，成交只能在之后。这是"假设当天就能买到"的理想化假设。', '']
    lines.append(f'    {"延迟":<6}{"收益":>10}{"回撤":>11}{"夏普":>8}')
    for x in l:
        lag = x.get('lag')
        d = x.get('delta_vs_lag0')
        mark = '  ← 理想化（当天就能买）' if lag == 0 else ''
        lines.append(f'    {lag:<6}{pctv(x.get("return")):>10}{pctv(x.get("drawdown")):>11}'
                     f'{x.get("sharpe", 0):>8.2f}{mark}')
    l1 = next((x for x in l if x.get('lag') == 1), None)
    l0 = next((x for x in l if x.get('lag') == 0), None)
    lines.append('')
    if l1 and l0:
        d = l1.get('delta_vs_lag0')
        if (d or 0) < -0.005:
            # DM-173：旧文案「只有当天买才有收益」在 lag2/lag3 收益回升（甚至超过 lag0）
            # 时是**假断言**（实测 002583：lag0 +6.00% / lag1 +4.40% / lag2 +5.07% / lag3 +7.02%
            # —— 并非"只有当天买"）。改为如实描述：按 A股 T+1 的真实成交(lag1)收益缩水；
            # 若更晚的延迟回升则一并说明，避免结论与上方表格自相矛盾。
            r0 = l0.get('return')
            later = [x for x in l if (x.get('lag') or 0) > 1
                     and x.get('return') is not None and r0 is not None
                     and x.get('return') >= r0]
            tail = ''
            if later:
                b = max(later, key=lambda x: x.get('return'))
                tail = (f'（延迟 {b.get("lag")} 天后回升至 {pctv(b.get("return"))}，'
                        f'说明并非纯粹的信号日极值）')
            lines.append(f'  → 延迟 1 天（A股 T+1 的真实成交）后收益变化 {pctv(d)}{tail}：'
                         f'实盘按次日成交会明显缩水。')
        else:
            lines.append(f'  → 延迟 1 天后收益变化 {pctv(d)}。延迟后依然成立，比较扎实。')
    return '\n'.join(lines)


# ══════════════════════════════════════════════════════════════════
#  三、格式化小工具
# ══════════════════════════════════════════════════════════════════

def pctv(x, nd: int = 2, sign: bool = True) -> str:
    """把小数或百分数统一格式化成 ' +1.32% ' 风格。

    输入契约：本项目 backtest / rigor_audit 的 return、excess、dd 等字段
    **统一是「小数」**（0.0132 = 1.32%），所以这里一律乘 100。
    若上游哪天改成直接给百分数（13.2），需先换字段而不是靠猜 —— DM-147。
    """
    if x is None:
        return '—'
    try:
        v = float(x)
    except (TypeError, ValueError):
        return '—'
    v *= 100
    return f'{v:+.{nd}f}%' if sign else f'{v:.{nd}f}%'


def pct_rank(x) -> str:
    """分位数。placebo.percentile 是 0~1 的【分数】，不是百分数。"""
    if x is None:
        return '—'
    try:
        v = float(x)
    except (TypeError, ValueError):
        return '—'
    if 0.0 <= v <= 1.0:
        v *= 100
    return f'{v:.0f}%'


def _num(x, nd: int = 2) -> str:
    """裸数字格式化。z 值 / p 值 / 比率这类不是百分数的量用它。

    病灶：之前 `z = {z}` 直接插值，打印出 0.40564424971219715 —— DM-147。
    """
    if x is None:
        return '—'
    try:
        return f'{float(x):.{nd}f}'
    except (TypeError, ValueError):
        return '—'


def _ci_label(alpha) -> str:
    """置信水平标签。excess_ci.alpha 是【显著性水平】(0.05)，
    置信水平 = 1 - alpha = 95%。

    病灶：曾把 alpha 当百分数直接 pct_rank，打印成 "5% 区间"（语义反了）—— DM-147。
    """
    try:
        a = float(alpha)
    except (TypeError, ValueError):
        return '95%'
    if not (0.0 < a < 1.0):
        return '95%'
    return f'{(1.0 - a) * 100:.0f}%'


def _nb_base_ret(nb: Dict):
    """neighborhood.base 是 dict{return,sharpe,trades}，不是标量。

    病灶：早期按标量取导致 `基准收益 —` —— DM-147。
    兼容两种形态：旧版可能是裸数字。
    """
    b = nb.get('base')
    if isinstance(b, dict):
        return b.get('return')
    return b


def _nb_worst_line(nb: Dict) -> str:
    """worst_variant 是 dict，只取人话字段 desc + 收益影响，别把整个 dict 打印出来。"""
    w = nb.get('worst_variant')
    if not w:
        return ''
    if isinstance(w, dict):
        desc = w.get('desc') or w.get('dim') or '未知变动'
        delta = w.get('delta')
        tail = f'（这一项让收益变动 {pctv(delta)}）' if delta is not None else ''
        trades = w.get('trades')
        if trades is not None:
            tail += f'，交易数 {trades}'
        return f'  最脆弱的一改：{desc}{tail}\n'
    return f'  最脆弱：{w}\n'


def _v(ok_text: str, cond: bool, bad_text: str) -> str:
    return f'✅ {ok_text}' if cond else f'⚠️  {bad_text}'


# ── DM-174：「二元开关塞多态」专项修正 ──────────────────────────────
# 只要某分支有 ≥2 种「不通过」原因，就不能用一个 bool 的文案糊过去
# （DM-173 在 CI 卡上抓出、DM-174 横向扫到的同类）。以下两个 helper 把
# 被二元开关吃掉的多态状态显式还原。

# 参数稳定性 grade 是【三态】robust / moderate / fragile，不是 bool。
_NEIGHBORHOOD_ARROW = {
    'robust':   '✅ 像山丘（周围差不多），策略稳',
    'moderate': '⚠️  一般：有敏感维度，换个参数结果会变（但还没到孤峰）',
    'fragile':  '⚠️  像针尖（一动就崩），是碰巧撞出来的',
}


def _grade_arrow(grade) -> str:
    """参数稳定性 grade → 结论文案（robust / moderate / fragile 三态）。

    旧版 `_v(..., grade == 'robust', '像针尖…')` 把 moderate 也当成 fragile，
    与 confidence.py 的 gtxt{'moderate':'一般'} 口径打架。
    """
    return _NEIGHBORHOOD_ARROW.get(grade, f'⚠️  等级未知（grade={grade!r}），无法判定稳定性')


def _pbo_arrow(p: Dict, med: float) -> str:
    """PBO → 结论文案（含 `stable` 态；DM-174）。

    旧版 `_v(..., med < 0.20, pbo.verdict)` 只用中位数一个 bool ——
    当 `stable=False` 且 `med<0.20` 时打 ✅「可信」，与同一张卡上一行的
    「不一致，样本对切块方式敏感」以及上游 verdict（'△ 各分辨率结果不一致…'）
    自相矛盾。gate 仍是 med<0.20（与 confidence.py 口径一致，stable 只作保留项），
    所以这里保持 ✅ 的同时如实带出「不一致」保留，文案与 gate 不打架。
    """
    verdict = p.get('verdict') or ''
    if med < PBO_PASS_LINE:
        return ('✅ 训练优势能延续到考试，选择流程可信' if bool(p.get('stable', True))
                else '✅ 中位数偏低，但各分辨率结果不一致（跨度大）—— 结论需保留')
    return verdict or f'⚠️  选择流程偏弱（PBO={med:.3f} ≥ {PBO_PASS_LINE:.2f}）'


# ══════════════════════════════════════════════════════════════════
#  四、绿灯 / 黄灯 / 红灯
# ══════════════════════════════════════════════════════════════════

def build_verdict(rep: Dict) -> Dict:
    """把原始 report 压成 {level, verdict, one_line, why[], action}。

    level: green=可以用 / red=不要用 —— **二值**（T91 复核确认）。
    历史文档写过的 "yellow=有条件可用" 决策层**不产生**：P0 全是致命项
    （安慰剂检验 / 多重比较惩罚 / OOS 置信区间），任一项不过都不能"有条件推荐"，
    故与"原结论=不要用"一并归 red（刻意保守，不是漏写）。
    展示层仍保留 yellow 枚举位（`_PLAIN_LEVEL` / 前端 v2Label 等）——
    那是"渲染能力"（被 test_plain_summary 三态单测覆盖），与决策层无关。
    """
    headline = rep.get('headline', '')
    reasons = list(rep.get('reasons') or [])
    ra = rep.get('rigor') or {}
    cards = classify_rigor(ra)
    p0_fail = [c for c in cards if c['level'] == 'P0'
               and c['_g'] and not c['_g']()]

    bn = rep.get('benchmark') or {}
    attr = bn.get('attribution') or {}
    ret = (bn.get('combo_result') or {}).get('return')
    bh = next((x for x in bn.get('benchmarks', [])
               if x.get('name') == '买入持有'), {})
    bh_ret = bh.get('return')

    why: List[str] = []
    action = ''

    # ── DM-156：数字口径必须标明，否则同一份报告里会出现 ──
    #    "买入持有 -3.61%"（逐折考试段）与 "买入持有 +4.43%"（全区间）并列，
    #    看起来像自相矛盾。所有数字都要带区间标签。
    oos_mean = rep.get('wf_oos_mean')
    bh_mean = rep.get('wf_bh_mean')
    if oos_mean is None:
        # 从 folds 现场算（build_report 里已算过，但没存进 rep）
        _f = rep.get('folds') or []
        if _f:
            oos_mean = sum(x.get('oos_return', 0) for x in _f) / len(_f)
            bh_mean = sum(x.get('oos_bh_return', 0) for x in _f) / len(_f)

    # ── 归因：这套配方的价值到底来自哪一部分 ──
    se = attr.get('signal_edge')       # 买点选择的独立贡献
    pa = attr.get('passive_avg_excess')  # 被动风控的贡献

    # ── 红灯判定：二值（T91）──
    #   red = 原始结论为"不要用" 或 任一 P0 审计不过；green = 其余。
    #   曾有一条 `elif p0_fail:` 的黄灯分支，但上面 if 已含 `or p0_fail` →
    #   该 elif 恒 False（死代码），yellow 永不触发（T91 实测证）。
    #   设计取舍：P0 项全是致命项（安慰剂 / 多重比较 / OOS 置信区间），
    #   任一项不过都不该给"有条件可用" → 归 red（刻意保守，不是遗漏）。
    # ⚠️ DM-156：reasons 是 build_report 给的固定四条 ——
    #   [0] 几折里几折跑赢  [1] OOS 平均 vs 买入持有
    #   [2] 归因（买点/风控）  [3] 评估组合数与耗时
    # 其中 [1][2] 会被下面「逐折考试段」「价值来源」两行替代（避免同义重复），
    # 所以这里只取 [0]，最后再补 [3]。
    _r0 = reasons[:1]
    _r_last = reasons[3:4]
    if '不要用' in headline or p0_fail:
        level = 'red'
        one = '不要用这套配方'
        if '不要用' not in headline:
            why.append(f'严谨性审计有 {len(p0_fail)} 项关键项未通过')
        for r in _r0:
            why.append(r)
    else:
        level = 'green'
        one = '可以考虑用'
        for r in _r0:
            why.append(r)

    # ── 逐折考试段（带口径标签）──
    if oos_mean is not None and bh_mean is not None:
        why.append(f'逐折考试段（年化）：策略平均 {pctv(oos_mean)} vs 买入持有 {pctv(bh_mean)}'
                   f'（{len(rep.get("folds") or [])} 折的平均，每折都是没参与训练的数据）')

    # ── 全区间对照（带口径标签）──
    if ret is not None and bh_ret is not None:
        diff = ret - bh_ret
        why.append(f'全区间对照：策略年化 {pctv(ret)} vs 买入持有 {pctv(bh_ret)}'
                   f'（差 {pctv(diff)}）—— 这一段含训练数据，仅供参考')

    # ── ★ 最有价值的一条：价值来自「选得准」还是「躲得好」──
    edge_note = ''
    if se is not None and pa is not None:
        if se <= 0 and pa > 0:
            edge_note = ('全部来自「少交易 / 躲下跌」，不是「买点选得准」'
                         '—— 买点贡献是负的，换掉它结果不会更差')
            why.append(f'价值来源：买点选择贡献 {pctv(se)}（负）· '
                       f'躲下跌/少交易贡献 {pctv(pa)}（正）')
        elif se > 0:
            edge_note = '买点选择本身有正贡献，不只是靠躲下跌'
            why.append(f'价值来源：买点选择贡献 {pctv(se)}（正）· '
                       f'风控贡献 {pctv(pa)}')
        else:
            why.append(f'价值来源：买点 {pctv(se)} · 风控 {pctv(pa)} —— 两者都不理想')

    # ── 出手条件：明确「什么情况下这个结论才成立」──
    #   二值（red / green）—— 与上面 level 判定一致，无 yellow 分支（T91）。
    if level == 'red':
        if edge_note:
            action = (f'这套配方的价值{edge_note}。'
                      f'所以：可以把它当"风控模板"（机械地少交易、控回撤），'
                      f'但不要指望它告诉你买什么 —— 它的买点相对随机没有优势。')
        else:
            action = ('当前证据不支持按此配方操作。'
                      '要推翻这个结论，需要：更多数据（当前折数太少）、'
                      '或换一批买点策略重测。')
    else:
        action = '可按此配方操作。仍建议先用小仓位实盘验证 1~2 个季度。'

    # 收尾补上"评估规模"（信息性，放最后不干扰判断）
    for r in _r_last:
        why.append(r)

    return {
        'level': level, 'verdict': one, 'one_line': headline,
        'why': why, 'action': action,
        # DM-156：把"这套配方的价值来自哪里"单独输出 ——
        # 用户反馈"没有我想要的东西"，而这条（买点负贡献 / 风控正贡献）
        # 恰恰是最该拿走的结论，不能再埋在中段。
        'value_source': edge_note,
        'p0_fail': [c['title'] for c in p0_fail],
        # 病灶：原来直接塞 classify_rigor 的 cards（带 _d/_g 两个 lambda），
        # json.dump 报 "Object of type function is not JSON serializable"，
        # 整个 evolve 任务 500 —— DM-147。
        # verdict 只需要「标题 + 是否通过」这个摘要，明细由 cards_for_api 单独提供。
        'cards': [
            {'level': c['level'], 'title': c['title'],
             'passed': (bool(c['_g']()) if c.get('_g') else None)}
            for c in cards
        ],
        'ret': ret, 'bh_ret': bh_ret,
    }


# ══════════════════════════════════════════════════════════════════
#  四人话版摘要（T60）—— 把工程字段翻译成"听汇报的人"能直接读的一段话
# ══════════════════════════════════════════════════════════════════
#
#  为什么单独做一层（DM-208）：
#    verdict_v2 / rigor_cards 是"工程版"——面向排查问题的人，字段齐全但术语密（DSR/PBO/折数）。
#    使用者的直接反馈是"看不懂在说什么"。这里把同一份 rep 再压一层成"人话版"：
#      结论先行 → 3~5 个关键数字配白话解释 → 风险直白提示 → 一句可执行建议。
#    纯新增函数，不改任何既有字段，可被 evolve.py 直接挂到 rep['plain_summary']。
#  遵守 DM-156：所有涉及收益的数字都标清"哪个区间"（全区间 / 逐折考试段）。

# 首屏「一句话结论」三态文案（T66）：
#   每态在一句里交代「能不能用 → 为什么」，「怎么办」由紧随其后的 advice 承载
#   （首屏同一块内「怎么办：…」一行）→ 三要素在首屏一眼可读全。
#   不把「怎么办」也塞进本行：否则同一屏会出现两条几乎相同的建议（T66 反例）。
_PLAIN_LEVEL = {
    'green':  '这套配方可以考虑用 —— 关键体检全过。',
    'yellow': '这套配方只能小仓位试、别当真 —— 有几项关键体检没过。',
    'red':    '这套配方现在不要用 —— 有致命审计没过关。',
}


def _plain_headline(level: str, blockers: List[str]) -> str:
    """首屏「一句话结论」：能不能用 + 为什么（怎么办由 advice 承载）。

    红灯有两种来源（build_verdict）：① 有致命审计（P0）没过 → 有 blockers 名目；
    ② 原始结论就是"不要用"（考试成绩没过关，P0 未必不过）→ blockers 为空。
    ② 不能照搬「有致命审计没过关」（那是 ① 的口径），给一条对应的实话 —— T66。
    """
    if level == 'red' and not blockers:
        return ('这套配方现在不要用 —— '
                '它在"没见过的数据"上没能压过"什么都不做"。')
    return _PLAIN_LEVEL.get(level, '这套配方的结论还不确定。')

# 工程术语（风险项）→ 一句白话。命中即替换，取首个命中的规则。
_PLAIN_RISK_RULES = [
    ('安慰剂', '选出来的配方和"随便乱选一堆组合"分不出高下 —— 看起来的好可能只是运气。'),
    ('DSR', '系统试了很多种配方；扣掉"试得越多、越容易碰巧撞到好的"这份加成后，不达标。'),
    ('多重比较', '系统试了很多种配方；扣掉"试得越多、越容易碰巧撞到好的"这份加成后，不达标。'),
    ('选择流程', '从一堆配方里"挑冠军"这件事本身不太可靠 —— 训练时挑出的第一，考试时未必还站得住。'),
    ('参数稳定性', '配方稍微改一点，结果就变很多 —— 像是刚好碰巧凑出来的那组参数。'),
    ('孤峰', '配方稍微改一点，结果就变很多 —— 像是刚好碰巧凑出来的那组参数。'),
    ('脆弱', '配方稍微改一点，结果就变很多 —— 像是刚好碰巧凑出来的那组参数。'),
    ('独立性', '每天的涨跌前后相关，普通统计检验可能高估了它真正的本事。'),
    ('不独立', '每天的涨跌前后相关，普通统计检验可能高估了它真正的本事。'),
    ('OOS', '用来考试的数据段太少，换个时间段结论可能就变。'),
    ('置信区间', '用来考试的数据段太少，换个时间段结论可能就变。'),
    ('折数', '用来考试的数据段太少，换个时间段结论可能就变。'),
    ('CPCV', '还没做"换各种时间切法看稳不稳"的检查。'),
]


def _risk_to_plain(text: str) -> str:
    """把一条工程风险文案翻成白话；翻不了返回空串（调用方跳过）。"""
    t = text or ''
    for kw, plain in _PLAIN_RISK_RULES:
        if kw in t:
            return plain
    return ''


def _plain_risks(conf: Dict, limit: int = 3) -> List[str]:
    """从 confidence 的失败项与 caveats 里挑风险，翻成白话并去重，最多 limit 条。"""
    seen, out = set(), []
    pool = (list(conf.get('failed_p0') or [])
            + list(conf.get('failed_p1') or [])
            + list(conf.get('caveats') or []))
    for item in pool:
        p = _risk_to_plain(item)
        if p and p not in seen:
            seen.add(p)
            out.append(p)
        if len(out) >= limit:
            break
    return out


def build_plain_summary(rep: Dict) -> Dict:
    """把一份 evolve 报告压成「人话版摘要」。

    返回 {
      'code', 'level', 'headline',
      'key_numbers': [{'label','value','plain'} …3~5 条],
      'risks': [一句白话风险, …],
      'advice': 一句可执行建议（不含问号）,
      'blockers': [致命项名目, …]（T76）,
      'lifecycle': {…} 或 None（T77）,
      'fold_note': '本次结论基于 N 折…' 或 None（T89）,
      'exec_note': '成交口径披露…'（T138，恒定非空）,
    }
    """
    vv = rep.get('verdict_v2') or {}
    conf = rep.get('confidence') or {}
    bn = rep.get('benchmark') or {}
    folds = rep.get('folds') or []

    level = vv.get('level') or 'red'
    # T66：blockers 提前算 —— headline 需要据"有没有致命项"区分红灯的两种来源
    blockers = list(vv.get('p0_fail') or [])
    headline = _plain_headline(level, blockers)

    comp = bn.get('combo_result') or {}
    ret = vv.get('ret')
    if ret is None:
        ret = comp.get('return')
    bh_ret = vv.get('bh_ret')
    if bh_ret is None:
        bh_ret = next((x.get('return') for x in bn.get('benchmarks', [])
                       if x.get('name') == '买入持有'), None)

    oos_mean = bh_mean = None
    if folds:
        oos_mean = sum(x.get('oos_return', 0.0) for x in folds) / len(folds)
        bh_mean = sum(x.get('oos_bh_return', 0.0) for x in folds) / len(folds)

    # ── 3~5 个关键数字，每个都配一句白话 ──
    nums: List[Dict] = []

    if bh_ret is not None:
        nums.append({
            'label': '这只票同期',
            'value': pctv(bh_ret),
            'plain': (f'什么都不做、一直满仓拿着不动，这段历史里大约每年 {pctv(bh_ret)}。'
                      f'这是所有策略要打败的底线。'),
        })

    if ret is not None:
        if bh_ret is not None:
            tail = ('比什么都不做还差' if ret < bh_ret else '比什么都不做略强')
        else:
            tail = ''
        nums.append({
            'label': '这套策略的成绩',
            'value': pctv(ret),
            'plain': (f'按这套配方交易，全区间年化 {pctv(ret)}'
                      + (f'（同期一直拿着是 {pctv(bh_ret)}，{tail}）。' if bh_ret is not None else '。')),
        })

    if oos_mean is not None:
        if oos_mean < (bh_mean or 0):
            judge = '还不如什么都不做'
        elif oos_mean < 0:
            judge = '比同期基准好一点，但两边都还是亏的，谈不上本事'
        else:
            judge = '比基准好，算真本事'
        nums.append({
            'label': '在它没见过的数据上',
            'value': pctv(oos_mean),
            'plain': (f'把历史切成 {len(folds)} 段、每段都拿没参与训练的数据单独考它，'
                      f'平均年化 {pctv(oos_mean)}（同期基准 {pctv(bh_mean)}）—— '
                      f'这才是真本事，{judge}。'),
        })

    score = conf.get('score')
    if score is not None:
        lvl_label = conf.get('level_label') or ''
        nums.append({
            'label': '值不值得信',
            'value': f'{float(score):.0f} / 100',
            'plain': (f'系统体检给了 {float(score):.1f} 分'
                      + (f'（{lvl_label}）' if lvl_label else '')
                      + ' —— 分越低越别信这套配方。'
                      # T116：精度错觉治理 —— 这个分数是"点估计"（固定搜索种子 42 那条路径的
                      # 结果，evolve.py:382 写死）。T115 实测同一输入换一条搜索路径，confidence.score
                      # 跨种子极差 27.5 / 45 / 40 分 → 在数字旁明示，别把小数位当精确值。
                      # 与 T89 fold_note（折数轴）互补：这条讲的是"搜索路径轴"。
                      + '（这是"点估计"——它只是固定那条搜索路径的结果：'
                      + '换个随机起点重跑，这个分数可差 20~45 分，别把小数位当精确值。）'),
        })

    n_trials = (rep.get('rigor') or {}).get('n_trials')
    if folds or n_trials:
        parts = []
        if folds:
            parts.append(f'{len(folds)} 段')
        if n_trials:
            parts.append(f'试了 {int(n_trials)} 套')
        nums.append({
            'label': '样本够不够',
            'value': ' · '.join(parts) if parts else '—',
            'plain': (f'一共只用了 {len(folds)} 段数据来考试'
                      + (f'，却要试 {int(n_trials)} 种配方才挑出这一个' if n_trials else '')
                      + ' —— 挑得多、考得少，很容易是运气。'),
        })

    nums = nums[:5]

    risks = _plain_risks(conf)

    # ── T76：致命项硬信号（否决项）──
    # 工程版报告被折叠后，`verdict_v2.p0_fail`（"这些不过，结论作废"）跟着被藏起，
    # 而 risks 只给"白话风险"、不给硬计数与名目 → 最关键的否决信号在首屏消失。
    # 这里把致命项独立成 blockers（纯新增字段，直接取自 verdict_v2.p0_fail，
    # 与结论同源、非二次判定），供人话版首屏与折叠条展示。
    # （blockers 已在函数开头算好，T66：headline 需要它 → 不在此重复赋值）

    # ── T77：配方生命周期状态（"现在该不该用" + 趋势）──
    # 工程版报告被折叠后，`lifecycle`（四态 healthy/watch/decaying/failed + 趋势 delta）
    # 跟着被藏进工程版；而人话版摘要只有"这一次能不能用"的结论（headline 取自 verdict_v2），
    # 缺"随时间变好还是变差"这一层。这里把 lifecycle 透传成派生字段（**同源**，直接取自
    # rep['lifecycle']，不做二次判定 → 不触 DM-156），供首屏与纯文本展示。
    lc = rep.get('lifecycle') or {}
    lc_field = None
    if isinstance(lc, dict) and lc.get('label'):
        _t = lc.get('trend') or {}
        lc_field = {
            'state': lc.get('state'),
            'label': lc.get('label'),
            'direction': _t.get('direction'),
            'delta_score': _t.get('delta_score'),
        }

    # ── T89：折数敏感性稳定性提示（T65 研究产品化）──
    # T65 实测（`tools/research/test_fold_sensitivity.py`）：同一 seed / 标的 / 搜索下，
    # 只把折数换成 2/3/5/8 就会让 `rigor.dsr.dsr` 0.042↔1.000、`confidence.score` 12.5↔30
    # （逐位可复现 → 是折数因果，不是噪声）。T96 在 T13 确定性修复后复验（同一脚本、PYTHONHASHSEED=0）：
    # `headline.grade` **不再随折数乱跳**（002583 四折恒 fail；6 择标里仅 600652 grade 会翻），
    # DSR/可信度仍会翻 → 原文案「分级与 DSR 就会改变」已过度断言"分级"，据此改为"DSR 与可信度"。
    # 但报告把"用了几折"藏进了工程版折叠区 → 首屏看不出"这个数字只对 X 折成立"。这里把它透传到结论处。
    # **同源**：n_folds 直接取 rep['reproducibility']['n_folds']（复用已有字段，不新增
    # n_folds 字段），不做二次判定 → 不触 DM-156「两个结论打架」。
    _nfold = (rep.get('reproducibility') or {}).get('n_folds')
    fold_note = None
    if isinstance(_nfold, int) and _nfold > 0:
        fold_note = (f'本次结论基于 {_nfold} 折交叉验证（walk-forward）。'
                     f'实测：只把折数换成 2/3/5/8（其余参数不变），'
                     f'DSR 与可信度就会改变（个别标的连分级也会翻）—— '
                     f'所以"能用/不能用"只对 {_nfold} 折成立，'
                     f'换个折数结论可能翻，别把它当成定论。')

    advice = (vv.get('action') or '').strip()
    if not advice:
        advice = {
            'green':  '可以先用小仓位实盘试 1~2 个季度，别一上来就重仓。',
            'yellow': '先放进"观察名单"，小仓位跟进，等关键体检全过再加大。',
            'red':    '先别按这套配方操作；要么补更多数据重跑，要么换一批买点策略重测。',
        }.get(level, '结论还不确定，建议先别据此操作。')
    advice = advice.replace('？', '。').replace('?', '。')

    return {
        'code': rep.get('code', ''),
        'level': level,
        'headline': headline,
        'key_numbers': nums,
        'risks': risks,
        # T76：致命项名目（硬否决信号）—— 折叠态下也必须可见
        'blockers': blockers,
        # T77：配方生命周期（"现在该不该用" + 趋势）—— 折叠态下也必须可见
        'lifecycle': lc_field,
        # T89：折数敏感性稳定性提示 —— 结论只对当前折数成立（同源透传 n_folds）
        'fold_note': fold_note,
        # T138：成交口径披露上首屏 —— 把 T137 的两句「单一来源」常量
        # **同源透传**成一个派生字段（直接拼接 EXEC_DISCLOSURE + EXEC_CAPACITY_HINT，
        # 不做任何二次判定 → 不触 DM-156「两个结论打架」），供 EvolveView 首屏展示。
        # 字段恒存在（两句恒非空）→ 前端 `v-if` 非空即渲染，红灯/绿灯都一样披露。
        'exec_note': f'{EXEC_DISCLOSURE} {EXEC_CAPACITY_HINT}',
        'advice': advice,
    }


def format_plain_summary(rep: Dict) -> str:
    """把人话版摘要渲染成纯文本（可直接贴给用户 / 前端展示）。"""
    s = build_plain_summary(rep)
    code = s.get('code') or ''
    title = f'{code} 策略进化 · 人话版摘要'.strip()
    L: List[str] = []
    A = L.append
    A('━━━ ' + title + ' ' + '━' * max(0, 46 - len(title)))
    A('')
    A(f'【结论】{s["headline"]}')
    A('')
    # T76：致命项紧跟结论 —— 纯文本输出同样不能被"折叠"藏掉否决信号
    if s.get('blockers'):
        A(f'【致命项】{len(s["blockers"])} 项致命审计未通过（这些不过，结论作废）：')
        A('  ' + '、'.join(s['blockers']))
        A('')
    # T77：配方状态（"现在该不该用" + 趋势）—— 纯文本同样不能被"折叠"藏掉
    lc = s.get('lifecycle') or {}
    if lc.get('label'):
        _line = f'【配方状态】{lc["label"]}'
        if lc.get('direction'):
            _line += f' · 趋势 {lc["direction"]}'
        if lc.get('delta_score') is not None:
            _line += f'（较上次 {lc["delta_score"]:+.1f} 分）'
        A(_line)
        A('')
    # T89：折数敏感性提醒 —— 紧跟结论/配方状态，提示"这个结论只对当前折数成立"
    fn = s.get('fold_note')
    if fn:
        A(f'【稳定性提醒】{fn}')
        A('')
    A('【几个关键数字】')
    for i, n in enumerate(s['key_numbers'], 1):
        A(f'  {i}) {n["label"]} · {n["value"]}')
        A(f'     → {n["plain"]}')
    if not s['key_numbers']:
        A('  （这份报告没有可提炼的数字）')
    A('')
    A('【要当心的】')
    if s['risks']:
        for r in s['risks']:
            A(f'  · {r}')
    else:
        A('  · 本次未发现明显的体检红灯。')
    A('')
    # ── T137：成交口径披露（T135 方案 B）──
    # 人话版也必须交代：上面所有收益都建立在「任意金额都能全额成交」的假设上。
    # T135 实证低流动性票在 1000 万本金下 Δ年化可达 −25~−32pp → 不披露＝系统性高估。
    # **纯文本行**（前端渲染的是 build_plain_summary 的字段，不是本函数输出）
    # → 不新增任何被前端 result.* 读取的字段（不触 DM-210 fixture 重算）。
    A('【成交口径】')
    A(f'  {EXEC_DISCLOSURE}')
    A(f'  {EXEC_CAPACITY_HINT}')
    A('')
    A('【怎么办】')
    A(f'  {s["advice"]}')
    return '\n'.join(L)


LEVEL_STYLE = {
    'red':   ('🔴', '不要用'),
    'yellow': ('🟡', '有条件可用'),
    'green':  ('🟢', '可以考虑用'),
}


# ══════════════════════════════════════════════════════════════════
#  五、主格式化函数
# ══════════════════════════════════════════════════════════════════

def format_report_v2(rep: Dict, show_glossary: bool = True) -> str:
    """DM-146 改版后的报告：三层结构 + 严重性排序 + 术语表。"""
    if rep.get('error'):
        return f'\n运行失败：{rep["error"]}\n'

    L: List[str] = []
    A = L.append
    v = build_verdict(rep)
    icon, label = LEVEL_STYLE[v['level']]

    # ═══ 第 1 层：30 秒结论 ═══
    A('━' * 70)
    A(f'  {rep.get("code", "")} 策略自进化报告')
    A('━' * 70)
    A('')
    # DM-160：配方状态 —— 放在最顶，一个词回答"现在该不该用"
    lc = rep.get('lifecycle')
    if isinstance(lc, dict) and lc.get('label'):
        A(f'  ┌─ 配方状态：{lc["label"]}'
          f'（可信度 {lc.get("score")}）')
        _t = lc.get('trend') or {}
        if _t.get('delta_score') is not None:
            A(f'  │  趋势 {_t.get("direction")}'
              f'（较上次 {_t["delta_score"]:+.1f} 分，历史 {lc.get("history_n")} 次）')
        else:
            A(f'  │  {_t.get("direction", "首次评估")}')
        for _r in (lc.get('reasons') or [])[:2]:
            A(f'  │  · {_r}')
        for _a in (lc.get('actions') or [])[:2]:
            A(f'  │  → {_a}')
        A('  └' + '─' * 60)
        A('')
    A(f'  {icon}  {label}：{v["verdict"]}')
    if v['p0_fail']:
        A(f'     ⚠️ 关键审计未通过：{"、".join(v["p0_fail"])}')
    # DM-155：结论可信度合成（九项审计 → 一个等级 + 一个分数）
    conf = rep.get('confidence')
    if isinstance(conf, dict) and conf.get('level'):
        A('')
        A(f'  结论可信度：{conf.get("level_label", conf["level"])}')
        A(f'    评分 {conf.get("score", 0)}/100'
          f'（关键 {conf.get("p0_pass_rate", 0):.0%} · '
          f'重要 {conf.get("p1_pass_rate", 0):.0%} · '
          f'参考 {conf.get("p2_pass_rate", 0):.0%}）')
        # T116：精度错觉治理 —— 与 plain_summary 同源口径，明示这个分数是"点估计"
        # （固定搜索种子），换一条搜索路径可漂 20~45 分（T115）。
        A('    （这个分数是"点估计"：换个随机起点重跑可差 20~45 分，别当精确值）')
        _cv = conf.get('caveats') or []
        if _cv:
            A(f'    打折项 {len(_cv)} 条：')
            for _x in _cv[:5]:
                A(f'      · {_x}')
    A('')
    A('  为什么')
    for w in v['why'][:5]:
        A(f'    · {w}')
    A('')
    # DM-156：原标题是"下一步"，但内容其实是"这套配方能拿来做什么 / 不能做什么"。
    # 用户反馈"没有我想要的东西" —— 标题和内容对不上是原因之一。
    A('  那能用它做什么')
    A(f'    → {v["action"]}')
    A('')

    # ═══ 第 1 层附：零件诊断（DM-157）═══
    # 用户反馈："只做检验然后告诉我不能用 哪个不能用？不能用你要解决问题呀"
    # 所以除了"能不能用"，还要给出"动哪个零件、换成什么"。
    ca = rep.get('component_audit')
    if isinstance(ca, dict) and 'error' not in ca and ca.get('baseline') is not None:
        A('━' * 70)
        A('  【零件诊断】哪个零件拖后腿、换成什么（诊断结果，需再验证才可用）')
        A('━' * 70)
        A('')
        A(f'  当前配方年化 {pctv(ca["baseline"])}'
          f'（诊断区间 {ca.get("baseline_trades", "?")} 笔交易）')
        if ca.get('note'):
            A(f'  ⚠️ {ca["note"]}')
        A('')
        imp = ca.get('importance') or {}
        zh_part = {'buy': '买点策略', 'sell': '卖点策略', 'exit': '出场参数'}
        A('  各零件敏感度（换掉它，年化最多能改善多少）：')
        for _k in ('buy', 'sell', 'exit'):
            _vv = imp.get(_k) or {}
            _b = _vv.get('best')
            if _b is None:
                continue
            _tag = '  ← 瓶颈' if ca.get('bottleneck') == _k else ''
            A(f'    {zh_part[_k]:8s} {pctv(_b)}'
              f'（换成「{_vv.get("best_label")}」，共试 {_vv.get("n")} 个）{_tag}')
        for _key, _title in (('buy_swap', '换买点 · TOP3'),
                             ('sell_swap', '换卖点 · TOP3')):
            _lst = ca.get(_key) or []
            if not _lst:
                continue
            A('')
            A(f'  {_title}：')
            for _x in sorted(_lst, key=lambda z: -z['ret'])[:3]:
                A(f'    {pctv(_x["ret"])}（{pctv(_x["delta"])}）  {_x["label"]}')
        A('')
        for _s in (ca.get('suggestions') or []):
            A(f'    · {_s}')
        A('')

    # ═══ 第 1 层附二：改善验证（DM-158）═══
    # 零件诊断只是"可能有用"，这一步回答"样本外到底成不成立"。
    iv = rep.get('improve_validation')
    if isinstance(iv, dict) and 'error' not in iv and iv.get('baseline'):
        _b = iv['baseline']
        A('━' * 70)
        A('  【改善验证】上面的建议，拿到样本外测了一遍')
        A('━' * 70)
        A('')
        if iv.get('overlap_warning'):
            A(f'  {iv["overlap_warning"]}')
            A('')
        A(f'  基线（当前配方）：{iv.get("n_folds", 3)} 折样本外平均超额 '
          f'{pctv(_b.get("excess_mean"))}（跑赢 {_b.get("beat")}/{_b.get("n_folds")} 折）')
        A('')
        _cands = iv.get('candidates') or []
        if _cands:
            A(f'    {"改善方案":30s}{"样本外超额":>11s}{"跑赢":>7s}  结论')
            for _r in _cands:
                _o = _r['oos']
                # DM-174：旧版二元「ok ? 成立 : 不成立」把「等价 / 更差 / 不稳」
                # 三种不成立原因糊成一句 —— 与 component_audit 同源，共用 helper。
                _mk = improve_verdict(_r)
                _d = _r['delta_excess']
                _dt = '等价' if abs(_d) < 1e-9 else f'{_d:+.1%}'
                A(f'    {_r["label"][:28]:30s}{pctv(_o["excess_mean"]):>11s}'
                  f'{f"{_o["beat"]}/{_o["n_folds"]}":>7s}  {_mk}（{_dt}）')
        A('')
        _nv = len(iv.get('verified') or [])
        _nr = len(iv.get('rejected') or [])
        A(f'  → 样本外成立 {_nv} 个 / 不成立 {_nr} 个')
        if _nr:
            # DM-174：不成立有多种原因，别一律扣"过拟合"帽子（逐行结论列已分开标注）
            A('    ⚠️ 未成立的原因不一：➖ 等价（该参数没起作用）/ '
              '⚠️  不稳（均值升但没一折跑赢）/ ❌ 不如基线 —— 见上表结论列')
        A('')

    # ═══ 第 2 层：关键审计（按 P0 → P1 → P2 排序）═══
    # 病灶：原来读 v['cards']（build_verdict 的返回），但 build_verdict 改成
    # 纯数据摘要后 cards 里就没有 _d/_g 了 → KeyError: '_g'。DM-147
    # 正确做法：这里直接向 classify_rigor 要原始卡片，明细渲染只在这一处发生。
    cards = classify_rigor(rep.get('rigor'))
    if cards:
        A('━' * 70)
        A('  【关键审计】先看这里 —— 按「是否致命」排序，P0 不过就不用往下看了')
        A('━' * 70)
        for lv, name in (('P0', '致命项（不过则结论作废）'),
                         ('P1', '重要项（削弱可信度）'),
                         ('P2', '参考项（不改变结论）')):
            sub = [c for c in cards if c['level'] == lv]
            if not sub:
                continue
            A('')
            A(f'  ▌{lv} {name}')
            for c in sub:
                ok = c['_g']() if c['_g'] else None
                mark = '' if ok is None else ('  ✅通过' if ok else '  ❌未通过')
                A(f'   ┌─ {c["title"]}{mark}')
                try:
                    A(c['_d']())
                except Exception as e:                       # 报告不能因审计崩
                    A(f'    （渲染失败：{e}）')
                A('   └' + '─' * 60)
        A('')

    # ═══ 第 2 层附：配方与逐折 ═══
    A('━' * 70)
    A('  【配方详情】系统给这只股票配了什么')
    A('━' * 70)
    for f in rep.get('folds', [])[:1]:
        A(f'    {f.get("combo")}')
    A('')
    folds = rep.get('folds') or []
    if folds:
        A('  逐折考试记录（训练段找配方 → 测试段考卷）')
        _emb = rep.get('embargo')
        if _emb:
            A(f'    ⓘ 训练段末尾保留 {_emb} 根缓冲（避开"末尾强制平仓"把训练成绩抬高）')
        A(f'    {"折":<4}{"测试区间":<26}{"训练(年化)":>10}{"考试(年化)":>10}'
          f'{"买入持有(年化)":>11}{"超额(年化)":>10}')
        for f in folds:
            te = f'{f.get("test_range", ["", ""])[0]}~{f.get("test_range", ["", ""])[1]}'
            A(f'    {f.get("fold", 0):<4}{te:<26}{pctv(f.get("is_train_return")):>10}'
              f'{pctv(f.get("oos_return")):>10}{pctv(f.get("oos_bh_return")):>11}'
              f'{pctv(f.get("excess")):>10}')
        A('')

    bn = rep.get('benchmark') or {}
    cr = bn.get('combo_result') or {}
    if cr:
        A('  和其它做法比（同一区间）')
        A(f'    {"做法":<16}{"年化":>10}{"最大回撤":>11}{"夏普":>8}{"交易":>7}')
        A(f'    {"【本配方】":<16}{pctv(cr.get("return")):>10}{pctv(cr.get("drawdown")):>11}'
          f'{cr.get("sharpe", 0):>8.2f}{cr.get("trades", 0):>7}')
        for x in bn.get('benchmarks', []):
            A(f'    {x.get("name", ""):<16}{pctv(x.get("return")):>10}{pctv(x.get("drawdown")):>11}'
              f'{x.get("sharpe", 0):>8.2f}{x.get("trades", 0):>7}')
        A('')

    attr = bn.get('attribution') or {}
    if attr:
        A('  超额从哪来（把"多赚的部分"拆开）')
        A(f'    买点选得好带来的 : {pctv(attr.get("signal_edge"))}')
        A(f'    靠风控少亏带来的 : {pctv(attr.get("passive_avg_excess"))}')
        A(f'    → {attr.get("verdict", "")}')
        A('')

    # ═══ 第 3 层：术语表 ═══
    if show_glossary:
        A('━' * 70)
        A('  【术语对照】看不懂的词都在这')
        A('━' * 70)
        # 只输出本报告里真出现过的术语
        used = _collect_terms(rep)
        for t in used:
            txt = GLOSSARY.get(t) or explain(t)
            if not txt:
                continue                      # 无解释就不列，别让报告因 KeyError 崩
            A(f'    {t}')
            for line in txt.split('\n'):
                A(f'      {line}')
            A('')

    A('━' * 70)
    return '\n'.join(L)


def _collect_terms(rep: Dict) -> List[str]:
    """扫描报告里实际出现过的术语，按首次出现顺序返回。

    只收 GLOSSARY 里有解释的项 —— 没解释的写进报告只会增加噪音。
    """
    blob = repr(rep)
    found: List[str] = []
    for t in ('安慰剂检验', '执行时点', '参数稳定性', '样本独立性',
              '可执行性', '数据边界'):
        if t in blob:
            found.append(t)
    for t in ('DSR', 'OOS', '置信区间', '夏普', '最大回撤', '买入持有',
              '交易次数', 'n_eff', 'z 值', '‱', '一字板'):
        if t in blob:
            found.append(t)
    # 丢掉没有解释的（TERM_ALIAS 也查一遍）
    return [t for t in found if explain(t)]


# ══════════════════════════════════════════════════════════════════
#  六、单测自检
# ══════════════════════════════════════════════════════════════════

if __name__ == '__main__':
    fake = {
        'code': 'TEST001',
        'headline': '不要用',
        'reasons': ['3 折验证中 0/3 折跑赢买入持有', 'OOS 平均年化 -1.11%，买入持有 +6.61%'],
        'folds': [{'fold': 0, 'test_range': ['2020-01-01', '2023-01-01'],
                   'is_train_return': 0.14, 'oos_return': -0.0104,
                   'oos_bh_return': 0.0126, 'excess': -0.023,
                   'combo': '买[A+B] 卖[C] 出场[持≤5日+止盈20%]'}],
        'benchmark': {
            'combo_result': {'return': 0.0132, 'drawdown': -0.194, 'sharpe': 0.20, 'trades': 62},
            'benchmarks': [{'name': '买入持有', 'return': 0.0643, 'drawdown': -0.792,
                            'sharpe': 0.36, 'trades': 1}],
            'attribution': {'signal_edge': -0.0282, 'passive_avg_excess': -0.0229,
                            'verdict': '买点与风控均无正贡献'},
        },
        'rigor': {
            'placebo': {'z': 0.41, 'significant': False, 'n_perm': 60,
                        'best_excess': 0.0070, 'placebo_mean': -0.0205,
                        'placebo_std': 0.0677, 'percentile': 0.60},
            'dsr': {'dsr': 0.049, 'passes': False, 'n_trials': 130,
                    'observed_sharpe': 0.20, 'expected_max_sharpe': 0.54},
            'ci': {'point': -0.0211, 'lo': -0.2160, 'hi': 0.0075, 'n': 3},
            'lag': [{'lag': 0, 'return': 0.0132, 'drawdown': -0.194, 'sharpe': 0.20,
                     'delta_vs_lag0': 0.0},
                    {'lag': 1, 'return': 0.0, 'drawdown': -0.236, 'sharpe': 0.04,
                     'delta_vs_lag0': -0.0131}],
            'neighborhood': {'grade': '一般', 'base_ret': 0.0132, 'median_ret': 0.0132,
                             'best_delta': 0.0463, 'worst_delta': -0.1451,
                             'worst_variant': '去掉买点 MACD零轴上金叉', 'n_variants': 13},
            'independence': {'independent': True, 'rho1': -0.001, 'n': 5753, 'n_eff': 5753},
            'executability': {'no_limit': {'return': 0.0132}, 'with_limit': {'return': 0.0132,
                             'blocked_entry': 0, 'blocked_exit': 0}, 'delta_return': 0.0},
            'data_boundary': {'bias_note': '退市股已纳入（153/153），生存偏差已大幅缓解'},
        },
    }
    out = format_report_v2(fake)
    print(out)
    print(f'\n[自检] 报告 {len(out.splitlines())} 行，含 P0={sum(1 for c in classify_rigor(fake["rigor"]) if c["level"]=="P0")} 项')

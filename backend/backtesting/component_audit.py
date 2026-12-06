"""
组件级归因 —— 从"不能用"到"哪个零件不能用、换成什么"（DM-157）
=================================================================

问题（用户原话）：
> 只做检验 然后告诉我不能用 哪个不能用？不能用你要解决问题呀
> 不然让你自我进化干嘛

现有报告只说了"买点贡献 -2.94%"（聚合归因），但没说：
    · 买点里的哪个策略拖后腿？
    · 换成别的会不会更好？
    · 卖点/出场参数有没有问题？
    · 到底该动哪个零件？

**本模块做的是"拆零件 + 逐个替换"实验**：

    固定其余零件，只换一个 → 遍历候选池 → 看结果怎么变

产出：
    · 每个零件的"最佳替代"和"最差替代"
    · 零件的重要性排序（换掉它结果变化多大）
    · 明确的改善建议："把 X 换成 Y，预计提升 Z"

⚠️ 方法论提醒（必须遵守）：
    这是**诊断工具**，不是"再搜一遍最优"。如果拿它的结果去反向挑配方，
    就又多了一层数据挖掘。所以：
      · 它只报告"零件敏感度"，不报告"新最优配方"
      · 所有替换实验都在**同一区间**上进行（不宣称样本外有效性）
      · 发现的改善必须走完整 walk-forward 才算数
"""
from __future__ import annotations

from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np


def _bt(kl, prep, combo, cost, s: int, e: int, limit_check: bool, code: str,
        embargo: int = 20) -> Optional[Tuple[float, int]]:
    """在 [s, e) 上回测一个组合，返回 (年化收益, 交易笔数)。

    ⚠️ 口径说明（DM-157 实测踩过）：
       · 直接返回 `r.total_return` —— 它**本身就是年化**（backtest 内部做了年化，DM-154 确认）。
       · 第一版我以为是区间总收益、又乘了一次年数，结果 15 年区间的数字变成 +602%
         （其实年化只有 +14%），与报告其他地方的口径完全不一致。
       · 因为诊断区间对所有候选都一样长，**统一用年化比较即可**，不需要转换。

    ⚠️ 同时返回交易笔数：笔数为 0 的候选收益恒为 0，会在排名里污染「最好/最差」，
       调用方需要按笔数过滤。
    """
    from .per_stock_optimizer import backtest
    e_use = max(s + 20, e - max(0, int(embargo)))
    bmap = {i: v for i, v in prep['buy'].items() if s <= i < e_use}
    smap = {i: v for i, v in prep['sell'].items() if s <= i < e_use}
    try:
        r = backtest(kl[:e_use], combo, bmap, smap, prep.get('atr'), cost,
                     start_idx=s, code=code, limit_check=limit_check)
    except Exception:
        return None
    return float(r.total_return), int(r.trades)


def audit_components(kl: Sequence[dict], prep: Dict, combo,
                     strategy_pool: Sequence[str], cost,
                     start_idx: int = 120,
                     end_idx: Optional[int] = None,
                     label_fn=None,
                     limit_check: bool = True, code: str = '') -> Dict:
    """拆零件 + 逐个替换。

    参数
        combo        : 当前配方（StrategyCombo）
        strategy_pool: 候选策略池（通常是全部注册策略 + 缠论）
        end_idx      : DM-158 新增。诊断区间的终点（None = 到数据末尾）。
            ⚠️ 配 `validate_improvements(diag_end=...)` 使用：
            诊断只在 [start_idx, end_idx) 上做，验证在 [end_idx, n) 上做 ——
            这样才是真正的前后分离，而不是"同一段既挑又验"。
        label_fn     : 策略 ID → 中文名（可选）

    返回
        {
          'baseline': 当前配方收益,
          'buy_swap':  [{sid, label, ret, delta}, ...]  # 换买点策略
          'sell_swap': [...]
          'exit_swap': [...]                            # 换出场参数
          'importance': {buy, sell, exit}               # 各零件敏感度
          'bottleneck': 'buy'|'sell'|'exit'|None,       # 最该动的零件
          'suggestions': [str, ...]                     # 可执行建议
        }
    """
    from .per_stock_optimizer import StrategyCombo

    n = len(kl)
    e = int(end_idx) if end_idx else n          # DM-158：诊断区间可限定终点
    L = label_fn or (lambda x: x)

    _base = _bt(kl, prep, combo, cost, start_idx, e, limit_check, code)
    if _base is None:
        return {'error': '基准回测失败'}
    base, base_trades = _base

    out: Dict = {'baseline': base, 'baseline_trades': base_trades,
                 'buy_swap': [], 'sell_swap': [], 'exit_swap': []}
    # ⚠️ 基准无交易时，所有替换候选也会是 0，诊断失去意义 —— 直接说明。
    if base_trades == 0:
        out['note'] = ('当前配方在诊断区间内【没有产生任何交易】——'
                       '换卖点/换出场都不会有差异。瓶颈一定在买点策略上'
                       '（它没给出可执行的入场信号）。')
    min_trades = max(1, base_trades // 4) if base_trades else 1

    # ── ① 换买点策略（保持卖点与出场不变）──
    for sid in strategy_pool:
        c = StrategyCombo(buy_strategies=(sid,),
                          sell_strategies=combo.sell_strategies,
                          hold_days=combo.hold_days,
                          take_profit=combo.take_profit,
                          stop_loss=combo.stop_loss,
                          atr_channel=combo.atr_channel)
        if c.key() == combo.key():
            continue
        r = _bt(kl, prep, c, cost, start_idx, e, limit_check, code)
        if r is None or r[1] < min_trades:
            continue
        out['buy_swap'].append({'sid': sid, 'label': L(sid), 'ret': r[0],
                                'trades': r[1], 'delta': r[0] - base})

    # ── ② 换卖点策略 ──
    for sid in strategy_pool:
        c = StrategyCombo(buy_strategies=combo.buy_strategies,
                          sell_strategies=(sid,),
                          hold_days=combo.hold_days,
                          take_profit=combo.take_profit,
                          stop_loss=combo.stop_loss,
                          atr_channel=combo.atr_channel)
        if c.key() == combo.key():
            continue
        r = _bt(kl, prep, c, cost, start_idx, e, limit_check, code)
        if r is None:
            continue
        out['sell_swap'].append({'sid': sid, 'label': L(sid), 'ret': r[0],
                                 'trades': r[1], 'delta': r[0] - base})

    # ── ③ 换出场参数（单参数扫描）──
    grid = {
        'hold_days': [0, 3, 5, 10, 20, 40],
        'take_profit': [0.0, 0.05, 0.10, 0.20, 0.35],
        'stop_loss': [0.0, 0.03, 0.06, 0.10, 0.20],
        'atr_channel': [0.0, 1.5, 2.5, 4.0],
    }
    zh = {'hold_days': '最长持有日', 'take_profit': '止盈',
          'stop_loss': '止损', 'atr_channel': 'ATR通道'}
    for dim, vals in grid.items():
        for v in vals:
            kwargs = {'buy_strategies': combo.buy_strategies,
                      'sell_strategies': combo.sell_strategies,
                      'hold_days': combo.hold_days,
                      'take_profit': combo.take_profit,
                      'stop_loss': combo.stop_loss,
                      'atr_channel': combo.atr_channel}
            kwargs[dim] = v
            c = StrategyCombo(**kwargs)
            if c.key() == combo.key():
                continue
            r = _bt(kl, prep, c, cost, start_idx, e, limit_check, code)
            if r is None:
                continue
            out['exit_swap'].append({
                'dim': dim, 'dim_label': zh.get(dim, dim), 'value': v,
                'ret': r[0], 'trades': r[1], 'delta': r[0] - base,
                'label': f'{zh.get(dim, dim)} → {v}',
            })

    # ── ④ 零件敏感度：换掉后结果的【最好情况】有多好 ──
    def _best(lst):
        return max(lst, key=lambda x: x['ret']) if lst else None

    bb = _best(out['buy_swap'])
    sb = _best(out['sell_swap'])
    eb = _best(out['exit_swap'])
    imp = {
        'buy': {'best': bb['delta'] if bb else None,
                'best_label': bb['label'] if bb else None, 'n': len(out['buy_swap'])},
        'sell': {'best': sb['delta'] if sb else None,
                 'best_label': sb['label'] if sb else None, 'n': len(out['sell_swap'])},
        'exit': {'best': eb['delta'] if eb else None,
                 'best_label': eb['label'] if eb else None, 'n': len(out['exit_swap'])},
    }
    out['importance'] = imp

    # ── ⑤ 瓶颈判定：谁换掉后改善最大 ──
    cands = [(k, v['best']) for k, v in imp.items() if v['best'] is not None]
    bottleneck = max(cands, key=lambda x: x[1])[0] if cands else None
    out['bottleneck'] = bottleneck

    # ── ⑥ 可执行建议 ──
    sug: List[str] = []
    zh_part = {'buy': '买点策略', 'sell': '卖点策略', 'exit': '出场参数'}
    if bottleneck and imp[bottleneck]['best'] and imp[bottleneck]['best'] > 0.01:
        sug.append(
            f'瓶颈在【{zh_part[bottleneck]}】：换成「{imp[bottleneck]["best_label"]}」'
            f'可让收益从 {base:+.1%} 提升到 {base + imp[bottleneck]["best"]:+.1%}'
            f'（+{imp[bottleneck]["best"]:.1%}）')
        sug.append('⚠️ 这个改善是"同区间诊断结果"，必须走完整 walk-forward 才能采信'
                   '—— 直接照搬就是又一次数据挖掘')
    else:
        sug.append('没有单一零件能带来明显改善 —— 说明问题不在零件选择上，'
                   '而在这套框架本身（信号源质量不够）')

    # 当前零件本身表现如何
    for part, key in (('buy', 'buy_swap'), ('sell', 'sell_swap')):
        lst = out[key]
        if not lst:
            continue
        rank = sorted(lst, key=lambda x: -x['ret'])
        # 当前零件在替换池里的排名（越小越好；找不到说明当前零件不在池里）
        cur_sids = combo.buy_strategies if part == 'buy' else combo.sell_strategies
        pos = None
        for i, x in enumerate(rank):
            if x['sid'] in cur_sids:
                pos = i + 1
                break
        if pos is not None:
            sug.append(f'当前【{zh_part[part]}】在同池 {len(rank) + 1} 个候选里排第 {pos} 位'
                       + ('（已是最优）' if pos == 1 else f'（前 {pos-1} 个都比它好）'))
    out['suggestions'] = sug
    return out


def fixed_combo_oos(kl: Sequence[dict], prep: Dict, combo, cost,
                    n_folds: int = 3, train_min: int = 1500,
                    start_idx: int = 120, test_start: Optional[int] = None,
                    embargo: int = 20,
                    limit_check: bool = True, code: str = '') -> Dict:
    """固定配方的多折**样本外**评估（无搜索步骤）。

    与 walk_forward_validate 的区别：
        walk_forward  = 训练段"搜索"出配方 → 测试段考试
        本函数        = 配方已固定 → 只在测试段上评估

    用途：零件诊断给出的"改善配方"是**固定的**（不需要再搜索），
    要验证它是不是真的改善，只能在样本外测 —— 而不是拿诊断区间的数字当结论。

    test_start: DM-158 新增。显式指定"测试段从哪里开始"。
        ⚠️ 为什么需要它：第一版用 `start_idx + train_min` 作为测试起点，
        但诊断区间是 [120, n] —— **两者重叠**，导致"样本外"其实不干净
        （诊断在这段上挑的 TOP，又在这段上评估）。
        传入 test_start = 诊断区间的终点，才是真正的前后分离。

    返回 {fold_returns:[...], mean, bh_mean, excess_mean, beat, folds}
    """
    from .per_stock_optimizer import backtest, StrategyCombo
    n = len(kl)
    ts = test_start if test_start is not None else (start_idx + train_min)
    if n - ts < n_folds * 100:
        return {'error': f'测试段不足（{n - ts} 根 < {n_folds}×100）'}
    test_len = max(100, (n - ts) // n_folds)
    rows = []
    for f in range(n_folds):
        tr_end = ts + f * test_len
        te_end = min(n, tr_end + test_len)
        if te_end - tr_end < 60:
            break
        bmap = {i: v for i, v in prep['buy'].items() if tr_end <= i < te_end}
        smap = {i: v for i, v in prep['sell'].items() if tr_end <= i < te_end}
        try:
            r = backtest(kl[:te_end], combo, bmap, smap, prep.get('atr'), cost,
                         start_idx=tr_end, code=code, limit_check=limit_check)
            bh = backtest(kl[:te_end], StrategyCombo(), bmap, smap, prep.get('atr'),
                          cost, start_idx=tr_end, code=code, limit_check=limit_check)
        except Exception:
            continue
        rows.append({'fold': f, 'ret': r.total_return, 'bh': bh.total_return,
                     'excess': r.total_return - bh.total_return, 'trades': r.trades})
    if not rows:
        return {'error': '所有折都回测失败'}
    rets = [x['ret'] for x in rows]
    bhs = [x['bh'] for x in rows]
    exc = [x['excess'] for x in rows]
    return {
        'folds': rows,
        'mean': sum(rets) / len(rets),
        'bh_mean': sum(bhs) / len(bhs),
        'excess_mean': sum(exc) / len(exc),
        'beat': sum(1 for x in exc if x > 0),
        'n_folds': len(rows),
        'test_start': ts,
    }


def validate_improvements(kl: Sequence[dict], prep: Dict, base_combo, ca: Dict,
                          cost, top_n: int = 3, n_folds: int = 3,
                          train_min: int = 1500, start_idx: int = 120,
                          diag_end: Optional[int] = None,
                          embargo: int = 20, limit_check: bool = True,
                          code: str = '') -> Dict:
    """把零件诊断的「改善建议」拿去跑样本外验证（DM-158）。

    问题（这是零件诊断自己声明过的局限）：
        诊断给出"换成 X 能提升 +5%"，但那是**同区间**结果 ——
        直接照搬就是数据挖掘。必须样本外验证才算数。

    做法：
      ① 从诊断结果里取候选改善（各零件 TOP1 + 出场参数 TOP1）
      ② 逐个构造"改善配方"
      ③ 对基线和每个改善配方跑**同样的多折样本外评估**
      ④ 输出：哪个改善真的成立

    ⚠️ diag_end 的意义（DM-158）：诊断结果 `ca` 是在 [start_idx, diag_end) 上做的，
       验证必须在 **diag_end 之后**进行 —— 否则就是"用同一段数据既挑又验"，
       那个"样本外"是假的。传 None 会退化为 start_idx+train_min（可能重叠），
       此时结果里会带 `overlap_warning` 提醒。

    返回
        {
          'baseline': {...}, 'candidates': [...],
          'verified': [...], 'rejected': [...],
          'diag_range': [s,e], 'test_range': [s,e], 'clean': bool
        }
    """
    from .per_stock_optimizer import StrategyCombo

    n = len(kl)
    ts = diag_end if diag_end is not None else (start_idx + train_min)
    clean = diag_end is not None
    base_oos = fixed_combo_oos(kl, prep, base_combo, cost, n_folds=n_folds,
                               train_min=train_min, start_idx=start_idx,
                               test_start=ts, embargo=embargo,
                               limit_check=limit_check, code=code)
    if 'error' in base_oos:
        return {'error': base_oos['error']}

    # ── 收集候选改善 ──
    cands: List[Tuple[str, object]] = []

    def _mk(buy=None, sell=None, **kw):
        return StrategyCombo(
            buy_strategies=tuple(buy) if buy else base_combo.buy_strategies,
            sell_strategies=tuple(sell) if sell else base_combo.sell_strategies,
            hold_days=kw.get('hold_days', base_combo.hold_days),
            take_profit=kw.get('take_profit', base_combo.take_profit),
            stop_loss=kw.get('stop_loss', base_combo.stop_loss),
            atr_channel=kw.get('atr_channel', base_combo.atr_channel))

    for x in sorted(ca.get('buy_swap') or [], key=lambda z: -z['ret'])[:top_n]:
        cands.append((f'换买点 → {x["label"]}', _mk(buy=[x['sid']])))
    for x in sorted(ca.get('sell_swap') or [], key=lambda z: -z['ret'])[:top_n]:
        cands.append((f'换卖点 → {x["label"]}', _mk(sell=[x['sid']])))
    for x in sorted(ca.get('exit_swap') or [], key=lambda z: -z['ret'])[:top_n]:
        cands.append((f'{x["label"]}', _mk(**{x['dim']: x['value']})))

    rows = []
    seen = set()
    for label, c in cands:
        k = c.key()
        if k == base_combo.key() or k in seen:
            continue
        seen.add(k)
        oos = fixed_combo_oos(kl, prep, c, cost, n_folds=n_folds,
                              train_min=train_min, start_idx=start_idx,
                              test_start=ts, embargo=embargo,
                              limit_check=limit_check, code=code)
        if 'error' in oos:
            continue
        rows.append({
            'label': label,
            'combo': c.describe(),
            'oos': oos,
            'delta_excess': oos['excess_mean'] - base_oos['excess_mean'],
            'ok': oos['excess_mean'] > base_oos['excess_mean'] and oos['beat'] >= 1,
        })

    rows.sort(key=lambda r: -r['delta_excess'])
    verified = [r for r in rows if r['ok']]
    rejected = [r for r in rows if not r['ok']]
    return {
        'baseline': base_oos,
        'candidates': rows,
        'verified': verified,
        'rejected': rejected,
        'n_folds': n_folds,
        'diag_range': [start_idx, ts] if clean else None,
        'test_range': [ts, n],
        'clean': clean,
        'overlap_warning': (
            None if clean else
            '⚠️ 诊断区间与验证区间可能重叠（未传 diag_end）—— '
            '"样本外"不干净，结论只能当参考'),
    }


def improve_verdict(r: Dict) -> str:
    """改善候选的结论 → 多态文案（DM-174）。

    `validate_improvements` 给每个候选算一个 bool：
        ok = oos.excess_mean > baseline.excess_mean AND oos.beat >= 1
    一个 bool 背后至少有 3 种「不成立」原因，旧版一律写「❌ 不成立」，
    与该函数自己在下方对 delta≈0 候选给出的「完全等价（参数不起作用）」
    自相矛盾（实测 002583：换卖点/换最长持有日的 4 个候选 delta_excess=0，
    却统一标 ❌ 不成立）。此处逐态还原：

      ✅ 成立              : 样本外超额升 且 至少 1 折跑赢
      ➖ 与基线等价        : delta_excess ≈ 0（该参数在当前配方下不起作用）
      ⚠️  平均升但 0 折跑赢 : 均值升了却没有一折稳定跑赢（不稳，别采信）
      ❌ 不成立（不如基线）: 样本外超额不高于基线
    """
    o = r.get('oos') or {}
    d = r.get('delta_excess')
    beat = o.get('beat')
    if r.get('ok'):
        return '✅ 成立'
    if d is None:
        return '❌ 不成立（样本外不如基线）'
    if abs(d) < 1e-9:
        return '➖ 与基线等价（该参数未起作用）'
    if d > 0 and (beat or 0) < 1:
        return '⚠️  平均超额升但 0 折跑赢（不稳）'
    return '❌ 不成立（样本外不如基线）'


def format_improve_validation(res: Dict) -> str:
    """渲染改善验证结果。"""
    L: List[str] = []
    A = L.append
    if res.get('error'):
        return f'改善验证失败：{res["error"]}'
    b = res['baseline']
    A('━' * 62)
    A('  【改善验证】零件诊断的建议，样本外真的成立吗')
    A('━' * 62)
    A('')
    if res.get('diag_range') and res.get('test_range'):
        A(f'  诊断区间 {res["diag_range"][0]}~{res["diag_range"][1]}'
          f' → 验证区间 {res["test_range"][0]}~{res["test_range"][1]}'
          f'（{"前后分离 ✓" if res.get("clean") else "可能重叠"}）')
    if res.get('overlap_warning'):
        A(f'  {res["overlap_warning"]}')
    A(f'  基线（当前配方）：{res["n_folds"]} 折样本外平均超额 {b["excess_mean"]:+.2%}'
      f'（跑赢 {b["beat"]}/{b["n_folds"]} 折）')
    A('')
    cands = res.get('candidates') or []
    if not cands:
        A('  没有候选改善方案')
        return '\n'.join(L)
    A(f'  {"改善方案":28s}{"样本外超额":>11s}{"跑赢折数":>9s}{"相对基线":>10s}  结论')
    A('  ' + '─' * 70)
    for r in cands:
        o = r['oos']
        # DM-174：多态判定（等价 / 更差 / 不稳 分开说，与 report_v2 共用 helper）
        verdict = improve_verdict(r)
        d = r['delta_excess']
        # DM-158：delta=0 时原文案显示"比基线差 +0.00%"，自相矛盾 —— 分开表述
        dtxt = '与基线相同' if abs(d) < 1e-9 else f'{d:+.2%}'
        A(f'  {r["label"][:26]:28s}{o["excess_mean"]:>+11.2%}'
          f'{f"{o['beat']}/{o['n_folds']}":>9s}{dtxt:>10s}  {verdict}')
    v, rj = res.get('verified') or [], res.get('rejected') or []
    A('')
    A(f'  样本外成立 {len(v)} 个 / 不成立 {len(rj)} 个')
    # DM-158：delta=0 的候选说明该参数在当前配方下【不起作用】
    # （例如卖点信号总在止盈之前触发 → 止盈参数形同虚设），单独说明
    inert = [r for r in cands if abs(r['delta_excess']) < 1e-9]
    if inert:
        A('')
        A(f'  ⓘ {len(inert)} 个候选与原配方【完全等价】——'
          f'说明该参数在当前配方下不起作用（如卖点总在止盈前触发）：')
        A('    ' + ' · '.join(r['label'] for r in inert[:6]))
    if v:
        A('')
        A('  ✅ 样本外成立（可以考虑换）：')
        for r in v:
            A(f'    {r["label"]}  →  样本外超额 {r["oos"]["excess_mean"]:+.2%}'
              f'（{r["oos"]["beat"]}/{r["oos"]["n_folds"]} 折）')
            A(f'      配方：{r["combo"][:56]}')
    if rj:
        A('')
        # DM-174：rejected 一个 bool 里混了多种失败原因，不能一律称"过拟合候选"。
        #   · 均值升但 0 折跑赢 → 不稳（诊断看着好、样本外没延续）—— 才是过拟合候选
        #   · 样本外直接低于基线 → 换它不如不换
        #   · delta≈0 的"等价"候选已在上方 inert 段单列，不重复
        _unstable = [r for r in rj if (r.get('delta_excess') or 0) > 0]
        _worse = [r for r in rj if (r.get('delta_excess') or 0) < -1e-9]
        if _unstable:
            A('  ⚠️ 均值升但没一折稳定跑赢（诊断看着好、样本外没延续 —— 典型过拟合候选）：')
            for r in _unstable[:5]:
                A(f'    {r["label"]}（样本外 {r["oos"]["excess_mean"]:+.2%}，'
                  f'比基线 {r["delta_excess"]:+.2%}）')
        if _worse:
            A('  ❌ 样本外直接不如基线（换它不如不换）：')
            for r in _worse[:5]:
                A(f'    {r["label"]}（样本外 {r["oos"]["excess_mean"]:+.2%}，'
                  f'比基线 {r["delta_excess"]:+.2%}）')
    # DM-159：明确"单股成立 ≠ 可推广" —— 跨股实测结论（002583 → 8 只其他股票）：
    # 各改善的成立率只有 12%~38%，全部判为"个股特化"。
    A('')
    A('  ⚠️ 重要：以上"成立"只对**这一只股票**成立，不等于可以推广到别的股票。')
    A('     跨股实测（DM-159，源股 002583 → 8 只其他存续股）：'
      '各改善的成立率只有 12%~38%，全部属"个股特化"。')
    A('     要确认某个改善是否通用，跑：'
      'python tools/research/cross_stock_validate.py <代码> <目标数>')
    A('')
    return '\n'.join(L)


def format_component_audit(res: Dict, top: int = 5) -> str:
    """渲染成给人看的文本。"""
    L: List[str] = []
    A = L.append
    if res.get('error'):
        return f'组件归因失败：{res["error"]}'
    A('━' * 62)
    A('  【零件诊断】到底哪个零件不能用')
    A('━' * 62)
    A('')
    A(f'  当前配方年化：{res["baseline"]:+.2%}'
      f'（诊断区间 {res.get("baseline_trades", "?")} 笔交易）')
    if res.get('note'):
        A('')
        A(f'  ⚠️ {res["note"]}')
    A('')
    imp = res.get('importance') or {}
    zh = {'buy': '买点策略', 'sell': '卖点策略', 'exit': '出场参数'}
    A('  零件敏感度（换掉它，年化最多能改善多少）：')
    for k in ('buy', 'sell', 'exit'):
        v = imp.get(k) or {}
        b = v.get('best')
        if b is None:
            A(f'    {zh[k]:8s} 无数据')
            continue
        tag = ' ← 瓶颈' if res.get('bottleneck') == k else ''
        A(f'    {zh[k]:8s} 最多 {b:+.2%}'
          f'（最好是「{v.get("best_label")}」，共试 {v.get("n")} 个）{tag}')
    for key, title in (('buy_swap', '换买点策略'), ('sell_swap', '换卖点策略')):
        lst = res.get(key) or []
        if not lst:
            continue
        A('')
        A(f'  {title} · TOP{top}：')
        for x in sorted(lst, key=lambda z: -z['ret'])[:top]:
            A(f'    {x["ret"]:+8.2%}（{x["delta"]:+.2%}）  {x["label"]}')
    lst = res.get('exit_swap') or []
    if lst:
        A('')
        A(f'  换出场参数 · TOP{top}：')
        for x in sorted(lst, key=lambda z: -z['ret'])[:top]:
            A(f'    {x["ret"]:+8.2%}（{x["delta"]:+.2%}）  {x["label"]}')
    sug = res.get('suggestions') or []
    if sug:
        A('')
        A('  诊断结论：')
        for x in sug:
            A(f'    · {x}')
    A('')
    return '\n'.join(L)

# -*- coding: utf-8 -*-
"""缠论买卖点 —— 包装成策略，让进化引擎能选它当买点/卖点。

2026-09-10 新建。对应用户实际用法：「买入用缠论找点位就行」。

为什么要单独包装
----------------
缠论原本在 `services/chan_service.py`，提供的是「分析接口」而不是「策略」：
进化引擎只能从 `strategies/registry.py` 里挑策略，而缠论不在注册表里。
本模块把缠论的 bsp（买卖点）翻译成引擎认识的 signal 格式：
    {date, type: buy/sell, price, strategy: 'chan_bsp', indicator: '缠论bi买'}

2026-09-10 实测校正（两条，都是「看起来该有、实测发现没必要」的）
--------------------------------------------------------------------
1. **不提供 `_sure` 变体**。原设计有 `only_sure` 开关，但实测该项目 `analyze_chan`
   返回的 bsp **is_sure 全部为 True**（98/98）、level 全部是 'bi'，
   于是 `_sure` 版与不筛版结果**完全相同** —— 属于无效分支，已删除。
   不做「看起来可选、实际等价」的假选项。

2. **必须用 `force=False`**。实测同一只股票：
       force=True   → 1601 ms
       force=False  → 0 ms（走 analyze_chan 的模块级缓存）
   进化引擎对同一只股票要重复评估几十个组合，用 force=True 会把搜索拖慢两个数量级。
   代价：进程内首次调用写缓存，进程重启后失效（首只股票慢一次，可接受）。

实测信号量：600036 → 98 个买卖点（买 45 / 卖 53），区间 2003-04-16 ~ 2026-03-04。
"""
from __future__ import annotations

import os
import sys
from typing import Dict, List, Sequence

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

CHAN_STRATEGY_NAME = 'chan_bsp'
CHAN_DISPLAY_NAME = '缠论买卖点'
# DM-867：线段级别（seg_bsp）此前完全没被使用 —— `chan_bsp` 只读 `bsp`（笔级别）。
# 实证（`_audit/eval_chan_signals_v2.py`，24 只 / 548 个笔级别买点）：
#   笔级别 20 日超额 +5.40pp、胜率 72.4%；
#   线段级别 10 日超额 +3.97pp、胜率 79.7%（样本 69，偏少但胜率更高）。
# 两个级别是**不同粒度的零件**，不该二选一，所以各给一个策略名。
CHAN_SEG_STRATEGY_NAME = 'chan_seg_bsp'
CHAN_SEG_DISPLAY_NAME = '缠论线段买卖点'
CHAN_STRATEGY_NAMES = (CHAN_STRATEGY_NAME, CHAN_SEG_STRATEGY_NAME)


def chan_signals(kline: Sequence[dict], code: str, ktype: str = 'day',
                 level: str = 'bi') -> List[dict]:
    """算出缠论买卖点信号列表。

    参数
        kline   日K记录列表（需含 time/open/high/low/close/volume）
        code    股票代码
        ktype   周期（默认日线）
        level   'bi' = 笔级别（读 r['bsp']），'seg' = 线段级别（读 r['seg_bsp']）

    返回
        [{date, type, price, strategy, indicator}, ...]（按日期升序）
        date 与 kline 的 time 格式一致（YYYY-MM-DD）
    """
    import pandas as pd
    from backend.services.chan_service import analyze_chan

    if kline is None or len(kline) < 60:
        return []
    df = pd.DataFrame([{k: v for k, v in bar.items()
                        if k in ('time', 'open', 'high', 'low', 'close', 'volume')}
                       for bar in kline])
    if 'time' in df.columns:
        df = df.rename(columns={'time': 'date'})
    for c in ('open', 'high', 'low', 'close', 'volume'):
        if c in df.columns:
            df[c] = df[c].astype(float)
    try:
        # force=False 走缓存（实测 0ms vs force=True 1601ms）
        r = analyze_chan(df, code, ktype=ktype, force=False)
    except Exception:
        return []
    if not isinstance(r, dict):
        return []

    src = 'seg_bsp' if str(level).lower().startswith('seg') else 'bsp'
    strategy_name = CHAN_SEG_STRATEGY_NAME if src == 'seg_bsp' else CHAN_STRATEGY_NAME
    out: List[dict] = []
    for b in (r.get(src) or []):
        t = str(b.get('time') or '')[:10]
        price = b.get('price')
        if not t or price is None:
            continue
        is_buy = bool(b.get('buy'))
        lv = str(b.get('level') or ('seg' if src == 'seg_bsp' else 'bi'))
        out.append({
            'date': t,
            'type': 'buy' if is_buy else 'sell',
            'price': float(price),
            'strategy': strategy_name,
            'indicator': f'缠论{lv}{"买" if is_buy else "卖"}',
        })
    out.sort(key=lambda x: x['date'])
    return out


def attach_chan(prep: Dict, code: str, ktype: str = 'day',
                levels: Sequence[str] = ('bi', 'seg')) -> Dict:
    """把缠论信号写进 prepare_symbol 的结果结构（原地修改并返回）。

    注册名：笔级别 `chan_bsp`、线段级别 `chan_seg_bsp`，进化引擎可当买点或卖点勾选。

    DM-867：`levels` 默认两级都挂 —— 因为 `analyze_chan()` 一次计算就同时产出
    `bsp` 与 `seg_bsp`，多挂一级**没有额外计算成本**；而引擎在评估某个组合时
    只认组合里选中的策略名，所以多挂不会污染别的组合的结果。
    """
    kl = prep.get('kline')
    if not kl:
        return prep
    d2i = {str(b['time'])[:10]: i for i, b in enumerate(kl)}
    for lv in levels:
        for s in chan_signals(kl, code, ktype, level=lv):
            i = d2i.get(s['date'])
            if i is None:
                continue
            tgt = prep['buy'] if s['type'] == 'buy' else prep['sell']
            tgt.setdefault(i, set()).add(s['strategy'])
    return prep


def chan_signal_stats(kline: Sequence[dict], code: str, ktype: str = 'day') -> Dict:
    """统计缠论信号数量，用于体检展示。"""
    allp = chan_signals(kline, code, ktype)
    return {
        'total': len(allp),
        'buy': sum(1 for x in allp if x['type'] == 'buy'),
        'sell': sum(1 for x in allp if x['type'] == 'sell'),
        'first': allp[0]['date'] if allp else None,
        'last': allp[-1]['date'] if allp else None,
    }

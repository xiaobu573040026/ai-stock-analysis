"""
配方生命周期 —— 把一个词的状态回答"现在该不该用"（DM-160）
==============================================================

问题：
    现在报告会给五段结论（九项审计 / 零件诊断 / 改善验证 / 跨股验证 / 可信度），
    但用户还是要自己综合。他要的是一个词：**这只股票的配方现在处于什么状态？**

状态定义（四个状态 + 判据，全部预先声明）：

    🟢 健康 healthy
        判据：可信度 high，且（改善验证有成立项 或 没有可改善项）
        含义：当前配方可用，暂不需要动

    🟡 观察 watch
        判据：可信度 medium/low，但没有致命项未过
        含义：可以用，但有折扣 —— 小仓位、盯着

    🟠 衰减 decaying
        判据（任一）：
          · 与历史相比，可信度分数下降 ≥ 15 分
          · 改善验证【全部不成立】且存在明确瓶颈（说明配方该重构了）
          · 参数稳定性为 fragile（孤峰）
        含义：配方在变差，需要重新搜索或换零件

    🔴 失效 failed
        判据：可信度 unreliable（P0 有未过项）
        含义：当前证据不支持使用，需重跑或换股票

⚠️ 关键：**状态会变**。同一只股票上周 healthy、这周 failed 是完全可能的
   （市场结构变了、数据更新了）。所以本模块维护一份**结构化历史**，
   状态判定会参考趋势，而不只看单次快照。
"""
from __future__ import annotations

import json
import os
import time
from typing import Dict, List, Optional

# 历史文件（跨会话持久化）
_HISTORY_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    'data', 'strategy_lifecycle.json')

STATE_LABEL = {
    'healthy':  '🟢 健康',
    'watch':    '🟡 观察',
    'decaying': '🟠 衰减',
    'failed':   '🔴 失效',
}
# 分数下降多少算衰减（预先声明）
DECAY_DROP = 15.0


def _load_history() -> Dict:
    try:
        with open(_HISTORY_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {}


def _save_history(h: Dict) -> None:
    try:
        os.makedirs(os.path.dirname(_HISTORY_PATH), exist_ok=True)
        with open(_HISTORY_PATH, 'w', encoding='utf-8') as f:
            json.dump(h, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def _snapshot(rep: Dict) -> Dict:
    """从 report 里抽出用于生命周期判定的关键指标。"""
    conf = rep.get('confidence') or {}
    ca = rep.get('component_audit') or {}
    iv = rep.get('improve_validation') or {}
    rigor = rep.get('rigor') or {}
    nb = rigor.get('neighborhood') or {}
    return {
        'ts': time.strftime('%Y-%m-%d %H:%M'),
        'headline': rep.get('headline'),
        'conf_level': conf.get('level'),
        'conf_score': conf.get('score'),
        'p0_pass': conf.get('p0_pass_rate'),
        'p1_pass': conf.get('p1_pass_rate'),
        'bottleneck': ca.get('bottleneck'),
        'param_grade': nb.get('grade'),
        'improve_verified': len(iv.get('verified') or []),
        'improve_total': len(iv.get('candidates') or []),
        # combo_return：组合的**全区间年化**收益（= benchmark.combo_result.return，
        #   244 交易日幂年化口径）。刻意不叫 `oos_mean` —— 后者在
        #   walk_forward / component_audit 里是「逐折 OOS 收益的均值」，同名异义易误读
        #   （DM-179 S6）。本字段仅入库供回溯，不参与状态判定。
        'combo_return': (rep.get('benchmark') or {}).get('combo_result', {}).get('return'),
    }


def assess_lifecycle(rep: Dict, persist: bool = True,
                     code: Optional[str] = None) -> Dict:
    """判定配方生命周期状态。

    rep: evolve_symbol 的返回（需含 confidence / component_audit / improve_validation）
    persist: 是否把本次快照写入历史
    code: 股票代码（None 则从 rep 取）

    返回 {state, label, score, reasons[], actions[], trend, history_n}
    """
    code = code or rep.get('code') or '?'
    snap = _snapshot(rep)

    hist = _load_history()
    prev_list = hist.get(code) or []
    prev = prev_list[-1] if prev_list else None

    reasons: List[str] = []
    actions: List[str] = []

    conf_level = snap.get('conf_level')
    conf_score = snap.get('conf_score')
    nb_grade = snap.get('param_grade')
    iv_ok = snap.get('improve_verified') or 0
    iv_total = snap.get('improve_total') or 0

    # ── ① 失效：可信度 unreliable ──
    failed = (conf_level == 'unreliable') or ('不要用' in str(snap.get('headline') or ''))
    # ── ② 衰减信号（多条，任一成立）──
    decay_reasons = []
    if prev and conf_score is not None and prev.get('conf_score') is not None:
        drop = prev['conf_score'] - conf_score
        if drop >= DECAY_DROP:
            decay_reasons.append(f'可信度分数较上次下降 {drop:.0f} 分'
                                 f'（{prev["conf_score"]} → {conf_score}）')
    if iv_total > 0 and iv_ok == 0:
        decay_reasons.append(f'改善验证 {iv_total} 个候选全部不成立 —— 说明当前配方'
                             f'在瓶颈处没有可选的更优零件，需要重构而不是微调')
    if nb_grade == 'fragile':
        decay_reasons.append('参数稳定性是"孤峰"（一动就崩）—— 实盘参数偏差即失效')

    # ── ③ 定状态 ──
    if failed:
        state = 'failed'
        reasons.append(f'可信度 {conf_level}（P0 未过 {1 - (snap.get("p0_pass") or 0):.0%}）')
        for r in (rep.get('confidence') or {}).get('caveats', [])[:3]:
            reasons.append(r)
        actions.append('不要按当前配方操作')
        actions.append('重跑一次分析（可能是数据更新或市场结构变化）；'
                       '若仍不可信，考虑换股票或换策略框架')
    elif decay_reasons:
        state = 'decaying'
        reasons.extend(decay_reasons)
        if snap.get('bottleneck'):
            actions.append(f'瓶颈在【{snap["bottleneck"]}】—— 优先动这个零件')
        actions.append('重新跑完整分析，或手动调整瓶颈零件后重测')
    elif conf_level in ('low', 'medium'):
        state = 'watch'
        reasons.append(f'可信度 {conf_level}（评分 {conf_score}）—— 关键项过了，'
                       f'但重要项/参考项有折扣')
        for r in (rep.get('confidence') or {}).get('caveats', [])[:3]:
            reasons.append(r)
        actions.append('可以小仓位用，不要重仓')
        actions.append('盯住下次评估的可信度分数，掉 15 分以上要停')
    else:
        state = 'healthy'
        reasons.append(f'可信度 {conf_level}（评分 {conf_score}）')
        if iv_total:
            reasons.append(f'改善验证 {iv_ok}/{iv_total} 个成立（还有优化空间）')
        actions.append('可继续使用；按周跑监测确认没有衰减')

    out = {
        'state': state,
        'label': STATE_LABEL.get(state, state),
        'score': conf_score,
        'reasons': reasons,
        'actions': actions,
        'prev': prev,
        'history_n': len(prev_list),
    }

    # ── ④ 趋势 ──
    if prev:
        delta = (conf_score - prev['conf_score']) if (
            conf_score is not None and prev.get('conf_score') is not None) else None
        out['trend'] = {
            'delta_score': delta,
            'prev_state': prev.get('state'),
            'direction': ('↑ 变好' if (delta or 0) > 3 else
                          ('↓ 变差' if (delta or 0) < -3 else '→ 持平')),
        }
    else:
        out['trend'] = {'delta_score': None, 'prev_state': None,
                        'direction': '首次评估（无历史对比）'}

    # ── ⑤ 落历史 ──
    if persist:
        snap['state'] = state
        prev_list.append(snap)
        hist[code] = prev_list[-60:]          # 只留最近 60 次
        _save_history(hist)
        out['history_n'] = len(hist[code])
    return out


def format_lifecycle(lc: Dict) -> str:
    """渲染生命周期状态。"""
    L: List[str] = []
    A = L.append
    A('━' * 62)
    A('  【配方状态】一个词回答"现在该不该用"')
    A('━' * 62)
    A('')
    A(f'  {lc.get("label", "")}（可信度评分 {lc.get("score")}）')
    t = lc.get('trend') or {}
    if t.get('delta_score') is not None:
        A(f'  趋势：{t.get("direction")}（较上次 {t["delta_score"]:+.1f} 分）'
          f'  历史记录 {lc.get("history_n")} 次')
    else:
        A(f'  趋势：{t.get("direction")}')
    A('')
    if lc.get('reasons'):
        A('  为什么是这个状态：')
        for r in lc['reasons']:
            A(f'    · {r}')
    if lc.get('actions'):
        A('')
        A('  该做什么：')
        for a in lc['actions']:
            A(f'    → {a}')
    A('')
    return '\n'.join(L)

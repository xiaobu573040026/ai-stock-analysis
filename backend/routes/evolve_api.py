# -*- coding: utf-8 -*-
"""单股策略自进化系统 · HTTP 接口层

2026-09-10 新建。为 `backtesting/evolve.py` 提供网页端与 MCP 共用的 API。

设计要点：
  · **异步任务 + 进度**：一次完整演化要 8~60 秒（随 --search 变化），
    同步接口会让网页卡住甚至超时。所以走「提交任务 → 轮询进度 → 取报告」三段式。
  · **后台线程池**：单任务执行，用 ThreadPoolExecutor(max_workers=2)，
    防止同时提交几十个任务把机器打满（实测每只股票占一个 CPU 核）。
  · **结果缓存**：同一 (代码, 参数) 的结果复用，避免重复计算。
  · **任务清理**：只保留最近 200 个任务记录，防止内存无限增长。
"""
from __future__ import annotations

import threading
import time
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional

from flask import Blueprint, jsonify, request

from ..core.code_utils import _ascii_digits   # DM-161：只提取 ASCII 数字

bp = Blueprint('evolve', __name__)

# ══════════════════════════════════════════════════════════════════
#  任务存储（进程内，重启即失效 —— 演化本身耗时，可接受）
# ══════════════════════════════════════════════════════════════════

_TASKS: Dict[str, Dict] = {}
_TASK_ORDER: List[str] = []
_TASK_MAX = 200
_CACHE: Dict[str, Dict] = {}
_CACHE_MAX = 60
_LOCK = threading.Lock()
_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix='evolve')


def _trim_locked():
    while len(_TASK_ORDER) > _TASK_MAX:
        old = _TASK_ORDER.pop(0)
        _TASKS.pop(old, None)
    while len(_CACHE) > _CACHE_MAX:
        k = next(iter(_CACHE))
        _CACHE.pop(k, None)


def _cache_key(code: str, folds: int, train_min: int, search: float, slip: float) -> str:
    return f'{code}|{folds}|{train_min}|{search}|{slip}'


def _run_task(task_id: str, code: str, params: Dict):
    """后台执行演化。更新任务状态与进度。"""
    def progress(msg: str):
        with _LOCK:
            t = _TASKS.get(task_id)
            # T73：已取消的任务不再推进进度（冻结现场，避免「已停止却还在涨」）
            if t and not t.get('cancelled'):
                t['log'].append({'ts': time.time(), 'msg': msg})
                t['progress'] = min(t['progress'] + 6, 92)

    try:
        with _LOCK:
            t = _TASKS.get(task_id)
            if t is None or t.get('cancelled'):
                return                       # T73：排队期间就被取消 → 直接不跑
            t['status'] = 'running'
            t['started_at'] = time.time()
        from backend.backtesting.evolve import evolve_symbol
        rep = evolve_symbol(
            code,
            n_folds=params['folds'],
            train_min=params['train_min'],
            n_random=int(60 * params['search']),
            n_hill=int(40 * params['search']),
            n_evol=int(30 * params['search']),
            slippage_mult=params['slippage_mult'],
            auto_fetch=params['auto_fetch'],
            verbose=False,
            progress=progress,
        )
        with _LOCK:
            t = _TASKS.get(task_id)
            # T73：用户已取消 ⇒ 不把状态翻回 done/error、不写结果缓存（「停止」意图优先）
            if t and not t.get('cancelled'):
                t['status'] = 'error' if rep.get('error') else 'done'
                t['report'] = rep
                t['finished_at'] = time.time()
                t['progress'] = 100
                if not rep.get('error'):
                    _CACHE[_cache_key(code, params['folds'], params['train_min'],
                                     params['search'], params['slippage_mult'])] = rep
    except Exception as e:
        with _LOCK:
            t = _TASKS.get(task_id)
            if t and not t.get('cancelled'):
                t['status'] = 'error'
                t['report'] = {'error': f'{type(e).__name__}: {e}',
                               'traceback': traceback.format_exc()[-1500:]}
                t['finished_at'] = time.time()
                t['progress'] = 100


# ══════════════════════════════════════════════════════════════════
#  API
# ══════════════════════════════════════════════════════════════════

@bp.route('/api/evolve/submit', methods=['POST'])
def api_evolve_submit():
    """提交演化任务，返回 task_id。"""
    d = request.get_json(silent=True) or {}
    code = str(d.get('code') or '').strip()
    if not code:
        return jsonify({'error': '缺少股票代码'}), 400
    # 归一化：去掉 sh/sz/bj 前缀与后缀
    digits = _ascii_digits(code)   # DM-161：不用 isdigit()（Unicode 数字会穿透）
    if len(digits) != 6:
        return jsonify({'error': f'股票代码格式应为 6 位数字，收到：{code}'}), 400

    params = {
        'folds': int(d.get('folds') or 3),
        'train_min': int(d.get('train_min') or 1500),
        'search': float(d.get('search') or 1.0),
        'slippage_mult': float(d.get('slippage_mult') or 1.0),
        'auto_fetch': bool(d.get('auto_fetch', True)),
    }
    params['folds'] = max(2, min(params['folds'], 6))
    params['search'] = max(0.2, min(params['search'], 3.0))

    ck = _cache_key(digits, params['folds'], params['train_min'],
                    params['search'], params['slippage_mult'])
    with _LOCK:
        hit = _CACHE.get(ck)
    if hit and not d.get('force'):
        return jsonify({'cached': True, 'code': digits, 'report': hit, 'params': params})

    task_id = uuid.uuid4().hex[:12]
    with _LOCK:
        _TASKS[task_id] = {
            'task_id': task_id, 'code': digits, 'params': params,
            'status': 'queued', 'progress': 0, 'log': [],
            'created_at': time.time(), 'cancelled': False,   # T73：停止标记
        }
        _TASK_ORDER.append(task_id)
        _trim_locked()
    _POOL.submit(_run_task, task_id, digits, params)
    return jsonify({'cached': False, 'task_id': task_id, 'code': digits, 'params': params})


@bp.route('/api/evolve/status/<task_id>')
def api_evolve_status(task_id: str):
    """轮询任务进度。"""
    with _LOCK:
        t = _TASKS.get(task_id)
        if not t:
            return jsonify({'error': '任务不存在或已过期', 'task_id': task_id}), 404
        snap = {
            'task_id': t['task_id'], 'code': t['code'], 'status': t['status'],
            'progress': t['progress'], 'log': t['log'][-30:],
            'elapsed': round(time.time() - t['created_at'], 1),
        }
        if t['status'] in ('done', 'error'):
            snap['report'] = t.get('report')
    return jsonify(snap)


@bp.route('/api/evolve/cancel/<task_id>', methods=['POST'])
def api_evolve_cancel(task_id: str):
    """T73：请求停止某个演化任务（协作式「任务级取消」）。

    诚实披露（避免过度承诺）：演化在后台线程里跑的是同步 CPU 计算，Python 无法安全
    强杀线程，因此本端点**不中断正在执行的计算**，只做「任务级标记」：
      · 状态置 `cancelled` —— 任何 `/status` 轮询端下一拍即看到并收手；
      · `_run_task` 收尾时不再把状态翻回 done/error、也不写结果缓存 ——
        「用户按了停止」的意图优先，避免"取消了却命中缓存/又弹出报表"。
    真正的计算会在当前阶段自然结束（不会泄漏线程、不阻塞新任务）。

    幂等：任务已完成（done/error）时返回 ok=False + 当前状态，不改写已定论的结果。
    """
    with _LOCK:
        t = _TASKS.get(task_id)
        if not t:
            return jsonify({'error': '任务不存在或已过期', 'task_id': task_id}), 404
        if t['status'] in ('done', 'error'):
            return jsonify({'ok': False, 'task_id': task_id, 'status': t['status'],
                            'note': '任务已结束，无需停止'})
        if not t.get('cancelled'):
            t['cancelled'] = True
            t['cancelled_at'] = time.time()
        t['status'] = 'cancelled'
        return jsonify({'ok': True, 'task_id': task_id, 'status': 'cancelled'})


@bp.route('/api/evolve/report/<task_id>')
def api_evolve_report(task_id: str):
    """取最终报告（未完成则 202）。"""
    with _LOCK:
        t = _TASKS.get(task_id)
        if not t:
            return jsonify({'error': '任务不存在或已过期'}), 404
        if t['status'] not in ('done', 'error'):
            return jsonify({'status': t['status'], 'progress': t['progress']}), 202
        return jsonify({'status': t['status'], 'report': t.get('report')})


@bp.route('/api/evolve/preview', methods=['POST'])
def api_evolve_preview():
    """快速体检：只看数据够不够 + 各基准表现，不跑寻优（1 秒内返回）。

    用于用户输入代码后立刻给反馈，避免干等 8 秒才知道数据不够。
    """
    d = request.get_json(silent=True) or {}
    code = _ascii_digits(d.get('code'))   # DM-161
    if len(code) != 6:
        return jsonify({'error': '股票代码格式应为 6 位数字'}), 400
    from backend.backtesting.evolve import ensure_symbol_data, MIN_BARS_TRUSTWORTHY
    info = ensure_symbol_data(code, auto_fetch=False)
    return jsonify({
        'code': code,
        'bars': info['bars'],
        'quality': info['data_quality'],
        'enough': info['ok'],
        'min_required': MIN_BARS_TRUSTWORTHY,
        'message': info['message'],
    })


# ══════════════════════════════════════════════════════════════════
#  T6：同步重端点耗时预算门（synthesize）
# ══════════════════════════════════════════════════════════════════
# 实测（tools/research/bench_synthesize.py，600804 = 7475 根历史）：
#   prepare_symbol ≈ 4.8s（随 bars 线性）；每配方评估 ≈ 0.27s；
#   run_synthesis_challenge 内 max_eval=60 会给「实际评估数」封顶 →
#   n_gen 从 ~69 起，耗时与结果都不再变化（多出来的生成纯浪费，只抬高 n_trials）。
#   端到端曲线：n_gen=5→5.7s / 30→11.6s / 60→19.6s / 100·150·200→~21.2s（封顶）。
# 结论：这是**同步**端点，最坏 ~21s 会把 worker 与压测客户端一起拖到超时。
#   方案②：预估超预算即拒绝同步执行（不跑），并提示可行的 n_gen。
SYNTH_SYNC_BUDGET_S = 20.0        # 同步执行硬预算（秒）——超此值拒绝
SYNTH_PREP_PER_BAR_S = 6.4e-4     # prepare_symbol 每根 K 线耗时（实测拟合）
SYNTH_PER_RECIPE_S = 0.27         # 每配方评估耗时（实测拟合）
SYNTH_EVAL_CAP = 60               # = run_synthesis_challenge(max_eval) 默认值


def estimate_synthesize_seconds(bars: int, n_gen: int) -> float:
    """预估 synthesize 端到端秒数（保守上界）。

    模型 = 随 bars 线性增长的 prepare_symbol + 随 min(n_gen, EVAL_CAP) 线性增长的评估。
    拟合依据：实测曲线 n_gen∈{5,30,60,100,150,200} × 7475 根。
    """
    eff = min(max(int(n_gen), 0), SYNTH_EVAL_CAP)
    return SYNTH_PREP_PER_BAR_S * float(bars) + SYNTH_PER_RECIPE_S * eff + 0.1


def suggest_synthesize_n_gen(bars: int) -> int:
    """预算内可跑的最大 n_gen（给调用方的可行提示值）。"""
    room = SYNTH_SYNC_BUDGET_S - SYNTH_PREP_PER_BAR_S * float(bars) - 0.1
    if room <= SYNTH_PER_RECIPE_S:
        return 0
    return int(min(room / SYNTH_PER_RECIPE_S, SYNTH_EVAL_CAP))


@bp.route('/api/evolve/synthesize', methods=['POST'])
def api_evolve_synthesize():
    """DM-149：合成策略挑战 —— 让系统自己造策略，与手写策略同台对比。

    回答"能不能造出针对某只股票的更优策略"。核心设计见
    `backend/strategies/synthesizer.py` 模块头：
      · 原子库预声明（23 个原子，纯逻辑约束，不碰数据）
      · 每次生成精确记账 n_trials（DSR 靠这个）
      · 合成策略与手写策略走同一条回测链路，不做优待

    同步执行（单只股票约 10 秒）。参数：
        code    6 位股票代码
        n_gen   生成配方数（默认 30，上限 200）
        seed    随机种子（默认固定，保证可复现）
    """
    d = request.get_json(silent=True) or {}
    code = _ascii_digits(d.get('code'))   # DM-161
    if len(code) != 6:
        return jsonify({'error': '股票代码格式应为 6 位数字'}), 400
    try:
        n_gen = int(d.get('n_gen') or 30)
    except (TypeError, ValueError):
        n_gen = 30
    n_gen = max(5, min(n_gen, 200))
    try:
        seed = int(d.get('seed') or 20261009)
    except (TypeError, ValueError):
        seed = 20261009

    import os as _os
    import pandas as _pd
    from backend.backtesting.evolve import CACHE_DIR, ensure_symbol_data
    from backend.backtesting.per_stock_optimizer import prepare_symbol
    from backend.strategies.synthesizer import run_synthesis_challenge

    info = ensure_symbol_data(code, auto_fetch=False)
    if not info.get('ok'):
        return jsonify({'error': info.get('message') or '数据不足',
                        'bars': info.get('bars'),
                        'quality': info.get('data_quality')}), 400
    path = _os.path.join(CACHE_DIR, f'{code}.csv')
    if not _os.path.exists(path):
        return jsonify({'error': f'缓存文件不存在：{code}.csv'}), 400
    kl = _pd.read_csv(path).to_dict('records')
    for k in kl:
        k['is_realtime'] = False
    if len(kl) < 1200:
        return jsonify({'error': f'K线仅 {len(kl)} 根，合成挑战至少需要 1200 根'}), 400

    # T6：同步预算门 —— 预估超预算即拒绝同步执行（核心：不让 ~21s 长请求拖住 worker）
    est = estimate_synthesize_seconds(len(kl), n_gen)
    if est > SYNTH_SYNC_BUDGET_S:
        return jsonify({
            'status': 'too_heavy',
            'ran': False,
            'error': (f'预计耗时约 {est:.1f}s，超过同步预算 '
                      f'{SYNTH_SYNC_BUDGET_S:.0f}s，已拒绝同步执行'),
            'estimate_s': round(est, 1),
            'budget_s': SYNTH_SYNC_BUDGET_S,
            'bars': len(kl),
            'requested_n_gen': n_gen,
            'suggest_n_gen': suggest_synthesize_n_gen(len(kl)),
            'note': ('该端点同步执行；n_gen 超过约 69 后受内部 max_eval=60 封顶，'
                     '结果不再增加。请降低 n_gen 至 suggest_n_gen 或改用后台链路。'),
        }), 200

    try:
        prep = prepare_symbol(kl, code=code)
        out = run_synthesis_challenge(kl, prep, n_gen=n_gen, seed=seed)
    except Exception as e:
        return jsonify({'error': f'{type(e).__name__}: {e}'}), 500
    out['code'] = code
    out['bars'] = len(kl)
    out['sync_estimate_s'] = round(est, 1)
    return jsonify(out)


@bp.route('/api/evolve/options')
def api_evolve_options():
    """返回可调的策略池与参数说明（供前端渲染选项）。"""
    from backend.strategies.registry import default_registry as REG
    from backend.backtesting.per_stock_optimizer import (
        CostModel, StrategyCombo, SearchSpace, SEARCH_DEFAULT_ELITE)
    from backend.strategies.chan_bsp import (
        CHAN_DISPLAY_NAME, CHAN_SEG_DISPLAY_NAME, CHAN_STRATEGY_NAMES)
    from backend.strategies.registry import (
        independent_names as _independent_names, REDUNDANT_WITH, REDUNDANT_REASONS)
    c = CostModel()
    # DM-867：笔级别 + 线段级别两级
    # DM-869：展示用「全池」（含冗余成员，用户仍可单独回测），搜索用「去重池」
    names = sorted(set(REG.names()) | set(CHAN_STRATEGY_NAMES))
    pool = sorted(set(_independent_names()) | set(CHAN_STRATEGY_NAMES))

    # DM-149：把搜索空间的真实规模算出来给前端。
    # 用户问"是不是要选策略/能不能穷举" —— 答案是【不用选，全自动】且
    # 【穷举不可能：7 亿组合要数年】。把数字摆出来比讲道理有用。
    from math import comb
    _s = len(pool)
    _sp = SearchSpace(strategies=pool)
    _buy = sum(comb(_s, k) for k in range(_sp.max_buy + 1))
    _sell = sum(comb(_s, k) for k in range(_sp.max_sell + 1))
    _exits = (len(_sp.hold_days) * len(_sp.take_profits)
              * len(_sp.stop_losses) * len(_sp.atr_channels))
    # T141：标准档实际候选**上界** = n_random + elite*n_hill + n_evol（对齐 evolve 的
    # n_trials_declared）—— 原写 60+40+30=130 漏算爬山 elite(=6) 倍 → 前端「本次搜索」少报。
    _default_trials = 60 + SEARCH_DEFAULT_ELITE * 40 + 30   # = 330
    return jsonify({
        'strategies': names,
        # DM-869：真正进入组合搜索的池（去掉冗余族成员：macd_bottom_reversal /
        #   atr_breakout 与代表策略信号重叠 0.84 / 0.70，同池等于同一零件算两票）
        'search_pool': pool,
        'redundant_with': REDUNDANT_WITH,
        'redundant_reasons': REDUNDANT_REASONS,
        # DM-131：返回【全部】策略的中文名，不只缠论。
        # 原实现只特判 chan_bsp，前端拿不到其余 15 个的名字（label_of 已封装 ID→中文的坑）。
        'strategy_labels': {n: ({'chan_bsp': CHAN_DISPLAY_NAME,
                                 'chan_seg_bsp': CHAN_SEG_DISPLAY_NAME}.get(n)
                                or StrategyCombo.label_of(n)) for n in names},
        'search_space': {
            'strategies': _s,
            'max_buy': _sp.max_buy, 'max_sell': _sp.max_sell,
            'buy_combos': _buy, 'sell_combos': _sell, 'exit_combos': _exits,
            'total': _buy * _sell * _exits,
            'trials': _default_trials,
            'note': '搜索空间为理论上限；实际用启发式搜索+严格审计，不穷举',
        },
        'cost_model': {
            'commission': c.commission, 'stamp_tax': c.stamp_tax,
            'slippage': c.slippage, 'min_commission': c.min_commission,
        },
        'grades': {
            'strong': '值得使用', 'weak': '勉强可用',
            'wash': '没有优势', 'fail': '不要用',
        },
        'defaults': {'folds': 3, 'train_min': 1500, 'search': 1.0,
                     'slippage_mult': 1.0, 'auto_fetch': True},
        'search_hints': [
            {'v': 0.3, 'label': '快速试跑', 'desc': '约 3 秒，只看方向'},
            {'v': 1.0, 'label': '标准', 'desc': '约 8 秒，日常使用'},
            {'v': 2.0, 'label': '彻底搜索', 'desc': '约 30 秒，结论更稳'},
        ],
    })

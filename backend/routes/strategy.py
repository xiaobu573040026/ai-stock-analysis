import sys
import os
import time
import logging
import traceback
from flask import Blueprint, jsonify, request
from werkzeug.exceptions import HTTPException

log = logging.getLogger('stock-app')
LOG_SEP = "─" * 50
LOG_BORDER = "═" * 60

PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

from ..services.strategy import get_strategies, get_strategy_categories, detect_signals_by_strategies, STRATEGIES, compute_signal_strength
from ..services.multi_space_strength import calculate_multi_space_strength

bp = Blueprint('strategy', __name__)

# ────────────────────────────────────────────────────────────────
# DM-838（2026-12-06）：K 线数组结构校验
# 病灶（实测 fuzz，5 个 500）：三个 POST 只判断 len(kline)，不校验元素结构，
# 畸形入参把策略引擎的异常直接泄漏成 500：
#   {'kline': None}            → "object of type 'NoneType' has no len()"
#   {'kline': [0,1,2,...]}     → "'int' object is not subscriptable"
#   {'kline': [{'close':'x'}]} → "could not convert string to float: 'x'"
#   kline 缺 high              → KeyError('high')
#   kline 缺 volume            → KeyError('volume')
# 契约应为 400 + 中文原因（可被前端 toast 直接展示），而非 500 内部堆栈。
# 字段集来自实测：策略/引擎会读 open/high/low/close/volume 全部五项。
# ────────────────────────────────────────────────────────────────
_KLINE_NUM_FIELDS = ('open', 'high', 'low', 'close', 'volume')


def _kline_error(kline, min_len=30):
    """校验 K 线数组。通过返回 None，否则返回中文错误文案。"""
    if kline is None:
        return '缺少 kline（K 线数组）'
    if not isinstance(kline, list):
        return f'kline 必须为数组，实际为 {type(kline).__name__}'
    if len(kline) < min_len:
        return f'K 线数据不足（{len(kline)} 条，至少 {min_len} 条）'
    for i, bar in enumerate(kline):
        if not isinstance(bar, dict):
            return f'kline[{i}] 必须为对象，实际为 {type(bar).__name__}'
        for f in _KLINE_NUM_FIELDS:
            v = bar.get(f)
            if v is None:
                return f'kline[{i}] 缺少字段 {f}'
            try:
                x = float(v)
            except (TypeError, ValueError):
                return f'kline[{i}].{f} 不是数字：{v!r}'
            if x != x:
                return f'kline[{i}].{f} 是 NaN'
    return None


def _list_or_none_error(value, name):
    """可选数组参数校验：None 通过，非 list 返回错误文案。"""
    if value is None or isinstance(value, list):
        return None
    return f'{name} 必须为数组，实际为 {type(value).__name__}'


@bp.route('/api/strategy/list')
def api_strategy_list():
    """获取所有策略列表"""
    log.info(f"{LOG_BORDER}")
    log.info(f"▶ [API] /api/strategy/list 获取策略列表")
    log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")

    try:
        categories = get_strategy_categories()
        strategies = get_strategies()

        log.info(f"{LOG_SEP}")
        log.info(f"✓ [成功] 获取策略列表")
        log.info(f"  ├─ 策略总数: {len(strategies)} 个")
        log.info(f"  ├─ 分类数: {len(categories)} 个")
        for cat, items in categories.items():
            log.info(f"  │   ├─ {cat}: {len(items)} 个")
        log.info(f"{LOG_SEP}")

        return jsonify({
            'strategies': strategies,
            'categories': categories
        })
    except Exception as e:
        log.error(f"  ✗ [异常] {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/strategy/signals', methods=['POST'])
def api_strategy_signals():
    """根据启用的策略检测信号"""
    log.info(f"{LOG_BORDER}")
    log.info(f"▶ [API] /api/strategy/signals 策略信号检测")
    log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")

    try:
        data = request.get_json()
        if not isinstance(data, dict):
            # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
            return jsonify({'error': '请求体必须为 JSON 对象', 'signals': []}), 400
        if not data:
            return jsonify({'error': '无效请求数据', 'signals': []}), 400
        kline = data.get('kline')
        enabled_strategies = data.get('strategies', None)

        # DM-838：长度/结构校验前移，畸形 kline 走 400 而不是让引擎抛 500
        err = _kline_error(kline, 30)
        if err:
            log.warning(f"  ✗ [失败] {err}")
            return jsonify({'error': err, 'signals': []}), 400
        err = _list_or_none_error(enabled_strategies, 'strategies')
        if err:
            log.warning(f"  ✗ [失败] {err}")
            return jsonify({'error': err, 'signals': []}), 400

        log.info(f"  ├─ K线数据: {len(kline)} 条")
        log.info(f"  ├─ 指定策略数: {len(enabled_strategies) if enabled_strategies else '全部启用'}")

        t0 = time.time()
        signals = detect_signals_by_strategies(kline, enabled_strategies)
        elapsed = (time.time() - t0) * 1000

        buy_signals = [s for s in signals if s['type'] == 'buy']
        sell_signals = [s for s in signals if s['type'] == 'sell']

        # 按策略分组统计
        strategy_stats = {}
        for s in signals:
            strat = s.get('strategy', 'unknown')
            if strat not in strategy_stats:
                strategy_stats[strat] = {'buy': 0, 'sell': 0}
            strategy_stats[strat][s['type']] += 1

        log.info(f"{LOG_SEP}")
        log.info(f"✓ [成功] 策略信号检测完成")
        log.info(f"  ├─ 总信号数: {len(signals)} 个")
        log.info(f"  ├─ 买入信号: {len(buy_signals)} 个")
        log.info(f"  ├─ 卖出信号: {len(sell_signals)} 个")
        log.info(f"  ├─ 耗时: {elapsed:.0f}ms")
        log.info(f"  └─ 策略统计:")
        for strat, stats in strategy_stats.items():
            strat_name = STRATEGIES.get(strat, {}).get('name', strat)
            log.info(f"      ├─ {strat_name}: 买入{stats['buy']}/卖出{stats['sell']}")
        log.info(f"{LOG_SEP}")

        return jsonify({
            'signals': signals,
            'summary': {
                'total': len(signals),
                'buy': len(buy_signals),
                'sell': len(sell_signals),
                'strategy_stats': strategy_stats
            }
        })
    except HTTPException:
        # M3：畸形/非 JSON 请求体（get_json 抛 400/415）交全局处理器，勿吞成 500
        raise
    except Exception as e:
        log.error(f"  ✗ [异常] {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/strategy/score', methods=['POST'])
def api_strategy_score():
    """计算信号强度评分"""
    try:
        data = request.get_json()
        if not isinstance(data, dict):
            # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
            return jsonify({'error': '请求体必须为 JSON 对象', 'score': None}), 400
        if not data:
            return jsonify({'error': '无效请求数据', 'score': None}), 400
        signals = data.get('signals', [])
        if not signals:
            return jsonify({'error': '无信号数据', 'score': None}), 400
        # DM-838：signals 元素必须是对象（compute_signal_strength 逐项取字段，字符串/数字元素会崩）
        if not isinstance(signals, list):
            return jsonify({'error': f'signals 必须为数组，实际为 {type(signals).__name__}', 'score': None}), 400
        bad = next((s for s in signals if not isinstance(s, dict)), None)
        if bad is not None:
            return jsonify({'error': f'signals 元素必须为对象，实际为 {type(bad).__name__}', 'score': None}), 400
        result = compute_signal_strength(signals)
        return jsonify({'score': result})
    except HTTPException:
        # M3：畸形/非 JSON 请求体（get_json 抛 400/415）交全局处理器，勿吞成 500
        raise
    except Exception as e:
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/strategy/accuracy', methods=['POST'])
def api_strategy_accuracy():
    """信号准确性回测"""
    log.info(f"{LOG_BORDER}")
    log.info(f"▶ [API] /api/strategy/accuracy 信号准确性回测")
    log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    try:
        data = request.get_json()
        if not isinstance(data, dict):
            # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
            return jsonify({'error': '请求体必须为 JSON 对象'}), 400
        if not data:
            return jsonify({'error': '无效请求数据'}), 400
        kline = data.get('kline')
        signals = data.get('signals', [])
        enabled_strategies = data.get('strategies', None)

        # DM-838：先校验结构再过滤实时 bar（原第 163 行 `k.get()` 对非 dict 元素直接 AttributeError → 500）
        err = _kline_error(kline, 30)
        if err:
            log.warning(f"  ✗ [失败] {err}")
            return jsonify({'error': err}), 400
        if signals not in (None, []) and not isinstance(signals, list):
            return jsonify({'error': f'signals 必须为数组，实际为 {type(signals).__name__}'}), 400
        if signals:
            bad = next((s for s in signals if not isinstance(s, dict)), None)
            if bad is not None:
                return jsonify({'error': f'signals 元素必须为对象，实际为 {type(bad).__name__}'}), 400
        err = _list_or_none_error(enabled_strategies, 'strategies')
        if err:
            return jsonify({'error': err}), 400

        log.info(f"  ├─ K线数据: {len(kline)} 条")
        log.info(f"  ├─ 指定策略: {len(enabled_strategies) if enabled_strategies else '全部'}")

        # 过滤掉盘中实时数据，准确性回测只用已收盘的完整K线
        kline = [k for k in kline if not k.get('is_realtime', False)]

        log.info(f"  ├─ 过滤后K线: {len(kline)} 条")

        if len(kline) < 30:
            return jsonify({'error': f'已收盘 K 线不足（{len(kline)} 条，至少 30 条）'}), 400

        # 获取已收盘数据的日期范围，用于过滤信号
        closed_dates = set(str(k.get('time', ''))[:10] for k in kline)

        if not signals:
            signals = detect_signals_by_strategies(kline, enabled_strategies)
        # 过滤掉实时数据日期的信号
        signals = [s for s in signals if str(s.get('date', ''))[:10] in closed_dates]
        if not signals:
            log.info(f"  ├─ 未检测到信号")
            return jsonify({'results': {}, 'total_strategies': len(enabled_strategies) if enabled_strategies else 0, 'date_range': None})

        log.info(f"  ├─ 检测到信号: {len(signals)} 个")

        date_to_idx = {}
        for idx, k in enumerate(kline):
            date_to_idx[str(k.get('time', ''))[:10]] = idx

        check_periods = [1, 3, 5, 10]
        strategy_results = {}

        for signal in signals:
            strat_id = signal.get('strategy', 'unknown')
            signal_type = signal.get('type', '')
            signal_date = str(signal.get('date', ''))[:10]
            signal_price = signal.get('price', 0)

            if strat_id not in strategy_results:
                strategy_results[strat_id] = {
                    'buy': {'total': 0, 'wins': {p: 0 for p in check_periods}, 'returns': {p: [] for p in check_periods}, 'evaluated': {p: 0 for p in check_periods}},
                    'sell': {'total': 0, 'wins': {p: 0 for p in check_periods}, 'returns': {p: [] for p in check_periods}, 'evaluated': {p: 0 for p in check_periods}},
                    'name': STRATEGIES.get(strat_id, {}).get('name', strat_id)
                }

            signal_idx = date_to_idx.get(signal_date)
            if signal_idx is None: continue

            result_group = strategy_results[strat_id][signal_type]
            result_group['total'] += 1

            for period in check_periods:
                future_idx = signal_idx + period
                if future_idx < len(kline):
                    future_price = kline[future_idx].get('close', 0)
                    change_pct = (future_price - signal_price) / signal_price * 100 if signal_price > 0 else 0
                    result_group['returns'][period].append(change_pct)
                    result_group['evaluated'][period] += 1
                    is_correct = (future_price > signal_price) if signal_type == 'buy' else (future_price < signal_price)
                    if is_correct:
                        result_group['wins'][period] += 1

        summary = {}
        weights = {1: 0.15, 3: 0.25, 5: 0.35, 10: 0.25}
        for strat_id, d in strategy_results.items():
            s = {
                'name': d['name'],
                'buy': {'total': d['buy']['total'], 'accuracy': {}, 'avg_return': {}},
                'sell': {'total': d['sell']['total'], 'accuracy': {}, 'avg_return': {}}
            }
            for period in check_periods:
                # 用实际有数据的信号数作为分母，而不是总信号数
                be = d['buy']['evaluated'].get(period, 0)
                bw = d['buy']['wins'].get(period, 0)
                br = d['buy']['returns'].get(period, [])
                s['buy']['accuracy'][period] = round(bw / be * 100, 1) if be > 0 else 0
                s['buy']['avg_return'][period] = round(sum(br) / len(br), 2) if br else 0
                se = d['sell']['evaluated'].get(period, 0)
                sw = d['sell']['wins'].get(period, 0)
                sr = d['sell']['returns'].get(period, [])
                s['sell']['accuracy'][period] = round(sw / se * 100, 1) if se > 0 else 0
                s['sell']['avg_return'][period] = round(sum(sr) / len(sr), 2) if sr else 0

            # DM-119：加权准确率按有效样本加权——原把无样本周期（数据末端 10 日无足够未来K线，evaluated=0 → accuracy=0）
            # 按 0 分计入权重，系统性拉低新触发信号策略的排名；改为只对实际覆盖的周期按权重归一
            def _wacc(eval_map, acc_map):
                num = 0.0; den = 0.0
                for p, w in weights.items():
                    if eval_map.get(p, 0) > 0:
                        num += acc_map.get(p, 0) * w
                        den += w
                return num / den if den > 0 else 0
            buy_sc = _wacc(d['buy']['evaluated'], s['buy']['accuracy'])
            sell_sc = _wacc(d['sell']['evaluated'], s['sell']['accuracy'])
            bw = round(buy_sc, 1)
            sw2 = round(sell_sc, 1)
            s['buy']['weighted_accuracy'] = bw
            s['sell']['weighted_accuracy'] = sw2
            s['overall_score'] = round(bw * 0.6 + sw2 * 0.4, 1) if bw > 0 and sw2 > 0 else bw or sw2
            summary[strat_id] = s

        filtered = {k: v for k, v in summary.items() if v['overall_score'] > 0}
        sorted_summary = dict(sorted(filtered.items(), key=lambda x: x[1]['overall_score'], reverse=True))

        log.info(f"{LOG_SEP}")
        log.info(f"✓ [成功] 信号准确性回测完成")
        log.info(f"  ├─ 总信号数: {len(signals)}")
        log.info(f"  ├─ 策略数: {len(summary)}")
        log.info(f"  ├─ 有效策略: {len(sorted_summary)}")
        log.info(f"{LOG_SEP}")

        return jsonify({
            'results': sorted_summary, 'check_periods': check_periods,
            'total_signals': len(signals), 'total_strategies': len(summary),
            'valid_strategies': len(sorted_summary),
            'date_range': {'start': str(kline[0].get('time', ''))[:10] if kline else '',
                           'end': str(kline[-1].get('time', ''))[:10] if kline else '', 'days': len(kline)}
        })
    except HTTPException:
        # M3：畸形/非 JSON 请求体（get_json 抛 400/415）交全局处理器，勿吞成 500
        raise
    except Exception as e:
        log.error(f"  ✗ [异常] {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/strategy/multi_space_strength', methods=['POST'])
def api_multi_space_strength():
    """多空力量综合评分API"""
    log.info(f"{LOG_BORDER}")
    log.info(f"▶ [API] /api/strategy/multi_space_strength 多空力量综合评分")
    log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    
    try:
        data = request.get_json()
        if not isinstance(data, dict):
            # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
            return jsonify({'error': '请求体必须为 JSON 对象'}), 400
        if not data:
            return jsonify({'error': '无效请求数据'}), 400
        
        kline = data.get('kline')
        signals = data.get('signals', [])
        strategies = data.get('strategies', None)

        # DM-838：结构校验（quotes 全靠 kline 列取值，缺 volume 会 KeyError → 500）
        err = _kline_error(kline, 20)
        if err:
            log.warning(f"  ✗ [失败] {err}")
            return jsonify({'error': err}), 400
        if signals not in (None, []) and not isinstance(signals, list):
            return jsonify({'error': f'signals 必须为数组，实际为 {type(signals).__name__}'}), 400
        if signals:
            bad = next((s for s in signals if not isinstance(s, dict)), None)
            if bad is not None:
                return jsonify({'error': f'signals 元素必须为对象，实际为 {type(bad).__name__}'}), 400
        err = _list_or_none_error(strategies, 'strategies')
        if err:
            return jsonify({'error': err}), 400

        log.info(f"  ├─ K线数据: {len(kline)} 条")
        log.info(f"  ├─ 信号数据: {len(signals)} 个")
        log.info(f"  └─ 指定策略: {len(strategies) if strategies else '全部'}")

        # 如果没有提供信号，自动检测
        if not signals and strategies:
            signals = detect_signals_by_strategies(kline, strategies)
            log.info(f"  ├─ 自动检测信号: {len(signals)} 个")
        
        # 获取市场数据（用于市场情绪评分）
        market_data = None
        try:
            from .market import _cache, _TOP_MOVERS_KEY
            # DM-078：market.py 缓存 key 曾为 top_movers_{limit}（按 limit 分 key）。
            # DM-406（M44）：改为**单键** `_TOP_MOVERS_KEY`（'top_movers'）上限缓存。
            # 这里优先取单键，未命中再兼容旧式 top_movers_* 前缀（热重载窗口内可能残留旧键）。
            _mk = [k for k in _cache if k == _TOP_MOVERS_KEY or k.startswith('top_movers_')]
            if _mk:
                _mk.sort(key=lambda k: _cache[k].get('t', 0), reverse=True)
                market_data = _cache[_mk[0]]['d']
                log.info(f"  ├─ 从缓存获取市场数据成功 ({_mk[0]})")
        except Exception as e:
            log.warning(f"  ├─ 获取市场数据失败: {e}")
        
        # 计算综合评分
        result = calculate_multi_space_strength(kline, signals, market_data)
        
        log.info(f"{LOG_SEP}")
        log.info(f"✓ [成功] 多空力量评分完成")
        log.info(f"  ├─ 综合评分: {result['total_score']}")
        log.info(f"  ├─ 情绪判断: {result['sentiment']}")
        log.info(f"  ├─ 技术信号: {result['signal_score']}")
        log.info(f"  ├─ 资金流向: {result['money_flow_score']}")
        log.info(f"  ├─ 成交量: {result['volume_score']}")
        log.info(f"  ├─ 市场情绪: {result['sentiment_score']}")
        log.info(f"  └─ 波动率: {result['volatility_score']}")
        log.info(f"{LOG_SEP}")
        
        return jsonify({'score': result})
        
    except HTTPException:
        # M3：畸形/非 JSON 请求体（get_json 抛 400/415）交全局处理器，勿吞成 500
        raise
    except Exception as e:
        log.error(f"  ✗ [异常] {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500

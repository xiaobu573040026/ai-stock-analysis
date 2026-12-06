import sys
import os
import time
import logging
import traceback
from datetime import datetime
from flask import Blueprint, jsonify, request
from werkzeug.exceptions import HTTPException

# T170：回测对照策略的**唯一真相源**（与 `routes/selection.py` 同一处引用，
# 禁再在本文件硬编码候选清单 —— 见 DM-599 / t170_backtest_candidate_guard.py）。
from ..strategies.registry import BACKTEST_COMPARE_STRATEGIES
# DM-855：注册策略库（单一真相源）—— B 套内联实现只保留「注册库没有」的孤儿策略
from ..strategies.registry import default_registry as _strategy_registry
from ..strategies.base import IndicatorData
from ..backtesting.params import parse_capital

log = logging.getLogger('stock-app')

LOG_SEP = "─" * 50
LOG_BORDER = "═" * 60

PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

bp = Blueprint('stock_backtest', __name__)

# DM-855b：以下 4 个策略在注册库（backend/strategies/）与 services/strategy.py 的遗留内联里
#   都没有实现，且 K 线页也选不到（只能手工 POST 触发）—— 只有它们继续走下方内联交易循环。
_INLINE_ONLY_STRATEGIES = frozenset({
    'kdj_cross', 'volume_surge', 'volume_shrink_pullback', 'strong_stock_pullback',
})

# DM-855b：services/strategy.py 里仍保留内联实现的 4 个遗留策略（无 Strategy 类，
#   走 detect_signals_by_strategies 的 legacy 分支 —— 与 K 线页同源）
_LEGACY_STRATEGY_IDS = frozenset({
    'ma_arrange', 'morning_star', 'evening_star', 'triple_confirm',
})


@bp.route('/api/stock/backtest', methods=['POST'])
def api_stock_backtest():
    """回测策略 - 返回每个策略的回测结果"""
    from ..services.strategy import STRATEGIES
    from ..backtesting.metrics import TRADING_DAYS_PER_YEAR
    log.info(f"▶ [API] /api/stock/backtest 回测策略")
    log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    
    try:
        data = request.get_json()
        if not isinstance(data, dict):
            # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
            return jsonify({'error': '请求体必须为 JSON 对象'}), 400
        if not data:
            return jsonify({'error': '无效请求数据'}), 400
        kline = data.get('kline', [])
        enabled_strategies = data.get('strategies') or BACKTEST_COMPARE_STRATEGIES
        # DM-851：initial_capital 原先直接取原值 —— 0 会 float division by zero（500），
        # 'abc'/None 会在算术里 TypeError（500），负数则「负本金不亏钱」。入口统一校验。
        initial_capital = parse_capital(data.get('initial_capital'), 100000, 'initial_capital')

        # 过滤掉盘中实时数据，回测只用已收盘的完整K线
        kline = [k for k in kline if not k.get('is_realtime', False)]

        log.info(f"  ├─ 启用策略: {len(enabled_strategies)} 个")
        log.info(f"  ├─ 初始资金: {initial_capital}")
        log.info(f"  └─ K线数据: {len(kline)} 条 (已过滤实时数据)")

        if len(kline) < 60:
            return jsonify({'error': '数据不足，无法回测'}), 400

        def run_single_strategy(strat_name, kline, initial_capital, _registry_ind=None):
            """单个策略回测"""
            capital = initial_capital
            shares = 0
            buy_price = 0
            trades = []
            equity_curve = []
            dates = [k['time'] for k in kline]
            stop_loss_pct = 0.08
            take_profit_pct = 0.20
            # DM-857：下面两项与 BacktestEngine 默认口径对齐 —— 缺 max_holding_days 会让持仓
            #   无限拖长（实测 18/27 个策略笔数系统性少于 A 套），缺 slippage 则收益虚高 0.2%。
            max_holding_days = 20      # 超期强制平仓（次日开盘卖）
            slippage = 0.001           # 买卖各让 0.1%
            commission_rate = 0.0003
            stamp_tax = 0.0005   # DM-052：2023-08-28 起印花税减半 0.1%→0.05%（卖出单边）；原 0.001 旧税率致卖出费用多算一倍
            transfer_fee = 0.00001  # 过户费 0.001% 双边（沪深统一）
            min_fee = 5

            # DM-859：注册库策略直接委托 BacktestEngine（与 /api/backtest/run、MCP backtest_run
            #   同一份实现）。B 套自己那套执行循环与 engine 在「超期平仓计数边界 / 同日买卖先后 /
            #   实时 bar 剔除」上必然有细微差异 —— 实测 5/27 个策略笔数仍差 1 笔、18/27 收益差 2~7pp。
            #   同时修掉 B 套自算 Sharpe 的口径错误：原式 (avg_profit_pct - 3.0)/std 把「每笔 3%
            #   无风险」当基准（一笔平均持有十来天，无风险只应约 0.08%），导致 Sharpe 系统性偏低。
            #   字段映射回 B 套原名，前端无需改动。
            if strat_name not in _INLINE_ONLY_STRATEGIES:
                _strat_obj = next((_s for _s in _strategy_registry.all()
                                   if getattr(_s, 'name', None) == strat_name), None)
                if _strat_obj is not None:
                    from ..backtesting.engine import BacktestEngine as _BacktestEngine
                    _d = _BacktestEngine().run(_strat_obj, kline, initial_capital).to_dict()
                    _aw = _d.get('avg_win') or 0
                    _al = _d.get('avg_loss') or 0
                    return {
                        'strategy_id': strat_name,
                        'strategy_name': STRATEGIES.get(strat_name, {}).get('name', strat_name),
                        'initial_capital': _d.get('initial_capital'),
                        'final_capital': _d.get('final_capital'),
                        'total_return': _d.get('total_return'),
                        'total_return_pct': _d.get('total_return_pct'),
                        'annualized_return': _d.get('annualized_return'),
                        'total_trades': _d.get('total_trades'),
                        'winning_trades': _d.get('winning_trades'),
                        'losing_trades': _d.get('losing_trades'),
                        'win_rate': _d.get('win_rate'),
                        'max_drawdown': _d.get('max_drawdown_pct'),
                        'avg_profit': _d.get('avg_win'),
                        'avg_loss': _d.get('avg_loss'),
                        # 保留 B 套原语义（平均盈利 / 平均亏损），不换成 engine 的 profit_factor
                        #   （总额比与均值比在胜负笔数不等时并不相同）
                        'profit_loss_ratio': round(abs(_aw / _al), 2) if _al else 0,
                        'avg_holding_days': _d.get('avg_holding_days'),
                        'max_consecutive_wins': _d.get('max_consecutive_wins'),
                        'max_consecutive_losses': _d.get('max_consecutive_losses'),
                        'sharpe_ratio': _d.get('sharpe_ratio'),
                        'sortino_ratio': _d.get('sortino_ratio'),
                        'calmar_ratio': _d.get('calmar_ratio'),
                        'trade_details': [
                            {'buy_date': _t.get('entry_date'), 'buy_price': _t.get('entry_price'),
                             'sell_date': _t.get('exit_date'), 'sell_price': _t.get('exit_price'),
                             'profit': _t.get('pnl'), 'profit_pct': _t.get('pnl_pct'),
                             'reason': f"{_t.get('entry_reason') or ''} -> {_t.get('exit_reason') or ''}"}
                            for _t in (_d.get('trades') or [])[-10:]
                        ],
                    }

            # DM-855b：信号来源统一到 services.strategy.detect_signals_by_strategies ——
            #   与 K 线页 /api/strategy/signals 是同一份实现（注册库 27 个 + 遗留内联 4 个）。
            #   只有 _INLINE_ONLY_STRATEGIES 里那 4 个真孤儿才走下方内联分派。
            _registry_signals = None
            if strat_name not in _INLINE_ONLY_STRATEGIES and _registry_ind is not None:
                try:
                    from ..services.strategy import detect_signals_by_strategies as _detect_signals
                    _registry_signals = {}
                    for _sg in _detect_signals(kline, [strat_name], None):
                        _registry_signals.setdefault(str(_sg.get('date')), []).append(
                            (_sg.get('type'), _sg.get('indicator') or _sg.get('strategy') or ''))
                except Exception as _e:
                    log.warning(f"  ⚠ 策略信号生成失败，回退内联: {strat_name}: {_e}")
                    _registry_signals = None

            buy_index = -1

            # DM-857：engine 的 scan_start = 60（见 backend/backtesting/engine.py:264
            #   「前 60 根作为指标预热」；65 只是 run() 的数据长度门槛，不是索引起点）
            for i in range(60, len(kline) - 1):
                k = kline[i]
                next_k = kline[i + 1]
                prev_k = kline[i - 1]
                close_price = k.get('close', 0)
                current_equity = capital + shares * close_price
                equity_curve.append({'date': k['time'], 'equity': current_equity})

                if shares > 0 and buy_price > 0:
                    pnl_pct = (close_price - buy_price) / buy_price
                    if pnl_pct <= -stop_loss_pct:
                        sell_price = next_k.get('open', close_price) * (1 - slippage)
                        revenue = shares * sell_price
                        fee = max(revenue * commission_rate, min_fee) + revenue * stamp_tax + revenue * transfer_fee
                        capital += (revenue - fee)
                        trades.append({'date': dates[i + 1], 'type': 'sell', 'price': sell_price,
                            'shares': shares, 'amount': revenue, 'fee': round(fee, 2), 'reason': f'止损({pnl_pct:.1%})'})
                        shares = 0; buy_price = 0; buy_index = -1; continue
                    if pnl_pct >= take_profit_pct:
                        sell_price = next_k.get('open', close_price) * (1 - slippage)
                        revenue = shares * sell_price
                        fee = max(revenue * commission_rate, min_fee) + revenue * stamp_tax + revenue * transfer_fee
                        capital += (revenue - fee)
                        trades.append({'date': dates[i + 1], 'type': 'sell', 'price': sell_price,
                            'shares': shares, 'amount': revenue, 'fee': round(fee, 2), 'reason': f'止盈({pnl_pct:.1%})'})
                        shares = 0; buy_price = 0; buy_index = -1; continue

                    # DM-857：超期强制平仓（engine 的 max_holding_days 语义：持有满 N 根，次日开盘卖）
                    if buy_index >= 0 and (i - buy_index) >= max_holding_days:
                        sell_price = next_k.get('open', close_price) * (1 - slippage)
                        revenue = shares * sell_price
                        fee = max(revenue * commission_rate, min_fee) + revenue * stamp_tax + revenue * transfer_fee
                        capital += (revenue - fee)
                        trades.append({'date': dates[i + 1], 'type': 'sell', 'price': sell_price,
                            'shares': shares, 'amount': revenue, 'fee': round(fee, 2),
                            'reason': f'超期平仓({i - buy_index}根)'})
                        shares = 0; buy_price = 0; buy_index = -1; continue

                buy_signal = False; sell_signal = False; reason = ''

                # DM-855：注册库存在的策略一律用注册策略的信号（两套实现已漂移：实测 10/15 个
                #   同名策略笔数不同，rsi_obos 收益符号相反）。下方内联分派只服务 B 套独有的
                #   8 个孤儿策略（注册库无实现），因此仅在 _registry_signals is None 时执行。
                if _registry_signals is not None:
                    _hits = _registry_signals.get(dates[i]) or []
                    buy_signal = any(_t == "buy" for _t, _w in _hits) and shares == 0
                    sell_signal = any(_t == "sell" for _t, _w in _hits) and shares > 0
                    reason = next((_w for _t, _w in _hits
                                   if (_t == "buy" and shares == 0) or (_t == "sell" and shares > 0)), "")
                else:
                    buy_signal = False; sell_signal = False; reason = ""

                if _registry_signals is None:
                    if strat_name == 'ma_cross':
                        ma5 = k.get('ma5'); ma20 = k.get('ma20')
                        prev_ma5 = prev_k.get('ma5'); prev_ma20 = prev_k.get('ma20')
                        vol = k.get('volume', 0); avg_vol = sum(kline[j].get('volume', 0) for j in range(max(0, i-5), i)) / 5
                        if ma5 is not None and ma20 is not None and prev_ma5 is not None and prev_ma20 is not None and avg_vol > 0:
                            if prev_ma5 <= prev_ma20 and ma5 > ma20 and vol > avg_vol:
                                buy_signal = True; reason = 'MA5上穿MA20'
                            elif prev_ma5 >= prev_ma20 and ma5 < ma20 and vol > avg_vol:
                                sell_signal = True; reason = 'MA5下穿MA20'
                    elif strat_name == 'rsi_obos':
                        rsi = k.get('rsi'); prev_rsi = prev_k.get('rsi')
                        macd_hist = k.get('macd_hist'); prev_macd_hist = prev_k.get('macd_hist')
                        if rsi is not None and prev_rsi is not None:
                            # DM-119：与注册策略 overbought.py 方向统一——原内联"RSI 上穿30买"与实盘信号"下穿30买"相反，
                            # 导致回测收益/胜率与 /api/strategy/signals 实盘信号背离
                            if rsi < 30 and prev_rsi >= 30 and macd_hist is not None and prev_macd_hist is not None and macd_hist > prev_macd_hist:
                                buy_signal = True; reason = 'RSI超卖'
                            elif rsi > 70 and prev_rsi <= 70 and macd_hist is not None and prev_macd_hist is not None and macd_hist < prev_macd_hist:
                                sell_signal = True; reason = 'RSI超买'
                    elif strat_name == 'macd_cross':
                        macd = k.get('macd'); macd_signal = k.get('macd_signal')
                        prev_macd = prev_k.get('macd'); prev_macd_signal = prev_k.get('macd_signal')
                        vol = k.get('volume', 0); avg_vol = sum(kline[j].get('volume', 0) for j in range(max(0, i-5), i)) / 5
                        if macd is not None and macd_signal is not None and prev_macd is not None and prev_macd_signal is not None and avg_vol > 0:
                            if prev_macd <= prev_macd_signal and macd > macd_signal and vol > avg_vol:
                                buy_signal = True; reason = 'MACD金叉'
                            elif prev_macd >= prev_macd_signal and macd < macd_signal and vol > avg_vol:
                                sell_signal = True; reason = 'MACD死叉'
                    elif strat_name == 'kdj_cross':
                        k_val = k.get('k'); d_val = k.get('d')
                        prev_k_val = prev_k.get('k'); prev_d_val = prev_k.get('d')
                        if k_val is not None and d_val is not None and prev_k_val is not None and prev_d_val is not None:
                            if prev_k_val <= prev_d_val and k_val > d_val and k_val < 30: buy_signal = True; reason = 'KDJ低位金叉'
                            elif prev_k_val >= prev_d_val and k_val < d_val and k_val > 70: sell_signal = True; reason = 'KDJ高位死叉'
                    elif strat_name == 'boll_break':
                        bb_lower = k.get('bb_lower'); bb_upper = k.get('bb_upper')
                        prev_bb_lower = prev_k.get('bb_lower'); prev_bb_upper = prev_k.get('bb_upper')
                        vol = k.get('volume', 0); avg_vol = sum(kline[j].get('volume', 0) for j in range(max(0, i-5), i)) / 5
                        if all(v is not None for v in [bb_lower, bb_upper, prev_bb_lower, prev_bb_upper]) and avg_vol > 0:
                            if prev_k.get('close', 0) <= prev_bb_lower and close_price > bb_lower and vol > avg_vol * 1.3:
                                buy_signal = True; reason = '布林带下轨反弹'
                            elif prev_k.get('close', 0) >= prev_bb_upper and close_price < bb_upper and vol > avg_vol * 1.3:
                                sell_signal = True; reason = '布林带上轨回落'
                    elif strat_name == 'triple_confirm':
                        macd = k.get('macd'); macd_signal = k.get('macd_signal')
                        k_val = k.get('k'); d_val = k.get('d'); rsi = k.get('rsi')
                        prev_macd = prev_k.get('macd'); prev_macd_signal = prev_k.get('macd_signal')
                        prev_k_val = prev_k.get('k'); prev_d_val = prev_k.get('d'); prev_rsi = prev_k.get('rsi')
                        if all(v is not None for v in [macd, macd_signal, k_val, d_val, rsi, prev_macd, prev_macd_signal, prev_k_val, prev_d_val, prev_rsi]):
                            if prev_macd <= prev_macd_signal and macd > macd_signal and prev_k_val <= prev_d_val and k_val > d_val and rsi < 40 and rsi > prev_rsi:
                                buy_signal = True; reason = '三重确认(MACD+KDJ+RSI)'
                            elif prev_macd >= prev_macd_signal and macd < macd_signal and prev_k_val >= prev_d_val and k_val < d_val and rsi > 60 and rsi < prev_rsi:
                                sell_signal = True; reason = '三重确认卖出'
                    elif strat_name == 'ma_arrange':
                        ma5 = k.get('ma5'); ma10 = k.get('ma10'); ma20 = k.get('ma20'); ma30 = k.get('ma30')
                        prev_ma5 = prev_k.get('ma5'); prev_ma10 = prev_k.get('ma10'); prev_ma20 = prev_k.get('ma20')
                        # M98：原写法 `prev_k.get('ma20', 0/999999)` 是 M95 同形缺陷——kline 行的指标键
                        #   **存在但值为 None**（_assemble_kline_rows 把 NaN 转 None）时 `.get(k, 默认)`
                        #   仍返回 None ⇒ `prev_ma5 > prev_ma10 > None` 抛 TypeError 冒泡成整路由 500。
                        #   此处把 prev ma20 一并纳入显式 None 守卫：未成形则整支跳过（不臆造默认值，
                        #   与「无信号」同口径；对照 DM-467/M95）。
                        if all(v is not None for v in [ma5, ma10, ma20, ma30, prev_ma5, prev_ma10, prev_ma20]):
                            if ma5 > ma10 > ma20 > ma30 and not (prev_ma5 > prev_ma10 > prev_ma20):
                                buy_signal = True; reason = '均线多头排列'
                            elif ma5 < ma10 < ma20 < ma30 and not (prev_ma5 < prev_ma10 < prev_ma20):
                                sell_signal = True; reason = '均线空头排列'
                    elif strat_name == 'morning_star':
                        if i >= 2:
                            c1, c2, c3 = kline[i-2], kline[i-1], kline[i]
                            body2 = abs(c2['close'] - c2['open']); range2 = c2['high'] - c2['low']
                            if c1['close'] < c1['open'] and c3['close'] > c3['open'] and range2 > 0 and body2/range2 < 0.3 and c3['close'] > (c1['open'] + c1['close']) / 2:
                                buy_signal = True; reason = '早晨之星'
                    elif strat_name == 'evening_star':
                        if i >= 2:
                            c1, c2, c3 = kline[i-2], kline[i-1], kline[i]
                            body2 = abs(c2['close'] - c2['open']); range2 = c2['high'] - c2['low']
                            if c1['close'] > c1['open'] and c3['close'] < c3['open'] and range2 > 0 and body2/range2 < 0.3 and c3['close'] < (c1['open'] + c1['close']) / 2:
                                sell_signal = True; reason = '黄昏之星'
                    elif strat_name == 'volume_surge':
                        vol = k.get('volume', 0); avg_vol = sum(kline[j].get('volume', 0) for j in range(max(0, i-5), i)) / 5
                        if vol > 0 and avg_vol > 0:
                            if vol > avg_vol * 2:
                                if close_price > prev_k.get('close', 0): buy_signal = True; reason = f'放量上涨({vol/avg_vol:.1f}倍)'
                                else: sell_signal = True; reason = f'放量下跌({vol/avg_vol:.1f}倍)'
                    elif strat_name == 'breakout':
                        if i >= 20:
                            high_20 = max(kline[j]['high'] for j in range(i-20, i))
                            if close_price > high_20 and prev_k.get('close', 0) <= high_20:
                                buy_signal = True; reason = '突破20日高点'
                    elif strat_name == 'macd_divergence':
                        macd_hist = k.get('macd_hist')
                        if i >= 20 and macd_hist is not None:
                            prev_macd_hist = kline[i-10].get('macd_hist')
                            if prev_macd_hist is not None:
                                if close_price < kline[i-10]['close'] * 0.95 and macd_hist > prev_macd_hist: buy_signal = True; reason = 'MACD底背离'
                                elif close_price > kline[i-10]['close'] * 1.05 and macd_hist < prev_macd_hist: sell_signal = True; reason = 'MACD顶背离'
                    elif strat_name == 'rsi_divergence':
                        rsi = k.get('rsi')
                        if i >= 20 and rsi is not None:
                            prev_rsi = kline[i-10].get('rsi')
                            if prev_rsi is not None:
                                if close_price < kline[i-10]['close'] * 0.95 and rsi > prev_rsi: buy_signal = True; reason = 'RSI底背离'
                                elif close_price > kline[i-10]['close'] * 1.05 and rsi < prev_rsi: sell_signal = True; reason = 'RSI顶背离'

                    # ── A股特色策略回测 ──
                    elif strat_name == 'volume_shrink_pullback':
                        ma5 = k.get('ma5'); ma10 = k.get('ma10'); ma20 = k.get('ma20')
                        if ma5 is not None and ma10 is not None and ma20 is not None:
                            vol_ma10 = sum(kline[j].get('volume', 0) for j in range(max(0, i-10), i)) / 10
                            if ma5 > ma20 and close_price > ma20:
                                dist = abs(close_price - ma10) / ma10 if ma10 > 0 else 1
                                if dist < 0.05 and vol_ma10 > 0 and k.get('volume', 0) < vol_ma10 * 0.5:
                                    if close_price > prev_k.get('close', 0):
                                        buy_signal = True; reason = '缩量回调MA10'

                    elif strat_name == 'strong_stock_pullback':
                        ma10 = k.get('ma10')
                        if ma10 is not None and i >= 10:
                            recent_high = max(kline[j].get('high', 0) for j in range(max(0, i-10), i+1))
                            recent_low = min(kline[j].get('low', 0) for j in range(max(0, i-10), i+1))
                            if recent_low > 0:
                                gain = (recent_high - recent_low) / recent_low
                                if gain > 0.15:
                                    pullback = (recent_high - close_price) / recent_high if recent_high > 0 else 0
                                    if 0.03 < pullback < 0.08:
                                        dist = abs(close_price - ma10) / ma10 if ma10 > 0 else 1
                                        if dist < 0.02 and close_price > prev_k.get('close', 0):
                                            buy_signal = True; reason = f'强势股回调(涨{gain:.0%})'

                    elif strat_name == 'macd_above_zero_cross':
                        macd_val = k.get('macd'); macd_signal = k.get('macd_signal')
                        prev_macd = prev_k.get('macd'); prev_macd_signal = prev_k.get('macd_signal')
                        if macd_val is not None and macd_signal is not None and prev_macd is not None and prev_macd_signal is not None:
                            if macd_val > 0 and macd_val > macd_signal and prev_macd <= prev_macd_signal:
                                buy_signal = True; reason = 'MACD零轴上金叉'

                    elif strat_name == 'double_golden_cross':
                        macd_val = k.get('macd'); macd_signal = k.get('macd_signal')
                        k_val = k.get('k'); d_val = k.get('d')
                        prev_macd = prev_k.get('macd'); prev_macd_signal = prev_k.get('macd_signal')
                        prev_k_val = prev_k.get('k'); prev_d_val = prev_k.get('d')
                        if all(v is not None for v in [macd_val, macd_signal, k_val, d_val, prev_macd, prev_macd_signal, prev_k_val, prev_d_val]):
                            macd_cross = macd_val > macd_signal and prev_macd <= prev_macd_signal
                            kdj_cross = k_val > d_val and prev_k_val <= prev_d_val
                            if macd_cross and kdj_cross:
                                buy_signal = True; reason = '双金叉共振'

                    elif strat_name == 'ma_convergence_break':
                        ma5 = k.get('ma5'); ma10 = k.get('ma10'); ma20 = k.get('ma20')
                        if ma5 is not None and ma10 is not None and ma20 is not None:
                            ma_avg = (ma5 + ma10 + ma20) / 3
                            if ma_avg > 0:
                                max_dev = max(abs(ma5 - ma_avg), abs(ma10 - ma_avg), abs(ma20 - ma_avg)) / ma_avg
                                if max_dev < 0.02 and ma5 > ma10 > ma20:
                                    vol_ma = sum(kline[j].get('volume', 0) for j in range(max(0, i-5), i)) / 5
                                    if vol_ma > 0 and k.get('volume', 0) > vol_ma * 1.3:
                                        buy_signal = True; reason = '均线粘合突破'

                    # ── 数据验证高胜率策略回测 ──
                    elif strat_name == 'oversold_volume_rebound':
                        rsi_val = k.get('rsi')
                        if rsi_val is not None and i >= 5:
                            vol_ma5 = sum(kline[j].get('volume', 0) for j in range(max(0, i-5), i)) / 5
                            if rsi_val < 30 and vol_ma5 > 0 and k.get('volume', 0) > vol_ma5 * 1.5:
                                buy_signal = True; reason = '超跌放量反弹'
                            elif rsi_val > 75 and shares > 0:
                                sell_signal = True; reason = '超跌反弹卖出(RSI超买)'

                    elif strat_name == 'ma20_deviation_repair':
                        ma20_val = k.get('ma20')
                        k_val = k.get('k')
                        if ma20_val is not None and k_val is not None and ma20_val > 0:
                            deviation = (close_price - ma20_val) / ma20_val
                            if deviation < -0.05 and k_val < 20:
                                buy_signal = True; reason = f'均线偏离修复({deviation:.1%})'
                            elif -0.01 < deviation < 0.01 and shares > 0:
                                rsi_val = k.get('rsi')
                                if rsi_val is not None and rsi_val > 60:
                                    sell_signal = True; reason = '均线偏离修复完成'

                    elif strat_name == 'consecutive_drop_stabilize':
                        k_val = k.get('k')
                        bb_lower_val = k.get('bb_lower')
                        if k_val is not None and bb_lower_val is not None and i >= 3:
                            # 检查连续3天下跌
                            is_drop = all(kline[j].get('close', 0) < kline[j-1].get('close', 0) for j in range(i-2, i+1))
                            if is_drop and k_val < 20 and close_price <= bb_lower_val * 1.02:
                                buy_signal = True; reason = '连跌3天企稳'
                            elif is_drop and k_val > 70 and shares > 0:
                                sell_signal = True; reason = '连跌企稳卖出(KDJ高位)'

                    elif strat_name == 'macd_bottom_reversal':
                        macd_hist_val = k.get('macd_hist')
                        prev_macd_hist = prev_k.get('macd_hist')
                        if macd_hist_val is not None and prev_macd_hist is not None:
                            if prev_macd_hist < 0 and macd_hist_val > 0:
                                buy_signal = True; reason = 'MACD柱转正'
                            elif prev_macd_hist > 0 and macd_hist_val < 0 and shares > 0:
                                sell_signal = True; reason = 'MACD柱转负'

                    # ── 王者策略 v7.1 回测（优化版） ──
                    elif strat_name == 'king_strategy_v7':
                        ma5 = k.get('ma5'); ma10 = k.get('ma10'); ma20 = k.get('ma20')
                        rsi_val = k.get('rsi')
                        macd_val = k.get('macd'); macd_signal = k.get('macd_signal')
                        macd_hist = k.get('macd_hist'); prev_macd_hist = prev_k.get('macd_hist')
                        bb_upper = k.get('bb_upper'); bb_lower = k.get('bb_lower')
                        k_val = k.get('k'); d_val = k.get('d')
                        prev_k_val = prev_k.get('k'); prev_d_val = prev_k.get('d')
                        vol = k.get('volume', 0)
                    
                        if all(v is not None for v in [ma5, ma10, ma20]):
                            # 判断市场环境
                            if ma5 > ma10 > ma20 and close_price > ma20:
                                env = 1  # 上升趋势
                            elif ma5 < ma10 < ma20 and close_price < ma20:
                                env = -1  # 下降趋势
                            else:
                                env = 0
                        
                            vol_ma = sum(kline[j].get('volume', 0) for j in range(max(0, i-5), i)) / 5
                        
                            # 上升趋势：突破买入（v7.1更严格）
                            # DM-102：卖出块原嵌在 `shares == 0` 条件内（920 行 if 内嵌 948 行 if shares>0），
                            # 互斥导致 RSI/布林止盈永不执行——回测与实盘信号（strategy.py）严重背离
                            if env == 1:
                                if shares == 0:
                                    # MACD确认（金叉或柱转正）
                                    macd_golden = False
                                    if macd_val is not None and macd_signal is not None:
                                        prev_macd = prev_k.get('macd'); prev_signal = prev_k.get('macd_signal')
                                        if prev_macd is not None and prev_signal is not None:
                                            macd_golden = macd_val > macd_signal and prev_macd <= prev_signal
                                
                                    macd_hist_turn = False
                                    if macd_hist is not None and prev_macd_hist is not None:
                                        macd_hist_turn = prev_macd_hist < 0 and macd_hist > 0
                                
                                    macd_ok = macd_golden or macd_hist_turn
                                
                                    # 放量1.2倍
                                    vol_ok = vol_ma > 0 and vol > vol_ma * 1.2
                                
                                    # 突破5日高点
                                    high_5 = max(kline[j].get('high', 0) for j in range(max(0, i-5), i))
                                    breakout = close_price > high_5
                                
                                    # RSI<65
                                    rsi_ok = rsi_val is not None and rsi_val < 65
                                
                                    if macd_ok and vol_ok and breakout and rsi_ok:
                                        buy_signal = True; reason = '王者v7-上升突破'
                                else:
                                    # 上升趋势卖出（v7.1收紧止盈）
                                    if rsi_val is not None and rsi_val > 72:
                                        sell_signal = True; reason = '王者v7-RSI止盈'
                                    elif bb_upper is not None and close_price > bb_upper:
                                        sell_signal = True; reason = '王者v7-布林止盈'
                        
                            # 下降趋势：超跌反弹（v7.1放宽条件）
                            elif env == -1:
                                # 买入条件
                                if shares == 0:
                                    rsi_ok = rsi_val is not None and rsi_val < 30
                                    bb_ok = bb_lower is not None and close_price <= bb_lower * 1.05
                                    vol_ok = vol_ma > 0 and vol > vol_ma * 1.2
                                
                                    if rsi_ok and bb_ok and vol_ok:
                                        buy_signal = True; reason = '王者v7-下降超跌'
                            
                                # 卖出条件
                                if shares > 0 and rsi_val is not None and rsi_val > 55:
                                    sell_signal = True; reason = '王者v7-RSI止盈'
                        
                            # 震荡行情：只做超跌反弹（v7.1大幅收紧）
                            else:
                                # 买入条件
                                if shares == 0:
                                    rsi_oversold = rsi_val is not None and rsi_val < 25
                                    bb_touch = bb_lower is not None and close_price <= bb_lower * 1.02
                                    vol_surge = vol_ma > 0 and vol > vol_ma * 1.3
                                
                                    kdj_low = False
                                    if k_val is not None and d_val is not None and prev_k_val is not None and prev_d_val is not None:
                                        kdj_low = k_val < 20 and prev_k_val <= prev_d_val and k_val > d_val
                                
                                    if rsi_oversold and bb_touch and vol_surge and kdj_low:
                                        buy_signal = True; reason = '王者v7-震荡超跌'
                            
                                # 卖出条件
                                if shares > 0 and rsi_val is not None and rsi_val > 60 and k_val is not None and k_val > 70:
                                    sell_signal = True; reason = '王者v7-震荡止盈'

                if buy_signal and shares == 0:
                    buy_price = next_k.get('open', next_k.get('close', 0)) * (1 + slippage)
                    shares = int(capital / buy_price / 100) * 100
                    if shares > 0:
                        cost = shares * buy_price
                        fee = max(cost * commission_rate, min_fee) + cost * transfer_fee   # DM-052：买入收佣金+过户费
                        capital -= (cost + fee)
                        trades.append({'date': dates[i + 1], 'type': 'buy', 'price': buy_price,
                            'shares': shares, 'amount': cost, 'fee': round(fee, 2), 'reason': reason})
                        buy_index = i + 1
                elif sell_signal and shares > 0:
                    sell_price = next_k.get('open', next_k.get('close', 0)) * (1 - slippage)
                    revenue = shares * sell_price
                    fee = max(revenue * commission_rate, min_fee) + revenue * stamp_tax + revenue * transfer_fee
                    capital += (revenue - fee)
                    trades.append({'date': dates[i + 1], 'type': 'sell', 'price': sell_price,
                        'shares': shares, 'amount': revenue, 'fee': round(fee, 2), 'reason': reason})
                    shares = 0; buy_price = 0; buy_index = -1

            final_price = kline[-1]['close']
            final_capital = capital + shares * final_price
            equity_curve.append({'date': kline[-1]['time'], 'equity': final_capital})

            trade_results = []
            pending_buy = None
            for t in trades:
                if t['type'] == 'buy': pending_buy = t
                elif t['type'] == 'sell' and pending_buy:
                    buy = pending_buy; sell = t
                    profit = (sell['price'] - buy['price']) * buy['shares'] - buy.get('fee', 0) - sell.get('fee', 0)
                    profit_pct = profit / buy['amount'] * 100 if buy['amount'] > 0 else 0
                    trade_results.append({'buy_date': buy['date'], 'sell_date': sell['date'],
                        'buy_price': buy['price'], 'sell_price': sell['price'],
                        'profit': round(profit, 2), 'profit_pct': round(profit_pct, 2),
                        'reason': buy.get('reason', '') + ' -> ' + sell.get('reason', '')})
                    pending_buy = None

            winning_trades = [t for t in trade_results if t['profit'] > 0]
            losing_trades = [t for t in trade_results if t['profit'] <= 0]
            total_return = final_capital - initial_capital
            total_return_pct = (final_capital - initial_capital) / initial_capital * 100
            win_rate = len(winning_trades) / len(trade_results) * 100 if trade_results else 0
            avg_profit = sum(t['profit'] for t in winning_trades) / len(winning_trades) if winning_trades else 0
            avg_loss = sum(t['profit'] for t in losing_trades) / len(losing_trades) if losing_trades else 0
            profit_loss_ratio = abs(avg_profit / avg_loss) if avg_loss != 0 else 0

            trading_days = len(kline)
            years = trading_days / TRADING_DAYS_PER_YEAR
            annualized_return = ((1 + total_return_pct / 100) ** (1 / years) - 1) * 100 if years > 0 and total_return_pct > -100 else 0

            holding_days_list = []
            for tr in trade_results:
                try:
                    buy_dt = datetime.strptime(str(tr['buy_date'])[:10], '%Y-%m-%d')
                    sell_dt = datetime.strptime(str(tr['sell_date'])[:10], '%Y-%m-%d')
                    holding_days_list.append((sell_dt - buy_dt).days)
                except (ValueError, KeyError): pass
            avg_holding_days = sum(holding_days_list) / len(holding_days_list) if holding_days_list else 0

            max_consecutive_wins = 0; max_consecutive_losses = 0; current_wins = 0; current_losses = 0
            for tr in trade_results:
                if tr['profit'] > 0: current_wins += 1; current_losses = 0; max_consecutive_wins = max(max_consecutive_wins, current_wins)
                else: current_losses += 1; current_wins = 0; max_consecutive_losses = max(max_consecutive_losses, current_losses)

            max_drawdown = 0; peak = initial_capital
            for point in equity_curve:
                if point['equity'] > peak: peak = point['equity']
                if peak > 0:
                    drawdown = (peak - point['equity']) / peak * 100
                    if drawdown > max_drawdown: max_drawdown = drawdown

            if len(trade_results) > 1:
                returns = [tr['profit_pct'] for tr in trade_results]
                avg_return = sum(returns) / len(returns)
                variance = sum((r - avg_return) ** 2 for r in returns) / (len(returns) - 1)
                std_dev = variance ** 0.5
                sharpe_ratio = (avg_return - 3.0) / std_dev if std_dev > 0 else 0
                # Sortino比率：使用全部收益计算下行偏差
                downside_sq = sum(min(r, 0) ** 2 for r in returns) / len(returns)
                downside_dev = downside_sq ** 0.5
                sortino_ratio = (avg_return - 3.0) / downside_dev if downside_dev > 0 else 0
                calmar_ratio = annualized_return / max_drawdown if max_drawdown > 0 else 0
            else: sharpe_ratio = 0; sortino_ratio = 0; calmar_ratio = 0

            strategy_names = {sid: s['name'] for sid, s in STRATEGIES.items()}

            return {
                'strategy_id': strat_name,
                'strategy_name': strategy_names.get(strat_name, strat_name),
                'initial_capital': initial_capital, 'final_capital': round(final_capital, 2),
                'total_return': round(total_return, 2), 'total_return_pct': round(total_return_pct, 2),
                'annualized_return': round(annualized_return, 2), 'total_trades': len(trade_results),
                'winning_trades': len(winning_trades), 'losing_trades': len(losing_trades),
                'win_rate': round(win_rate, 2), 'max_drawdown': round(max_drawdown, 2),
                'avg_profit': round(avg_profit, 2), 'avg_loss': round(avg_loss, 2),
                'profit_loss_ratio': round(profit_loss_ratio, 2), 'avg_holding_days': round(avg_holding_days, 1),
                'max_consecutive_wins': max_consecutive_wins, 'max_consecutive_losses': max_consecutive_losses,
                'sharpe_ratio': round(sharpe_ratio, 2), 'sortino_ratio': round(sortino_ratio, 2),
                'calmar_ratio': round(calmar_ratio, 2), 'trade_details': trade_results[-10:]
            }

        # DM-856：两边都没有的策略名，原先静默返回「0 笔 / 0.00%」全成功结果 —— 用户会误以为
        #   「该策略在这只股票上没有信号」。改为入口明确 400 并列出可用清单。
        known_registry = {_s.name for _s in _strategy_registry.all()} | set(_LEGACY_STRATEGY_IDS)
        unknown = [s for s in enabled_strategies
                   if s not in _INLINE_ONLY_STRATEGIES and s not in known_registry]
        if unknown:
            return jsonify({'error': f'未知策略: {unknown}',
                            'unknown': unknown,
                            'available': sorted(known_registry | _INLINE_ONLY_STRATEGIES)}), 400

        # DM-855：同一份 kline 的指标只需构造一次，供各策略复用
        try:
            _registry_ind = IndicatorData(kline)
        except Exception as _e:
            log.warning(f'  ⚠ IndicatorData 构造失败，全部回退内联: {_e}')
            _registry_ind = None

        # DM-860：27 个策略互相独立，全历史（5914 根）串行实测 55.6s，而前端 postJSON
        #   默认超时 30s ⇒ 用户必然看到「回测失败」但后端其实算完了。策略只读 kline 与
        #   _registry_ind，各自 new 一个 BacktestEngine，无共享可变状态，故可安全并行。
        from concurrent.futures import ThreadPoolExecutor, as_completed
        results = {}
        _max_workers = min(8, max(1, (os.cpu_count() or 4)))
        if len(enabled_strategies) <= 1 or _max_workers <= 1:
            for strat in enabled_strategies:
                results[strat] = run_single_strategy(strat, kline, initial_capital, _registry_ind)
        else:
            _t0 = time.time()
            with ThreadPoolExecutor(max_workers=_max_workers) as _pool:
                _fut = {_pool.submit(run_single_strategy, _s, kline, initial_capital, _registry_ind): _s
                        for _s in enabled_strategies}
                for _f in as_completed(_fut):
                    _s = _fut[_f]
                    try:
                        results[_s] = _f.result()
                    except Exception as _e:
                        log.warning(f'  ⚠ 策略 {_s} 回测异常，跳过: {_e}')
                        results[_s] = {'strategy': _s, 'strategy_name': _s, 'total_trades': 0}
            log.info(f'  并行回测 {len(enabled_strategies)} 策略 / {_max_workers} 线程: {time.time() - _t0:.1f}s')

        start_date = kline[0].get('time', '')[:10] if kline else ''
        end_date = kline[-1].get('time', '')[:10] if kline else ''

        with_trades = sum(1 for r in results.values() if r.get('total_trades', 0) > 0)
        profitable = sum(1 for r in results.values() if r.get('total_return_pct', 0) > 0)

        log.info(f"{LOG_SEP}")
        log.info(f"✓ [完成] 策略回测完成")
        log.info(f"  ├─ 回测区间: {start_date} ~ {end_date}")
        log.info(f"  ├─ K线数据: {len(kline)} 条")
        log.info(f"  ├─ 策略数: {len(results)}")
        log.info(f"  ├─ 有交易: {with_trades} 个")
        log.info(f"  ├─ 盈利: {profitable} 个")
        log.info(f"{LOG_SEP}")

        return jsonify({
            'strategies': results,
            'backtest_info': {
                'start_date': start_date, 'end_date': end_date,
                'total_days': len(kline), 'initial_capital': initial_capital
            }
        })

    except HTTPException:
        # M3：畸形/非 JSON 请求体（get_json 抛 400/415）交全局处理器，勿吞成 500
        raise
    except ValueError as e:
        # DM-851：参数非法（ParamError 是 ValueError 子类）→ 400，不要吞成 500
        log.warning(f"  ✗ [参数错误] {e}")
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        log.error(f"  ✗ [异常] {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500

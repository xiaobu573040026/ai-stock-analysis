"""
回测 API 路由

- POST /api/backtest/run    — 运行策略回测
- GET  /api/backtest/history — 查询历史回测记录
"""

import json
import time
import logging
import traceback
from flask import Blueprint, jsonify, request
from werkzeug.exceptions import HTTPException

from ..database.connection import get_db
from ..backtesting.params import parse_capital, parse_engine_kwargs

log = logging.getLogger('stock-app')

LOG_SEP = "─" * 50
LOG_BORDER = "═" * 60

bp = Blueprint('backtest', __name__)


@bp.route('/api/backtest/run', methods=['POST'])
def api_backtest_run():
    """运行策略回测

    请求 JSON:
        strategy: 策略ID (str) — 如 'macd_cross'
        symbol:   股票代码 (str) — 如 '600519'
        kline:    K线数据 (list) — 完整K线数组
        initial_capital: 初始资金 (float, 可选, 默认100000)
        params:   额外参数 (dict, 可选) — stop_loss_pct, take_profit_pct, max_holding_days

    返回:
        BacktestResult 的 JSON 序列化 + report 摘要
    """
    log.info(f"{LOG_BORDER}")
    log.info(f"▶ [API] /api/backtest/run 策略回测")
    log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")

    try:
        data = request.get_json()
        if not isinstance(data, dict):
            # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
            return jsonify({'error': '请求体必须为 JSON 对象'}), 400
        if not data:
            return jsonify({'error': '无效请求数据'}), 400

        strategy_id = data.get('strategy', '')
        symbol = data.get('symbol', '')
        kline = data.get('kline', [])
        # DM-850：非法参数必须在入口拒绝。负止损/负持仓天数会让「≤ -阈值」条件恒真，
        # 每笔立刻平仓 → 返回 200 却是荒谬结论；null 则直接 TypeError 泄漏成 500。
        initial_capital = parse_capital(data.get('initial_capital'), 100000, 'initial_capital')
        params = data.get('params') or {}

        if not strategy_id:
            return jsonify({'error': '缺少 strategy 参数'}), 400
        if not kline or len(kline) < 65:
            return jsonify({'error': f'K线数据不足，需要至少65条，当前{len(kline)}条'}), 400

        # 过滤实时数据
        kline = [k for k in kline if not k.get('is_realtime', False)]
        if len(kline) < 65:
            return jsonify({'error': f'过滤实时数据后不足65条: {len(kline)}条'}), 400

        # 获取策略
        from ..strategies.registry import default_registry
        strategy = default_registry.get(strategy_id)
        if not strategy:
            available = default_registry.names()
            return jsonify({
                'error': f'未知策略: {strategy_id}',
                'available_strategies': available,
            }), 404

        # 构建引擎参数
        # DM-850：逐项范围校验（原先 float(params[key]) 对 null 抛 TypeError → 500，
        # 且对负数/超限值完全放行 → 静默产出错误回测结论）
        engine_kwargs = parse_engine_kwargs(params, {})

        log.info(f"  ├─ 策略: {strategy_id} ({getattr(strategy, 'description', '')})")
        log.info(f"  ├─ 股票: {symbol}")
        log.info(f"  ├─ K线: {len(kline)} 条")
        log.info(f"  ├─ 初始资金: {initial_capital:,.0f}")
        if engine_kwargs:
            log.info(f"  ├─ 自定义参数: {engine_kwargs}")

        # 运行回测
        from ..backtesting.engine import BacktestEngine
        from ..backtesting.report import generate_report

        t0 = time.time()
        engine = BacktestEngine(**engine_kwargs)
        result = engine.run(strategy, kline, initial_capital, symbol=symbol)
        elapsed = (time.time() - t0) * 1000

        report = generate_report(result)

        # 持久化到数据库
        _save_backtest_result(result, strategy_id, symbol)

        log.info(f"{LOG_SEP}")
        log.info(f"✓ [完成] 回测完成 ({elapsed:.0f}ms)")
        log.info(f"  ├─ 策略: {result.strategy_name}")
        log.info(f"  ├─ 区间: {result.start_date} ~ {result.end_date}")
        log.info(f"  ├─ 总收益: {result.total_return_pct:+.2f}%")
        log.info(f"  ├─ 年化收益: {result.annualized_return:+.2f}%")
        log.info(f"  ├─ 最大回撤: {result.max_drawdown_pct:.2f}%")
        log.info(f"  ├─ Sharpe: {result.sharpe_ratio:.2f}")
        log.info(f"  ├─ 胜率: {result.win_rate:.1f}%")
        log.info(f"  └─ 交易笔数: {result.total_trades}")
        log.info(f"{LOG_SEP}")

        return jsonify({
            'result': result.to_dict(),
            'report': report,
            'elapsed_ms': round(elapsed, 0),
        })

    except HTTPException:
        # M3：畸形/非 JSON 请求体（get_json 抛 400/415）交全局处理器，勿吞成 500
        raise
    except ValueError as e:
        log.warning(f"  ✗ [参数错误] {e}")
        return jsonify({'error': str(e)}), 400
    except Exception as e:
        log.error(f"  ✗ [异常] {e}")
        traceback.print_exc()
        return jsonify({'error': f'回测执行失败: {str(e)}'}), 500


@bp.route('/api/backtest/history')
def api_backtest_history():
    """查询历史回测记录

    查询参数:
        symbol:   股票代码 (可选)
        strategy: 策略ID (可选)
        limit:    返回条数 (默认 20)
        offset:   偏移量 (默认 0)

    返回:
        回测记录列表（不含权益曲线等大字段）
    """
    log.info(f"▶ [API] /api/backtest/history 查询回测历史")

    try:
        symbol = request.args.get('symbol', '')
        strategy = request.args.get('strategy', '')
        # DM-115: limit/offset 非数字回退默认（原 int("abc") 抛 ValueError → 500；与 top_movers 的 DM-079 同款修复）
        try:
            limit = max(1, min(int(request.args.get('limit', 20)), 200))
        except (TypeError, ValueError):
            limit = 20
        try:
            offset = max(0, int(request.args.get('offset', 0)))
        except (TypeError, ValueError):
            offset = 0

        conditions = []
        params_list = []
        if symbol:
            conditions.append('symbol = ?')
            params_list.append(symbol)
        if strategy:
            conditions.append('strategy_id = ?')
            params_list.append(strategy)

        where_clause = ''
        if conditions:
            where_clause = 'WHERE ' + ' AND '.join(conditions)

        query = f"""
            SELECT id, strategy_id, strategy_name, symbol,
                   start_date, end_date, initial_capital, final_capital,
                   total_return_pct, annualized_return, max_drawdown_pct,
                   sharpe_ratio, win_rate, total_trades, created_at
            FROM backtest_results
            {where_clause}
            ORDER BY created_at DESC
            LIMIT ? OFFSET ?
        """
        params_list.extend([limit, offset])

        with get_db() as conn:
            rows = conn.execute(query, params_list).fetchall()

        results = []
        for row in rows:
            results.append({
                'id': row['id'],
                'strategy_id': row['strategy_id'],
                'strategy_name': row['strategy_name'],
                'symbol': row['symbol'],
                'start_date': row['start_date'],
                'end_date': row['end_date'],
                'initial_capital': row['initial_capital'],
                'final_capital': row['final_capital'],
                'total_return_pct': row['total_return_pct'],
                'annualized_return': row['annualized_return'],
                'max_drawdown_pct': row['max_drawdown_pct'],
                'sharpe_ratio': row['sharpe_ratio'],
                'win_rate': row['win_rate'],
                'total_trades': row['total_trades'],
                'created_at': row['created_at'],
            })

        # 总数
        count_query = f"SELECT COUNT(*) as cnt FROM backtest_results {where_clause}"
        count_params = params_list[:-2] if params_list else []
        with get_db() as conn:
            total = conn.execute(count_query, count_params).fetchone()['cnt']

        log.info(f"  ├─ 查询结果: {len(results)} 条 (总计 {total})")

        return jsonify({
            'results': results,
            'total': total,
            'limit': limit,
            'offset': offset,
        })

    except Exception as e:
        log.error(f"  ✗ [异常] {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/backtest/strategies')
def api_backtest_strategies():
    """获取可用于回测的策略列表"""
    from ..strategies.registry import default_registry

    strategies = []
    for s in default_registry.all():
        strategies.append({
            'id': s.name,
            'name': s.description.split('，')[0] if s.description else s.name,
            'category': s.category,
            'description': s.description,
        })

    return jsonify({'strategies': strategies})


def _save_backtest_result(result, strategy_id: str, symbol: str):
    """将回测结果持久化到数据库"""
    try:
        with get_db() as conn:
            conn.execute("""
                INSERT INTO backtest_results
                    (strategy_id, strategy_name, symbol, start_date, end_date,
                     initial_capital, final_capital, total_return, total_return_pct,
                     annualized_return, max_drawdown, max_drawdown_pct,
                     sharpe_ratio, sortino_ratio, calmar_ratio,
                     win_rate, profit_factor,
                     total_trades, winning_trades, losing_trades,
                     avg_win, avg_loss, avg_holding_days,
                     max_consecutive_wins, max_consecutive_losses,
                     trades_json, equity_curve_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                strategy_id, result.strategy_name, symbol,
                result.start_date, result.end_date,
                result.initial_capital, result.final_capital,
                result.total_return, result.total_return_pct,
                result.annualized_return,
                result.max_drawdown, result.max_drawdown_pct,
                result.sharpe_ratio, result.sortino_ratio, result.calmar_ratio,
                result.win_rate, result.profit_factor,
                result.total_trades, result.winning_trades, result.losing_trades,
                result.avg_win, result.avg_loss, result.avg_holding_days,
                result.max_consecutive_wins, result.max_consecutive_losses,
                json.dumps([t.to_dict() for t in result.trades], ensure_ascii=False),
                json.dumps(result.equity_curve, ensure_ascii=False),
            ))
            conn.commit()
        log.info(f"  ├─ 回测结果已保存到数据库")
    except Exception as e:
        log.warning(f"  ├─ 保存回测结果失败: {e}")

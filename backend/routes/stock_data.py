import sys
import os
import time
import logging
import traceback
import threading
from datetime import datetime
from flask import Blueprint, jsonify, request, Response

log = logging.getLogger('stock-app')

LOG_SEP = "─" * 50
LOG_BORDER = "═" * 60

PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

from ..services.stock_service import get_realtime_data, get_stock_info, get_history_kline, is_trading_hours, merge_realtime_to_history, market_phase
from ..services.swr_cache import SWRCache   # M113：进程级 single-flight + SWR 单一真相源

bp = Blueprint('stock_data', __name__)


@bp.before_request
def _validate_stock_code():
    """DM-101：路由层统一校验 code 参数格式（6位数字 或 sh/sz/bj+6位）——
    原无校验，恶意/脏代码直接进缓存路径与数据源 URL（路径穿越/SSRF 防御深度不足）；
    实测 ../ 穿越与 7 位代码返回"获取数据失败"，应在入口明确 400 拒绝"""
    from ..core.code_utils import _valid_code
    code = request.args.get('code', '')
    if code and not _valid_code(code):
        log.warning(f"  ✗ [参数错误] 非法股票代码格式: {str(code)[:50]}")
        return jsonify({'error': '无效的股票代码格式（应为 6 位数字）'}), 400


@bp.route('/api/stock/realtime')
def api_stock_realtime():
    """实时行情API"""
    code = request.args.get('code', '')
    log.info(f"{LOG_BORDER}")
    log.info(f"▶ [API] /api/stock/realtime 实时行情查询")
    log.info(f"  ├─ 请求参数:")
    log.info(f"  │   └─ code: {code}")
    log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    
    if not code:
        log.warning(f"  ✗ [参数错误] 缺少股票代码参数")
        return jsonify({'error': '缺少股票代码'}), 400
    
    try:
        t0 = time.time()
        data = get_realtime_data(code)
        elapsed = (time.time() - t0) * 1000
        
        if data:
            log.info(f"{LOG_SEP}")
            log.info(f"✓ [成功] 实时行情查询完成")
            log.info(f"  ├─ 股票代码: {data.get('code', '?')}")
            log.info(f"  ├─ 股票名称: {data.get('name', '?')}")
            log.info(f"  ├─ 当前价格: {data.get('price', 0)}")
            log.info(f"  ├─ 涨跌额: {data.get('change', 0)}")
            log.info(f"  ├─ 涨跌幅: {data.get('changePercent', 0)}%")
            log.info(f"  └─ 总耗时: {elapsed:.0f}ms")
            log.info(f"{LOG_SEP}")
            return jsonify(data)
        
        log.warning(f"  ✗ [空数据] 查询返回空数据")
        # T270：失败态不得写 0 —— `price=0` 会被 AI agent / 报表读成「0 元股票」
        # （MCP `stock_realtime` 把该 dict 原样交给模型）。保留键形状（前端多处直接读
        # `d.price`，且 `if (d.price)` 守卫已是既有写法），值置 null + 显式可用性标记。
        return jsonify({'error': '获取数据失败', 'name': '', 'price': None,
                        'prev_close': None, 'quote_available': False})

    except Exception as e:
        log.error(f"  ✗ [异常] {e}")
        traceback.print_exc()
        return jsonify({'error': str(e), 'name': '', 'price': None,
                        'prev_close': None, 'quote_available': False})


@bp.route('/api/stock/info')
def api_stock_info():
    """股票基本信息API"""
    code = request.args.get('code', '')
    log.info(f"{LOG_BORDER}")
    log.info(f"▶ [API] /api/stock/info 基本信息查询")
    log.info(f"  ├─ 请求参数:")
    log.info(f"  │   └─ code: {code}")
    log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    
    if not code:
        log.warning(f"  ✗ [参数错误] 缺少股票代码参数")
        return jsonify({'error': '缺少股票代码'}), 400
    
    try:
        t0 = time.time()
        data = get_stock_info(code)
        elapsed = (time.time() - t0) * 1000
        
        log.info(f"{LOG_SEP}")
        log.info(f"✓ [成功] 基本信息查询完成")
        log.info(f"  ├─ 股票代码: {code}")
        log.info(f"  ├─ 股票名称: {data.get('股票简称', data.get('name', '未知'))}")
        log.info(f"  ├─ 信息字段数: {len(data)} 个")
        log.info(f"  └─ 总耗时: {elapsed:.0f}ms")
        log.info(f"{LOG_SEP}")
        return jsonify(data or {})
    
    except Exception as e:
        log.error(f"  ✗ [异常] {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/stock/history')
def api_stock_history():
    """历史数据API"""
    code = request.args.get('code', '')
    start = request.args.get('start')
    end = request.args.get('end')
    # T652：MCP stock_history 的 limit 参数此前被静默忽略——后端全量拉取+序列化+传输
    # （实测 600036 = 5893 行），再由 MCP 客户端 trim 裁尾，纯带宽/序列化浪费。
    # 服务端直接裁尾：limit 为正整数时只返回末尾 N 条（与 MCP 文档「末尾 N 条」一致）。
    limit_arg = request.args.get('limit')
    
    log.info(f"{LOG_BORDER}")
    log.info(f"▶ [API] /api/stock/history 历史数据查询")
    log.info(f"  ├─ 请求参数:")
    log.info(f"  │   ├─ code: {code}")
    log.info(f"  │   ├─ start: {start if start else '不限制'}")
    log.info(f"  │   └─ end: {end if end else '不限制'}")
    log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    
    if not code:
        log.warning(f"  ✗ [参数错误] 缺少股票代码参数")
        return jsonify({'error': '缺少股票代码'}), 400
    
    try:
        t0 = time.time()
        df = get_history_kline(code, start_date=start, end_date=end)
        elapsed = (time.time() - t0) * 1000
        
        if df.empty:
            log.warning(f"  ✗ [空数据] 历史数据为空")
            return jsonify({'data': []})
        
        records = df.to_dict(orient='records')
        for r in records:
            if 'date' in r:
                r['date'] = str(r['date'])
        # T652：limit 服务端裁尾（原全量返回，MCP 端再裁）
        try:
            n = int(limit_arg) if limit_arg else 0
            if n > 0 and len(records) > n:
                records = records[-n:]
        except (TypeError, ValueError):
            pass
        
        log.info(f"{LOG_SEP}")
        log.info(f"✓ [成功] 历史数据查询完成")
        log.info(f"  ├─ 股票代码: {code}")
        log.info(f"  ├─ 记录数量: {len(records)} 条")
        log.info(f"  └─ 总耗时: {elapsed:.0f}ms")
        log.info(f"{LOG_SEP}")
        return jsonify({'data': records})
    
    except Exception as e:
        log.error(f"  ✗ [异常] {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


# ── chan（缠论）进程级 single-flight（T193）────────────────────────────────
# 原实现只有 `chan_service._CHAN_CACHE`（LRU 600s，**无 in-flight 去重**）：并发冷调用
# （多人同开同一只票 / 服务刚起 / 多标签盘中刷新）各自跑一遍完整缠论重算 —— T177 矩阵实测
# 该端点是**唯一**「重计算型且无单飞」的冷路径（冷 ~733ms / 热 ~27ms）。
# 收敛为公共 `SWRCache`（M113 单一真相源）。**语义裁定：ttl == max_age ⇒ 纯单飞、不 stale-serve**
# —— 缠论结构随当日新 bar 变化，返旧值会与 K 线图最新笔/中枢错位（与 M113/T177 的 SWR 不同，
# 见 T193 报告 §2）。两层缓存主从：本层（key=`ktype:code`，600s）为**主**；`analyze_chan`
# 内层 `_CHAN_CACHE`（key 含 len(df)，monitor.py 直调时仍生效）为**副** —— 本层被 max_entries
# 逐出后仍可命中内层，不必重算。
_chan_swr = SWRCache(ttl=600, max_age=600, name='chan', max_entries=64)


def _build_chan(code, ktype, no_cache):
    """纯构建：取 K 线（与图表同源·全量历史）→ 跑缠论，返回结构化结果（不落缓存、不 jsonify）。

    失败一律**降级为 `{'error': …}` payload**（与改动前逐字一致：引擎未加载 / 数据不足 /
    构造降级 / 其它异常都返回 200 + error 体），故正常路径不抛异常。
    """
    from ..services.chan_service import analyze_chan, _load_kline_fast
    from ..services.stock_service import get_history_kline
    # 与图表同源（全量历史，5分钟内存缓存）→ 缠论结果与K线图时间严格对齐；
    # 全量数据交给 analyze_chan 内部做有界窗口（_CHAN_WINDOW=20000，可覆盖 A 股全部历史）。
    df = get_history_kline(code, ktype=ktype, no_cache=no_cache)
    if df is None or len(df) < 60:
        # 兜底：本地预缓存（可能稍旧，但总比没结果强）
        df = _load_kline_fast(code)
    return analyze_chan(df, code, ktype=ktype, force=no_cache)


@bp.route('/api/kline/chan')
def api_kline_chan():
    """缠论结构分析：笔/线段/中枢/买卖点（基于 chan.py 算法层）。ktype 跟随周期

    nc=1 时强制重算（跳过本层 SWR + get_history_kline 5min 缓存 + analyze_chan 10min 缓存），
    盘中缠论轮询重算用它拿到最新 K 线后的新结构。
    并发冷调用经 `_chan_swr` 进程级 single-flight 去重（T193）。
    """
    code = request.args.get('code', '')
    ktype = request.args.get('ktype', 'day')
    if ktype not in ('day', 'week', 'month'):
        ktype = 'day'
    no_cache = request.args.get('nc', '') == '1'
    if not code:
        return jsonify({'error': '缺少股票代码'}), 400
    swr_key = f'{ktype}:{code}'
    if no_cache:
        _chan_swr.invalidate(swr_key)          # nc=1：强制重算（连同内层 _CHAN_CACHE / 300s kline 缓存）
    result, err = _chan_swr.get_or_build(swr_key, lambda: _build_chan(code, ktype, no_cache))
    if err is not None:
        log.error(f"[Chan] 接口异常 {code}: {err}")
        return jsonify({'error': f'缠论分析异常: {str(err)[:120]}'}), 500
    if isinstance(result, dict) and result.get('error'):
        # 错误档**不落缓存**（原实现同样不写 `_CHAN_CACHE`）—— 否则「引擎未加载 / 数据不足」这类
        # 可恢复失败会被钉到 TTL 到期，K 线源一恢复页面也不自愈（T157/T172 降级档家族）。
        _chan_swr.invalidate(swr_key)
    result['ktype'] = ktype
    return jsonify(result)


@bp.route('/api/stock/intraday')
def api_stock_intraday():
    """分时数据（腾讯 minute 源）"""
    code = request.args.get('code', '')
    log.info(f"▶ [API] /api/stock/intraday code={code}")
    if not code:
        return jsonify({'error': '缺少股票代码'}), 400
    try:
        from ..services.stock_service import get_intraday
        return jsonify(get_intraday(code))
    except Exception as e:
        log.error(f"  ✗ [异常] 分时 {code}: {e}")
        return jsonify({'error': str(e)}), 500


# ── profile 进程级 single-flight + SWR 缓存（M113）──────────────────────────
# 性能优化（2026-08-17）：外部 4 源每次 ~3.9s 是切股卡顿主因 → 60s 进程缓存。
# M113：原实现只有「60s TTL 缓存」，两处缺口（与 M49 insight 同族）：
#   ① 并发冷调用各自 fan-out 一遍（原无 single-flight）→ 重复打源；
#   ② 每个 TTL 到期后的首个请求同步阻塞重建（原实现过期即整段重建）。
# 收敛为公共 `SWRCache`（TTL 内直返 / TTL<age<MAX 返旧值 + 后台重建 / 冷则单飞；失败不缓存）。
_profile_swr = SWRCache(ttl=60, max_age=120, name='profile', max_entries=64)


def _build_stock_profile(code):
    """纯构建：实时行情 + 基本面 + 新闻 + 资金流 4 源并行聚合（不落缓存、不 jsonify）。

    失败一律**逐源降级**（外层 try/except 兜住），故正常路径不抛异常；异常由 SWR 层的
    「失败不缓存」语义处理（同批 waiter 共享该错误、下次可重试）。
    """
    from ..services import data_source
    from ..services.stock_service import get_realtime_data
    from concurrent.futures import ThreadPoolExecutor

    out = {'code': code, 'quote': {}, 'fundamental': None, 'news': [], 'capital_flow': None}

    def _fetch_quote():
        q = get_realtime_data(code)
        if q:
            out['quote'] = {
                'name': q.get('name', ''), 'price': q.get('price', 0),
                'change': q.get('change', 0), 'changePercent': q.get('changePercent', 0),
                'open': q.get('open', 0), 'high': q.get('high', 0), 'low': q.get('low', 0),
                'volume': q.get('volume', 0), 'amount': q.get('amount', 0),
                'prevClose': q.get('prev_close', 0), 'source': q.get('source', ''),
            }

    def _fetch_fund():
        f = data_source.get_stock_fundamental(code)
        if f:
            out['fundamental'] = f

    def _fetch_news():
        out['news'] = data_source.get_stock_news(code, limit=6) or []

    def _fetch_flow():
        cf = data_source.get_capital_flow(code)
        if cf:
            out['capital_flow'] = cf

    tasks = [('行情', _fetch_quote), ('基本面', _fetch_fund), ('新闻', _fetch_news), ('资金流', _fetch_flow)]
    with ThreadPoolExecutor(max_workers=4) as ex:
        futures = {}
        for name, fn in tasks:
            futures[ex.submit(fn)] = name
        for fut in futures:
            try:
                fut.result()
            except Exception as e:
                log.warning(f"  ↳ {futures[fut]}失败 {code}: {e}")
    return out


@bp.route('/api/stock/profile')
def api_stock_profile():
    """单股资料聚合：实时行情 + 基本面 + 新闻 + 资金流（选股结果抽屉用）

    进程级 single-flight + SWR（M113，同 M49 insight 范式）。
    """
    code = request.args.get('code', '').strip()
    log.info(f"▶ [API] /api/stock/profile code={code}")
    if not code:
        return jsonify({'error': '缺少股票代码'}), 400
    payload, err = _profile_swr.get_or_build(code, lambda: _build_stock_profile(code))
    if err is not None:
        log.error(f"  ✗ [异常] profile 构建失败 {code}: {err}")
        return jsonify({'error': str(err)[:100]}), 500
    return jsonify(payload)

from flask import Blueprint, jsonify
from ..middleware import get_metrics_summary

try:
    import psutil
    import os
    HAS_PSUTIL = True
except ImportError:
    HAS_PSUTIL = False

bp = Blueprint('perf', __name__)


def _collect_cache_stats():
    """M48：汇总各层内存缓存的命中率/条目数（此前只有 TTLCache 有可观测性）。

    - TTLCache（stock_quote/stock_kline）：原生 `stats()`（hit/miss/hit_rate/size）
    - CountedDict（market._MALL_CACHE / monitor._CACHE / monitor._LAST_GOOD）：`stats()`
    - 其余裸 dict 缓存：只报条目数（未接入计数器，见 M48 报告 §缓存命中率）
    """
    out = {}
    try:
        from ..cache import stock_quote_cache, stock_kline_cache
        out['ttl.stock_quote'] = stock_quote_cache.stats()
        out['ttl.stock_kline'] = stock_kline_cache.stats()
    except Exception as e:
        out['ttl'] = {'err': f"{type(e).__name__}: {e}"}

    # CountedDict 缓存：报完整统计
    counted = [
        ('counted.market._MALL_CACHE', 'backend.routes.market', '_MALL_CACHE'),
        ('counted.monitor._CACHE', 'backend.routes.monitor', '_CACHE'),
        ('counted.monitor._LAST_GOOD', 'backend.routes.monitor', '_LAST_GOOD'),
    ]
    for label, mod, attr in counted:
        try:
            m = __import__(mod, fromlist=[attr])
            obj = getattr(m, attr)
            out[label] = obj.stats() if hasattr(obj, 'stats') else {'entries': len(obj)}
        except Exception as e:
            out[label] = {'err': f"{type(e).__name__}: {e}"}

    # 裸 dict 缓存：只报条目数
    plain = [
        ('entries.market._cache', 'backend.routes.market', '_cache'),
        ('entries.stock_service._cache', 'backend.services.stock_service', '_cache'),
        ('entries.chan_service._CHAN_CACHE', 'backend.services.chan_service', '_CHAN_CACHE'),
        ('entries.news._AGG_CACHE', 'backend.routes.news', '_AGG_CACHE'),
        ('entries.news._AI_CACHE', 'backend.routes.news', '_AI_CACHE'),
    ]
    for label, mod, attr in plain:
        try:
            m = __import__(mod, fromlist=[attr])
            obj = getattr(m, attr)
            out[label] = {'entries': len(obj)}
        except Exception as e:
            out[label] = {'err': f"{type(e).__name__}: {e}"}
    return out


@bp.route('/api/perf')
def performance():
    """System performance metrics."""
    result = {
        'memory': None,
        'endpoints': get_metrics_summary(),
        'caches': _collect_cache_stats(),
    }

    if HAS_PSUTIL:
        try:
            process = psutil.Process(os.getpid())
            mem = process.memory_info()
            result['memory'] = {
                'rss_mb': round(mem.rss / 1024 / 1024, 1),
                'vms_mb': round(mem.vms / 1024 / 1024, 1),
            }
        except Exception:
            pass

    return jsonify(result)

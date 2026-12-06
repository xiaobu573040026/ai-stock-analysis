import time
import logging
from collections import deque
from flask import request, g

log = logging.getLogger('stock-app.request')

# Metrics storage (last 100 requests per endpoint)
_metrics = {}  # endpoint -> deque(maxlen=100)


def _record_metric(endpoint, method, status, elapsed_ms):
    if endpoint not in _metrics:
        _metrics[endpoint] = deque(maxlen=100)
    _metrics[endpoint].append({
        'method': method,
        'status': status,
        'elapsed_ms': elapsed_ms,
        'timestamp': time.time()
    })


def get_metrics_summary():
    """Get performance metrics summary."""
    summary = {}
    for endpoint, records in _metrics.items():
        if not records:
            continue
        elapsed = [r['elapsed_ms'] for r in records]
        elapsed.sort()
        n = len(elapsed)
        summary[endpoint] = {
            'count': n,
            'avg_ms': round(sum(elapsed) / n, 1),
            'p50_ms': round(elapsed[n // 2], 1),
            'p95_ms': round(elapsed[int(n * 0.95)], 1) if n >= 20 else round(elapsed[-1], 1),
            'max_ms': round(max(elapsed), 1),
            'min_ms': round(min(elapsed), 1),
        }
    return summary


def setup_request_logging(app):
    """Register request timing middleware on the Flask app."""

    @app.before_request
    def _before():
        g.start_time = time.time()

    @app.after_request
    def _after(response):
        elapsed = (time.time() - getattr(g, 'start_time', time.time())) * 1000
        status = response.status_code
        method = request.method
        path = request.path

        # Record metric for performance monitoring
        _record_metric(path, method, status, elapsed)

        if status >= 500:
            log.error(f"{method} {path} [{status}] {elapsed:.0f}ms")
        elif status >= 400:
            log.warning(f"{method} {path} [{status}] {elapsed:.0f}ms")
        elif elapsed > 1000:
            log.warning(f"{method} {path} [{status}] {elapsed:.0f}ms (slow)")
        else:
            log.info(f"{method} {path} [{status}] {elapsed:.0f}ms")

        return response

import secrets
import os
import json
import logging
from functools import wraps
from flask import request, jsonify

log = logging.getLogger('stock-app.auth')

# Token file path
_TOKEN_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'data', '.auth_token')

def _load_or_create_token():
    """Load existing token or create a new one."""
    try:
        if os.path.exists(_TOKEN_FILE):
            with open(_TOKEN_FILE, 'r') as f:
                return f.read().strip()
    except Exception:
        pass
    # Generate new token
    token = secrets.token_urlsafe(32)
    try:
        os.makedirs(os.path.dirname(_TOKEN_FILE), exist_ok=True)
        with open(_TOKEN_FILE, 'w') as f:
            f.write(token)
    except Exception as e:
        log.warning(f"Failed to save auth token: {e}")
    return token

# Global token
API_TOKEN = _load_or_create_token()

# Endpoints that don't require auth
_EXEMPT_PATHS = {
    '/api/health',
    '/api/docs',
    '/api/perf',
    '/',
}

def setup_auth(app):
    """Setup authentication middleware."""
    @app.before_request
    def check_auth():
        # T695（2026-11-21）：放行 CORS 预检。
        # 病灶（实测）：浏览器从 `http://127.0.0.1:PORT` 打开页面时，任何指向
        # `http://localhost:PORT/api/...` 的请求都会先发 OPTIONS 预检，而预检**不带** Authorization
        # ⇒ 这里回 401 ⇒ 浏览器判定 "Response to preflight request doesn't pass access control check"
        # ⇒ 请求被 CORS 拦死（`net::ERR_FAILED`，页面表现为「点了没反应」）。
        # 预检本身不读取任何业务数据，放行不降低安全性：真正的请求仍然要过下面的 token 校验。
        if request.method == 'OPTIONS':
            return None
        # Skip exempt paths
        if request.path in _EXEMPT_PATHS:
            return
        # Skip non-API paths (static files)
        if not request.path.startswith('/api/'):
            return
        # Check token
        token = request.headers.get('Authorization', '').replace('Bearer ', '')
        if not token:
            token = request.args.get('token', '')
        if token != API_TOKEN:
            return jsonify({'error': 'Unauthorized'}), 401

    # Add token to health response
    original_health = app.view_functions.get('health_check')
    if original_health:
        @wraps(original_health)
        def health_with_token():
            resp = original_health()
            if hasattr(resp, 'json'):
                data = resp.json
                if isinstance(data, dict):
                    data['auth_token'] = API_TOKEN
                    resp.set_data(json.dumps(data))
            return resp
        app.view_functions['health_check'] = health_with_token

# -*- coding: utf-8 -*-
"""DM-122 回归测试：错误返回的 HTTP 状态码契约。

背景（问题 4）：全库曾有 40 处 `return jsonify({'error': ...})` 不带状态码，
一律返回 HTTP 200，导致调用方无法区分成功/失败。

本用例只覆盖**参数校验阶段**的端点——它们在取数之前返回，不触网、快、确定性好。
验收标准：客户端错误必须返回 4xx，且响应体仍带可读的 `error` 文案。
"""
import json

import pytest

# (method, url, body, expected_status, 说明)
CASES = [
    ('POST', '/api/favorites/add', {}, 400, '缺 code'),
    ('POST', '/api/analysis/ai', {}, 400, '空 body'),
    ('POST', '/api/analysis/ai', {'name': 'x'}, 400, '缺 code'),
    ('POST', '/api/analysis/ai/query', {'code': '600519'}, 400, '缺 query'),
    ('POST', '/api/strategy/signals', {}, 400, '空 body'),
    ('POST', '/api/strategy/signals', {'kline': [1, 2, 3]}, 400, 'K线不足 30 条'),
    ('POST', '/api/strategy/score', {}, 400, '空 body'),
    ('POST', '/api/strategy/score', {'signals': []}, 400, '无信号数据'),
    ('POST', '/api/strategy/accuracy', {}, 400, '空 body'),
    ('POST', '/api/stock/backtest', {'kline': []}, 400, 'K线不足 60 条'),
    ('GET', '/api/stock/info', None, 400, '缺 code'),
    ('GET', '/api/stock/kline', None, 400, '缺 code'),
    ('GET', '/api/stock/history', None, 400, '缺 code'),
    ('GET', '/api/stock/intraday', None, 400, '缺 code'),
    ('GET', '/api/kline/chan', None, 400, '缺 code'),
]


@pytest.mark.parametrize('method,url,body,expected,desc', CASES)
def test_client_error_has_4xx(client, method, url, body, expected, desc):
    if method == 'GET':
        r = client.get(url)
    else:
        r = client.post(url, data=json.dumps(body))
    assert r.status_code == expected, (
        f'{method} {url}（{desc}）应返回 {expected}，实际 {r.status_code}'
    )
    payload = r.get_json(silent=True)
    assert isinstance(payload, dict), f'{method} {url} 响应体应为 JSON 对象'
    assert payload.get('error'), f'{method} {url} 响应体应带可读的 error 文案'


def test_duplicate_favorite_returns_409(client):
    """重复添加自选应返回 409（冲突），而非 200。"""
    favs = client.get('/api/favorites').get_json(silent=True) or {}
    items = favs.get('favorites') or []
    if not items:
        pytest.skip('自选列表为空，无法构造重复添加场景')
    code = items[0].get('code') or items[0].get('symbol')
    r = client.post('/api/favorites/add', data=json.dumps({'code': code}))
    assert r.status_code == 409, f'重复添加 {code} 应返回 409，实际 {r.status_code}'
    assert '已在自选' in (r.get_json(silent=True) or {}).get('error', '')


def test_unauthorized_returns_401(app):
    """无鉴权头访问受保护端点应返回 401。"""
    anon = app.test_client()
    r = anon.get('/api/favorites')
    assert r.status_code == 401
    assert (r.get_json(silent=True) or {}).get('error') == 'Unauthorized'


def test_health_is_exempt(app):
    """/api/health 免鉴权，且回传 auth_token 供前端引导。"""
    anon = app.test_client()
    r = anon.get('/api/health')
    assert r.status_code == 200

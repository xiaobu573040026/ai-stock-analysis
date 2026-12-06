# -*- coding: utf-8 -*-
"""pytest 共享配置：把项目根目录加入 sys.path，并提供 Flask test_client。

pyproject.toml 早已声明 `testpaths = ["tests"]`，但 tests/ 目录此前不存在
（DM-122 问题 6：零测试）。本目录为补齐的首批用例，聚焦「纯函数逻辑」与
「接口契约」两类不依赖外部行情源的确定性断言，可离线快速跑完。
"""
import logging
import pathlib
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 测试期静音应用日志（app 初始化与请求会打大量 INFO）
logging.disable(logging.CRITICAL)


@pytest.fixture(scope='session')
def app():
    """Flask 应用（session 级，避免重复初始化蓝图）。"""
    from backend.app import app as flask_app
    flask_app.config.update(TESTING=True)
    return flask_app


@pytest.fixture(scope='session')
def client(app):
    """带鉴权头的 test_client。

    鉴权走 backend/auth/middleware.py 的 before_request，除白名单外均需
    `Authorization: Bearer <API_TOKEN>`；这里从同一模块取 token，避免硬编码。
    """
    from backend.auth.middleware import API_TOKEN
    c = app.test_client()
    c.environ_base['HTTP_AUTHORIZATION'] = f'Bearer {API_TOKEN}'
    c.environ_base['CONTENT_TYPE'] = 'application/json'
    return c

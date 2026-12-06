# -*- coding: utf-8 -*-
"""DM-122 回归测试：行情/数据源请求必须绕过系统代理。

**背景**：进程环境里若残留 `HTTP_PROXY` / `HTTPS_PROXY`，而代理软件已经退出
（端口无人监听），`urllib` 与 `requests` 都会先尝试连代理 → `WinError 10061
由于目标计算机积极拒绝`，导致大盘页 indices / sectors / top_movers 全部返回
空数据，且响应仍是 HTTP 200，前端完全无从感知。

**根因**：行情源（新浪/腾讯/东财）与 akshare 全是境内站点，本就不该经代理。
修复方式是各模块显式构造不挂代理的 opener / 传 `proxies={'http': None}`。

本文件既断言这些隔离措施存在，也静态扫描防止新增裸调用。
"""
import importlib
import pathlib
import re

from urllib.request import ProxyHandler

ROOT = pathlib.Path(__file__).resolve().parent.parent
BACKEND = ROOT / 'backend'

# (模块路径, 属性名)
OPENER_TARGETS = [
    ('backend.routes.market', '_direct_opener'),
    ('backend.routes.selection', '_direct_opener'),
    ('backend.services.fund_cache', '_direct_opener'),
]


def _load_opener(module_name, attr):
    import importlib
    return getattr(importlib.import_module(module_name), attr)


def test_openers_have_no_active_proxy():
    """三处直连 opener 不得带任何有效代理。

    一个反直觉点：`build_opener(ProxyHandler({}))` 构造出的 opener，其 `handlers`
    里**看不到**那个空 ProxyHandler —— 因为空 proxies 不会生成 `*_open` 方法，
    `OpenerDirector.add_handler` 判定"无可用方法"后跳过它。真正的隔离效果来自
    `build_opener` 把默认 ProxyHandler 移出了 default_classes。
    所以这里断言"不存在带非空 proxies 的 handler"，而非"必须有一个空 handler"。
    """
    for module_name, attr in OPENER_TARGETS:
        opener = _load_opener(module_name, attr)
        active = [h.proxies for h in opener.handlers
                  if isinstance(h, ProxyHandler) and h.proxies]
        assert not active, (
            f'{module_name}.{attr} 带有效代理 {active}，'
            '代理软件退出后行情请求会全线失败'
        )


def test_openers_built_with_empty_proxy_in_source():
    """源码级断言：三处 opener 必须以 `ProxyHandler({})` 构造。

    为什么不能只靠运行时 handlers 断言：`build_opener()` 在**无代理环境**下
    同样不会产生 ProxyHandler，若有人把 `ProxyHandler({})` 改成默认构造，
    运行时断言在开发机上照样通过 —— 只有线上有代理时才会暴露。
    查源码文本才能稳定拦住这种退化。
    """
    pat = re.compile(
        r'_direct_opener\s*=\s*urllib\.request\.build_opener\('
        r'\s*urllib\.request\.ProxyHandler\(\s*\{\}\s*\)\s*\)'
    )
    for module_name, attr in OPENER_TARGETS:
        mod = importlib.import_module(module_name)
        src = pathlib.Path(mod.__file__).read_text(encoding='utf-8')
        assert pat.search(src), (
            f'{module_name} 的 {attr} 未用 ProxyHandler({{}}) 构造'
            '（代理软件退出后会读环境代理导致请求全线失败）'
        )


def test_data_source_disables_proxy():
    """data_source 的 requests 调用必须传 proxies={'http': None, 'https': None}。"""
    from backend.services.data_source import _NO_PROXY
    assert _NO_PROXY == {'http': None, 'https': None}


def test_akshare_call_wrapped_in_no_proxy_env():
    """akshare 无法传 proxies，必须用 _no_proxy_env 临时摘除环境变量。"""
    from backend.services import data_source
    src = pathlib.Path(data_source.__file__).read_text(encoding='utf-8')
    idx = src.find('ak.stock_news_em')
    assert idx > 0, '未找到 ak.stock_news_em 调用'
    window = src[max(0, idx - 260):idx]
    assert '_no_proxy_env()' in window, (
        'ak.stock_news_em 调用前未使用 _no_proxy_env()，代理故障时个股新闻会拿不到'
    )


def test_no_bare_proxy_reading_requests_left():
    """静态扫描：backend 下不应再有读环境代理的裸请求调用。

    允许两种情况：同行或邻近行出现 `proxies=`，或该调用本身经由
    `_direct_opener` / 其它显式直连入口发出。
    """
    offenders = []
    for py in sorted(BACKEND.rglob('*.py')):
        lines = py.read_text(encoding='utf-8', errors='replace').splitlines()
        for i, line in enumerate(lines, 1):
            if '_direct_opener' in line:
                continue
            bare_urlopen = re.search(r'urllib\.request\.urlopen\(', line)
            bare_requests = re.search(r'requests\.(get|post)\(', line)
            if not (bare_urlopen or bare_requests):
                continue
            # 跨行调用：把当前行与后两行拼起来看是否传了 proxies
            window = ' '.join(lines[i - 1:i + 2])
            if 'proxies=' in window:
                continue
            offenders.append(f'{py.relative_to(ROOT)}:{i}')
    assert not offenders, (
        '以下位置使用默认（读环境代理）的请求方式，代理故障时会静默失败：\n  '
        + '\n  '.join(offenders)
    )


def test_empty_proxy_handler_blocks_env_proxy(monkeypatch):
    """验证隔离手法本身有效（带对照组，确保测试不是空跑）。

    为什么需要它：上面那条静态断言只在"环境恰好有代理"时才有区分度 ——
    `build_opener()` 在无代理环境下同样不会产生 ProxyHandler，退化了也检不出来。
    这里主动注入代理环境变量，对照默认构造与生产构造的差异。
    """
    import urllib.request

    monkeypatch.setenv('HTTP_PROXY', 'http://127.0.0.1:7877')
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:7877')

    def active_proxies(opener):
        return [h.proxies for h in opener.handlers
                if isinstance(h, ProxyHandler) and h.proxies]

    # 对照组：默认 opener 会读到环境代理
    assert active_proxies(urllib.request.build_opener()), (
        '对照组未检出环境代理，本测试失去区分度'
    )
    # 生产手法：显式空 ProxyHandler 屏蔽环境代理
    assert not active_proxies(
        urllib.request.build_opener(urllib.request.ProxyHandler({}))
    ), 'ProxyHandler({}) 未能屏蔽环境代理'

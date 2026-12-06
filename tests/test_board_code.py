# -*- coding: utf-8 -*-
"""DM-122 回归测试：A 股代码段判定（重点覆盖 920 北交所新代码段）。

三个必须成立的不变量：

1. **920 属北交所**——2023 年后启用的新代码段，与 4x/8x 传统段同为北交所，
   涨跌停 30%（修复前被当 10% 处理，346 只股票阈值算错）。
2. **900 沪B 不得被误判为北交所**——900 与 920 都以 9 开头，是最容易踩的边界。
3. **判定顺序必须「先北交所、后沪市」**——沪市判定含 startswith('9')，
   若北交所判定在其后，920 会被沪市分支吃掉（修复前的真实缺陷）。

另覆盖三处代码前缀拼装的跨模块一致性（core / services / routes 各一份实现）。
"""
import pytest

from backend.core.code_utils import _prefix_code
from backend.routes.favorites import _normalize_code
from backend.routes.market import _is_bj_code, _is_sh_code, _limit_pct, _strip_prefix
from backend.services.data_source import sina_full_code

# ── 北交所判定 ────────────────────────────────────────────────────────────
BJ_CASES = [
    ('920725', True),   # 920 新段
    ('920802', True),
    ('920001', True),
    ('430047', True),   # 4x 传统段
    ('830799', True),   # 8x 传统段
    ('871981', True),
    ('bj920725', True),  # 带前缀
    ('bj430047', True),
    ('900901', False),   # 沪B：9 开头但非北交所 ← 关键边界
    ('600519', False),
    ('688981', False),
    ('000001', False),
    ('300750', False),
    ('sh600519', False),
    ('sz000001', False),
]

# ── 沪市判定（必须排除 920） ──────────────────────────────────────────────
SH_CASES = [
    ('600519', True),
    ('688981', True),
    ('900901', True),    # 沪B 属沪市
    ('920725', False),   # ← 920 不是沪市（修复前被 startswith('9') 误判）
    ('920802', False),
    ('000001', False),
    ('300750', False),
    ('bj920725', False),
]

# ── 涨跌停阈值 ────────────────────────────────────────────────────────────
LIMIT_CASES = [
    ('920725', '', 30.0),        # 北交所新段
    ('430047', '', 30.0),        # 北交所传统段
    ('830799', '', 30.0),
    ('900901', '', 10.0),        # 沪B 走主板档
    ('600519', '', 10.0),
    ('000001', '', 10.0),
    ('002594', '', 10.0),
    ('300750', '', 20.0),        # 创业板
    ('301001', '', 20.0),
    ('688981', '', 20.0),        # 科创板
    ('600519', 'ST某某', 5.0),   # ST 优先
]

# ── 三处前缀拼装实现的一致性 ──────────────────────────────────────────────
# (裸代码, 期望带前缀)
PREFIX_CASES = [
    ('920725', 'bj920725'),
    ('430047', 'bj430047'),
    ('830799', 'bj830799'),
    ('600519', 'sh600519'),
    ('688981', 'sh688981'),
    ('000001', 'sz000001'),
    ('300750', 'sz300750'),
]

# ── 新浪全代码（数据源层，日志 887 条 ERROR 的元凶） ──────────────────────
SINA_CASES = PREFIX_CASES + [
    ('sh600519', 'sh600519'),   # 已带前缀应幂等
    ('bj920725', 'bj920725'),
]


@pytest.mark.parametrize('code,expected', BJ_CASES)
def test_is_bj_code(code, expected):
    assert _is_bj_code(code) is expected, f'_is_bj_code({code!r}) 应为 {expected}'


@pytest.mark.parametrize('code,expected', SH_CASES)
def test_is_sh_code(code, expected):
    assert _is_sh_code(code) is expected, f'_is_sh_code({code!r}) 应为 {expected}'


@pytest.mark.parametrize('code,name,expected', LIMIT_CASES)
def test_limit_pct(code, name, expected):
    assert _limit_pct(code, name) == expected, f'_limit_pct({code!r}, {name!r}) 应为 {expected}'


@pytest.mark.parametrize('code,expected', [
    ('920725', '920725'), ('bj920725', '920725'),
    ('sh600519', '600519'), ('sz000001', '000001'), ('600519', '600519'),
])
def test_strip_prefix(code, expected):
    assert _strip_prefix(code) == expected


@pytest.mark.parametrize('code,expected', PREFIX_CASES)
def test_prefix_code(code, expected):
    """core/code_utils._prefix_code"""
    assert _prefix_code(code) == expected


@pytest.mark.parametrize('code,expected', PREFIX_CASES)
def test_normalize_code(code, expected):
    """routes/favorites._normalize_code"""
    assert _normalize_code(code) == expected


@pytest.mark.parametrize('code,expected', SINA_CASES)
def test_sina_full_code(code, expected):
    """services/data_source.sina_full_code——920 拼成 sh920xxx 会导致三源全查不到"""
    assert sina_full_code(code) == expected


def test_prefix_impls_agree_on_920():
    """三处独立实现（core / routes.market 语义 / services）对 920 必须同口径。

    跨端口径分裂是 DM-122 的成因：前端 FavoritesView.vue 早已用 /^(4|8|920)/，
    后端却只认 4/8。此断言防止未来再次分裂。
    """
    for raw in ('920725', '430047', '830799'):
        assert _prefix_code(raw) == f'bj{raw}'
        assert _normalize_code(raw) == f'bj{raw}'
        assert sina_full_code(raw) == f'bj{raw}'
        assert _is_bj_code(raw) is True
        assert _is_sh_code(raw) is False

"""静态检查：前端判空不得使用 truthy —— JS 空数组是 truthy。

## 背景（真实缺陷，非假想）

`MarketView.vue` 原先这样判定三个大盘接口是否成功：

    if (idxRes.status === 'fulfilled' && idxRes.value.indices) { ... } else anyFail = true

而后端 `routes/market.py` 在数据源全挂时返回的是
`{'indices': [], 'updated': '...'}` —— **空数组且无 error 字段**。
JS 里 `[]` 是 truthy，于是：

1. 走「成功」分支 → `indices.value = []` **用空数据覆盖掉上一次刷新的有效数据**
   （30 秒自动刷新时，页面会从「有数据」突然变「空白」）
2. `anyFail` 保持 `false` → 末尾那句 `error.value = '数据加载失败...'` **永不触发**
   → 用户只看到空白页，毫无提示

对照 `top_movers`：后端 `market.py:341` 专门带了 `error: '股票列表为空'`，
前端 `:123` 也判了 `!movRes.value.error` —— 说明**作者本意就是「失败要提示」**，
indices / sectors 两处只是漏了 length 判定。故这是实现与意图不一致的客观缺陷。

## 判据

正确写法：`.value.indices?.length`（或 `.value.indices.length`）
错误写法：`.value.indices)`（裸判定，直接以右括号收尾）

所以 `\\.value\\.(indices|sectors)\\s*\\)` 命中即为退化。
"""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
MARKET_VIEW = ROOT / 'frontend' / 'src' / 'views' / 'MarketView.vue'

# 裸判定：.value.indices) / .value.sectors) —— 后面直接是右括号，说明没做 length 检查
_BARE_TRUTHY = re.compile(r'\.value\.(indices|sectors)\s*\)')


@pytest.fixture(scope='module')
def market_src():
    if not MARKET_VIEW.exists():
        pytest.skip(f'未找到 {MARKET_VIEW}（前端目录可能未检出）')
    return MARKET_VIEW.read_text(encoding='utf-8')


def test_market_view_guards_arrays_by_length(market_src):
    """indices / sectors 的判定必须带 length，不能依赖空数组的 truthy 值。"""
    hits = _BARE_TRUTHY.findall(market_src)
    assert not hits, (
        f'{MARKET_VIEW.name} 存在裸 truthy 判空：{hits}。'
        'JS 中空数组是 truthy，后端数据源失败时返回 []，'
        '会导致「用空数据覆盖有效数据」且错误提示不触发。请改为 `?.length`。'
    )


def test_market_view_checks_top_movers_total(market_src):
    """top_movers 判定除 error 外还要看 total —— 正常 5000+，为 0 必然是异常。"""
    assert 'movRes.value.total' in market_src, (
        f'{MARKET_VIEW.name} 的 top_movers 判定缺少 total 检查：'
        '数据源部分失败时后端会返回 up/down 全 0 且无 error 的响应体，'
        '仅判 !error 会让页面静默显示全 0。'
    )


def test_market_view_still_reports_failure(market_src):
    """anyFail 置位后必须仍有错误提示 —— 防止为了「不报错」而删掉提示。"""
    assert 'anyFail = true' in market_src, 'anyFail 置位逻辑被移除'
    assert '数据加载失败' in market_src, '错误提示文案被移除，失败将再次静默'

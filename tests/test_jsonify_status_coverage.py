# -*- coding: utf-8 -*-
"""DM-122 回归测试：静态扫描 `return jsonify` 的状态码覆盖。

规则（问题 4 的机械化验收）：

* **纯错误**（响应体只有 `error` 一个 key）→ 必须带 HTTP 状态码。
  这类返回的语义就是「请求失败」，返回 200 会让调用方无法区分成败。
* **降级契约**（响应体除 `error` 外还带业务字段，如 `models` / `kline` /
  `signals` / `name`）→ 允许保持 200。这类端点的契约是「返回可渲染的空结果」，
  前端靠业务字段渲染空状态，不是报错。

判定依据是响应体的 key 数量，不依赖行号，因此代码移动不会让测试失效。
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent
BACKEND = ROOT / 'backend'

_RETURN = re.compile(r'return\s+jsonify\s*\(')
_STATUS = re.compile(r'^\s*,\s*(\d{3})\b')
_KEY = re.compile(r"['\"](\w+)['\"]\s*:")

# 当前已知的降级契约端点上限（ai_config×2 / selection×1 / stock_data×2 / stock_kline×2）
_MAX_DEGRADED = 10


def _iter_error_returns():
    """遍历 backend 下所有含 'error' 的 `return jsonify(...)`。

    产出 (文件, 行号, 响应体源码, 右括号之后的 40 字符)。
    用括号配平定位 jsonify 的结束位置，因此支持跨行书写。
    """
    for py in sorted(BACKEND.rglob('*.py')):
        src = py.read_text(encoding='utf-8', errors='replace')
        for m in _RETURN.finditer(src):
            i, depth, in_str = m.end(), 1, None
            while i < len(src) and depth > 0:
                ch = src[i]
                if in_str:
                    if ch == '\\':
                        i += 2
                        continue
                    if ch == in_str:
                        in_str = None
                elif ch in ('"', "'"):
                    in_str = ch
                elif ch in '([{':
                    depth += 1
                elif ch in ')]}':
                    depth -= 1
                i += 1
            body = src[m.end():i]
            if "'error'" not in body and '"error"' not in body:
                continue
            yield py, src[:m.start()].count('\n') + 1, body, src[i:i + 40]


def test_pure_error_returns_have_status_code():
    """纯错误返回必须带 HTTP 状态码。"""
    offenders = []
    for py, line_no, body, tail in _iter_error_returns():
        if _STATUS.match(tail):
            continue
        if len(set(_KEY.findall(body))) <= 1:
            offenders.append(f'{py.relative_to(ROOT)}:{line_no}')
    assert not offenders, (
        '以下「纯错误」返回未带 HTTP 状态码（应为 4xx/5xx）：\n  '
        + '\n  '.join(offenders)
    )


def test_error_returns_are_never_bare_200():
    """带状态码的必须是 4xx/5xx——防手滑写成 `, 200`。"""
    bad = []
    for py, line_no, body, tail in _iter_error_returns():
        m = _STATUS.match(tail)
        if m and int(m.group(1)) < 400:
            bad.append(f'{py.relative_to(ROOT)}:{line_no} → {m.group(1)}')
    assert not bad, 'error 返回不应带 2xx/3xx 状态码：\n  ' + '\n  '.join(bad)


def test_degraded_returns_are_bounded():
    """降级契约端点数量应受控，异常增长说明有人用 200+error 掩盖真实错误。"""
    degraded = []
    for py, line_no, body, tail in _iter_error_returns():
        if _STATUS.match(tail):
            continue
        keys = set(_KEY.findall(body))
        if len(keys) > 1:
            degraded.append((f'{py.relative_to(ROOT)}:{line_no}', sorted(keys - {'error'})))
    assert len(degraded) <= _MAX_DEGRADED, (
        f'降级契约端点异常增多（{len(degraded)} 处，上限 {_MAX_DEGRADED}）：\n  '
        + '\n  '.join(f'{f} extra={k}' for f, k in degraded)
    )

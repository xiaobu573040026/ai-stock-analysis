"""MCP 服务端核心：与智能交易分析系统后端通信的客户端层。

职责边界：只负责 HTTP 传输 + token 管理 + 错误归一化，不含业务逻辑。
被 mcp_server.py 的工具函数调用。

认证：后端 /api/* 要求 `Authorization: Bearer <token>`（DM-106）。
token 从 /api/health 惰性获取并缓存——后端每次启动会生成新 token
（data/.auth_token），缓存让 MCP 侧对后端重启透明。
"""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

# ── 配置 ──
BASE_URL = os.environ.get("STOCK_API_BASE", "http://127.0.0.1:8080").rstrip("/")
TOKEN_FILE = os.environ.get(
    "STOCK_AUTH_TOKEN_FILE",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", ".auth_token"),
)

DEFAULT_TIMEOUT = float(os.environ.get("STOCK_API_TIMEOUT", "90"))

# 缓存命中判定：距上次请求不足该秒数，直接复用（后端 K线指标缓存 TTL 是 30s）
CACHE_TTL = float(os.environ.get("STOCK_MCP_CACHE_TTL", "20"))

_token_cache: str | None = None
_token_lock = threading.Lock()

# (method, path, body) -> (timestamp, payload)
_resp_cache: dict[tuple, tuple[float, Any]] = {}
_cache_lock = threading.Lock()


class ApiError(RuntimeError):
    """后端返回的非 2xx 响应。携带状态码与原始 body 便于排查。"""

    def __init__(self, status: int, message: str, body: Any = None):
        super().__init__(f"[{status}] {message}")
        self.status = status
        self.message = message
        self.body = body


def _read_token_file() -> str | None:
    """从 data/.auth_token 读 token。文件不存在返回 None（回落到 /api/health）。"""
    try:
        with open(TOKEN_FILE, encoding="utf-8") as f:
            t = f.read().strip()
            return t or None
    except OSError:
        return None


def get_token(force_refresh: bool = False) -> str:
    """获取 API token。优先读本地文件（最快），其次调 /api/health。

    后端重启会换 token，所以这里不做永久缓存——每次进程重启自然重读，
    同一进程内用 force_refresh 时重新拉一次。
    """
    global _token_cache
    with _token_lock:
        if _token_cache and not force_refresh:
            return _token_cache

        tok = _read_token_file()
        if not tok:
            # 文件读不到（后端在别处部署 / 首启动尚未生成）→ 走 health 端点
            with urllib.request.urlopen(f"{BASE_URL}/api/health", timeout=15) as r:
                data = json.loads(r.read())
                tok = data.get("auth_token")
        if not tok:
            raise ApiError(401, f"无法获取 API token（文件与 /api/health 都没有）")

        _token_cache = tok
        return tok


def reset_token_cache() -> None:
    """后端重启后调用，下次请求会重新取 token。"""
    global _token_cache
    with _token_lock:
        _token_cache = None
    with _cache_lock:
        _resp_cache.clear()


def _cache_get(key: tuple) -> Any | None:
    with _cache_lock:
        hit = _resp_cache.get(key)
        if hit and (time.time() - hit[0]) < CACHE_TTL:
            return hit[1]
    return None


def _cache_put(key: tuple, value: Any) -> None:
    with _cache_lock:
        if len(_resp_cache) > 128:          # 容量上限，防长期运行内存膨胀
            _resp_cache.clear()
        _resp_cache[key] = (time.time(), value)


def _parse(body: bytes) -> Any:
    if not body:
        return None
    try:
        return json.loads(body)
    except json.JSONDecodeError:
        return {"_raw": body.decode("utf-8", "replace")[:2000]}


def request(
    method: str,
    path: str,
    params: dict[str, Any] | None = None,
    body: Any = None,
    timeout: float | None = None,
    use_cache: bool = False,
    retries: int = 1,
    raw: bool = False,
    sse: bool = False,
) -> Any:
    """发起一次后端请求，返回解析后的 JSON。

    401 → 自动刷新 token 重试一次（覆盖后端重启场景）
    超时/连接错误 → 指数退避重试 `retries` 次
    raw=True → 跳过出口裁剪（仅在调用方明确需要完整数据时用）
    sse=True → 后端返回 text/event-stream，原样返回**文本**（不做 JSON 解析、不裁剪），
               由调用方交给 aggregate_*_sse() 聚合（T160）
    """
    url = f"{BASE_URL}{path}"
    if params:
        clean = {k: v for k, v in params.items() if v is not None}
        if clean:
            url = f"{url}?{urllib.parse.urlencode(clean, doseq=True)}"

    cache_key = (method.upper(), url, json.dumps(body, sort_keys=True, ensure_ascii=False) if body else None)
    if use_cache:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
            req = urllib.request.Request(
                url, data=data, method=method.upper(),
                headers={
                    "Authorization": f"Bearer {get_token()}",
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout or DEFAULT_TIMEOUT) as r:
                if sse:
                    # text/event-stream：原样返回文本（SSE 不是 JSON，交给聚合器解析）
                    return r.read().decode("utf-8", "replace")
                payload = _parse(r.read())
            if use_cache:
                _cache_put(cache_key, payload)
            return payload if raw else _enforce_limit(payload)

        except urllib.error.HTTPError as e:
            payload = _parse(e.read())
            if e.code == 401 and attempt == 0:
                # token 失效（后端重启换 token）→ 刷新后重试
                reset_token_cache()
                continue
            msg = payload.get("error") if isinstance(payload, dict) else str(payload)
            raise ApiError(e.code, str(msg or e.reason), payload) from e

        except urllib.error.URLError as e:
            last_exc = e
            if attempt < retries:
                time.sleep(0.6 * (attempt + 1))
                continue
            raise ApiError(0, f"无法连接后端 {BASE_URL}：{e.reason}（后端没启动？）") from e

        except TimeoutError as e:
            last_exc = e
            if attempt < retries:
                continue
            raise ApiError(504, f"后端超时（>{int(timeout or DEFAULT_TIMEOUT)}s）：{path}") from e

    raise ApiError(0, f"请求失败：{last_exc}")


def get(path: str, params: dict | None = None, **kw) -> Any:
    return request("GET", path, params=params, **kw)


def post(path: str, body: Any = None, **kw) -> Any:
    return request("POST", path, body=body, **kw)


def delete(path: str, **kw) -> Any:
    return request("DELETE", path, **kw)


# ══════════════════════════════════════════════════════════
#  SSE 聚合（T160）
# ══════════════════════════════════════════════════════════
# 背景：/api/analysis/ai/auto、/api/analysis/ai/agent、/api/news/premarket/analyze
# 三个端点返回 text/event-stream。MCP 层原先把它们当 JSON 读 → json.loads 失败 →
# 落到 {"_raw": <前 2000 字原始 SSE>}，工具等于失效（模型拿到的是协议噪声）。
# 这里按 SSE 协议把事件流聚合成结构化结果。

_MARKERS = (
    "__STEP__:", "__STEP_END__:", "__THINKING__:",
    "__AGENT_PHASE__:", "__AGENT_QUERY__:", "__AGENT_THINKING__:",
    "__ERROR__:",
)


def _sse_payloads(text: str) -> list[str]:
    """从 SSE 文本里取出每个事件的 data 负载（多行 data 用 \\n 连接）。"""
    events, cur = [], []
    for line in (text or "").splitlines():
        if line.startswith("data:"):
            cur.append(line[5:].lstrip(" "))
        elif line == "":
            if cur:
                events.append("\n".join(cur))
                cur = []
    if cur:
        events.append("\n".join(cur))
    return events


def _sse_decode(s: str) -> str:
    """还原 DM-081 的 SSE 转义（编码顺序：先反斜杠后换行 → 逆序还原）。"""
    return s.replace("\\\\", "\x00").replace("\\n", "\n").replace("\x00", "\\")


def _sse_shape(text: str) -> str:
    """判定 SSE 载荷形态：'json'（news 类）或 'marker'（analysis 类）。"""
    for p in _sse_payloads(text):
        p = p.strip()
        if p and p != "[DONE]":
            return "json" if p.startswith("{") else "marker"
    return "marker"


def aggregate_analysis_sse(text: str) -> dict:
    """聚合 /api/analysis/ai/auto 与 /ai/agent 的 SSE 事件流为结构化结果。"""
    content, steps, thinking, queries, notices, error = [], [], [], [], [], None
    n = 0
    for raw in _sse_payloads(text):
        n += 1
        p = raw.strip("\n")
        if p == "[DONE]" or not p.strip():
            continue
        if p.startswith(("__STEP__:", "__STEP_END__:", "__AGENT_PHASE__:")):
            steps.append(_sse_decode(p.split(":", 1)[1]))
        elif p.startswith(("__THINKING__:", "__AGENT_THINKING__:")):
            thinking.append(_sse_decode(p.split(":", 1)[1]))
        elif p.startswith("__AGENT_QUERY__:"):
            queries.append(_sse_decode(p.split(":", 1)[1]))
        elif p.startswith("__ERROR__:"):
            error = _sse_decode(p.split(":", 1)[1])
        elif p.startswith("__NOTICE__:"):
            # T252：auto 链路截断可见性——历史上下文被精简/召回空/失败的提示，
            # 聚合为 notice 字段（不混入 content，调用方据此知晓「历史未完整随附」）。
            notices.append(_sse_decode(p.split(":", 1)[1]))
        else:
            content.append(_sse_decode(p))
    body = "".join(content).strip()
    return {
        "ok": error is None and bool(body),
        "content": body,
        "steps": steps,
        "thinking": thinking,
        "queries": queries,
        "notice": " ｜ ".join(notices) if notices else None,
        "error": error,
        "events": n,
        "_note": "由 SSE 事件流聚合（MCP 层）",
    }


def aggregate_news_sse(text: str) -> dict:
    """聚合 /api/news/premarket/analyze 的 SSE（JSON 事件：status/thinking/stream/done/error）。"""
    import json as _json
    done, err, stream_parts, status = None, None, [], None
    for raw in _sse_payloads(text):
        p = raw.strip()
        if p == "[DONE]" or not p:
            continue
        try:
            obj = _json.loads(p)
        except json.JSONDecodeError:
            continue
        t = obj.get("type")
        if t == "done":
            done = obj.get("data")
        elif t == "error":
            err = obj.get("content")
        elif t == "stream":
            stream_parts.append(obj.get("content", ""))
        elif t == "status":
            status = obj.get("content")
    if isinstance(done, dict):
        return {**done, "ok": True, "_note": "由 SSE done 事件聚合"}
    if err:
        return {"ok": False, "error": err, "status": status}
    return {"ok": False, "error": "SSE 流未产出 done/error 事件",
            "status": status, "partial": "".join(stream_parts)[:2000]}


def post_sse(path: str, body: Any = None, timeout: float | None = None,
             reducer=None) -> Any:
    """POST 一个 SSE 端点并聚合事件流为结构化结果（未指定 reducer 时按载荷形态自动选）。

    兼容分支：部分 SSE 端点在「无内容/命中缓存」时会直接返回纯 JSON（如
    /api/news/premarket/analyze 无新闻时）——此时按 JSON 返回，不强行套 SSE 聚合。
    """
    text = request("POST", path, body=body, timeout=timeout, sse=True)
    stripped = (text or "").lstrip()
    if stripped.startswith("{"):
        try:
            import json as _json
            return _enforce_limit(_json.loads(stripped))
        except json.JSONDecodeError:
            pass
    if reducer is None:
        reducer = aggregate_news_sse if _sse_shape(text) == "json" else aggregate_analysis_sse
    return _enforce_limit(reducer(text))


# ══════════════════════════════════════════════════════════
#  分发层统一裁剪
# ══════════════════════════════════════════════════════════
# 2026-10-09（MCP 深度审查）：原来只有 8/53 个工具手动包了 trim()，
# 其余 45 个全靠「后端恰好返回得小」才没撑爆上下文。真调
# chan_analysis 时返回 105,204 字符 → 直接触发 MCP 输出上限，
# 结果被落盘成文件、模型读不到，等于工具失效。
#
# 改成在出口统一裁剪：任何工具返回都过一遍 trim，
# 就不依赖每个工具作者记得包。
# 需要完整数据时用 raw=True 绕过（仅当调用方明确知道自己在做什么）。
# 单次返回硬上限，超出即裁剪并告知。
# 定值依据（均为实测）：
#   · 客户端对 >105,204 字符的响应直接拒绝（chan_analysis 撞过），6 万档也偏紧
#     （缠论裁到 64,348 仍被拒）→ 上限必须明显低于 6 万
#   · 30 根 K线（42 字段/根）序列化后约 39,439 字符 → 上限低于此值会把正常请求也裁掉
# 取 48000：K线场景（最常用）可完整返回，缠论类超大响应被裁到安全区。
# 另：字符数按 ensure_ascii=True 计——中文转义成 \uXXXX 后膨胀 3~5 倍。
MAX_CHARS = 48_000


def _enforce_limit(payload: Any, max_chars: int = MAX_CHARS) -> Any:
    """兜底：估算序列化体积，超限则裁剪并说明。

    与 trim() 的区别：trim() 按条目数裁（kline/signals 等已知长数组），
    这个按总体积裁（未知结构的安全网）。

    注意裁剪保持原结构：只替换超限的子节点，不整体套一层 data。
    否则调用方原本读payload["count"] 会变成 payload["data"]["count"]，
    属于裁剪引入的破坏性变更。
    """
    import json as _json
    try:
        # 按 ensure_ascii=True 估算——这才是真正发到客户端的字节量。
        # 用 ensure_ascii=False 算会低估中文响应 3~5 倍，导致该裁的没裁。
        size = len(_json.dumps(payload, ensure_ascii=True, default=str))
    except (TypeError, ValueError):
        return payload
    if size <= max_chars:
        return payload

    def _shrink(obj: Any, budget: int, records: dict, path: str = '') -> Any:
        """在保持结构的前提下缩小体积。

        ⚠ 不往数组里塞标记对象：早期版本在 list 末尾追加 {"_item_truncated": ...}，
        导致 kline[-1] 不再是真实K线（回归测试抓到：断言 "ma5" in kline[-1] 失败，
        更严重的是调用方取「最新一根」会拿到标记而非行情）。改为把裁剪信息
        收集到 records，最后由顶层 _truncated_fields 统一说明。
        """
        if isinstance(obj, dict):
            out = {}
            for k, v in obj.items():
                if k in ("_truncated", "_original_chars", "_note", "_truncated_fields"):
                    continue
                sub = f'{path}.{k}' if path else k
                out[k] = _shrink(v, budget, records, sub)
            return out
        if isinstance(obj, list):
            if not obj:
                return obj
            # 二分保留末尾部分（行情数据时序，末尾最新）。
            # 预算留 25% 余量，否则二分结果序列化后仍会超（多字段嵌套时累积）。
            lo, hi = 0, len(obj)
            while lo < hi:
                mid = (lo + hi) // 2
                cand = obj[-mid:] if mid else []
                if len(_json.dumps(cand, ensure_ascii=True, default=str)) <= budget:
                    lo = mid + 1
                else:
                    hi = mid
            keep = max(1, min(lo - 1, len(obj)))
            if keep < len(obj):
                records[path or 'list'] = f'共 {len(obj)} 项，保留末尾 {keep} 项'
            return obj[-keep:]
        if isinstance(obj, str) and len(obj) > budget:
            records[path or 'str'] = f'字符串原长 {len(obj)}，已截断至 {budget}'
            return obj[:budget] + f"...[截断，原长 {len(obj)}]"
        return obj

    # 二次收敛：单轮二分可能因多字段叠加仍超限，最多迭代 8 轮收紧预算。
    # 预算必须按 ensure_ascii=True 的转义后体积算——中文会被转义成 6 字符的
    # \uXXXX，只按原字符串长度判断会低估 3~5 倍（实测缠论 44KB → 转义后 64KB）。
    budget = max(200, int(max_chars * 0.35))
    trimmed, records = None, {}
    for _ in range(8):
        records = {}
        trimmed = _shrink(payload, budget, records)
        try:
            size2 = len(_json.dumps(trimmed, ensure_ascii=True, default=str))
        except (TypeError, ValueError):
            return {"_truncated": True, "_original_chars": size,
                    "_note": "响应过大且无法安全裁剪", "_preview": str(payload)[:2000]}
        if size2 <= max_chars:
            break
        budget = max(200, int(budget * 0.5))
    else:
        return {"_truncated": True, "_original_chars": size,
                "_note": f"响应 {size} 字符超出上限且无法按字段裁剪",
                "_preview": str(payload)[:2000]}
    if not isinstance(trimmed, dict):
        trimmed = {"data": trimmed}
    trimmed["_truncated"] = True
    trimmed["_original_chars"] = size
    trimmed["_note"] = f"响应 {size} 字符超出 {max_chars} 上限，已按字段裁剪"
    if records:
        trimmed["_truncated_fields"] = records
    return trimmed


# ── 输出裁剪 ──
def trim(obj: Any, max_items: int = 20, max_str: int = 4000) -> Any:
    """裁剪大响应，避免撑爆模型上下文。

    K线全量 6000 条 × 42 字段 ≈ 3.5MB，必须裁。裁剪规则：
    列表保留末尾 max_items 项（行情数据时序，末尾最新）；
    字符串超长截断；并注入 `_truncated` 标记说明裁了什么。
    """
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k == "kline" and isinstance(v, list) and len(v) > max_items:
                out[k] = v[-max_items:]
                out["_truncated"] = f"kline 共 {len(v)} 条，仅返回末尾 {max_items} 条"
            elif k == "signals" and isinstance(v, list) and len(v) > max_items:
                # 2026-10-09：原字段名 `_signals_truncated` 与后端的 `signals_truncated`
                # （语义=后端100条上限是否触发）撞名，且两者可能取值相反 → AI/前端易误读。
                # 改名 `_mcp_signals_trimmed` 明确标示"这是 MCP 层的二次裁剪"。
                # 正常路径下后端已按 signals_limit 裁好，这里不会触发（留作兜底）。
                out[k] = v[-max_items:]
                out["_mcp_signals_trimmed"] = f"MCP 按 max_items={max_items} 裁剪：{len(v)} → {max_items} 条"
            else:
                out[k] = trim(v, max_items, max_str)
        return out
    if isinstance(obj, list):
        if len(obj) > max_items:
            return {"_items": obj[-max_items:], "_total": len(obj),
                    "_note": f"共 {len(obj)} 项，仅返回末尾 {max_items} 项"}
        return [trim(x, max_items, max_str) for x in obj]
    if isinstance(obj, str) and len(obj) > max_str:
        return obj[:max_str] + f"...[截断，原长 {len(obj)} 字符]"
    return obj
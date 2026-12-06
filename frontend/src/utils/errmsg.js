/**
 * M28：把原生 Error 转成用户可读的中文提示。
 *
 * 背景：裸 `fetch` 因超时/取消被 `AbortController.abort()` 时抛的是 `AbortError`，
 * 其 `.message` 是**浏览器英文原文**（Chromium：`The user aborted a request.` /
 * `signal is aborted without reason`；Firefox：`The operation was aborted. `）。
 * 多处 catch 直接 `'xxx失败：' + e.message` 把这句技术黑话展示给了用户。
 *
 * 约定（与 DM-356 / M26 的三态口径一致，不把原因压平）：
 *   - `AbortError` → 「请求超时，请稍后重试」
 *     （本项目裸 fetch 的 abort **只由内部定时器触发**，无外部取消入口 → 语义即超时；
 *       `api()` 层的超时/取消分流见 `api/index.js`，不经过本函数）
 *   - 真·网络错误（后端未起 / 断网）→ 中文网络提示（`TypeError: Failed to fetch` 等同样是英文）
 *   - 其它错误 → 优先 `e.message`，回退到 `fallback`
 *
 * 用法：`showToast('回测失败：' + friendlyErr(e), 'error')`
 */
export function friendlyErr(e, fallback = '请求失败') {
  if (!e) return fallback
  if (e.name === 'AbortError') return '请求超时，请稍后重试'
  const msg = e.message || ''
  if (/Failed to fetch|NetworkError|Network request failed|Load failed|Network connection/i.test(msg)) {
    return '网络连接失败，请检查网络或后端是否运行'
  }
  return msg || fallback
}

/**
 * M68：HTTP 状态码「可重试性」唯一真相源。
 *
 * 背景：`api()` 原来只把响应体原样返回、**丢弃 HTTP 状态码**，于是
 *   「4xx 业务拒绝（改输入才有用）」与「5xx 服务故障（重试才有用）」
 *   在前端是同一条提示 —— 用户无从判断该重试还是该改输入。
 *
 * 口径（与后端状态码语义对齐，见 `backend/routes/*.py`）：
 *   - 5xx（500/502/503…）→ 服务端故障，**可重试**
 *   - 408 请求超时 / 429 限流 → **可重试**
 *   - 其余 4xx（400/404/409/422…）→ 业务拒绝，重试无用，须按提示调整
 *
 * 单一来源：`api/index.js` 也 `import` 本函数，避免「同值双写」漂移。
 */
export function isRetryableStatus(status) {
  return typeof status === 'number' && (status >= 500 || status === 408 || status === 429)
}

/**
 * M68：把「api() 失败对象」渲染成**带行动指引**的用户文案。
 *
 * 输入即 `api()` 失败时返回的对象：`{ error, status?, retryable?, httpError? }`
 * （旧的、`api()` 内部失败/裸 fetch 失败的对象只有 `error`，无 status ⇒ 原样返回）。
 *
 *   - `retryable === true`  → 追加「（服务暂时不可用，可稍后重试）」
 *   - 4xx 业务拒绝（有 status、不可重试）→ 不加后缀（body 文案本身已可执行）
 *
 * 用法：`showToast(apiErrHint(d, '添加失败'), 'error')`
 */
export function apiErrHint(d, fallback = '请求失败') {
  if (!d || typeof d !== 'object') return fallback
  const msg = d.error || d.message || fallback
  if (d.retryable === true) return msg + '（服务暂时不可用，可稍后重试）'
  return msg
}

/**
 * M82：把「HTTP 非 2xx 的响应体」补成与 `api()` **同口径**的可诊断对象。
 *
 * 背景：`api()`（M68/DM-440）已在 `!res.ok` 时附加 `status`/`retryable`/`httpError`，
 * 但全站三处**裸 fetch 包装器**（`SelectionView::apiFetch`、
 * `useKline::fetchJSON` / `useKline::postJSON`）仍是 `return await r.json()` —— **不看 `r.ok`**
 * ⇒ 这些路径上「4xx 业务拒绝（改输入才有用）」与「5xx 服务故障（重试才有用）」**逐字同形**，
 * 且 5xx 时缺「（服务暂时不可用，可稍后重试）」指引。
 *
 * 口径与 `api()` 完全一致（可重试性**唯一真相源** = `isRetryableStatus`，禁内联双写）：
 *   - 非 2xx → 附加 `status` / `retryable` / `httpError`（**纯新增字段**，
 *     `error` 取值不变 ⇒ 既有消费者零改动）
 *   - 非 JSON 体（Flask 默认 404/500 HTML 等，`data` 传 `null`）→ 中文兜底
 *     「服务返回错误（HTTP N）」，不再漏英文 `Unexpected token '<'`
 *
 * 用法（包装器内，在读体成功或读体失败之后）：
 *   `if (!r.ok) return attachHttpStatus(data, r.status)`   // data = 已解析的响应体
 *   `if (!r.ok) return attachHttpStatus(null, r.status)`   // 体解析失败（非 JSON）
 */
export function attachHttpStatus(data, status) {
  const body = (data && typeof data === 'object' && !Array.isArray(data)) ? { ...data } : {}
  const bodyMsg = body.error || body.message
  body.error = bodyMsg || `服务返回错误（HTTP ${status}）`
  body.status = status
  body.retryable = isRetryableStatus(status)
  body.httpError = true
  return body
}

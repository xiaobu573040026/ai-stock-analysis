// M68：`isRetryableStatus` 为 HTTP 状态码可重试性的**唯一真相源**（定义在 utils/errmsg.js，
// 与本文件共享，避免"同值双写"漂移；`apiErrHint` 也复用同一口径）。errmsg 无副作用、不反向 import。
import { isRetryableStatus } from '../utils/errmsg'

const toastListeners = []

export function showToast(msg, type = 'info') {
  toastListeners.forEach(fn => fn(msg, type))
}

export function onToast(fn) {
  toastListeners.push(fn)
  return () => {
    const i = toastListeners.indexOf(fn)
    if (i > -1) toastListeners.splice(i, 1)
  }
}

function getBaseUrl() {
  if (import.meta.env.DEV) return ''
  return window.location.origin
}

// ── Auth token management ──
let _authToken = ''
let _authReady = false

/**
 * Fetch the auth token from /api/health on first load.
 * Returns immediately on subsequent calls (cached).
 */
export async function ensureAuth() {
  if (_authReady) return _authToken
  try {
    const baseUrl = getBaseUrl()
    const res = await fetch(new URL('/api/health', baseUrl || window.location.href).toString())
    const data = await res.json()
    if (data.auth_token) {
      _authToken = data.auth_token
      _authReady = true
    }
  } catch (e) {
    // Non-fatal: requests will still be attempted without token
    if (import.meta.env.DEV) console.warn('[API] Auth token fetch failed:', e.message)
  }
  return _authToken
}

// Kick off token fetch eagerly (don't await — it'll be ready by the time real API calls happen)
const _authPromise = ensureAuth()

// ── Global fetch interceptor: auto-inject auth token for all /api/ calls ──
// This covers the 30+ direct fetch() calls in views/composables that don't use the api() wrapper.
const _origFetch = window.fetch.bind(window)
window.fetch = async (input, init = {}) => {
  const url = typeof input === 'string' ? input : input?.url || ''
  if (url.includes('/api/') && !url.includes('/api/health')) {
    // Wait for token if not yet loaded (first call only)
    if (!_authReady) await _authPromise
    if (_authToken) {
      const headers = new Headers(init.headers || {})
      if (!headers.has('Authorization')) {
        headers.set('Authorization', `Bearer ${_authToken}`)
      }
      init = { ...init, headers }
    }
  }
  return _origFetch(input, init)
}

// ── DM-161：GET 请求去重（in-flight dedup）──────────────────────────
// 问题：页面加载时多个组件会同时请求同一个接口（如指数/自选价格被顶栏、
//       侧栏、首页三处同时拉），后端要处理 3 倍的相同请求。
//       后端压测已证明并发是它的弱项（见 DM-161 日志优化）。
// 做法：同一个 URL 的"进行中"请求只发一次，其余复用同一个 promise。
//
// ⚠️ 只对【无取消信号的 GET】生效：
//      POST/PUT/DELETE 有副作用，去重会导致"第二次调用被吞掉"；
//      带 AbortSignal 的请求需要独立取消能力，共享 promise 会破坏它。
const _inflight = new Map()

export default async function api(url, options = {}) {
  const _m = (options.method || 'GET').toUpperCase()
  if (_m === 'GET' && !options.signal && !options._noDedup) {
    if (_inflight.has(url)) {
      if (import.meta.env.DEV) console.log('[API] ⇄ 复用进行中的请求', url)
      return _inflight.get(url)
    }
    const p = _apiImpl(url, options).finally(() => _inflight.delete(url))
    _inflight.set(url, p)
    return p
  }
  return _apiImpl(url, options)
}

async function _apiImpl(url, options = {}) {
  // 2026-10-09（P1-9 加固）：默认超时 20000 → 35000。
  // 原 20s 的依据是「多数接口 <1s」，但漏算了冷启动与多源降级：
  //   · K线冷加载实测 3.3~5.7s（三源并发 + 降级等待）
  //   · 缠论冷缓存 15s
  //   · 选股 run 的前置缓存任务可能数十秒
  // 慢接口目前都显式传了自己的 timeout（AI 链路 120s、缠论 60s），所以 20s 尚未造成
  // 线上故障；但任何「新加的稍慢接口忘记传 timeout」都会踩线。提到 35s 留出余量，
  // 同时仍能在真挂死时及时断开（不至于让用户无限等）。
  const { _retries = 2, signal: externalSignal, timeout = 35000, ...fetchOpts } = options

  // DM-101：重试改循环（原递归实现每次重试对 externalSignal 重复 addEventListener，
  // 仅触发时释放一次，未触发则监听滞留累积）；每次尝试的监听在 finally 移除，零残留
  // M26：区分「内部定时器超时」与「外部 signal 真取消」——两者都抛 AbortError，
  // 但语义完全不同。原实现统一返回 {error:'请求已取消'}，用户会把超时误读成"自己取消了"。
  const timeoutSec = Math.round(timeout / 1000)
  let lastError = null
  for (let attempt = 0; attempt <= _retries; attempt++) {
    const controller = new AbortController()
    let timedOut = false  // 每次尝试独立复位
    const timeoutId = setTimeout(() => { timedOut = true; controller.abort() }, timeout)
    let extAbortHandler = null
    if (externalSignal) {
      if (externalSignal.aborted) {
        clearTimeout(timeoutId)
        return { error: '请求已取消', cancelled: true }
      }
      extAbortHandler = () => controller.abort()
      externalSignal.addEventListener('abort', extAbortHandler, { once: true })
    }
    try {
      const baseUrl = getBaseUrl()
      const fullUrl = new URL(url, baseUrl || window.location.href)
      const method = (fetchOpts.method || 'GET').toUpperCase()
      if (import.meta.env.DEV) console.log('[API] →', method, fullUrl.toString())

      // Merge headers with auth token
      const headers = { 'Content-Type': 'application/json', ...fetchOpts.headers }
      if (_authToken) {
        headers['Authorization'] = `Bearer ${_authToken}`
      }

      const res = await fetch(fullUrl.toString(), {
        ...fetchOpts,
        headers,
        signal: controller.signal
      })
      // M68：HTTP 状态码语义不再被丢弃。
      // 原实现 `return await res.json()` —— 4xx/5xx 的 `{error}` 体与 200 体**无差别返回**，
      // 于是「400 输入错（改输入才有用）」与「500 服务故障（重试才有用）」在前端同形。
      // 现：非 2xx 时在响应体上附加 `status` / `retryable` / `httpError`（**纯新增字段**，
      // `error` 取值不变 ⇒ 全部既有消费者零改动）；非 JSON 体给中文兜底（不再漏英文 `Unexpected token`）。
      let data = null
      try {
        data = await res.json()
      } catch (parseErr) {
        if (!res.ok) {
          return {
            error: `服务返回错误（HTTP ${res.status}）`,
            status: res.status,
            retryable: isRetryableStatus(res.status),
            httpError: true,
          }
        }
        throw parseErr  // 2xx 却解析失败 → 沿用原语义（进 catch 分支）
      }
      if (!res.ok) {
        const body = (data && typeof data === 'object' && !Array.isArray(data)) ? { ...data } : {}
        const bodyMsg = body.error || body.message
        body.error = bodyMsg || `服务返回错误（HTTP ${res.status}）`
        body.status = res.status
        body.retryable = isRetryableStatus(res.status)
        body.httpError = true
        if (import.meta.env.DEV) console.warn('[API] ✗ HTTP', res.status, fullUrl.toString())
        return body
      }
      if (import.meta.env.DEV) console.log('[API] ✓', fullUrl.toString())
      return data
    } catch (e) {
      if (import.meta.env.DEV) console.error('[API] ✗', url, e.name === 'AbortError' ? (timedOut ? `超时(${timeoutSec}s)` : '请求取消') : e.message)
      if (e.name === 'AbortError') {
        // M26：三态区分——① 内部定时器超时（timedOut）→ 超时文案；② 外部 signal 取消 → 取消文案；
        // ③ 兜底（非以上两种，理论不可达）→ 中断文案，绝不冒充"用户取消"。
        if (timedOut) return { error: `请求超时（${timeoutSec}s）`, timeout: true }
        if (externalSignal?.aborted) return { error: '请求已取消', cancelled: true }
        return { error: '请求已中断', cancelled: true }
      }
      lastError = e
      const retryable = e.message?.includes('Failed to fetch') || e.message?.includes('NetworkError') || e.message?.includes('Network request failed')
      if (attempt < _retries && retryable) {
        await new Promise(r => setTimeout(r, 1000))
        continue
      }
      return { error: e.message }
    } finally {
      clearTimeout(timeoutId)
      if (extAbortHandler) externalSignal.removeEventListener('abort', extAbortHandler)
    }
  }
  return { error: lastError?.message || '请求失败' }
}

// T174：原 `formatNum` / `formatMoney` 是本文件的**第二份实现**，与 `utils/format.js` 的
//   同名/同义函数行为不同（`formatNum` 无千分位且空值 → '0.00'）⇒ 消费点行为分叉。
//   已收敛到 `../utils/format` 单一真相源，此处只做**转发**（保留旧 import 路径可用，杜绝再写一份）。
export { formatNum, formatMoney } from '../utils/format'

export function profitClass(v) {
  return v > 0 ? 'profit-pos' : v < 0 ? 'profit-neg' : ''
}


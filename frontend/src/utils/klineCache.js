/**
 * K线数据本地缓存（IndexedDB，TTL 分级）
 *
 * 设计目标：避免每次切页返回/重复打开都重新请求后端，命中缓存直接渲染。
 * TTL 矩阵（产品经理统筹，按周期实时性要求分级）：
 *   intraday 分时:  60s   （盘中实时性要求最高）
 *   day      日线:  6h    （历史数据当日有效，收盘后数据定稿）
 *   week     周线:  6h
 *   month    月线:  6h
 *   chan     缠论:  6h    （随日线同周期）
 *   signals  信号:  30s   （依赖最新数据，变化快）
 */
const DB_NAME = 'stock-kline-cache'
const DB_VERSION = 1
const STORE = 'kline'
// ── 数据语义版本号：后端数据结构/数据范围升级时 bump（如：全历史 3198→6057 条）
// 缓存 key 带版本后缀（600519_day → 600519_day_v3），版本升级后旧缓存自动失效，
// 由容量清理机制（保留 20 条最新）淘汰孤儿缓存——防"一直加载老数据"。
const CACHE_VERSION = 3

// TTL 策略（2026-08-19 架构调整：个体用户浏览器端缓存，历史数据当天 6 小时有效；
// 当日变动数据（分时/信号）保持短 TTL 秒级刷新；超过 TTL 访问自动清除重查）
const TTL_MAP = {
  intraday: 60 * 1000,          // 分时：当日盘中变动，60s 防抖
  day: 6 * 60 * 60 * 1000,      // 日线：历史数据 6 小时有效（当天内）
  week: 6 * 60 * 60 * 1000,     // 周线：同上
  month: 6 * 60 * 60 * 1000,    // 月线：同上
  chan: 6 * 60 * 60 * 1000,     // 缠论标记：随日线 6 小时
  signals: 30 * 1000,           // 信号：30s 防抖（后端可能重算）
}

const TTL_FALLBACK = 10 * 60 * 1000

// ── T287：key 类别是唯一真相源 ────────────────────────────────────────────────
// 病灶：旧代码拿 key 的**最后一段**去查 TTL_MAP，而查表发生在加版本后缀之后
//   （`600036_day_v3` 的最后一段是 `v3`）⇒ 查表恒 `undefined` ⇒ 日线/周线/月线/缠论本该 6h
//   全部被静默降级成 10 分钟兜底（用户切走 11 分钟回来就白等一次网络）。
// 修法：先剥版本后缀，再从尾部往前找已知类别（key 约定形如 `<code>_<kind>`）。
const KEY_KINDS = ['intraday', 'day', 'week', 'month', 'chan', 'signals']

/** 解析 key 的类别（`600036_day` / `600036_day_v3` 都 ⇒ 'day'；未知 ⇒ ''） */
export function cacheKeyKind(key) {
  const base = String(key == null ? '' : key).replace(/_v\d+$/, '')
  const parts = base.split('_')
  for (let i = parts.length - 1; i >= 0; i--) {
    if (KEY_KINDS.indexOf(parts[i]) >= 0) return parts[i]
  }
  return ''
}

/** 该 key 的 TTL（毫秒）—— 未登记类别走 10 分钟兜底 */
export function cacheTtlMs(key) {
  return TTL_MAP[cacheKeyKind(key)] || TTL_FALLBACK
}

// ── T287：结构合法性**按类别分派** ────────────────────────────────────────────
// 病灶：旧判据只认 `data.kline`（日线形状），而分时写入的是 `{points, date, pre_close, ...}`
//   ⇒ 每次读都判「结构非法」→ `delete` → 返回 null ⇒ **分时缓存 100% 未命中**
//   （T284 的「缓存命中残值分支」因此是死代码）。
// 判据：写进缓存的是什么形状，读取器就必须认什么形状（set → get 往返必须命中）。
const BAR_KEYS = ['time', 'open', 'high', 'low', 'close']

function _isKlineShape(d) {
  return !!d && Array.isArray(d.kline) && d.kline.length > 0 &&
    typeof d.kline[0] === 'object' && d.kline[0] != null &&
    BAR_KEYS.every(k => k in d.kline[0])
}

function _isIntradayShape(d) {
  return !!d && Array.isArray(d.points) && d.points.length > 0 &&
    typeof d.points[0] === 'object' && d.points[0] != null &&
    'time' in d.points[0] && 'price' in d.points[0]
}

/** 该 key 对应的载荷结构是否合法（非法 ⇒ 清除并视为未命中） */
export function isCacheDataValid(key, data) {
  const kind = cacheKeyKind(key)
  if (kind === 'intraday') return _isIntradayShape(data)
  if (kind) return _isKlineShape(data)     // day/week/month/chan/signals 均存 kline
  // 未登记类别（未来新增 key）：任一合法形状即放行，避免「新 key 一律失效」
  return _isKlineShape(data) || _isIntradayShape(data)
}

// ── T292：股本补值的轻量键（不进主缓存）────────────────────────────────────────
// 病灶：`/api/stock/info` 常态**无 `总股本` 键**（本机 Sina/datacenter 档实测缺），
//   日线缓存命中路径仍调 `fillShareFromProfile` ⇒ 每次「切走再切回同一只票」都白打一次
//   `/api/stock/profile`（多源聚合，实测冷 5.5s），只为补一个几乎不变的股本数。
// 修法：补到的 `total_share` 单独存一条 localStorage 轻量键（按代码隔离、随
//   `klineCacheClearForCode` 一起清），命中路径先读它 ⇒ 零请求；没有该键时才补一次。
const SHARE_KEY = 'kline_share_'

/** 读取某只票已补到的总股本（股）。无 / 非法 ⇒ null（0 与 NaN 不冒充「已知」） */
export function klineShareGet(code) {
  try {
    const raw = localStorage.getItem(SHARE_KEY + String(code == null ? '' : code))
    if (raw === null || raw === '') return null
    const n = Number(raw)
    return isFinite(n) && n > 0 ? n : null
  } catch (e) { return null }
}

/** 记住某只票的总股本（股）。非法值不写；返回是否真的写入 */
export function klineShareSet(code, totalShare) {
  try {
    const n = Number(totalShare)
    if (!isFinite(n) || n <= 0) return false
    localStorage.setItem(SHARE_KEY + String(code == null ? '' : code), String(n))
    return true
  } catch (e) { return false }
}

// ── T294：补值回写主缓存（异步补到的字段不再「永久缺失」）──────────────────────
// 病灶：`loadKline` 的网络分支先 `fillShareFromProfile(...)`（fire-and-forget；profile 多源聚
//   合实测冷 5.5s），紧接着 `klineCacheSet(cacheKey, { ..., stockInfo: stockInfo.value, ... })`
//   —— 而 `klineCacheSet` 里 `JSON.parse(JSON.stringify(data))` 是**写入时刻**的深拷贝 ⇒
//   异步补到的字段（`总股本`）永远进不了那份快照，只能靠 `kline_share_<code>` 旁路键兜。
// 修法：补值完成后按 `key` 轻量 patch 一次，**保留原 `ts`**（不刷新 TTL，否则缓存永不过期）；
//   仍不把补值 `await` 进主写点（首屏延迟，T187 裁决不变）。
// 语义：只往**已存在**的 `stockInfo` 对象里合并（不凭空造行 / 不造字段），失败返回 false
//   由调用方有界重试（patch 与 `klineCacheSet` 是两条异步链，极端情况下先后可能倒置）。
export async function klineCachePatchStockInfo(key, fields) {
  try {
    if (!fields || typeof fields !== 'object') return false
    const vk = vkey(key)
    const db = await openDB()
    const row = await new Promise((resolve) => {
      const req = db.transaction(STORE, 'readonly').objectStore(STORE).get(vk)
      req.onsuccess = () => resolve(req.result || null)
      req.onerror = () => resolve(null)
    })
    if (!row || !row.data || !row.data.stockInfo || typeof row.data.stockInfo !== 'object') return false
    let changed = false
    Object.keys(fields).forEach(k => {
      const v = fields[k]
      if (v === undefined || v === null || v === '') return
      row.data.stockInfo[k] = v
      changed = true
    })
    if (!changed) return false
    const tx = db.transaction(STORE, 'readwrite')
    // ts 沿用原值：补值只是补字段，不得把 6h/60s 的 TTL 时钟重置
    tx.objectStore(STORE).put({ key: vk, data: row.data, ts: row.ts })
    return true
  } catch (e) {
    console.error('[klineCache] 补值回写失败:', e && e.message || e)
    return false
  }
}

let dbPromise = null

function openDB() {
  if (dbPromise) return dbPromise
  dbPromise = new Promise((resolve, reject) => {
    if (typeof indexedDB === 'undefined') { reject(new Error('IndexedDB 不可用')); return }
    const req = indexedDB.open(DB_NAME, DB_VERSION)
    req.onupgradeneeded = () => {
      const db = req.result
      if (!db.objectStoreNames.contains(STORE)) {
        db.createObjectStore(STORE, { keyPath: 'key' })
      }
    }
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
  return dbPromise
}

function vkey(key) { return key + '_v' + CACHE_VERSION }

/** 写入缓存（key 如 "600519_day"，内部自动带版本后缀） */
export async function klineCacheSet(key, data) {
  try {
    key = vkey(key)
    const db = await openDB()
    // IndexedDB 结构化克隆无法处理 Vue reactive Proxy → 先 JSON 深拷贝为普通对象
    let plain = data
    try { plain = JSON.parse(JSON.stringify(data)) } catch (e) {}
    const tx = db.transaction(STORE, 'readwrite')
    tx.objectStore(STORE).put({ key, data: plain, ts: Date.now() })
    // 控制容量：删除过期条目（保留 20 个最新条目防膨胀）
    const allReq = tx.objectStore(STORE).getAll()
    tx.oncomplete = () => {
      const all = allReq.result || []
      if (all.length > 20) {
        const sorted = all.sort((a, b) => (b.ts || 0) - (a.ts || 0))
        const stale = sorted.slice(20)
        const db2 = db
        const tx2 = db2.transaction(STORE, 'readwrite')
        const store2 = tx2.objectStore(STORE)
        stale.forEach(x => store2.delete(x.key))
      }
    }
  } catch (e) { console.error('[klineCache] 写入失败:', e && e.message || e) }
}

/** 读取缓存。命中且未过期 → { data, fresh: true, ageMs }；过期/无 → null */
export async function klineCacheGet(key) {
  try {
    key = vkey(key)
    const db = await openDB()
    return await new Promise((resolve) => {
      const req = db.transaction(STORE, 'readonly').objectStore(STORE).get(key)
      req.onsuccess = () => {
        const row = req.result
        if (!row) return resolve(null)
        // ── 数据完整性校验（Chrome 兼容兜底）：旧版本可能写入坏结构缓存 →
        // 命中后渲染失败 = 图表空白。结构非法直接清除并视为未命中，走网络重新拉取。
        const data = row.data
        const valid = isCacheDataValid(key, data)
        if (!valid) {
          console.warn('[klineCache] 缓存数据非法，已清除:', key)
          try { db.transaction(STORE, 'readwrite').objectStore(STORE).delete(key) } catch (e) {}
          return resolve(null)
        }
        const ttl = cacheTtlMs(key)
        const age = Date.now() - (row.ts || 0)
        if (age <= ttl) {
          resolve({ data, fresh: true, ageMs: age })
        } else {
          // 过期：清除本地缓存记录，下次访问重新查询（用户策略：超过有效期清理重查）
          try { db.transaction(STORE, 'readwrite').objectStore(STORE).delete(key) } catch (e) {}
          resolve(null)
        }
      }
      req.onerror = () => resolve(null)
    })
  } catch (e) { console.error('[klineCache] 读取失败:', e && e.message || e); return null }
}

/** 手动清除某 key（如用户强制刷新） */
/** 清除指定股票的所有缓存（DM-SMART：全局清理本股票浏览器数据）
 * 遍历 IndexedDB 删除该 code 前缀的所有 key（各周期+版本后缀） */
export async function klineCacheClearForCode(code) {
  try {
    // T292：股本轻量键与主缓存同属「本股票的浏览器数据」⇒ 一起清（否则清缓存后仍走旧股本）
    try { localStorage.removeItem(SHARE_KEY + String(code == null ? '' : code)) } catch (e) {}
    const db = await openDB()
    const tx = db.transaction(STORE, 'readwrite')
    const store = tx.objectStore(STORE)
    const req = store.getAll()
    req.onsuccess = () => {
      const all = req.result || []
      all.forEach(row => {
        if (row.key && String(row.key).indexOf(code) === 0) store.delete(row.key)
      })
    }
  } catch (e) { console.error('[klineCache] 清除失败:', e && e.message || e) }
}

/** 全部清除 */
/** 获取 TTL 配置（供调试/展示） */

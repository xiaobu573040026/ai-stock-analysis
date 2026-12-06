// ═══════════════ 缠论信号通知层（CHAN_MONITOR_RD） ═══════════════
// 1. 浏览器系统通知（Notification API，需授权，拒绝则静默降级站内）
// 2. 信号记录持久化（localStorage chan_signal_log，保留 30 天）
// 3. 已通知去重（sessionStorage 指纹集合，防重复弹窗）
// 4. 导出 loadSignalLog 供监测页展示历史

const LOG_KEY = 'chan_signal_log'
const LOG_TTL = 30 * 24 * 3600 * 1000   // 30 天
const NOTIFIED_KEY = 'chan_notified'

/** 请求系统通知权限（用户点开监测页时调用一次） */
export function requestNotifyPermission() {
  try {
    if ('Notification' in window && Notification.permission === 'default') {
      Notification.requestPermission().catch(() => {})
    }
  } catch (e) { /* 静默 */ }
}

/** 系统通知是否可用（已授权） */
export function notifyEnabled() {
  try { return 'Notification' in window && Notification.permission === 'granted' } catch (e) { return false }
}

/** 发系统通知（失败静默） */
function systemNotify(title, body, url) {
  try {
    if (notifyEnabled()) {
      const n = new Notification(title, { body, icon: '/favicon.ico', tag: 'chan-signal' })
      if (url) n.onclick = () => { window.focus(); window.location.href = url }
      setTimeout(() => n.close(), 15000)
    }
  } catch (e) { /* 静默 */ }
}

/** 信号指纹（code_type_time） */
function sigFp(sig) {
  return `${sig.code}_${sig.type}_${sig.time}`
}

/** 是否已通知过（去重） */
export function isNotified(fp) {
  try {
    const set = JSON.parse(sessionStorage.getItem(NOTIFIED_KEY) || '[]')
    return set.includes(fp)
  } catch (e) { return false }
}

/** 标记已通知 */
export function markNotified(fp) {
  try {
    const set = JSON.parse(sessionStorage.getItem(NOTIFIED_KEY) || '[]')
    set.push(fp)
    sessionStorage.setItem(NOTIFIED_KEY, JSON.stringify(set.slice(-500)))  // 最多 500 条
  } catch (e) { /* 静默 */ }
}

/** 记录信号到本地日志（置顶，去重，保留 30 天） */
export function recordSignal(sig) {
  try {
    let log = loadSignalLog()
    const fp = sigFp(sig)
    if (log.some(x => x._fp === fp)) return log
    const now = Date.now()
    log.unshift({ ...sig, _fp: fp, _ts: now })
    // 清理过期
    log = log.filter(x => now - (x._ts || 0) < LOG_TTL)
    localStorage.setItem(LOG_KEY, JSON.stringify(log.slice(0, 500)))
    return log
  } catch (e) { return [] }
}

/** 读取本地信号记录（新→旧，彻底排序：按记录时间 _ts 降序，缺失 _ts 时按信号时间 time 字符串降序兜底） */
export function loadSignalLog() {
  try {
    const arr = JSON.parse(localStorage.getItem(LOG_KEY) || '[]')
    const list = Array.isArray(arr) ? arr.slice() : []
    // 排序键：_ts（记录时间戳，毫秒）优先；_ts 缺失/相等时用 time（信号日期 YYYY-MM-DD 字符串可比较）降序
    return list.sort((a, b) => {
      const ta = Number(a._ts) || 0
      const tb = Number(b._ts) || 0
      if (ta && tb && ta !== tb) return tb - ta          // 最新记录在前
      if (ta && !tb) return -1
      if (tb && !ta) return 1
      return String(b.time || '').localeCompare(String(a.time || ''))  // 同批/无 _ts：按信号时间倒序
    })
  } catch (e) { return [] }
}

/**
 * 处理一批新信号：返回 { shouldNotify: [sig...], log }
 * 通知按 sessionStorage 指纹去重（防重复弹窗）；**记录**则每次扫描都落库（recordSignal 内部按 _fp 去重），
 * 保证右侧信号记录始终展示历史检测结果（DM-111：原实现只记录 fresh，已通知过的信号不再入记录）。
 */
export function processSignals(signals) {
  const fresh = []
  let log = loadSignalLog()
  for (const sig of (signals || [])) {
    const fp = sigFp(sig)
    if (!isNotified(fp)) {
      markNotified(fp)
      fresh.push({ ...sig, _fp: fp })  // DM-120：fresh 附指纹——原无 _fp，MonitorView Notification tag='chan-'+undefined 恒 'chan-undefined'，浏览器按 tag 去重失效
    }
    log = recordSignal(sig)
  }
  return { fresh, log }
}

/** 信号类型 → 文案/颜色（红涨绿跌：买=红 卖=绿） */
export function sigStyle(type) {
  const isBuy = String(type || '').includes('买')
  const isSell = String(type || '').includes('卖')
  if (isBuy) return { color: '#dc2626', label: type, cls: 'sig-buy' }
  if (isSell) return { color: '#16a34a', label: type, cls: 'sig-sell' }
  return { color: '#6b7280', label: type || '信号', cls: 'sig-neutral' }
}

/**
 * 时间/日期格式化统一工具（问题5：统一并完善时间与日期显示格式）
 *
 * 输入兼容三种常见格式：
 *   1. '20260817161440'      腾讯实时行情原始串（YYYYMMDDHHMMSS）
 *   2. '20:14:40' / '20:14'  新浪/腾讯时分秒（无日期，补当天日期）
 *   3. '2026-08-17T00:00:00.000000'  pandas ISO 串（截取日期）
 *   4. '20260817'            腾讯分时 date（YYYYMMDD）
 */

function pad(n) { return n < 10 ? '0' + n : String(n) }

/** '20260817161440' → '2026-08-17 16:14:40'；纯 8 位数字 → 日期；其他原样返回 */
export function fmtRawTime(raw) {
  if (!raw) return ''
  const s = String(raw).trim()
  if (/^\d{14}$/.test(s)) {
    return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)} ${s.slice(8, 10)}:${s.slice(10, 12)}:${s.slice(12, 14)}`
  }
  if (/^\d{8}$/.test(s)) {
    return `${s.slice(0, 4)}-${s.slice(4, 6)}-${s.slice(6, 8)}`
  }
  return s
}

/** 'HH:MM:SS' 或 'HH:MM' → '今天 HH:MM'（无日期的时间补当天日期，供"数据更新时间"标注） */
export function fmtTimeOnly(raw) {
  if (!raw) return ''
  const s = String(raw).trim()
  if (/^\d{1,2}:\d{2}(:\d{2})?$/.test(s)) {
    const now = new Date()
    return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())} ${s}`
  }
  return fmtRawTime(s)
}

/** ISO 串 '2026-08-17T00:00:00.000000' → '2026-08-17'；已有 'YYYY-MM-DD' 原样返回 */
export function fmtDateOnly(d) {
  if (!d) return ''
  const m = String(d).match(/^(\d{4})-(\d{2})-(\d{2})/)
  return m ? `${m[1]}-${m[2]}-${m[3]}` : fmtRawTime(String(d))
}

/** 今天 'YYYY-MM-DD'（本地时区） */
export function todayStr() {
  const d = new Date()
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}

/** 当前完整时间 'YYYY-MM-DD HH:mm:ss' */
export function nowStr() {
  const d = new Date()
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
}

/** 'YYYY-MM-DD HH:mm:ss' → 'YYYY-MM-DD HH:mm'（去秒，用于卡片标注） */
export function fmtShort(dt) {
  const s = fmtRawTime(dt)
  return s.length >= 16 ? s.slice(0, 16) : s
}

/** 日期是否今天（比较 'YYYY-MM-DD' 或 'YYYYMMDD'） */
export function isToday(d) {
  if (!d) return false
  return fmtDateOnly(d) === todayStr()
}

/** 数字格式化：千分位分隔 + 指定小数位（NaN/空返回 '--'） */
export function formatNum(v, decimals = 2) {
  if (v === undefined || v === null || isNaN(v)) return '--'
  return Number(v).toLocaleString('zh-CN', { minimumFractionDigits: decimals, maximumFractionDigits: decimals })
}

/** 价格格式化（固定2位小数） */
export function formatPrice(p) {
  return p != null && !isNaN(p) ? Number(p).toFixed(2) : '--'
}

/**
 * 行情报价（个股现价 / 指数点位）的**单一真相源**——T174 收敛：
 *   固定 2 位小数、**不加千分位**（A 股行情惯例：`1500.00` 而非 `1,500.00`）；
 *   非法值或 ≤0（无报价 / 停牌占位）→ '--'。
 *   与 `formatPrice` 的唯一区别是「0 / 负值」语义：那里 0 → '0.00'，这里 → '--'（"没有报价"）。
 * ⚠️ 榜单/指数条/其它展示「价格/点位」处一律走此处，勿再各写一份（护栏 `t174_number_ssot_guard.py`）。
 */
export function fmtQuotePrice(p) {
  const n = Number(p)
  return (p != null && p !== '' && Number.isFinite(n) && n > 0) ? n.toFixed(2) : '--'
}

/**
 * 金额格式化（人民币符号 + 千分位 + 固定 2 位小数）——T174 从 `api/index.js` 上收为**单一真相源**
 *   （原 `api/index.js::formatMoney` 与 `FavoritesView.vue::fmtM` 逐字重复实现同一行为）。
 *   缺值 → '¥0.00'（保留原语义：金额语义下「无值即 0 元」，不渲染 '--'）。
 */
export function formatMoney(n) {
  return '¥' + Number(n || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

/** 涨跌幅格式化（带正号+百分号，默认2位小数）
 *  T174：判据由 `isNaN` 收紧为 `Number.isFinite` —— 缺值/空串/`Infinity` 一律 '--'，
 *  不再把 `Number('')=0` 的 '+0.00%' 或 `Infinity.toFixed()` 的 '+Infinity%' 渲给用户。 */
export function fmtPct(v, decimals = 2) {
  if (v === undefined || v === null || v === '') return '--'
  const num = Number(v)
  if (!Number.isFinite(num)) return '--'
  return (num >= 0 ? '+' : '') + num.toFixed(decimals) + '%'
}

/**
 * 大数短格式（元/股/市值/成交额/成交量 的**单一真相源**）——T158 收敛：
 *   阈值：≥1e12 → '1.20万亿'；≥1e8 → '1.23亿'；≥1e4 → '5300万'；其余 → 整数。
 *   小数位：万亿/亿 = 2 位（中文金融惯例）；**万 = 0 位**（'5300万' 而非 '5300.00万'）。
 *   阈值按**绝对值**判定（负值如资金净流出 -1.2e8 → '-1.20亿'，符号保留）。
 *   空/0/NaN → '--'（市值/股本/成交额/成交量等大数字段「0=无数据」——退市股后端归 0 亦显 '--'，
 *   与详情 valText / KlineQuotePanel formatAmount 口径一致；护栏 `t238_zero_value_format_guard.py`）。
 * ⚠️ 全站（盘口/榜单/自选/K线/详情/选股）大数一律走此处，勿再各写一份（护栏 `t158_number_format_guard.py`）。
 */
export function fmtVol(v) {
  if (v == null || v === '' || isNaN(v) || Number(v) === 0) return '--'
  const n = Number(v)
  const abs = Math.abs(n)
  if (abs >= 1e12) return (n / 1e12).toFixed(2) + '万亿'
  if (abs >= 1e8) return (n / 1e8).toFixed(2) + '亿'
  if (abs >= 1e4) return (n / 1e4).toFixed(0) + '万'
  return n.toFixed(0)
}

/** 带正负号的大数短格式（资金净流入/流出等有符号金额）：正数补 '+'，负数保留 '-'。 */
export function fmtVolSigned(v) {
  if (v == null || isNaN(v)) return '--'
  return (Number(v) > 0 ? '+' : '') + fmtVol(v)
}

/**
 * 无符号百分比（换手率/振幅等恒非负比率）——与 `fmtPct`（涨跌幅，带正号）区分：
 *   `fmtPercent(1.2345)` → '1.23%'；空/NaN → '--'；**不拼 '%' 到缺值上**（DM-117）。
 */
export function fmtPercent(v, decimals = 2) {
  if (v == null || v === '' || isNaN(v)) return '--'
  return Number(v).toFixed(decimals) + '%'
}

/** 股票代码去交易所前缀（sh/sz/bj → 纯数字） */

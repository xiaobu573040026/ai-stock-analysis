// T163 · 「停牌 / 未开盘（尚无成交）」判据的唯一真相源（对齐 M93 / DM-463 / DM-373 家族）。
//
// 背景：数据源（腾讯）对停牌 / 未开盘标的把 `open/high/low/volume/amount` 恒置 0，而
//   `price` = 停牌前最后收盘（>0）⇒ 五字段里的 0 被当成「真实数值」渲染，与「真实平盘」
//   逐字同形（0.00 / +0.00%）。判据：**有价（price>0）但本轮完全无成交（五字段全 0）**。
//
// 口径中性：盘前对**所有**标的同样命中，故标记文案写「尚无成交（未开盘 / 停牌）」，
//   不写死「停牌」（避免盘前误报）。此前该判据在 FavoritesView 详情面板以 computed
//   `rtNoTrade` 内联存在（M93）；T163 把它抽成共享函数，让**自选列表行**与**详情面板**
//   共用同一判据，杜绝「同一判据两处各写一份、日后各自漂移」（本仓反复踩过的家族）。
export function isNoTrade(q) {
  if (!q) return false
  if (!(Number(q.price) > 0)) return false
  const zero = (v) => v === undefined || v === null || Number(v) === 0
  return zero(q.open) && zero(q.high) && zero(q.low) && zero(q.volume) && zero(q.amount)
}

// 中性标记文案（列表行 badge / 详情面板 chip 共用，保证同一口径）
export const NO_TRADE_LABEL = '尚无成交'
export const NO_TRADE_HINT = '尚无成交（未开盘 / 停牌）：现价为停牌前最后收盘，涨跌幅不适用'

// T188 · 「K 线数据断更」判据的唯一真相源（跨源混排披露；同 T163 做法，杜绝两处各写一份日后漂移）。
//
// 背景：`KlineQuotePanel` 同卡渲染两个来源 —— 「最新价/涨跌额/涨跌幅」取自 **kline 末根**，
//   「昨收/今开/最高/最低/成交量/成交额/换手率」取自 **实时源**（`/api/stock/info`）。K 线一旦断更
//   （长期停牌 / 北交所 43·83 旧码已换 920 新码），同屏会并存两个相差数倍的价格且零标注。
//
// 阈值 15 自然日 —— **实测标定**（T188 收尾补完轮）：全市场同步休市的最长连续间隔 ≈ 13 自然日
//   （600036 全历史 5877 根实测 2004-01-16 → 2004-01-29 春节；历史更长的间隔 47/53/65 日经查
//   均为个股停牌 / 股改，非市场休市）。取 15 留 2 日余量 ⇒ 长假期间不会把「全市场都还没出今日
//   K 线」误报成单只股票断更；而真正的断更（换码 / 长期停牌）动辄数十至数百日，仍会命中。
export const STALE_KLINE_DAYS = 15

// 入参 'YYYY-MM-DD'（或任意可 slice 出日期的串）；无值 / 不可解析 → false（宁可不报，不误报）
export function isStaleKlineDate(dateStr) {
  if (!dateStr) return false
  const t = Date.parse(String(dateStr).slice(0, 10) + 'T00:00:00')
  if (isNaN(t)) return false
  const now = new Date()
  const today0 = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  return (today0 - t) / 86400000 > STALE_KLINE_DAYS
}

// 中性标记文案（工具栏 badge / 面板披露条共用，保证同一口径）
export const STALE_KLINE_LABEL = '数据已停更'
export const STALE_KLINE_HINT = 'K线数据日远早于今日（可能长期停牌，或代码已更换）'

// T276 · 「残值价」**判据**的唯一真相源（自选详情 / 自选列表行 / 监控列表共用）。
//
// 背景：T269 只把「有价 ≠ 今日价」落到**洞察面板 + MCP** 两处，`quote_stale` 全仓消费点
//   仅 market.py / MarketInsightPanel.vue / mcp_server.py；自选详情仍把 300029（0.12）/
//   430047（8.17）当今日价配一句「尚无成交」，自选列表 / 监控列表同形 —— 同一只退市股在
//   不同页面「价格可不可信」的表述打架。
//
// 判据（两条合取，与后端 `backend/routes/market.py::_is_stale_quote` **同序同阈值**）：
//   ① `isNoTrade(q)`：有价但本轮完全无成交（open/high/low/volume/amount 全 0）；
//      —— 盘前对全市场同样命中，单取①会把每只票都标成残值；
//   ② 数据日距今 > `STALE_KLINE_DAYS`（15 自然日；全市场最长休市 13 天 ⇒ 长假不误报）。
//      —— 单取②会把长假期间的正常股标成残值。
// 缺 `dataDate` / 不可解析 → false（宁可不报，不误报）。
export function isStaleQuote(q, dataDate) {
  if (!isNoTrade(q)) return false
  return isStaleKlineDate(dataDate)
}

// T269 · 「残值价」文案的唯一真相源（个股洞察头部 badge + 披露条共用）。
//
// 背景：T265 只区分「有价 / 无价」，但**有价也可能是残值** —— 停牌 / 退市 / 换码股由
//   Tencent/Sina 返回的最后成交价（实测 300029=0.12、430047=8.17），五字段全 0（零成交），
//   且数据日远早于今日。此时渲「¥0.12 +0.00%」等于告诉用户「今天 0.12 元、平盘」。
// 后端判据同源：`backend/routes/market.py::_is_stale_quote`（零成交 ∧ 数据日 > 15 自然日）。
export const QUOTE_STALE_LABEL = '残值价'
export const QUOTE_STALE_HINT = '当前无成交：现价为停牌/退市前最后价，涨跌幅不适用（不是今日实时价）'

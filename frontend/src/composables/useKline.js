// ═══════════════════════════════════════════════════════════════════
// useKline.js — KlineView.vue 全部脚本逻辑（composable 封装）
// 从 KlineView.vue 抽离：状态声明、计算属性、图表渲染、缠论叠加、
// 策略信号、数据加载、分时图、自动刷新、生命周期钩子。
// ═══════════════════════════════════════════════════════════════════
import { ref, onMounted, onUnmounted, onActivated, onDeactivated, watch, nextTick, computed } from 'vue'
import { usePersist } from '../utils/persist'
import { useRoute, useRouter } from 'vue-router'
import { showToast } from '../api'
import { useKlineStore } from '../stores/kline'
import { klineCacheGet, klineCacheSet, klineCacheClearForCode, klineShareGet, klineShareSet, klineCachePatchStockInfo } from '../utils/klineCache'
import { fmtRawTime, fmtShort, todayStr, isToday, fmtVol } from '../utils/format'
import { friendlyErr, apiErrHint, attachHttpStatus } from '../utils/errmsg'
import { createChart, CandlestickSeries, HistogramSeries, LineSeries, CrosshairMode, ColorType, createSeriesMarkers } from 'lightweight-charts'
// T701：探测「mouse/contextmenu 是否被外部用户脚本在 document 捕获阶段掐断」
import { inputBlockState } from '../utils/interactionBridge'
import { getChartThemeOptions, getCrosshairThemeOptions, getCandleColors, getVolumeColors, useChartTheme } from './useChartTheme'

export function useKline() {
  const route = useRoute()
  const router = useRouter()
  const klineStore = useKlineStore()
  const stockCode = ref('')
  const stockName = ref('')
  const latestClose = ref(0)
  const latestChg = ref(0)
  const latestPct = ref('0.00')
  const loading = ref(false)
  // T2b：专用于「K线数据加载中」的遮罩标志。
  // 原实现直接用 loading —— 而 runBacktest/runAccuracyTest 也把 loading 置 true，
  // 导致跑回测时整个K线图被「加载中...」遮罩盖住（实际不是加载K线，误导且遮住图表）。
  const chartLoading = ref(false)
  const dataTime = ref('')
  const dataDate = ref('')
  const phaseLabel = ref('')
  const isTradingDay = ref(false)
  const klData = ref([])
  const sigs = ref([])
  const summary = ref(null)
  const backtestResult = ref(null)
  const backtestInfo = ref(null)
  const accuracyResult = ref(null)
  const accuracyLoading = ref(false)
  const accuracyTotalStrategies = ref(0)
  const accuracyDateRange = ref(null)
  const stockInfo = ref(null)
  const ktype = ref('day')
  const chartMode = ref('kline')
  try {
    const savedKt = localStorage.getItem('kline_ktype')
    if (savedKt === 'week' || savedKt === 'month') ktype.value = savedKt
    if (localStorage.getItem('kline_chart_mode') === 'intraday') chartMode.value = 'intraday'
  } catch (e) {}
  const showStrategyPanel = ref(false)
  const showBacktestPanel = ref(true)
  const showAccuracyPanel = ref(true)
  const strategies = ref([])
  const strategyCategories = ref({})
  const enabledStrategies = ref([])
  let _history = []
  try {
    const _raw = localStorage.getItem('stockHistory')
    if (_raw) {
      const _parsed = JSON.parse(_raw)
      if (Array.isArray(_parsed)) _history = _parsed
    }
  } catch (e) { /* DM-115: localStorage 损坏/被清 → 空历史，不崩页面 */ }
  const stockHistory = ref(_history)
  const showHistory = ref(false)

  function addToHistory(code, name) {
    if (!code) return
    const existing = stockHistory.value.findIndex(h => h.code === code)
    if (existing >= 0) stockHistory.value.splice(existing, 1)
    stockHistory.value.unshift({ code, name: name || code, time: new Date().toLocaleTimeString() })
    if (stockHistory.value.length > 20) stockHistory.value = stockHistory.value.slice(0, 20)
    localStorage.setItem('stockHistory', JSON.stringify(stockHistory.value))
  }
  function selectFromHistory(item) { stockCode.value = item.code; showHistory.value = false; loadKline() }
  function clearHistory() { stockHistory.value = []; localStorage.removeItem('stockHistory'); showHistory.value = false }
  function jumpToAnalysis() { if (!stockCode.value) { showToast('请先查询股票', 'warning'); return }; router.push({ path: '/analysis', query: { code: stockCode.value } }) }

  if (klineStore.strategiesInitialized && klineStore.enabledStrategies !== null) {
    enabledStrategies.value = [...klineStore.enabledStrategies]
  }
  const signalScore = ref(null)
  const signalFilter = ref('all')
  const showAllSignals = ref(false)
  const crosshairVisible = ref(false)
  const crosshairData = ref({ time: '', open: 0, high: 0, low: 0, close: 0, volume: 0, changePct: undefined, signal: null })
  const crosshairStyle = ref({ left: '0px', top: '0px' })
  let klineMap = {}
  let signalMap = {}
  const chartRef = ref(null)
  const intradayRef = ref(null)
  const intradayVisible = ref(false)
  const intradayData = ref({ name: '', time: '', price: 0, avg: 0, pct: 0, volume: 0, preClose: 0 })
  const intradayStyle = ref({ left: '0px', top: '0px' })
  let intradayChart = null
  let intradayPriceSeries = null
  let intradayAvgSeries = null
  let intradayVolSeries = null
  let intradayRaw = null
  let intradayDate = ''
  // T284：残值占位态（退市/换码旧码的分时只有一根量为 0 的点）——
  //   非空时界面渲常驻提示条，且**不得**把占位点画成分时线。
  const intradayStale = ref(null)
  // T285：残值提示当前对应的股票代码 —— 只在「切股」时清场；
  //   定时轮询刷新时不预先清（否则提示块每 30s 闪断一次、同一条 toast 反复弹）。
  let intradayStaleCode = ''
  let intradayPreClose = 0
  // T289：分时点属于**非当前交易日**（源把往日完整分时当当日返回）—— 涨跌幅不可用今日 pre_close 算
  // T289：必须是 ref —— 模板要跟踪；普通 let 只在 setup 时取值（模板恒 false）
  const intradayHistorical = ref(false)
  let intradayMap = {}
  let intradayTimer = null
  let intradayResizeObserver = null
  const activeIndicators = ref(['ma5', 'ma10', 'ma20', 'vol'])
  usePersist(activeIndicators, 'kline_indicators', ['ma5', 'ma10', 'ma20', 'vol'])
  const isRealtime = ref(false)
  const tradingHours = ref(false)
  let refreshTimer = null
  let klineSeq = 0
  let intradaySeq = 0

  const backtestTotalCount = computed(() => backtestResult.value ? Object.keys(backtestResult.value).length : 0)
  const filteredBacktestResult = computed(() => {
    if (!backtestResult.value) return []
    return Object.entries(backtestResult.value).filter(([key, strat]) => strat.total_trades > 0).sort((a, b) => b[1].total_return_pct - a[1].total_return_pct).map(([key, strat]) => ({ key, ...strat }))
  })
  const hasBacktestNoTrade = computed(() => { if (!backtestResult.value) return false; return Object.values(backtestResult.value).every(s => s.total_trades === 0) })
  const sortedAccuracyResult = computed(() => {
    if (!accuracyResult.value) return []
    return Object.entries(accuracyResult.value).filter(([key, data]) => data.overall_score > 0).sort((a, b) => b[1].overall_score - a[1].overall_score).map(([key, data]) => ({ key, ...data }))
  })
  const bestStrategy = computed(() => {
    if (!filteredBacktestResult.value.length) return null
    let best = null; let bestScore = -Infinity
    for (const s of filteredBacktestResult.value) {
      const score = Math.min(s.total_return_pct, 500) / 5 * 0.3 + s.win_rate * 0.25 + Math.min(Math.max(s.sharpe_ratio, 0), 5) * 20 * 0.25 - s.max_drawdown * 0.2
      if (score > bestScore) { bestScore = score; best = s }
    }
    return best
  })
  const categorySummary = computed(() => {
    if (!filteredBacktestResult.value.length) return []
    const cats = {}
    for (const s of filteredBacktestResult.value) {
      const cat = getStrategyCategory(s.key)
      if (!cats[cat]) cats[cat] = { name: cat, count: 0, totalReturn: 0 }
      cats[cat].count++; cats[cat].totalReturn += s.total_return_pct
    }
    return Object.values(cats).map(c => ({ ...c, avgReturn: Math.round(c.totalReturn / c.count * 10) / 10 })).sort((a, b) => b.avgReturn - a.avgReturn)
  })

  // ── 智能分析（从原始文件提取） ──
  const smartAnalysis = computed(() => {
    const data = klData.value
    if (!data || data.length < 30) return null
    const len = data.length
    const last = data[len - 1]
    const prev = data[len - 2]
    const close = last.close, high = last.high, low = last.low, open = last.open, volume = last.volume
    const ma = (period) => { let s = 0; for (let i = Math.max(0, len - period); i < len; i++) s += data[i].close; return s / Math.min(period, len) }
    const ema = (arr, period) => { const r = new Array(arr.length); const alpha = 2 / (period + 1); r[0] = arr[0]; for (let i = 1; i < arr.length; i++) r[i] = alpha * arr[i] + (1 - alpha) * r[i - 1]; return r }
    const closes = data.map(d => d.close)
    const gains = new Float64Array(len), losses = new Float64Array(len)
    for (let i = 1; i < len; i++) { const c = closes[i] - closes[i - 1]; if (c > 0) gains[i] = c; else losses[i] = -c }
    let ag = 0, al = 0
    for (let i = 1; i <= 14; i++) { ag += gains[i]; al += losses[i] }
    ag /= 14; al /= 14
    for (let i = 15; i < len; i++) { ag = (ag * 13 + gains[i]) / 14; al = (al * 13 + losses[i]) / 14 }
    const rsi = al === 0 ? 100 : Math.round(100 - 100 / (1 + ag / al))
    const ema12Arr = ema(closes, 12), ema26Arr = ema(closes, 26)
    const difArr = ema12Arr.map((v, i) => v - ema26Arr[i])
    const deaArr = ema(difArr, 9)
    const dif = difArr[len - 1], dea = deaArr[len - 1]
    const macdVal = (dif - dea) * 2
    const difPrev = difArr[len - 2], deaPrev = deaArr[len - 2]
    const macdCross = dif > dea && difPrev <= deaPrev ? '金叉' : dif < dea && difPrev >= deaPrev ? '死叉' : dif > dea ? 'DIF上方' : 'DIF下方'
    let atrSum = 0
    for (let i = Math.max(1, len - 14); i < len; i++) { atrSum += Math.max(data[i].high - data[i].low, Math.abs(data[i].high - data[i - 1].close), Math.abs(data[i].low - data[i - 1].close)) }
    const atr = atrSum / 14
    const ma5 = ma(5), ma10 = ma(10), ma20 = ma(20), ma60 = ma(60)
    const maTrend = ma5 > ma10 && ma10 > ma20 ? '多头排列' : ma5 < ma10 && ma10 < ma20 ? '空头排列' : '交叉震荡'
    let trendDays = 0, trendDir = 'flat'
    for (let i = len - 1; i >= 1; i--) { if (data[i].close > data[i - 1].close) { if (trendDir === 'up' || trendDir === 'flat') { trendDir = 'up'; trendDays++ } else break } else if (data[i].close < data[i - 1].close) { if (trendDir === 'down' || trendDir === 'flat') { trendDir = 'down'; trendDays++ } else break } else break }
    const trendText = trendDays > 0 ? `${trendDir === 'up' ? '上涨' : '下跌'}${trendDays}天` : '横盘整理'
    let vol5 = 0, vol20 = 0
    for (let i = len - 5; i < len; i++) vol5 += data[i].volume
    for (let i = Math.max(0, len - 25); i < len - 5; i++) vol20 += data[i].volume
    vol5 /= 5; vol20 /= Math.max(1, Math.min(20, len - 5))
    const volRatio = vol20 > 0 ? vol5 / vol20 : 1
    const volTrend = volRatio > 1.5 ? '放量' : volRatio < 0.7 ? '缩量' : '正常'
    let swingHighs = [], swingLows = []
    for (let i = 2; i < len - 2; i++) {
      if (data[i].high > data[i-1].high && data[i].high > data[i-2].high && data[i].high > data[i+1].high && data[i].high > data[i+2].high) swingHighs.push(data[i].high)
      if (data[i].low < data[i-1].low && data[i].low < data[i-2].low && data[i].low < data[i+1].low && data[i].low < data[i+2].low) swingLows.push(data[i].low)
    }
    const nearResistances = swingHighs.filter(h => h > close).sort((a, b) => a - b).slice(0, 2)
    const nearSupports = swingLows.filter(l => l < close).sort((a, b) => b - a).slice(0, 2)
    let bbSum = 0; for (let i = len - 20; i < len; i++) bbSum += data[i].close; const bbMid = bbSum / 20
    let bbStd = 0; for (let i = len - 20; i < len; i++) bbStd += (data[i].close - bbMid) ** 2
    bbStd = (bbStd / 20) ** 0.5
    const bbUpper = bbMid + 2 * bbStd, bbLower = bbMid - 2 * bbStd
    const resistance = nearResistances[0] ? Math.round(nearResistances[0] * 100) / 100 : Math.round(bbUpper * 100) / 100
    const support = nearSupports[0] ? Math.round(nearSupports[0] * 100) / 100 : Math.round(bbLower * 100) / 100
    const resistance2 = nearResistances[1] ? Math.round(nearResistances[1] * 100) / 100 : Math.round((close + atr * 3) * 100) / 100
    const support2 = nearSupports[1] ? Math.round(nearSupports[1] * 100) / 100 : Math.round((close - atr * 3) * 100) / 100
    const stopLoss = Math.round(Math.min(support, close - atr * 1.5) * 100) / 100
    const target = Math.round(Math.max(resistance, close + atr * 2) * 100) / 100
    const predictHigh = Math.round((close + atr) * 100) / 100
    const predictLow = Math.round((close - atr) * 100) / 100
    const atrArr = []
    for (let i = 20; i < len; i++) { let tr = 0; for (let j = Math.max(1, i - 14); j <= i; j++) { tr += Math.max(data[j].high - data[j].low, Math.abs(data[j].high - data[j-1].close), Math.abs(data[j].low - data[j-1].close)) }; atrArr.push(tr / 14) }
    const atrSorted = [...atrArr].sort((a, b) => a - b)
    const atrRank = atrSorted.filter(v => v <= atr).length / Math.max(atrSorted.length, 1)
    const volRegime = atrRank > 0.8 ? '高波动' : atrRank < 0.2 ? '低波动' : '正常波动'
    const body = Math.abs(close - open), range = high - low
    const bodyRatio = range > 0 ? body / range : 0
    const isDoji = bodyRatio < 0.1 && range / close > 0.005
    const isLongYang = close > open && bodyRatio > 0.7 && (close - open) / open > 0.02
    const isLongYin = close < open && bodyRatio > 0.7 && (open - close) / open > 0.02
    let candlePattern = '普通K线'
    if (isDoji) candlePattern = '十字星(犹豫)'
    else if (isLongYang) candlePattern = '大阳线(强势)'
    else if (isLongYin) candlePattern = '大阴线(弱势)'
    else if (bodyRatio > 0.5 && close > open) candlePattern = '阳线'
    else if (bodyRatio > 0.5 && close < open) candlePattern = '阴线'
    let bull = 0, bear = 0
    if (rsi < 25) bull += 10; else if (rsi < 35) bull += 6; else if (rsi < 45) bull += 3
    else if (rsi > 75) bear += 10; else if (rsi > 65) bear += 6; else if (rsi > 55) bear += 3
    if (dif > dea && difPrev <= deaPrev) bull += 10; else if (dif < dea && difPrev >= deaPrev) bear += 10
    else if (dif > dea && macdVal > 0) bull += 6; else if (dif < dea && macdVal < 0) bear += 6
    else if (dif > dea) bull += 3; else if (dif < dea) bear += 3
    if (ma5 > ma10 && ma10 > ma20) bull += 10; else if (ma5 < ma10 && ma10 < ma20) bear += 10
    else if (close > ma20) bull += 3; else if (close < ma20) bear += 3
    if (close < bbLower) bull += 10; else if (close > bbUpper) bear += 10
    else if (close < bbMid) bull += 3; else bear += 3
    if (trendDir === 'up' && trendDays >= 3 && trendDays <= 8) bull += 10
    else if (trendDir === 'down' && trendDays >= 3 && trendDays <= 8) bear += 10
    else if (trendDir === 'up' && trendDays > 8) bear += 3
    else if (trendDir === 'down' && trendDays > 8) bull += 3
    if (volRatio > 1.5 && close > prev.close) bull += 10
    else if (volRatio > 1.5 && close < prev.close) bear += 10
    else if (volRatio < 0.5) { bull += 2; bear += 2 }
    const kVal = last.k ?? 50, dVal = last.d ?? 50
    const kPrev = prev.k ?? 50, dPrevVal = prev.d ?? 50
    if (kVal < 20 && kPrev <= dPrevVal && kVal > dVal) bull += 10
    else if (kVal > 80 && kPrev >= dPrevVal && kVal < dVal) bear += 10
    else if (kVal < 30) bull += 4
    else if (kVal > 70) bear += 4
    if (len >= 3) { const mom3 = (close - data[len-4].close) / data[len-4].close * 100; if (mom3 > 5) bull += 10; else if (mom3 > 3) bull += 5; else if (mom3 < -5) bear += 10; else if (mom3 < -3) bear += 5 }
    if (len >= 20) { let high20 = -Infinity, low20 = Infinity; for (let j = len - 20; j < len; j++) { high20 = Math.max(high20, data[j].high); low20 = Math.min(low20, data[j].low) }; if (high20 > low20) { const pos = (close - low20) / (high20 - low20); if (pos < 0.2) bull += 5; else if (pos < 0.3) bull += 3; else if (pos > 0.8) bear += 5; else if (pos > 0.7) bear += 3 } }
    if (len >= 3) { const up3 = data[len-1].close > data[len-2].close && data[len-2].close > data[len-3].close; const down3 = data[len-1].close < data[len-2].close && data[len-2].close < data[len-3].close; if (up3) bear += 5; else if (down3) bull += 5 }
    if (isLongYang) bull += 3; else if (isLongYin) bear += 3; else if (isDoji) { bull += 1; bear += 1 }
    const total = bull + bear || 1
    const upProb = Math.round(bull / total * 100)
    const downProb = 100 - upProb
    let verdict = '震荡整理', verdictClass = 'sentiment-neutral'
    if (upProb >= 70) { verdict = '强烈看涨'; verdictClass = 'sentiment-bull' } else if (upProb >= 58) { verdict = '偏多'; verdictClass = 'sentiment-bull' } else if (downProb >= 70) { verdict = '强烈看跌'; verdictClass = 'sentiment-bear' } else if (downProb >= 58) { verdict = '偏空'; verdictClass = 'sentiment-bear' }
    let rsiClass = 'ind-neutral', rsiStatus = '中性'
    if (rsi < 25) { rsiClass = 'ind-bull'; rsiStatus = '极度超卖' } else if (rsi < 35) { rsiClass = 'ind-bull'; rsiStatus = '超卖' } else if (rsi < 45) { rsiClass = 'ind-bull'; rsiStatus = '偏低' } else if (rsi > 75) { rsiClass = 'ind-bear'; rsiStatus = '极度超买' } else if (rsi > 65) { rsiClass = 'ind-bear'; rsiStatus = '超买' } else if (rsi > 55) { rsiClass = 'ind-bear'; rsiStatus = '偏高' }
    let macdClass = dif > dea ? 'ind-bull' : dif < dea ? 'ind-bear' : 'ind-neutral', macdDir = dif > 0 ? '零轴上方' : '零轴下方'
    let maClass = maTrend === '多头排列' ? 'ind-bull' : maTrend === '空头排列' ? 'ind-bear' : 'ind-neutral', maDir = close > ma20 ? '价在均线上' : '价在均线下'
    let volClass = 'ind-neutral', volDir = '平稳'
    if (volRatio > 1.5) { volDir = close > prev.close ? '资金流入' : '资金流出'; volClass = close > prev.close ? 'ind-bull' : 'ind-bear' } else if (volRatio < 0.7) { volDir = '观望情绪' }
    const atrPct = atr / close
    const volatilityPct = Math.min(Math.round(atrPct * 1000), 100)
    const volatility = (atrPct * 100).toFixed(2) + '%'
    let volatilityClass = 'risk-low', riskLevel = '低风险', riskClass = 'risk-badge-low'
    if (atrPct > 0.04) { volatilityClass = 'risk-high'; riskLevel = '高风险'; riskClass = 'risk-badge-high' } else if (atrPct > 0.025) { volatilityClass = 'risk-mid'; riskLevel = '中风险'; riskClass = 'risk-badge-mid' }
    let advice = '观望为主，等待明确信号', adviceClass = 'advice-neutral', adviceIcon = 'fas fa-eye'
    const bullish = upProb >= 60 && ma5 > ma10 && dif > dea, bearish = downProb >= 60 && ma5 < ma10 && dif < dea
    const overbought = rsi > 70 || close > bbUpper, oversold = rsi < 30 || close < bbLower
    if (bullish && !overbought) { advice = `趋势偏多，可考虑买入。止损参考${stopLoss}，目标${target}`; adviceClass = 'advice-buy'; adviceIcon = 'fas fa-arrow-up' } else if (bullish && overbought) { advice = '趋势偏多但短期超买，建议等回调再买入'; adviceClass = 'advice-neutral'; adviceIcon = 'fas fa-clock' } else if (bearish && !oversold) { advice = `趋势偏空，建议观望或减仓。支撑参考${support}`; adviceClass = 'advice-sell'; adviceIcon = 'fas fa-arrow-down' } else if (bearish && oversold) { advice = '趋势偏空但已超卖，可能出现反弹，不宜追空'; adviceClass = 'advice-neutral'; adviceIcon = 'fas fa-clock' } else if (oversold) { advice = '超卖区域，可关注反弹机会，轻仓试探'; adviceClass = 'advice-buy'; adviceIcon = 'fas fa-exclamation-triangle' } else if (overbought) { advice = '超买区域，注意回调风险，不宜追高'; adviceClass = 'advice-sell'; adviceIcon = 'fas fa-exclamation-triangle' }
    const strats = []
    const P = (name, dir, confidence, reason, icon) => strats.push({ name, dir, confidence, reason, icon })
    if (maTrend === '多头排列') { P('均线系统', 'buy', 75, 'MA5>MA10>MA20', 'fa-arrow-trend-up') }
    else if (maTrend === '空头排列') { P('均线系统', 'sell', 75, 'MA5<MA10<MA20', 'fa-arrow-trend-down') }
    else if (close > ma20) { P('均线系统', 'buy', 50, '站上MA20', 'fa-arrow-trend-up') }
    else { P('均线系统', 'sell', 50, '跌破MA20', 'fa-arrow-trend-down') }
    if (macdCross === '金叉') { P('MACD', 'buy', 85, 'DIF上穿DEA金叉', 'fa-wave-square') }
    else if (macdCross === '死叉') { P('MACD', 'sell', 85, 'DIF下穿DEA死叉', 'fa-wave-square') }
    else if (dif > dea) { P('MACD', 'buy', 55, 'DIF在DEA上方', 'fa-wave-square') }
    else { P('MACD', 'sell', 55, 'DIF在DEA下方', 'fa-wave-square') }
    if (rsi < 25) { P('RSI', 'buy', 80, 'RSI=' + rsi + ' 极度超卖', 'fa-gauge-high') }
    else if (rsi < 35) { P('RSI', 'buy', 60, 'RSI=' + rsi + ' 超卖', 'fa-gauge-high') }
    else if (rsi > 75) { P('RSI', 'sell', 80, 'RSI=' + rsi + ' 极度超买', 'fa-gauge-high') }
    else if (rsi > 65) { P('RSI', 'sell', 60, 'RSI=' + rsi + ' 超买', 'fa-gauge-high') }
    else { P('RSI', 'hold', 40, 'RSI=' + rsi + ' 中性', 'fa-gauge-high') }
    if (kVal < 20 && kVal > dVal && kPrev <= dPrevVal) { P('KDJ', 'buy', 80, '超卖区K上穿D金叉', 'fa-arrows-turn-to-dots') }
    else if (kVal > 80 && kVal < dVal && kPrev >= dPrevVal) { P('KDJ', 'sell', 80, '超买区K下穿D死叉', 'fa-arrows-turn-to-dots') }
    else if (kVal < 30) { P('KDJ', 'buy', 45, 'K=' + Math.round(kVal) + ' 偏低', 'fa-arrows-turn-to-dots') }
    else if (kVal > 70) { P('KDJ', 'sell', 45, 'K=' + Math.round(kVal) + ' 偏高', 'fa-arrows-turn-to-dots') }
    else { P('KDJ', 'hold', 40, 'K=' + Math.round(kVal) + ' 中性', 'fa-arrows-turn-to-dots') }
    if (close < bbLower) { P('布林带', 'buy', 70, '触及下轨', 'fa-chart-simple') }
    else if (close > bbUpper) { P('布林带', 'sell', 70, '触及上轨', 'fa-chart-simple') }
    else if (close > bbMid) { P('布林带', 'buy', 45, '中轨上方', 'fa-chart-simple') }
    else { P('布林带', 'sell', 45, '中轨下方', 'fa-chart-simple') }
    if (volRatio > 1.5 && close > prev.close) { P('量价', 'buy', 75, '放量上攻', 'fa-fire') }
    else if (volRatio > 1.5 && close < prev.close) { P('量价', 'sell', 75, '放量下杀', 'fa-fire') }
    else if (volRatio < 0.7) { P('量价', 'hold', 45, '缩量观望', 'fa-fire') }
    else { P('量价', 'hold', 40, '量能正常', 'fa-fire') }
    if (trendDir === 'up' && trendDays >= 3 && trendDays <= 8) { P('趋势动能', 'buy', 65, '连涨' + trendDays + '天', 'fa-route') }
    else if (trendDir === 'down' && trendDays >= 3 && trendDays <= 8) { P('趋势动能', 'sell', 65, '连跌' + trendDays + '天', 'fa-route') }
    else if (trendDir === 'up' && trendDays > 8) { P('趋势动能', 'hold', 50, '连涨' + trendDays + '天警惕见顶', 'fa-route') }
    else { P('趋势动能', 'hold', 40, '横盘整理', 'fa-route') }
    if (len >= 4) { const mom3 = (close - data[len - 4].close) / data[len - 4].close * 100; if (mom3 > 5) { P('动量', 'buy', 80, '3日涨幅 +' + mom3.toFixed(1) + '%', 'fa-bolt') } else if (mom3 < -5) { P('动量', 'sell', 80, '3日跌幅 ' + mom3.toFixed(1) + '%', 'fa-bolt') } else { P('动量', 'hold', 40, '3日动量 ' + (mom3 >= 0 ? '+' : '') + mom3.toFixed(1) + '%', 'fa-bolt') } }
    const _cd = chanData.value
    const _sureBsp = (_cd?.seg_bsp || []).filter(b => b.is_sure !== false).slice(-1)[0] || (_cd?.bsp || []).filter(b => b.is_sure !== false).slice(-1)[0]
    const _unsureBsp = (_cd?.seg_bsp || []).filter(b => b.is_sure === false).slice(-1)[0] || (_cd?.bsp || []).filter(b => b.is_sure === false).slice(-1)[0]
    const _lastBsp = _sureBsp || _unsureBsp
    if (_lastBsp && _lastBsp.time) { const _sure = _lastBsp.is_sure !== false; P('缠论', _lastBsp.buy ? 'buy' : 'sell', _sure ? (_lastBsp.level === 'seg' ? 90 : 80) : 55, `${_lastBsp.label}${_sure ? '' : '（待确认）'}（${String(_lastBsp.time).slice(5, 10)}${_lastBsp.level === 'seg' ? '，线段级' : ''}）`, 'fa-dragon') }
    const buyVotes = strats.filter(s => s.dir === 'buy').length
    const sellVotes = strats.filter(s => s.dir === 'sell').length
    const holdVotes = strats.filter(s => s.dir === 'hold').length
    let consensus = '观望', consensusClass = 'sentiment-neutral', consensusIcon = 'fa-hand'
    if (buyVotes >= 5 && buyVotes - sellVotes >= 3) { consensus = '买入（强共振）'; consensusClass = 'sentiment-bull'; consensusIcon = 'fa-arrow-trend-up' } else if (buyVotes > sellVotes) { consensus = '偏买入'; consensusClass = 'sentiment-bull'; consensusIcon = 'fa-arrow-trend-up' } else if (sellVotes >= 5 && sellVotes - buyVotes >= 3) { consensus = '卖出（强共振）'; consensusClass = 'sentiment-bear'; consensusIcon = 'fa-arrow-trend-down' } else if (sellVotes > buyVotes) { consensus = '偏卖出'; consensusClass = 'sentiment-bear'; consensusIcon = 'fa-arrow-trend-down' } else { consensus = '观望（多空均衡）'; consensusClass = 'sentiment-neutral'; consensusIcon = 'fa-hand' }
    const buyZone = `${Math.min(support, close - atr * 0.5).toFixed(2)} ~ ${close.toFixed(2)}`
    const sellZone = `${resistance.toFixed(2)} ~ ${target.toFixed(2)}`
    // M99：无涨跌幅交易日计数（判据同前端 M97 `FavoritesView::irregularDays` 与后端 `technical.irregular_days`）
    //   关键价位（压/撑）/ 止损目标 / 涨跌预测区间同属"窗口派生值"，含无涨跌幅日时需给中性口径注记。
    let irregularCount = 0
    for (let i = 1; i < len; i++) {
      const pv = data[i - 1].close
      if (!pv) continue
      if (Math.abs((data[i].close - pv) / pv * 100) > 31) irregularCount++
    }
    let position = '观望（0-10%）', positionClass = 'pos-neutral'
    if (buyVotes >= 5 && buyVotes - sellVotes >= 3) { position = '积极建仓（50-70%）'; positionClass = 'pos-bull' } else if (buyVotes > sellVotes) { position = '轻仓试探（20-40%）'; positionClass = 'pos-bull' } else if (sellVotes >= 5 && sellVotes - buyVotes >= 3) { position = '清仓回避（0%）'; positionClass = 'pos-bear' } else if (sellVotes > buyVotes) { position = '减仓防守（0-20%）'; positionClass = 'pos-bear' }
    return { upProb, downProb, verdict, verdictClass, predictHigh, predictLow, resistance, resistance2, support, support2, stopLoss, target, rsi, rsiClass, rsiStatus, macdStatus: macdCross, macdClass, macdDir, maStatus: maTrend, maClass, maDir, volStatus: volTrend, volClass, volDir, volatility, volatilityPct, volatilityClass, riskLevel, riskClass, advice, adviceClass, adviceIcon, trendText, trendDays, trendDir, volRegime, atrRank: Math.round(atrRank * 100), candlePattern, bodyRatio: Math.round(bodyRatio * 100), bbUpper: Math.round(bbUpper * 100) / 100, bbLower: Math.round(bbLower * 100) / 100, strategies: strats, buyVotes, sellVotes, holdVotes, consensus, consensusClass, consensusIcon, buyZone, sellZone, position, positionClass, irregularCount,
      // DM-129：共振分析加日期时间线——标注本次分析针对的交易日（末根K线/后端 data_date），
      // 让用户明确共振结论是哪一天盘后/实时给出的，避免拿历史快照当今日结论误判。
      // dataDate(后端交易日)优先，缺失时回退末根 K 线 time；同时保留末根原始 time 供精确到分钟。
      date: (dataDate.value || String(last.time).slice(0, 10)),
      asOfFull: String(last.time || '').slice(0, 16), }
  })

  // ── M100：K线「指标面板」口径提示（MA / BOLL / RSI 参考性） ──
  //  两个**相互独立**的成因，均可让指标面板上的均线/布林/RSI 显得离谱或干脆不出现：
  //   ① **当前指标窗口**含「无涨跌幅交易日」（判据同 M97/M99：|单日涨跌| > 31% ⇒ 超出任意板块上限）
  //      ⇒ MA5/MA10 等一开出来就把 ±177% 的巨幅 bar 平均进去（实测 601091 MA5 极差 12.64 / 现价 23）。
  //      · 窗口按**当前最长均线**收窄（MA5/10/20/30/60 ⇒ 60 根）：只有落在窗口内的无涨跌幅日才
  //        会"进入"当前均线 / BOLL(20) / RSI(14)。全库实测 **248 只**含 |chg|>31 的历史跳变，
  //        其中 **246 只的跳变在首 5 根之外**（多为 1993~1996 无限价时代 / 复牌 / 除权跳变）——
  //        若按**整段历史**计数，三十年前的老股也会被挂上本提示（事实失真）⇒ 必须按窗口收窄。
  //   ② 历史不足 20 根（次新股上市初期）⇒ talib 的 MA20 / BOLL(20) / RSI(14) 恒 NaN，**根本不画线**
  //      （实测 601091 仅 11 根：ma20/ma60/rsi14/boll 全不生成，而 MA20 默认就是开启状态）。
  //  注意：**故意不复用 `smartAnalysis`** —— 后者在 `len < 30` 时返回 null（次新股恰好落在这一档），
  //  若挂在它上面，本提示对最需要它的标的（601091 等）恰恰永远不显示。
  //  中性口径：只注明成因与"参考性弱"，不宣称异常、不改任何数值（对照 DM-373 / M97 / M99）；
  //  「上市初期」只在**确为上市初期**（历史 < 20 根，或跳变落在最早 10 根内＝新股前 5 日）时才收束，
  //  **不做无条件 append**（否则远古跳变会被误标成"上市初期"——实测 49 只长历史老股会命中）。
  const INDICATOR_WINDOW = 60   // 当前最长默认均线 MA60 的窗口
  const indicatorCaveat = computed(() => {
    const data = klData.value
    if (!data || data.length < 2) return ''
    const lo = Math.max(1, data.length - INDICATOR_WINDOW)
    let irrWin = 0       // 落在当前指标窗口内的无涨跌幅日数
    let earlyIrr = false // 最早 10 根内是否出现过（⇒ 新股上市前 5 日）
    for (let i = 1; i < data.length; i++) {
      const pv = data[i - 1].close
      if (!pv) continue
      if (Math.abs((data[i].close - pv) / pv * 100) > 31) {
        if (i >= lo) irrWin++
        if (i <= 10) earlyIrr = true
      }
    }
    const parts = []
    if (irrWin > 0) parts.push(`当前均线/BOLL/RSI 窗口（最长 ${INDICATOR_WINDOW} 根）含 ${irrWin} 个无涨跌幅交易日（新股上市前5日 / 退市整理等），已含该口径`)
    if (data.length < 20) parts.push(`仅 ${data.length} 根 K 线，MA20 / BOLL / RSI 尚未生成`)
    if (parts.length && (data.length < 20 || earlyIrr)) parts.push('上市初期指标参考性弱')
    return parts.join('；')
  })

  // ── 侧栏面板视图配置 ──
  const sideViews = [
    { id: 'quote', label: '个股信息', icon: 'fa-info-circle', condition: () => !!stockInfo.value },
    { id: 'smart', label: '智能分析', icon: 'fa-brain', condition: () => !!smartAnalysis.value },
    { id: 'backtest', label: '回测分析', icon: 'fa-chart-bar', condition: () => true },
  ]
  // DM-115 遗留：localStorage 裸读保护——隐私模式/存储损坏时 getItem 抛异常，不崩 K线页
  let _savedSide = 'quote', _savedBt = 'strategy', _savedSmart = 'strategy'
  try {
    _savedSide = localStorage.getItem('kline_side_view') || 'quote'
    _savedBt = localStorage.getItem('kline_bt_tab') || 'strategy'
    _savedSmart = localStorage.getItem('kline_smart_tab') || 'strategy'
  } catch (e) {}
  const activeSideView = ref(_savedSide)
  const btTab = ref(_savedBt)
  const smartTab = ref(_savedSmart)
  watch(smartTab, (v) => { try { localStorage.setItem('kline_smart_tab', v) } catch (e) {} })
  let sideViewUserPicked = false
  function switchSideView(id) { if (!sideViews.some(v => v.id === id)) return; activeSideView.value = id; sideViewUserPicked = true; try { localStorage.setItem('kline_side_view', id) } catch (e) {} }
  const firstAvailableView = computed(() => { const v = sideViews.find(v => v.condition()); return v ? v.id : 'signals' })
  watch(firstAvailableView, (fid) => { if (sideViewUserPicked) return; const cur = sideViews.find(v => v.id === activeSideView.value); if (!cur || !cur.condition()) activeSideView.value = fid })

  // DM-840（2026-12-06）：回测结果「算出来但看不见」。
  // 病灶（Puppeteer 实测）：点工具栏「信号回测」→ POST /api/strategy/accuracy 13.9s 返回 200，
  //   toast 显示「信号回测完成，有效策略: 27/27」，但页面 rows=0、body 里没有任何「综合评分/胜率」字样。
  //   原因：结果只写进 accuracyResult/backtestResult，**不切右侧栏视图、不切 tab**；
  //   侧栏默认 view='quote'，btTab 默认 'strategy' ⇒ 明细永远不在 DOM 里，用户只看到 3 秒 toast。
  //   处理：结果落地后主动聚焦到「回测分析」+ 对应 tab，并展开面板。
  function focusBacktest(tab) {
    if (activeSideView.value !== 'backtest') {
      activeSideView.value = 'backtest'
      try { localStorage.setItem('kline_side_view', 'backtest') } catch (e) {}
    }
    btTab.value = tab
    if (tab === 'accuracy') showAccuracyPanel.value = true
    else showBacktestPanel.value = true
  }
  // DM-840 附带：btTab 一直只有 localStorage 读取（_savedBt）没有写入方，等于死记忆；补上与 smartTab 对称的持久化
  watch(btTab, (v) => { try { localStorage.setItem('kline_bt_tab', v) } catch (e) {} })
  function onSideViewKeydown(e) { const _t = e.target?.tagName; if (_t === 'INPUT' || _t === 'TEXTAREA' || _t === 'SELECT') return; if (e.altKey && e.key >= '1' && e.key <= '9' && !e.ctrlKey && !e.metaKey) { const idx = Number(e.key) - 1; if (idx < sideViews.length) { e.preventDefault(); switchSideView(sideViews[idx].id); return } } /* T699（2026-11-21）：K 线键盘平移 —— 不依赖鼠标拖动/滚轮，位移量确定（8 根/次）；Home = 显示全部 */ if (chartMode.value === 'kline' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) { if (e.key === 'ArrowLeft') { e.preventDefault(); panByBars(-8); return } if (e.key === 'ArrowRight') { e.preventDefault(); panByBars(8); return } if (e.key === 'Home') { e.preventDefault(); fitChart(); return } } }  // DM-124：输入框聚焦时忽略 Alt 快捷键（原在代码输入框打字会误切右侧面板）

  const filteredSignals = computed(() => { let arr = sigs.value; if (enabledStrategies.value.length > 0) { arr = arr.filter(s => enabledStrategies.value.includes(s.strategy)) }; if (signalFilter.value !== 'all') { arr = arr.filter(s => s.type === signalFilter.value) }; return arr })
  const displayedSignals = computed(() => { const arr = filteredSignals.value; if (showAllSignals.value) return [...arr].reverse(); return arr.slice(-50).reverse() })
  const isAllSelected = computed(() => strategies.value.length > 0 && enabledStrategies.value.length === strategies.value.length)
  const isPartialSelected = computed(() => enabledStrategies.value.length > 0 && enabledStrategies.value.length < strategies.value.length)
  // T62：建议停用策略 id→一句原因（供策略面板/信号列表/回测表角标；数据来自后端 recommended_disabled 字段）
  const depStrategyMap = computed(() => { const m = {}; for (const s of strategies.value) { if (s.recommended_disabled) m[s.id] = s.disabled_reason || '' } return m })

  function toggleSelectAll() { if (isAllSelected.value) { enabledStrategies.value = [] } else { enabledStrategies.value = strategies.value.map(s => s.id) }; klineStore.setEnabledStrategies([...enabledStrategies.value]); _applyStrategyChange() }
  function onStrategyChange() { klineStore.setEnabledStrategies([...enabledStrategies.value]); _applyStrategyChange() }
  function _applyStrategyChange() { if (!klData.value.length) return; if (enabledStrategies.value.length > 0) { detectSignalsByStrategies() } else { _signalSeq++; sigs.value = []; _allMarkers = []; if (markersInstance) markersInstance.setMarkers([]) } }
  function getStrategyCategory(strategyId) { const map = { 'macd_cross': '趋势跟踪', 'ma_cross': '趋势跟踪', 'rsi_obos': '超买超卖', 'boll_break': '超买超卖', 'breakout': '突破信号', 'ma_convergence_break': '突破信号', 'macd_divergence': '背离信号', 'rsi_divergence': '背离信号', 'macd_above_zero_cross': 'A股特色', 'double_golden_cross': 'A股特色', 'oversold_volume_rebound': '数据验证策略', 'ma20_deviation_repair': '数据验证策略', 'consecutive_drop_stabilize': '数据验证策略', 'macd_bottom_reversal': '数据验证策略', 'king_strategy_v7': '王者策略' }; return map[strategyId] || '其他' }
  function accuracyScoreClass(score) { return score >= 60 ? 'score-high' : score >= 50 ? 'score-medium' : 'score-low' }
  function selectOnlyStrategy(key) { enabledStrategies.value = [key]; klineStore.setEnabledStrategies([...enabledStrategies.value]); if (klData.value.length) detectSignalsByStrategies() }
  function formatDate(d) { return d ? String(d).slice(0, 10) : '' }

  // ── 图表管理 ──
  let chart = null, cSeries = null, markersInstance = null
  let vSeries = null, maSeries = {}, bbSeries = { upper: null, mid: null, lower: null }, sarSeries = null
  let macdMacdSeries = null, macdSignalSeries = null, macdHistSeries = null
  let kSeries = null, dSeries = null, jSeries = null, rsiSeries = null, cciSeries = null, wrSeries = null
  let dmiPlusSeries = null, dmiMinusSeries = null, dmiAdxSeries = null, obvSeries = null
  let resizeObserver = null

  function fmtP(p) { const n = Number(p); return (p === null || p === undefined || p === '' || isNaN(n)) ? '--' : n.toFixed(2) }
  const emptyText = computed(() => { if (!stockCode.value) return '请输入股票代码，点击查询'; if (phaseLabel.value) return `暂无K线数据（当前${phaseLabel.value}，可能停牌或代码有误）`; return '暂无K线数据，请确认代码或稍后重试' })
  const intradayDateLabel = ref('')
  function refreshIntradayLabel() { if (!intradayDate) { intradayDateLabel.value = ''; return }; const d = fmtRawTime(intradayDate); intradayDateLabel.value = isToday(d) ? `分时 · ${d} 当日` : `分时 · ${d} 历史快照` }
  // T158：成交量/成交额短格式收敛到 utils/format.js 单一真相源（原本地缺「万亿」档）
  function formatVolume(vol) { return vol ? fmtVol(vol) : '--' }
  function formatAmount(amount) { return amount ? fmtVol(amount) : '--' }
  function formatTime(dateStr) { if (!dateStr) return ''; const match = dateStr.match(/^(\d{4})-(\d{2})-(\d{2})/); return match ? `${match[1]}-${match[2]}-${match[3]}` : dateStr }
  function getSignalColor(signal) { if (signal.color) return signal.color; const colors = { 'MACD': signal.type === 'buy' ? '#3b82f6' : '#f97316', 'KDJ': signal.type === 'buy' ? '#8b5cf6' : '#ec4899', 'RSI': signal.type === 'buy' ? '#06b6d4' : '#ef4444', '布林带': signal.type === 'buy' ? '#22c55e' : '#dc2626', 'CCI': signal.type === 'buy' ? '#6d8cff' : '#f59e0b', 'WR': signal.type === 'buy' ? '#10b981' : '#ef4444', 'SAR': signal.type === 'buy' ? '#059669' : '#dc2626', 'DMI': signal.type === 'buy' ? '#4d6bfe' : '#ec4899', 'MA': signal.type === 'buy' ? '#f97316' : '#3b82f6', '均线': signal.type === 'buy' ? '#f97316' : '#3b82f6', 'OBV': signal.type === 'buy' ? '#22c55e' : '#ef4444' }; for (const [key, color] of Object.entries(colors)) { if (signal.indicator.includes(key)) return color }; return signal.type === 'buy' ? '#22c55e' : '#ef4444' }
  function filterSignalsByIndicators() { if (sigs.value.length === 0) return []; if (enabledStrategies.value.length > 0) { return sigs.value.filter(sig => enabledStrategies.value.includes(sig.strategy)) }; return sigs.value }
  function shortIndicator(text) { if (!text) return ''; const map = { 'MACD金叉': 'MACD金', 'MACD死叉': 'MACD死', 'KDJ低位金叉': 'KDJ金', 'KDJ高位死叉': 'KDJ死', 'MA5上穿MA20': 'MA金叉', 'MA5下穿MA20': 'MA死叉', '均线多头排列': '多头排列', '均线空头排列': '空头排列', 'EMA趋势带多头': 'EMA多头', 'EMA趋势带空头': 'EMA空头', 'RSI超卖': 'RSI超卖', 'RSI超买': 'RSI超买', '触及布林下轨': 'BOLL下轨', '触及布林上轨': 'BOLL上轨', '布林收窄突破': 'BOLL窄突', '早晨之星': '早晨之星', '黄昏之星': '黄昏之星', '看涨吞没': '看涨吞没', '看跌吞没': '看跌吞没', '上涨十字星': '十字星↓', '下跌十字星': '十字星↑', '放量上涨': '放量↑', '放量下跌': '放量↓', '量价齐升': '量价↑', '缩量回调至均线': '缩量回调', '突破20日高点': '突破压力', '跌破20日低点': '跌破支撑', 'MACD底背离': 'MACD底背', 'MACD顶背离': 'MACD顶背', 'RSI底背离': 'RSI底背', 'RSI顶背离': 'RSI顶背', '三重确认买入': '三重买', '三重确认卖出': '三重卖', '动量共振买入': '动量买', '动量共振卖出': '动量卖', '回踩MA20支撑': '回踩支撑', '向上跳空': '跳空↑', '向下跳空': '跳空↓', '双底突破颈线': '双底突破' }; if (map[text]) return map[text]; if (text.includes('RSI超卖')) return 'RSI超卖'; if (text.includes('RSI超买')) return 'RSI超买'; return text.length > 6 ? text.slice(0, 6) : text }

  // ── 图表初始化（多pane一体化） ──
  const PANE_H = { vol: 130, macd: 180, kdj: 180, rsi: 160, cci: 180, wr: 160, dmi: 180, obv: 180 }
  const viewH = ref(typeof window !== 'undefined' ? window.innerHeight : 900)
  function onViewResize() { viewH.value = window.innerHeight }
  function mainPaneFactor() { return Math.max(480, viewH.value - 190) }
  const chartAreaHeight = computed(() => { let h = mainPaneFactor(); for (const key of Object.keys(PANE_H)) { if (key !== 'vol' && activeIndicators.value.includes(key)) h += PANE_H[key] }; return h })
  watch(chartAreaHeight, (h) => { if (!chart || !chartRef.value) return; try { const panes = chart.panes(); if (panes.length > 0) panes[0].setStretchFactor(mainPaneFactor()) } catch (e) {}; try { chart.resize(chartRef.value.clientWidth, h) } catch (e) {} })

  const paneStates = {}
  function ensurePaneState(key) { if (!paneStates[key]) paneStates[key] = { ready: false, series: [], paneIndex: -1, setData: null, clearData: null }; return paneStates[key] }
  let nextFreePaneIdx = 1
  function nextFreePaneIndex() { while (true) { const used = Object.values(paneStates).some(s => s.ready && s.paneIndex === nextFreePaneIdx); if (!used) return nextFreePaneIdx++; nextFreePaneIdx++ } }
  function setPaneStretch(idx, factor) { try { const panes = chart.panes(); if (panes.length > idx) panes[idx].setStretchFactor(factor) } catch (e) {} }
  function syncPaneRemoval() { const closed = Object.values(paneStates).filter(s => s.ready && !isPaneActive(s)); closed.sort((a, b) => b.paneIndex - a.paneIndex); for (const s of closed) { try { s.clearData() } catch (e) {}; for (const ser of s.series) { try { chart.removeSeries(ser) } catch (e) {} }; s.series = []; if (s.paneIndex > 0) { try { chart.removePane(s.paneIndex) } catch (e) {} } /* DM-111: pane 0 是主图，volume 内嵌其中不可删 */; s.ready = false; s.paneIndex = -1 }; nextFreePaneIdx = 1 }
  function isPaneActive(state) { const key = Object.keys(paneStates).find(k => paneStates[k] === state); return key ? activeIndicators.value.includes(key) : false }

  function setupMacdPane(state) { const idx = nextFreePaneIndex(); macdMacdSeries = chart.addSeries(LineSeries, { color: '#3b82f6', lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, idx); macdSignalSeries = chart.addSeries(LineSeries, { color: '#f97316', lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, idx); macdHistSeries = chart.addSeries(HistogramSeries, { color: 'var(--text2)', priceLineVisible: false, lastValueVisible: false }, idx); macdHistSeries.createPriceLine({ price: 0, color: 'rgba(100,116,139,0.4)', lineWidth: 1, lineStyle: 2, axisLabelVisible: false }); state.series = [macdMacdSeries, macdSignalSeries, macdHistSeries]; state.paneIndex = idx; state.setData = (data) => { const len = data.length; const a = [], s = [], h = []; for (let i = 0; i < len; i++) { const t = formatTime(data[i].time); if (data[i].macd != null) a.push({ time: t, value: data[i].macd }); if (data[i].macd_signal != null) s.push({ time: t, value: data[i].macd_signal }); if (data[i].macd_hist != null) h.push({ time: t, value: data[i].macd_hist, color: data[i].macd_hist >= 0 ? 'rgba(239,68,68,.5)' : 'rgba(34,197,94,.5)' }) }; macdMacdSeries.setData(a); macdSignalSeries.setData(s); macdHistSeries.setData(h) }; state.clearData = () => { macdMacdSeries.setData([]); macdSignalSeries.setData([]); macdHistSeries.setData([]) }; setPaneStretch(idx, PANE_H.macd) }
  function setupKdjPane(state) { const idx = nextFreePaneIndex(); const fixed = { priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }) }; kSeries = chart.addSeries(LineSeries, { color: '#3b82f6', lineWidth: 2, ...fixed }, idx); dSeries = chart.addSeries(LineSeries, { color: '#f97316', lineWidth: 2, ...fixed }, idx); jSeries = chart.addSeries(LineSeries, { color: '#ef4444', lineWidth: 2, ...fixed }, idx); kSeries.createPriceLine({ price: 80, color: 'rgba(100,116,139,0.4)', lineWidth: 1, lineStyle: 2, axisLabelVisible: false }); kSeries.createPriceLine({ price: 20, color: 'rgba(100,116,139,0.4)', lineWidth: 1, lineStyle: 2, axisLabelVisible: false }); state.series = [kSeries, dSeries, jSeries]; state.paneIndex = idx; state.setData = (data) => { const len = data.length; const a = [], b = [], c = []; for (let i = 0; i < len; i++) { const t = formatTime(data[i].time); if (data[i].k != null) a.push({ time: t, value: data[i].k }); if (data[i].d != null) b.push({ time: t, value: data[i].d }); if (data[i].j != null) c.push({ time: t, value: data[i].j }) }; kSeries.setData(a); dSeries.setData(b); jSeries.setData(c) }; state.clearData = () => { kSeries.setData([]); dSeries.setData([]); jSeries.setData([]) }; setPaneStretch(idx, PANE_H.kdj) }
  function setupRsiPane(state) { const idx = nextFreePaneIndex(); rsiSeries = chart.addSeries(LineSeries, { color: '#8b5cf6', lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }) }, idx); rsiSeries.createPriceLine({ price: 70, color: 'rgba(100,116,139,0.5)', lineWidth: 1, lineStyle: 2, axisLabelVisible: false }); rsiSeries.createPriceLine({ price: 30, color: 'rgba(100,116,139,0.5)', lineWidth: 1, lineStyle: 2, axisLabelVisible: false }); state.series = [rsiSeries]; state.paneIndex = idx; state.setData = (data) => { const a = []; for (let i = 0; i < data.length; i++) { if (data[i].rsi != null) a.push({ time: formatTime(data[i].time), value: data[i].rsi }) }; rsiSeries.setData(a) }; state.clearData = () => { rsiSeries.setData([]) }; setPaneStretch(idx, PANE_H.rsi) }
  function setupCciPane(state) { const idx = nextFreePaneIndex(); cciSeries = chart.addSeries(LineSeries, { color: '#6d8cff', lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, idx); cciSeries.createPriceLine({ price: 100, color: 'rgba(100,116,139,0.4)', lineWidth: 1, lineStyle: 2, axisLabelVisible: false }); cciSeries.createPriceLine({ price: -100, color: 'rgba(100,116,139,0.4)', lineWidth: 1, lineStyle: 2, axisLabelVisible: false }); state.series = [cciSeries]; state.paneIndex = idx; state.setData = (data) => { const a = []; for (let i = 0; i < data.length; i++) { if (data[i].cci != null) a.push({ time: formatTime(data[i].time), value: data[i].cci }) }; cciSeries.setData(a) }; state.clearData = () => { cciSeries.setData([]) }; setPaneStretch(idx, PANE_H.cci) }
  function setupWrPane(state) { const idx = nextFreePaneIndex(); wrSeries = chart.addSeries(LineSeries, { color: '#f59e0b', lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false, autoscaleInfoProvider: () => ({ priceRange: { minValue: 0, maxValue: 100 } }) }, idx); wrSeries.createPriceLine({ price: 80, color: 'rgba(100,116,139,0.4)', lineWidth: 1, lineStyle: 2, axisLabelVisible: false }); wrSeries.createPriceLine({ price: 20, color: 'rgba(100,116,139,0.4)', lineWidth: 1, lineStyle: 2, axisLabelVisible: false }); state.series = [wrSeries]; state.paneIndex = idx; state.setData = (data) => { const a = []; for (let i = 0; i < data.length; i++) { if (data[i].wr14 != null) a.push({ time: formatTime(data[i].time), value: data[i].wr14 }) }; wrSeries.setData(a) }; state.clearData = () => { wrSeries.setData([]) }; setPaneStretch(idx, PANE_H.wr) }
  function setupDmiPane(state) { const idx = nextFreePaneIndex(); dmiPlusSeries = chart.addSeries(LineSeries, { color: '#22c55e', lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, idx); dmiMinusSeries = chart.addSeries(LineSeries, { color: '#ef4444', lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, idx); dmiAdxSeries = chart.addSeries(LineSeries, { color: '#3b82f6', lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, idx); state.series = [dmiPlusSeries, dmiMinusSeries, dmiAdxSeries]; state.paneIndex = idx; state.setData = (data) => { const len = data.length; const a = [], b = [], c = []; for (let i = 0; i < len; i++) { const t = formatTime(data[i].time); if (data[i].plus_di != null) a.push({ time: t, value: data[i].plus_di }); if (data[i].minus_di != null) b.push({ time: t, value: data[i].minus_di }); if (data[i].adx != null) c.push({ time: t, value: data[i].adx }) }; dmiPlusSeries.setData(a); dmiMinusSeries.setData(b); dmiAdxSeries.setData(c) }; state.clearData = () => { dmiPlusSeries.setData([]); dmiMinusSeries.setData([]); dmiAdxSeries.setData([]) }; setPaneStretch(idx, PANE_H.dmi) }
  function setupObvPane(state) { const idx = nextFreePaneIndex(); obvSeries = chart.addSeries(LineSeries, { color: '#4d6bfe', lineWidth: 2, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }, idx); state.series = [obvSeries]; state.paneIndex = idx; state.setData = (data) => { const a = []; for (let i = 0; i < data.length; i++) { if (data[i].obv != null) a.push({ time: formatTime(data[i].time), value: data[i].obv }) }; obvSeries.setData(a) }; state.clearData = () => { obvSeries.setData([]) }; setPaneStretch(idx, PANE_H.obv) }
  function setupVolPane(state) {
    // DM-111：成交量内嵌主图底部（同一 pane，overlay scale，不可拖拽调节），
    // 不再单独占一个 pane 框。K线 right scale 占上部，volume scale 占下部。
    const volColors = getVolumeColors()
    vSeries = chart.addSeries(HistogramSeries, {
      priceFormat: { type: 'volume' },
      priceLineVisible: false,
      lastValueVisible: false,
      priceScaleId: 'volume',
    })  // 不传 pane index → 默认 pane 0（主图）
    try { chart.priceScale('volume').applyOptions({ scaleMargins: { top: 0.74, bottom: 0.04 } }) } catch (e) {}
    state.series = [vSeries]
    state.paneIndex = 0
    state.setData = (data) => {
      const len = data.length
      const arr = new Array(len)
      for (let i = 0; i < len; i++) {
        arr[i] = { time: formatTime(data[i].time), value: data[i].volume, color: data[i].close >= data[i].open ? volColors.up : volColors.down }
      }
      vSeries.setData(arr)
    }
    state.clearData = () => { if (vSeries) vSeries.setData([]) }
    // volume 内嵌主图：无独立 pane，不 setStretch
  }
  const PANE_SETUPS = { vol: setupVolPane, macd: setupMacdPane, kdj: setupKdjPane, rsi: setupRsiPane, cci: setupCciPane, wr: setupWrPane, dmi: setupDmiPane, obv: setupObvPane }
  const PANE_KEYS = ['vol', 'macd', 'kdj', 'rsi', 'cci', 'wr', 'dmi', 'obv']
  function renderPanes() { if (!chart || !klData.value.length) return; const data = klData.value; for (const key of PANE_KEYS) { const on = activeIndicators.value.includes(key); if (!on) continue; const state = ensurePaneState(key); if (!state.ready) { PANE_SETUPS[key](state); state.ready = true }; state.setData(data) }; syncPaneRemoval() }

  function renderAll() {
    if (!chart || !klData.value.length) return
    const data = klData.value, len = data.length
    const candleArr = new Array(len)
    klineMap = {}; signalMap = {}
    for (let i = 0; i < len; i++) { const d = data[i]; const t = formatTime(d.time); candleArr[i] = { time: t, open: d.open, high: d.high, low: d.low, close: d.close }; klineMap[t] = d }
    for (const s of sigs.value) { const t = formatTime(s.date); if (!signalMap[t]) signalMap[t] = s }
    try { cSeries.setData(candleArr); renderMarkers(); refreshIndicators(); chart.timeScale().fitContent(); renderPanes() } catch (e) { console.error('[Kline] 图表渲染异常:', e); try { chart.timeScale().fitContent() } catch (e2) {} }
  }

  let _allMarkers = [], _markerTimer = null, _renderMarkersTimer = null, _closeHistoryOnDocClick = null
  function renderMarkers() {
    if (!markersInstance || !chart) { if (!_renderMarkersTimer) _renderMarkersTimer = setTimeout(() => { _renderMarkersTimer = null; renderMarkers() }, 100); return }
    _allMarkers = sigs.value.map(s => ({ time: formatTime(s.date), position: s.type === 'buy' ? 'belowBar' : 'aboveBar', color: s.type === 'buy' ? '#16a34a' : '#dc2626', shape: s.type === 'buy' ? 'arrowUp' : 'arrowDown', text: shortIndicator(s.indicator), size: 3, textColor: s.type === 'buy' ? '#15803d' : '#b91c1c' }))
    _allMarkers.sort((a, b) => a.time < b.time ? -1 : a.time > b.time ? 1 : 0)
    _updateVisibleMarkers()
  }

  // ── 缠论叠加 ──
  const showChan = ref(false)
  const chanData = ref(null)
  const chanSummary = computed(() => { const d = chanData.value; if (!d || d.error) return ''; const bi = (d.bi || []).length, zs = (d.zs || []).length, bsp = (d.bsp || []).length, fx = (d.fractals || []).length, bc = (d.beichi || []).length; if (!bi && !zs && !bsp) return ''; return `${bi}笔/${fx}分型 ${zs}中枢 ${bsp}买卖点 ${bc}背驰` })
  let chanBiSeries = null, chanZsHigh = null, chanZsLow = null, chanSegSeries = null, chanSegZsHigh = null, chanSegZsLow = null
  const chanLoading = ref(false)  // DM-121：原 let 普通变量——computed chanTitle 读 .value 恒 undefined，"缠论计算中"永不显示，计算中可重复开关
  let _chanAttachedChart = null, _chanMarkers = []
  let chanRectPrimitive = null, _chanRectAttached = null
  let chanMarkersPrimitive = null, _chanMarkersAttached = null

  class ChanRectsRenderer { constructor(rects, getChart, getSeries) { this._rects = rects; this._getChart = getChart; this._getSeries = getSeries } draw(target) { drawChanRects(target, this._rects, this._getChart(), this._getSeries()) } update() {} }
  class ChanRectsPaneView { constructor(rects, getChart, getSeries) { this._rects = rects; this._getChart = getChart; this._getSeries = getSeries; this._renderer = new ChanRectsRenderer(rects, getChart, getSeries) } renderer() { return this._renderer } zOrder() { return 'bottom' } }
  class ChanRectsPrimitive { constructor(rects, getChart, getSeries) { this._rects = rects; this._views = [new ChanRectsPaneView(rects, getChart, getSeries)]; this._getChart = getChart } paneViews() { return this._views } updateAllViews() {} requestUpdate() { this._getChart()?.requestUpdate?.() } detached() {} }
  function ensureChanRectPrimitive() { if (!cSeries || !chart) return; if (chanRectPrimitive && _chanRectAttached === cSeries) return; if (chanRectPrimitive && _chanRectAttached) { try { _chanRectAttached.detachPrimitive(chanRectPrimitive) } catch (e) {} }; const rects = []; chanRectPrimitive = new ChanRectsPrimitive(rects, () => chart, () => cSeries); try { cSeries.attachPrimitive(chanRectPrimitive); _chanRectAttached = cSeries } catch (e) { console.error('[缠论] 中枢矩形块创建失败:', e) } }
  function drawChanRects(target, rects, ch, cs) { if (!rects.length || !ch || !cs) return; try { target.useBitmapCoordinateSpace(scope => { const { context, horizontalPixelRatio, verticalPixelRatio } = scope; const ts = ch.timeScale(); for (const r of rects) { if (r.begin_time == null || r.end_time == null) continue; const x1 = ts.timeToCoordinate(r.begin_time), x2 = ts.timeToCoordinate(r.end_time); if (x1 == null || x2 == null) continue; const yT = cs.priceToCoordinate(r.high), yB = cs.priceToCoordinate(r.low); if (yT == null || yB == null) continue; const left = Math.min(x1, x2) * horizontalPixelRatio, width = Math.abs(x2 - x1) * horizontalPixelRatio; const top = Math.min(yT, yB) * verticalPixelRatio, height = Math.max(1, Math.abs(yT - yB) * verticalPixelRatio); context.fillStyle = r.fill; context.fillRect(left, top, width, height); context.strokeStyle = r.color; context.lineWidth = 1; context.strokeRect(left + 0.5, top + 0.5, width - 1, height - 1) } }) } catch (e) {} }
  function setChanRects() { if (!chanRectPrimitive || !_chanRectAttached) return; const rects = chanRectPrimitive._rects; rects.length = 0; const d = chanData.value; for (const z of (d?.zs || [])) { if (!z || z.begin_time == null || z.end_time == null) continue; rects.push({ begin_time: z.begin_time, end_time: z.end_time, high: z.high, low: z.low, color: 'rgba(245,158,11,0.9)', fill: 'rgba(245,158,11,0.10)' }) }; for (const z of (d?.seg_zs || [])) { if (!z || z.begin_time == null || z.end_time == null) continue; rects.push({ begin_time: z.begin_time, end_time: z.end_time, high: z.high, low: z.low, color: 'rgba(139,92,246,0.9)', fill: 'rgba(139,92,246,0.12)' }) }; chart?.requestUpdate?.() }

  class ChanMarkersRenderer { constructor(items, getChart, getSeries) { this._items = items; this._getChart = getChart; this._getSeries = getSeries } draw(target) { drawChanMarkers(target, this._items, this._getChart(), this._getSeries()) } update() {} }
  class ChanMarkersPaneView { constructor(items, getChart, getSeries) { this._items = items; this._getChart = getChart; this._getSeries = getSeries; this._renderer = new ChanMarkersRenderer(items, getChart, getSeries) } renderer() { return this._renderer } zOrder() { return 'top' } }
  class ChanMarkersPrimitive { constructor(items, getChart, getSeries) { this._items = items; this._views = [new ChanMarkersPaneView(items, getChart, getSeries)]; this._getChart = getChart } paneViews() { return this._views } updateAllViews() {} requestUpdate() { this._getChart()?.requestUpdate?.() } detached() {} }
  function ensureChanMarkersPrimitive() { if (!cSeries || !chart) return; if (chanMarkersPrimitive && _chanMarkersAttached === cSeries) return; if (chanMarkersPrimitive && _chanMarkersAttached) { try { _chanMarkersAttached.detachPrimitive(chanMarkersPrimitive) } catch (e) {} }; chanMarkersPrimitive = new ChanMarkersPrimitive([], () => chart, () => cSeries); try { cSeries.attachPrimitive(chanMarkersPrimitive); _chanMarkersAttached = cSeries } catch (e) { console.error('[缠论] 标记 primitive 创建失败:', e) } }
  function drawChanMarkers(target, items, ch, cs) { if (!items.length || !ch || !cs) return; try { target.useBitmapCoordinateSpace(scope => { const { context: ctx, horizontalPixelRatio: hpr, verticalPixelRatio: vpr } = scope; const ts = ch.timeScale(); const prio = m => { const t = String(m.text || ''); if (t.startsWith('线')) return 3; if (/[买买卖]/.test(t) && !/背驰/.test(t)) return 2.5; if (/背驰/.test(t)) return 2; return 1 }; const ordered = [...items].sort((a, b) => prio(b) - prio(a)); const placed = []; for (const m of ordered) { const x = ts.timeToCoordinate(m.time); if (x == null) continue; const y = cs.priceToCoordinate(m._price); if (y == null || !isFinite(y)) continue; const above = m.position === 'aboveBar'; const iconY = (above ? y - 16 : y + 16) * vpr, textY = (above ? y - 30 : y + 30) * vpr; ctx.fillStyle = m.color; if (m.shape === 'circle') { ctx.beginPath(); ctx.arc(x * hpr, iconY, 5 * hpr, 0, Math.PI * 2); ctx.fill() } else if (m.shape === 'square') { ctx.fillRect(x * hpr - 5 * hpr, iconY - 5 * vpr, 10 * hpr, 10 * vpr) } else if (m.shape === 'arrowUp') { ctx.beginPath(); ctx.moveTo(x * hpr, iconY); ctx.lineTo(x * hpr - 6 * hpr, iconY + 10 * vpr); ctx.lineTo(x * hpr + 6 * hpr, iconY + 10 * vpr); ctx.closePath(); ctx.fill() } else if (m.shape === 'arrowDown') { ctx.beginPath(); ctx.moveTo(x * hpr, iconY); ctx.lineTo(x * hpr - 6 * hpr, iconY - 10 * vpr); ctx.lineTo(x * hpr + 6 * hpr, iconY - 10 * vpr); ctx.closePath(); ctx.fill() }; if (m.text) { ctx.font = `bold ${13 * hpr}px system-ui, -apple-system, "Microsoft YaHei", sans-serif`; const tw = ctx.measureText(m.text).width; const box = { l: x * hpr - tw / 2 - 3, r: x * hpr + tw / 2 + 3, t: textY - 9, b: textY + 9 }; const overlap = placed.some(p => box.l < p.r && box.r > p.l && box.t < p.b && box.b > p.t); if (overlap) continue; placed.push(box); ctx.fillStyle = m.textColor || m.color; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText(m.text, x * hpr, textY) } } }) } catch (e) {} }
  function setChanMarkers() { if (!chanMarkersPrimitive || !_chanMarkersAttached) return; chanMarkersPrimitive._items.length = 0; for (const m of _chanMarkers) chanMarkersPrimitive._items.push(m); chart?.requestUpdate?.() }

  function isIndexCode(c) { const s = String(c || ''); return /^(sh00\d{4}|sz399\d{3})$/.test(s) }
  const chanTitle = computed(() => { if (isIndexCode(stockCode.value)) return '缠论暂不支持指数'; if (chartMode.value === 'intraday') return '缠论仅支持 K线周期'; if (chanLoading.value) return '缠论计算中...'; return '缠论结构：笔/中枢/买卖点（算法自动计算）' })
  function toggleChan() { if (chartMode.value !== 'kline') { showToast('缠论仅支持 K线周期（分时模式不可用）', 'warning'); return }; if (isIndexCode(stockCode.value)) { showToast('缠论暂不支持指数（K线/指标/AI分析可用）', 'warning'); return }; showChan.value = !showChan.value; try { localStorage.setItem('kline_show_chan', showChan.value ? '1' : '0') } catch (e) {}; if (showChan.value) { if (chanData.value) renderChan(); else loadChan() } else { clearChan() } }
  let _chanSeq = 0  // DM-117：缠论请求序号——快速切股/自动刷新时旧响应丢弃，防旧股笔/中枢覆盖新股
  // DM-122：K线缓存时效判断——跨日（缓存数据日期非今天）或盘中（缓存标记 trading_hours）且超 60s 视为不可用，
  // 强制走网络重拉。原 6h TTL 让盘中命中数小时前缓存，"最新价"与自选/AI/交易页实时价矛盾
  // T287b：日期门补「最近一个交易日」档 —— 开盘前 / 周末 / 假期，源返回的 data_date 天然是上一交易日，
  //   `cd === today` 恒假 ⇒ 日线 6h TTL 在这些时段完全不生效（实测 2026-10-20 04:39 data_date=2026-10-19，
  //   reload 仍重拉 5880 根）。规则：
  //   · 本机处于交易时段（工作日 09:30~15:05）⇒ **只认今天**（盘中可能出现当日新 bar，绝不拿昨天的图冒充）；
  //   · 非交易时段 ⇒ 也接受「与本机上次成功加载看到的行情日一致」的缓存（此时源也只能给这一天）。
  function _inTradingSession(now) {
    const wd = now.getDay()
    if (wd === 0 || wd === 6) return false
    const m = now.getHours() * 60 + now.getMinutes()
    return m >= 9 * 60 + 30 && m <= 15 * 60 + 5
  }
  function _lastMarketDate() { try { return localStorage.getItem('kline_last_market_date') || '' } catch (e) { return '' } }
  function _rememberMarketDate(v) {
    try { if (v) localStorage.setItem('kline_last_market_date', String(v)) } catch (e) {}
  }
  function _isCacheUsable(cached) {
    if (!cached || !cached.data) return false
    const d = cached.data
    if (!d.kline || !d.kline.length) return false
    const cd = d.data_date || String(d.kline[d.kline.length - 1].time || '').slice(0, 10)
    const now = new Date(), p = n => String(n).padStart(2, '0')
    const today = `${now.getFullYear()}-${p(now.getMonth() + 1)}-${p(now.getDate())}`
    if (cd !== today) {
      const sameAsLastMarketDay = !!cd && cd === _lastMarketDate()
      const ins = _inTradingSession(now)
      if (!sameAsLastMarketDay || ins) return false
    }
    if (d.trading_hours && (cached.ageMs || 0) > 60000) return false
    return true
  }
  async function loadChan(silent = false, force = false) { if (!stockCode.value) return;
    // T703：缠论基于 A 股日线中枢/笔段实现，商品（含 24h 交易的外盘）不适用 ⇒ 明确说明而不是发一个必失败的请求
    if (_isCommodityCode(stockCode.value)) { chanLoading.value = false; if (!silent) showToast('商品的缠论结构识别暂未适配（股票专有），可改用 MA/MACD/BOLL 等指标', 'info'); return } if (chartMode.value !== 'kline') { chanLoading.value = false; return }; const mySeq = ++_chanSeq; chanLoading.value = true; const ctrl = new AbortController(); const timer = setTimeout(() => ctrl.abort(), 60000); try { const nc = force ? '&nc=1' : ''; const res = await fetch(`/api/kline/chan?code=${stockCode.value}&ktype=${ktype.value}${nc}`, { signal: ctrl.signal }); let d = null; try { d = await res.json() } catch (pe) { if (res.ok) throw pe }; if (mySeq !== _chanSeq) return; if (!res.ok) { if (!silent) showToast(apiErrHint(attachHttpStatus(d, res.status), '缠论数据加载失败'), 'error'); return }; if (d && d.error) { if (!silent) showToast(d.error, 'warning'); return }; chanData.value = d; renderChan(); if (silent) return; const nbi = (d.bi || []).length, nzs = (d.zs || []).length, nbsp = (d.bsp || []).length; if (nbi + nzs + nbsp > 0) { showToast(`缠论完成：${nbi}笔 ${nzs}中枢 ${nbsp}买卖点`, 'success') } else { showToast('缠论完成：当前区间未识别出有效结构', 'info') } } catch (e) { if (mySeq !== _chanSeq) return; if (!silent) { if (e.name === 'AbortError') showToast('缠论计算超时(60s)，请稍后重试', 'error'); else showToast('缠论数据加载失败', 'error') } } finally { clearTimeout(timer); if (mySeq === _chanSeq) chanLoading.value = false } }
  function ensureChanSeries() { if (!chart) return; if (chanBiSeries && _chanAttachedChart === chart) return; if (chanBiSeries && _chanAttachedChart) { try { _chanAttachedChart.removeSeries(chanBiSeries) } catch (e) {}; try { _chanAttachedChart.removeSeries(chanZsHigh) } catch (e) {}; try { _chanAttachedChart.removeSeries(chanZsLow) } catch (e) {}; try { _chanAttachedChart.removeSeries(chanSegSeries) } catch (e) {}; try { _chanAttachedChart.removeSeries(chanSegZsHigh) } catch (e) {}; try { _chanAttachedChart.removeSeries(chanSegZsLow) } catch (e) {} }; chanBiSeries = null; chanZsHigh = null; chanZsLow = null; chanSegSeries = null; chanSegZsHigh = null; chanSegZsLow = null; const common = { lineWidth: 1, crosshairMarkerVisible: false, priceLineVisible: false, lastValueVisible: false }; try { chanBiSeries = chart.addSeries(LineSeries, { color: '#0ea5e9', lineStyle: 0, ...common }); chanZsHigh = chart.addSeries(LineSeries, { color: '#ec4899', lineStyle: 2, ...common }); chanZsLow = chart.addSeries(LineSeries, { color: '#ec4899', lineStyle: 2, ...common }); chanSegSeries = chart.addSeries(LineSeries, { color: '#10b981', lineWidth: 2, lineStyle: 0, ...common }); chanSegZsHigh = chart.addSeries(LineSeries, { color: '#8b5cf6', lineWidth: 2, lineStyle: 2, ...common }); chanSegZsLow = chart.addSeries(LineSeries, { color: '#8b5cf6', lineWidth: 2, lineStyle: 2, ...common }); _chanAttachedChart = chart } catch (e) { console.error('[缠论] 创建 series 失败:', e) } }
  function renderChan() { const d = chanData.value; if (!d || !chart) return; ensureChanSeries(); if (!chanBiSeries) return; ensureChanRectPrimitive(); ensureChanMarkersPrimitive(); try { const m = new Map(); for (const b of (d.bi || [])) { if (!b || b.start_time == null || b.end_time == null) continue; m.set(b.start_time, b.start); m.set(b.end_time, b.end) }; const pts = Array.from(m.entries()).sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0).map(([time, value]) => ({ time, value })); chanBiSeries.setData(pts) } catch (e) { console.error('[缠论] 笔数据失败:', e) }; try { const hm = new Map(), lm = new Map(); for (const z of (d.zs || [])) { if (!z || z.begin_time == null || z.end_time == null) continue; hm.set(z.begin_time, z.high); hm.set(z.end_time, z.high); lm.set(z.begin_time, z.low); lm.set(z.end_time, z.low) }; const toPts = entries => Array.from(entries).sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0).map(([time, value]) => ({ time, value })); chanZsHigh.setData(toPts(hm)); chanZsLow.setData(toPts(lm)) } catch (e) { console.error('[缠论] 中枢数据失败:', e) }; if (chanSegSeries) { try { const m = new Map(); for (const s of (d.segments || [])) { if (!s || s.start_time == null || s.end_time == null) continue; m.set(s.start_time, s.start); m.set(s.end_time, s.end) }; const pts = Array.from(m.entries()).sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0).map(([time, value]) => ({ time, value })); chanSegSeries.setData(pts) } catch (e) { console.error('[缠论] 线段数据失败:', e) } }; if (chanSegZsHigh && chanSegZsLow) { try { const hm = new Map(), lm = new Map(); for (const z of (d.seg_zs || [])) { if (!z || z.begin_time == null || z.end_time == null) continue; hm.set(z.begin_time, z.high); hm.set(z.end_time, z.high); lm.set(z.begin_time, z.low); lm.set(z.end_time, z.low) }; const toPts = entries => Array.from(entries).sort((a, b) => a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0).map(([time, value]) => ({ time, value })); chanSegZsHigh.setData(toPts(hm)); chanSegZsLow.setData(toPts(lm)) } catch (e) { console.error('[缠论] 线段中枢数据失败:', e) } }; setChanRects(); _chanMarkers = (d.bsp || []).map(b => { const s = b.is_sure !== false; return { time: b.time, _price: b.price, position: b.buy ? 'belowBar' : 'aboveBar', color: s ? (b.buy ? '#ef4444' : '#22c55e') : (b.buy ? '#fca5a5' : '#86efac'), shape: s ? (b.buy ? 'arrowUp' : 'arrowDown') : 'circle', text: s ? b.label : b.label + '?', size: s ? 3 : 2, textColor: s ? (b.buy ? '#dc2626' : '#16a34a') : '#94a3b8' } }); _chanMarkers = _chanMarkers.concat((d.seg_bsp || []).map(b => { const s = b.is_sure !== false; return { time: b.time, _price: b.price, position: b.buy ? 'belowBar' : 'aboveBar', color: s ? (b.buy ? '#ef4444' : '#22c55e') : (b.buy ? '#fca5a5' : '#86efac'), shape: s ? 'square' : 'circle', text: '线' + b.label + (s ? '' : '?'), size: s ? 3 : 2, textColor: s ? (b.buy ? '#dc2626' : '#16a34a') : '#94a3b8' } })); _chanMarkers = _chanMarkers.concat((d.fractals || []).map(f => ({ time: f.time, _price: f.price, position: f.type === 'top' ? 'aboveBar' : 'belowBar', color: f.type === 'top' ? '#f97316' : '#06b6d4', shape: 'circle', text: f.type === 'top' ? '顶' : '底', size: 2, textColor: f.type === 'top' ? '#ea580c' : '#0891b2' }))); _chanMarkers = _chanMarkers.concat((d.beichi || []).map(bc => { const seg = bc.level === 'seg'; return { time: bc.time, _price: bc.price, position: bc.type === 'top' ? 'aboveBar' : 'belowBar', color: seg ? (bc.type === 'top' ? '#f59e0b' : '#c026d3') : (bc.type === 'top' ? '#eab308' : '#a855f7'), shape: bc.type === 'top' ? 'arrowDown' : 'arrowUp', text: (seg ? '线段' : '') + (bc.type === 'top' ? '顶背驰' : '底背驰'), size: seg ? 3 : 2, textColor: seg ? (bc.type === 'top' ? '#d97706' : '#a21caf') : (bc.type === 'top' ? '#ca8a04' : '#9333ea') } })); setChanMarkers(); renderMarkers() }
  function clearChan() { _chanMarkers = []; if (chanRectPrimitive && _chanRectAttached) { try { _chanRectAttached.detachPrimitive(chanRectPrimitive) } catch (e) {} }; chanRectPrimitive = null; _chanRectAttached = null; if (chanMarkersPrimitive && _chanMarkersAttached) { try { _chanMarkersAttached.detachPrimitive(chanMarkersPrimitive) } catch (e) {} }; chanMarkersPrimitive = null; _chanMarkersAttached = null; if (chanBiSeries && _chanAttachedChart) { try { _chanAttachedChart.removeSeries(chanBiSeries) } catch (e) {}; try { _chanAttachedChart.removeSeries(chanZsHigh) } catch (e) {}; try { _chanAttachedChart.removeSeries(chanZsLow) } catch (e) {}; try { _chanAttachedChart.removeSeries(chanSegSeries) } catch (e) {}; try { _chanAttachedChart.removeSeries(chanSegZsHigh) } catch (e) {}; try { _chanAttachedChart.removeSeries(chanSegZsLow) } catch (e) {} }; chanBiSeries = null; chanZsHigh = null; chanZsLow = null; chanSegSeries = null; chanSegZsHigh = null; chanSegZsLow = null; _chanAttachedChart = null; chart?.requestUpdate?.(); renderMarkers() }

  function _updateVisibleMarkers() { if (!markersInstance || !_allMarkers.length) return; try { const range = chart.timeScale().getVisibleLogicalRange(); if (!range) { markersInstance.setMarkers(_allMarkers.slice(-80)); return }; const data = klData.value; const from = Math.max(0, Math.floor(range.from) - 10), to = Math.min(data.length - 1, Math.ceil(range.to) + 10); if (!data[from] || !data[to]) { markersInstance.setMarkers(_allMarkers.slice(-80)); return }; const startTime = formatTime(data[from].time), endTime = formatTime(data[to].time); const visible = _allMarkers.filter(m => m.time >= startTime && m.time <= endTime); markersInstance.setMarkers(visible.length > 0 ? visible : _allMarkers.slice(-20)) } catch(e) { markersInstance.setMarkers(_allMarkers.slice(-80)) } }
  // ── 自定义均线 ──
  const customMaPeriods = ref([])
  const customMaPeriod = ref(0)
  let customMaSeries = {}
  try { customMaPeriods.value = JSON.parse(localStorage.getItem('kline_custom_ma') || '[]') || [] } catch (e) { customMaPeriods.value = [] }
  function _persistCustomMa() { try { localStorage.setItem('kline_custom_ma', JSON.stringify(customMaPeriods.value)) } catch (e) {} }
  function applyCustomMa() { const p = Number(customMaPeriod.value); if (!p || p < 1 || p > 500) { showToast('请输入有效周期（1-500）', 'warning'); return }; if (customMaPeriods.value.includes(p)) { showToast('该周期已存在', 'info'); return }; customMaPeriods.value.push(p); customMaPeriod.value = 0; _persistCustomMa(); refreshCustomMa(); showToast(`已添加 MA${p}`, 'success') }
  function removeCustomMa(p) { customMaPeriods.value = customMaPeriods.value.filter(x => x !== p); _persistCustomMa(); if (customMaSeries[p] && chart) { try { chart.removeSeries(customMaSeries[p]) } catch (e) {} }; delete customMaSeries[p] }
  function refreshCustomMa() { if (!chart || !klData.value.length) return; const closes = klData.value.map(d => Number(d.close) || 0); for (const p of customMaPeriods.value) { if (!customMaSeries[p] || !customMaSeries[p]._attached) { try { customMaSeries[p] = chart.addSeries(LineSeries, { color: '#8b5cf6', lineWidth: 1, priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false }) } catch (e) { console.warn('[Kline] 自定义均线创建失败:', e && e.message); continue } }; const pts = []; let sum = 0; for (let i = 0; i < closes.length; i++) { sum += closes[i]; if (i >= p) sum -= closes[i - p]; if (i >= p - 1) pts.push({ time: formatTime(klData.value[i].time), value: +(sum / p).toFixed(3) }) }; try { customMaSeries[p].setData(pts) } catch (e) {} } }
  function resetCustomMaSeries() { customMaSeries = {} }
  function refreshIndicators() { if (!chart || !klData.value.length) return; refreshCustomMa(); /* vol visibility now handled by pane system */ const data = klData.value, len = data.length; const buildSeries = (key) => { const arr = []; for (let i = 0; i < len; i++) { const v = data[i][key]; if (v != null) arr.push({ time: formatTime(data[i].time), value: v }) }; return arr }; const mas = [5, 10, 20, 30, 60]; mas.forEach(n => { const key = 'ma' + n, show = activeIndicators.value.includes(key); if (maSeries[n]) { maSeries[n].applyOptions({ visible: show }); if (show) { maSeries[n].setData(buildSeries(key)) } else { maSeries[n].setData([]) } } }); const showBoll = activeIndicators.value.includes('boll'); if (bbSeries.upper) { bbSeries.upper.applyOptions({ visible: showBoll }); bbSeries.mid.applyOptions({ visible: showBoll }); bbSeries.lower.applyOptions({ visible: showBoll }); if (showBoll) { bbSeries.upper.setData(buildSeries('bb_upper')); bbSeries.mid.setData(buildSeries('bb_mid')); bbSeries.lower.setData(buildSeries('bb_lower')) } else { bbSeries.upper.setData([]); bbSeries.mid.setData([]); bbSeries.lower.setData([]) } }; const showSar = activeIndicators.value.includes('sar'); if (sarSeries) { sarSeries.applyOptions({ visible: showSar }); if (showSar) { sarSeries.setData(buildSeries('sar')) } else { sarSeries.setData([]) } } }

  // ── 初始化图表 ──
  let _initChartTries = 0
  function initChart(callback) {
    if (!chartRef.value) return
    if (chartMode.value !== 'kline') { _initChartTries = 0; return }
    const container = chartRef.value, rect = container.getBoundingClientRect()
    let width = rect.width, height = rect.height
    if (width <= 10 || height <= 10) { if (_initChartTries < 20) { _initChartTries++; setTimeout(() => initChart(callback), 50) } else { console.warn('[Kline] 图表容器尺寸异常，停止重试:', width, height); _initChartTries = 0 }; return }
    _initChartTries = 0
    if (chart) { chart.resize(width, height); if (callback) callback(); return }
    const themeOpts = getChartThemeOptions()
    const crosshairOpts = getCrosshairThemeOptions()
    const candleColors = getCandleColors()
    chart = createChart(container, { width, height, layout: { ...themeOpts.layout, type: ColorType.Solid }, grid: themeOpts.grid, crosshair: { mode: CrosshairMode.Normal, ...crosshairOpts }, rightPriceScale: { ...themeOpts.rightPriceScale, minimumWidth: 76, scaleMargins: { top: 0.08, bottom: 0.30 } }, timeScale: { ...themeOpts.timeScale, timeVisible: true, secondsVisible: false },
      // T687：显式声明平移/缩放 —— v5 默认虽开启，但若任一处 applyOptions 覆盖就会"只能缩放不能拖"。
      //   按住左键拖动 = 平移；滚轮/双指 = 缩放；触屏单指横拖 = 平移。
      handleScroll: { mouseWheel: true, pressedMouseMove: true, horzTouchDrag: true, vertTouchDrag: false },
      handleScale: { mouseWheel: true, pinch: true, axisPressedMouseMove: true, axisDoubleClickReset: true } })
    cSeries = chart.addSeries(CandlestickSeries, { ...candleColors })
    // Volume is now in its own pane (handled by renderPanes → setupVolPane)
    const mas = [5, 10, 20, 30, 60], colors = ['#f97316', '#3b82f6', '#8b5cf6', '#06b6d4', '#10b981']
    mas.forEach((n, i) => { maSeries[n] = chart.addSeries(LineSeries, { color: colors[i % colors.length], lineWidth: 2, crosshairMarkerVisible: false }) })
    bbSeries.upper = chart.addSeries(LineSeries, { color: '#22c55e', lineWidth: 1, style: 2 }); bbSeries.mid = chart.addSeries(LineSeries, { color: '#3b82f6', lineWidth: 1 }); bbSeries.lower = chart.addSeries(LineSeries, { color: '#ef4444', lineWidth: 1, style: 2 })
    sarSeries = chart.addSeries(LineSeries, { color: '#f59e0b', lineWidth: 1, crosshairMarkerVisible: false })
    markersInstance = createSeriesMarkers(cSeries, [], { autoScale: true, zOrder: 'normal' })
    chart.timeScale().fitContent()
    try { const panes = chart.panes(); if (panes.length > 0) panes[0].setStretchFactor(mainPaneFactor()) } catch (e) {}
    try { if (localStorage.getItem('kline_show_chan') === '1') { showChan.value = true; loadChan() } } catch (e) {}
    resizeObserver = new ResizeObserver(entries => { const { width, height } = entries[0].contentRect; if (chart && width > 0 && height > 0) chart.resize(width, height) }); resizeObserver.observe(container)
    // ── T694（2026-11-21 回退修复）：横向滚轮 / Shift+滚轮 / 触控板双指横滑 → 平移时间轴 ──
    //   病灶：v5 的 `handleScale.mouseWheel`（缩放）优先级高于 `handleScroll.mouseWheel`（平移），
    //   于是**所有** wheel 事件都被当成缩放 —— 触控板双指横滑（deltaX）也一样，
    //   交互上就等于「只能缩放、不能左右移动浏览」。按住左键拖拽本身是好的（实测 before/after 日期 2021-11-29→2024-03-21），
    //   所以缺的不是 pressedMouseMove，而是「滚轮/触控板的横向浏览」这条路。
    //   修法：容器上**捕获** wheel，只在横向意图明确时（|deltaX|>|deltaY| 或按住 Shift）拦截并平移；
    //   纵向滚轮原样放行 ⇒ 缩放行为完全不变（不改变用户已有习惯）。
    //   平移量按「一屏可见根数 × 滚动比例」换算，与浏览器横向滚动的手感一致。
    if (!container._dshWheelBound) {
      container._dshWheelBound = true
      container.addEventListener('wheel', (e) => {
        if (!chart) return
        const horiz = Math.abs(e.deltaX) > Math.abs(e.deltaY) || e.shiftKey
        if (!horiz) return
        let ts = null
        try { ts = chart.timeScale() } catch (err) { return }
        const range = ts && ts.getVisibleLogicalRange && ts.getVisibleLogicalRange()
        if (!range || !(range.to > range.from)) return
        e.preventDefault(); e.stopPropagation()
        const bars = range.to - range.from
        const w = container.clientWidth || 1
        const dx = (e.shiftKey && Math.abs(e.deltaX) < Math.abs(e.deltaY)) ? e.deltaY : e.deltaX
        const shift = (dx / w) * bars
        try { ts.setVisibleLogicalRange({ from: range.from + shift, to: range.to + shift }) } catch (err) { /* 边界外忽略 */ }
      }, { passive: false })
    }
    // ── T701（2026-11-21）：鼠标事件被外部脚本掐断时，用 pointer 事件接管拖拽平移 ──
    //   实测根因：Tampermonkey《百度谷歌三列卡片展示自动续页版》的 AC_FREE_SELECTION() 对非搜索引擎站点
    //   在 **document 捕获阶段** stopPropagation(['contextmenu','mousedown','mouseup',...])，
    //   而 lightweight-charts 内部全用 mouse 事件 ⇒ 装了该脚本的 Chrome 里鼠标拖拽**完全失效**（Edge 正常）。
    //   该脚本不拦 pointerdown/move/up，所以用它们自己驱动 timeScale。
    //   **条件启用**：未装脚本时库原生拖拽仍在工作，两条一起跑会双倍位移 ⇒ 先自检再接管。
    if (!container._dshPointerPan) {
      container._dshPointerPan = true
      let _pdrag = null
      const _pdDown = (e) => {
        if (!chart || e.button !== 0) return
        if (!inputBlockState().mouse) return          // 原生拖拽可用 → 不接管（Edge / 未装脚本）
        const rect = container.getBoundingClientRect()
        if (e.clientX - rect.left > rect.width - 80) return   // 右侧价格轴留给库做轴缩放
        if (e.clientY - rect.top > rect.height - 30) return   // 底部时间轴同上
        _pdrag = { x: e.clientX, id: e.pointerId, moved: false }
      }
      const _pdMove = (e) => {
        if (!_pdrag || (_pdrag.id != null && e.pointerId !== _pdrag.id)) return
        const dx = e.clientX - _pdrag.x
        if (!_pdrag.moved && Math.abs(dx) < 3) return
        _pdrag.moved = true
        try {
          const ts = chart.timeScale()
          const range = ts.getVisibleLogicalRange && ts.getVisibleLogicalRange()
          if (range && range.to > range.from) {
            const bars = range.to - range.from
            const w = container.clientWidth || 1
            const shift = -(dx / w) * bars            // 向右拖 → 看更早的数据
            ts.setVisibleLogicalRange({ from: range.from + shift, to: range.to + shift })
          }
        } catch (err) { /* 边界外忽略 */ }
        _pdrag.x = e.clientX
      }
      const _pdUp = () => { _pdrag = null }
      container.addEventListener('pointerdown', _pdDown)
      window.addEventListener('pointermove', _pdMove, { passive: true })
      window.addEventListener('pointerup', _pdUp)
      window.addEventListener('pointercancel', _pdUp)
    }
    chart.timeScale().subscribeVisibleLogicalRangeChange(() => { if (_markerTimer) clearTimeout(_markerTimer); _markerTimer = setTimeout(_updateVisibleMarkers, 80) })
    chart.subscribeCrosshairMove((param) => {
      if (!param || !param.time || !param.point || param.point.x < 0 || param.point.y < 0) { crosshairVisible.value = false; return }
      const time = param.time; const d = klineMap[typeof time === 'string' ? time : String(time)]
      if (!d) { crosshairVisible.value = false; return }
      const idx = klData.value.indexOf(d); const prev = idx > 0 ? klData.value[idx - 1] : null; const changePct = prev && prev.close ? ((d.close - prev.close) / prev.close * 100).toFixed(2) : undefined; const timeStr = formatTime(d.time); const sig = signalMap[timeStr] || null
      crosshairData.value = { time: formatTime(d.time), open: d.open, high: d.high, low: d.low, close: d.close, volume: d.volume, changePct, signal: sig || null }
      const ctr = chartRef.value
      if (ctr) { const rect = ctr.getBoundingClientRect(); const x = param.point.x, y = param.point.y; const tooltipW = 180; const left = x > rect.width / 2 ? x - tooltipW - 15 : x + 15; const top = Math.max(10, Math.min(y - 60, rect.height - 200)); crosshairStyle.value = { left: left + 'px', top: top + 'px' } }
      crosshairVisible.value = true
    })
    if (callback) callback()
  }

  // ── fetchJSON ──
  // M82：非 2xx 时按 HTTP 状态码附加 status/retryable/httpError（对齐 api() / M68·DM-440）——
  // 原实现直接取 `res.json()` 而不看 `res.ok` ⇒ 4xx「业务拒绝」与 5xx「服务故障」逐字同形。
  async function fetchJSON(url, timeout = 45000, retries = 1) {
    let lastErr = null
    for (let attempt = 0; attempt <= retries; attempt++) {
      const ctrl = new AbortController()
      const t = setTimeout(() => ctrl.abort(), timeout)
      try {
        const res = await fetch(url, { signal: ctrl.signal })
        clearTimeout(t)
        let data = null
        try {
          data = await res.json()
        } catch (parseErr) {
          if (!res.ok) return attachHttpStatus(null, res.status)  // 非 JSON 错误体 → 中文兜底
          throw parseErr
        }
        if (!res.ok) return attachHttpStatus(data, res.status)
        return data
      } catch (e) {
        clearTimeout(t)
        lastErr = e
        if (attempt < retries) { await new Promise(r => setTimeout(r, 600)); continue }
        const err = new Error(e && e.name === 'AbortError' ? '加载超时（20秒），请检查后端是否运行、网络是否正常' : '网络异常，请检查连接')
        err._net = true
        throw err
      }
    }
    throw lastErr
  }
  // DM-117：POST JSON 带超时（原裸 fetch 无超时，挂起会占满浏览器连接池并永久 loading）
  // M82：同 fetchJSON —— 非 2xx 附加 status/retryable/httpError（对齐 api()），消费点用 apiErrHint 渲「可稍后重试」。
  async function postJSON(url, body, timeout = 30000) {
    const ctrl = new AbortController()
    const t = setTimeout(() => ctrl.abort(), timeout)
    try {
      const res = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal: ctrl.signal })
      let data = null
      try {
        data = await res.json()
      } catch (parseErr) {
        if (!res.ok) return attachHttpStatus(null, res.status)
        throw parseErr
      }
      if (!res.ok) return attachHttpStatus(data, res.status)
      return data
    } finally {
      clearTimeout(t)
    }
  }

  async function loadStrategies() { if (_isCommodityCode(stockCode.value)) { strategies.value = []; strategyCategories.value = {}; return } try { const data = await fetchJSON('/api/strategy/list', 20000, 1); if (data.strategies) { strategies.value = Object.values(data.strategies); strategyCategories.value = data.categories; if (!klineStore.strategiesInitialized) { const saved = klineStore.enabledStrategies; enabledStrategies.value = (saved && saved.length) ? [...saved] : [] }; if (klData.value.length) { detectSignalsByStrategies() } } } catch (e) { console.error('[Kline] 加载策略列表失败:', e) } }
  let _signalSeq = 0
  async function detectSignalsByStrategies() { if (!klData.value.length || !enabledStrategies.value.length) return; const mySeq = ++_signalSeq; try { const data = await postJSON('/api/strategy/signals', { kline: klData.value, strategies: enabledStrategies.value }, 60000); if (mySeq !== _signalSeq) return; if (data.signals) { sigs.value = data.signals; renderMarkers() } } catch (e) { console.error('[Kline] 策略信号检测失败:', e) } }
  async function fetchSignalScore() { if (!klData.value.length) { signalScore.value = null; return }; try { const data = await postJSON('/api/strategy/multi_space_strength', { kline: klData.value, signals: sigs.value, strategies: enabledStrategies.value }, 30000); if (data.score) { signalScore.value = data.score } } catch (e) { console.error('[Kline] 评分计算失败:', e); try { const data = await postJSON('/api/strategy/score', { signals: sigs.value }, 30000); if (data.score) signalScore.value = data.score } catch (e2) { console.error('回退评分也失败:', e2) } } }
  async function runAccuracyTest() { if (!klData.value.length) { showToast('请先加载K线数据', 'warning'); return };
    // T703：信号回测统计的是股票策略的历史胜率，商品无对应口径
    if (_isCommodityCode(stockCode.value)) { showToast('商品暂不支持信号回测（口径为 A 股策略胜率）', 'info'); return }; if (!strategies.value.length) { showToast('策略列表未加载', 'warning'); return }; accuracyLoading.value = true; try { const allStrategyIds = strategies.value.map(s => s.id); const d = await /* DM-861：全历史 5914 根实测 68.0s，postJSON 默认 30s 必然 AbortError */ postJSON('/api/strategy/accuracy', { kline: klData.value, signals: [], strategies: allStrategyIds }, 120000); if (d.error) { showToast(apiErrHint(d, '信号回测失败'), 'error'); accuracyLoading.value = false; return }; accuracyResult.value = d.results || {}; accuracyTotalStrategies.value = d.total_strategies || 0; accuracyDateRange.value = d.date_range || null; const validCount = Object.keys(d.results || {}).length; if (validCount === 0) { showToast('信号回测完成，数据范围内未检测到信号', 'info') } else { focusBacktest('accuracy'); showToast(`信号回测完成，有效策略: ${validCount}/${d.total_strategies}`, 'success') } } catch (e) { showToast('信号回测失败: ' + friendlyErr(e), 'error') } finally { accuracyLoading.value = false } }
  function exportBacktest() { if (!filteredBacktestResult.value.length) { showToast('暂无回测结果可导出，请先点「策略回测」', 'warning'); return } const header = '排名,策略名称,总收益%,年化收益%,胜率%,交易次数,盈亏比,最大回撤%,夏普比率,平均持仓天数\n'; const rows = filteredBacktestResult.value.map((s, i) => `${i+1},${s.strategy_name},${s.total_return_pct},${s.annualized_return},${s.win_rate},${s.total_trades},${s.profit_loss_ratio},${s.max_drawdown},${s.sharpe_ratio},${s.avg_holding_days}`).join('\n'); const blob = new Blob(['\ufeff' + header + rows], { type: 'text/csv;charset=utf-8;' }); const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = `策略回测_${stockCode.value}.csv`; a.click() }
  function exportAccuracy() { if (!sortedAccuracyResult.value.length) { showToast('暂无信号回测结果可导出，请先点「信号回测」', 'warning'); return } const header = '排名,策略名称,综合评分%,买入加权%,卖出加权%,买入1日%,买入5日%,卖出1日%,卖出5日%\n'; const rows = sortedAccuracyResult.value.map((s, i) => `${i+1},${s.name},${s.overall_score},${s.buy.weighted_accuracy},${s.sell.weighted_accuracy},${s.buy.accuracy[1]||0},${s.buy.accuracy[5]||0},${s.sell.accuracy[1]||0},${s.sell.accuracy[5]||0}`).join('\n'); const blob = new Blob(['\ufeff' + header + rows], { type: 'text/csv;charset=utf-8;' }); const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = `信号回测_${stockCode.value}.csv`; a.click() }
  function toggleIndicator(key) { const idx = activeIndicators.value.indexOf(key); if (idx >= 0) { activeIndicators.value.splice(idx, 1) } else { activeIndicators.value.push(key) }; klineStore.setActiveIndicators([...activeIndicators.value]) }

  async function clearStockCache() { if (!stockCode.value) { showToast('请先输入股票代码', 'warning'); return }; const code = stockCode.value; await klineCacheClearForCode(code); klineStore.setKlineData({ stockCode: '', stockName: '', klineData: [], signals: [], latestClose: 0, latestChg: 0, latestPct: '0.00', summary: null, stockInfo: null, activeIndicators: [] }); try { ['kline_show_chan','kline_chart_mode','kline_custom_ma','kline_side_view'].forEach(k => localStorage.removeItem(k)) } catch (e) {}; showToast(`已清除 ${code} 的浏览器缓存，正在重新获取...`, 'info'); await loadKline(true) }

  // ── T187：个股页「总股本」的 profile 兜底 ──────────────────────────────────
  // 病灶：push2 增值源（f84/f85）在本机**恒被 WAF 拦**（T173 真链路实测 8 只标的
  //   `/api/stock/info` 常态**无 `总股本`/`流通股`**）⇒ KlineQuotePanel 的「总股本」恒显 `--`；
  //   而**自选页一直有值**（`/api/stock/profile` → `fundamental.total_share`，东财 F10 REG_CAPITAL）。
  // 修法：把**同一源**接到个股页 —— 惰性 + 非阻塞（不进首屏关键路径），仅在缺失时发起一次；
  //   回来按代际号 `klineSeq` + 当前 code 双重校验，切股即丢弃 ⇒ 绝不串股。
  // 口径（T173 裁决延续）：`流通股` **不派生** —— F10 RPT_F10_BASIC_ORGINFO 只含 `REG_CAPITAL`
  //   （总股本，A+H，实测字段 57 个无流通股本）；而 `/api/stock/info` 的 `流通市值` 在腾讯档是
  //   真值、在 Sina 档是 `market_cap` 回退（`stock_service.py` Source B）⇒ `流通市值/现价`
  //   可能把**总股本冒充流通股**（误导，DM-373 家族）。故维持 `--`，缺失即缺失，不伪造。
  const _shareReady = v => v !== undefined && v !== null && v !== '' && isFinite(Number(v)) && Number(v) > 0
  // ── T294：补值回写主缓存 ───────────────────────────────────────────────────
  // 病灶：`klineCacheSet` 在 `fillShareFromProfile` 的 await 之前就写 `stockInfo` 快照，
  //   而写入时做的是**当时**的深拷贝 ⇒ 异步补到的 `总股本` 永远进不了缓存，只能靠
  //   `kline_share_<code>` 旁路键兜（T292）。清一次 localStorage 就得再等一次 profile。
  // 修法：补值完成后按 cacheKey 轻量 patch 一次（保留原 ts，不动 TTL）。
  //   有界重试：patch 与缓存写点是两条异步链，极端情况下 patch 可能先到（缓存行还没写）。
  async function _patchShareCache(cacheKey, totalShare) {
    if (!cacheKey || !_shareReady(totalShare)) return
    for (let i = 0; i < 4; i++) {
      const ok = await klineCachePatchStockInfo(cacheKey, { '总股本': Number(totalShare) })
      if (ok) return
      await new Promise(r => setTimeout(r, 250))
    }
  }
  async function fillShareFromProfile(info, seq, cacheKey) {
    if (!info || typeof info !== 'object') return
    if (_shareReady(info['总股本'])) return          // 源/缓存已给 ⇒ 零请求、不覆盖
    const code = stockCode.value
    if (!code) return
    // ── T292：先读「上次补到的股本」轻量键 ─────────────────────────────────────
    // 股本几乎不变，而 `/api/stock/profile` 是多源聚合（实测冷 5.5s）。日线缓存命中路径
    //   此前每次都调到这里 ⇒ **每次切走再切回同一只票都白打一次 profile**。
    // 现状：有键 ⇒ 直接用（零请求）；无键（首次/清过缓存）⇒ 仍补一次并落键。
    const known = klineShareGet(code)
    if (_shareReady(known)) {
      info['总股本'] = Number(known)
      _patchShareCache(cacheKey, known)             // T294：顺手把缓存补上（下次不依赖轻量键）
      return
    }
    try {
      const p = await fetchJSON(`/api/stock/profile?code=${encodeURIComponent(code)}`, 20000, 0)
      if (seq !== klineSeq || code !== stockCode.value) return   // 已切股 ⇒ 丢弃
      const ts = p && p.fundamental && p.fundamental.total_share
      if (_shareReady(ts) && !_shareReady(info['总股本'])) info['总股本'] = Number(ts)
      if (_shareReady(ts)) {
        klineShareSet(code, Number(ts))             // 落键：下次零请求
        _patchShareCache(cacheKey, ts)              // T294：回写主缓存（不 await，不影响首屏）
      }
    } catch (e) { /* 兜底失败：保持 `--`（不伪造） */ }
  }

  // T680：商品模式（?market=commodity）—— K 线数据改走 /api/commodity/kline，
  // 其余渲染/指标/交互全部复用，不另造图表。
  const marketMode = ref(route.query.market === 'commodity' ? 'commodity' : 'stock')
  // T703：商品代码前缀的唯一真相源 —— hf_/nf_ 外盘与国内期货、gds_ 上金所现货。
  //   以前只有 hf_/nf_ ⇒ 铂金（gds_PT9995）会被当成股票去请求 /api/stock/kline 而报「查无此股」。
  const _CMD_PREFIX = /^(hf_|nf_|gds_)/i
  const isCommodity = computed(() => _CMD_PREFIX.test(String(stockCode.value || '')))
  function _isCommodityCode(c) { return _CMD_PREFIX.test(String(c || '')) }
  function _cmdInfo(d) {
    if (!d || d.error) return {}
    // T708：商品信息**必须自带「单位」**（KlineQuotePanel 用它区分商品/股票），
    //   并把涨跌幅口径（较昨结 / 较前收）、成交量、持仓量一并带上 ——
    //   原来只映射名称/开高低/昨收，导致商品页快照显示「涨跌幅 -1.34%（较前收）」，
    //   与大宗商品页的「-2.61%（较昨结）」同屏不一致，成交量还恒为 `--`。
    return {
      '名称': d.name, '代码': d.code, '单位': d.unit, '交易所': d.exchange,
      '市场类型': 'commodity',
      '今开': d.open ?? null, '最高': d.high ?? null, '最低': d.low ?? null,
      '昨收': d.prev_close ?? null,
      '昨结': d.prev_settle ?? null,
      '涨跌幅': d.pct ?? null,
      '涨跌额': d.change ?? null,
      '涨跌幅口径': d.pct_base === 'settle' ? '较昨结' : '较前收',
      '成交量': d.volume ?? null, '持仓量': d.oi ?? null,
      '成交额': null,
      '数据日期': d.last_date || d.data_date || '',
    }
  }

  async function loadKline(forceRefresh = false) {
    if (!stockCode.value) { showToast('请输入股票代码', 'warning'); return }
    stopAutoRefresh(); const mySeq = ++klineSeq; loading.value = true; chartLoading.value = true; backtestResult.value = null; chanData.value = null; _chanMarkers = []; sigs.value = []
    // DM-130：切股/切换后回测与信号评分是上一只股的，必须一并清空，避免"上只股的回测/评分显示在新股面板"
    accuracyResult.value = null; accuracyLoading.value = false; accuracyDateRange.value = null; signalScore.value = null; backtestInfo.value = null
    if (chanBiSeries) { chanBiSeries.setData([]); chanZsHigh.setData([]); chanZsLow.setData([]) }
    const cacheKey = `${stockCode.value}_${ktype.value}`
    if (!forceRefresh) { const cached = await klineCacheGet(cacheKey); if (cached && _isCacheUsable(cached)) { const d = cached.data; try { sessionStorage.setItem('kline_queried', '1') } catch (e) {}; klData.value = d.kline; summary.value = d.summary || null; stockInfo.value = d.stockInfo || null; fillShareFromProfile(stockInfo.value, mySeq, cacheKey); isRealtime.value = d.is_realtime || false; tradingHours.value = (marketMode.value === 'commodity') ? true : (d.trading_hours || false); dataTime.value = d.data_time || ''; dataDate.value = d.data_date || (klData.value.length ? String(klData.value[klData.value.length - 1].time).slice(0, 10) : ''); phaseLabel.value = marketMode.value === 'commodity' ? '24小时交易' : (d.phase_label || ''); isTradingDay.value = d.trading_day ?? false; const last = klData.value[klData.value.length - 1], prev = klData.value[klData.value.length - 2]; latestClose.value = last.close; latestChg.value = prev ? +(last.close - prev.close).toFixed(2) : 0; latestPct.value = prev && prev.close ? (latestChg.value / prev.close * 100).toFixed(2) : '0.00'; stockName.value = d.name || stockInfo.value?.['股票简称'] || stockInfo.value?.['name'] || stockCode.value; addToHistory(stockCode.value, stockName.value); klineStore.setKlineData({ stockCode: stockCode.value, stockName: stockName.value, klineData: [...klData.value], signals: [...sigs.value], latestClose: latestClose.value, latestChg: latestChg.value, latestPct: latestPct.value, summary: summary.value, stockInfo: stockInfo.value, activeIndicators: [...activeIndicators.value] }); await nextTick(); if (chartMode.value === 'intraday') { loadIntraday() } else { initChart(() => { if (mySeq !== klineSeq) return; renderAll(); showToast(`已用本地缓存加载 ${klData.value.length} 条K线`, 'success'); fetchSignalScore(); if (enabledStrategies.value.length > 0) detectSignalsByStrategies(); if (showChan.value) loadChan() }) }; loading.value = false; chartLoading.value = false; stopAutoRefresh(); if (tradingHours.value) startAutoRefresh(); return } }
    try {
      // T682：商品模式改由「代码前缀」判定，不再依赖 URL —— 原实现只读 ?market=commodity，
//   从商品页跳来后再搜股票代码，会继续请求 /api/commodity/kline?code=600036 → 404 → 图表空、拖不动。
  const _isCmd = /^(hf_|nf_|gds_)/i.test(String(stockCode.value || ''));
  marketMode.value = _isCmd ? 'commodity' : 'stock';const fetches = [_isCmd ? fetchJSON(`/api/commodity/kline?code=${stockCode.value}&ktype=${ktype.value}&limit=10000`) : fetchJSON(`/api/stock/kline?code=${stockCode.value}&ktype=${ktype.value}&limit=10000`), _isCmd ? fetchJSON(`/api/commodity/detail?code=${stockCode.value}`, 20000, 1).catch(() => ({})) : fetchJSON(`/api/stock/info?code=${stockCode.value}`, 20000, 1).catch(() => ({}))]; if (!strategies.value.length) { fetches.push(fetchJSON('/api/strategy/list', 20000, 1).catch(() => ({}))) }
      const results = await Promise.all(fetches); if (mySeq !== klineSeq) return; const d = results[0], infoRes = results[1]
      if (results[2]) { strategies.value = Object.values(results[2].strategies || {}); strategyCategories.value = results[2].categories || {}; if (klineStore.strategiesInitialized && klineStore.enabledStrategies !== null && !enabledStrategies.value.length) { enabledStrategies.value = [...klineStore.enabledStrategies] } }
      if (d.error) { if (d.is_new_listing) { showToast('新上市，暂无历史K线（首日上市尚未生成日K）', 'info'); stockName.value = d.name || stockCode.value } else { showToast(d.error, 'error'); stockName.value = '' } klData.value = []; stockInfo.value = null; summary.value = null; sigs.value = []; chanData.value = null; _chanMarkers = []; backtestResult.value = null; accuracyResult.value = null; accuracyLoading.value = false; signalScore.value = null; backtestInfo.value = null; latestClose.value = 0; latestChg.value = 0; latestPct.value = '0.00'; klineStore.setKlineData({ stockCode: stockCode.value, stockName: d.is_new_listing ? (d.name || stockCode.value) : '', klineData: [], signals: [], latestClose: 0, latestChg: 0, latestPct: '0.00', summary: null, stockInfo: null, activeIndicators: [...activeIndicators.value] }); if (chartMode.value === 'kline') { await nextTick(); initChart(() => { if (mySeq === klineSeq) renderAll() }) }; loading.value = false; return }
      klData.value = d.kline || []; summary.value = d.summary || null; stockInfo.value = _isCmd ? _cmdInfo(infoRes) : (infoRes || null); if (!_isCmd) fillShareFromProfile(stockInfo.value, mySeq, cacheKey); isRealtime.value = d.is_realtime || false; tradingHours.value = (marketMode.value === 'commodity') ? true : (d.trading_hours || false); dataTime.value = d.data_time || ''; dataDate.value = d.data_date || (klData.value.length ? String(klData.value[klData.value.length - 1].time).slice(0, 10) : ''); phaseLabel.value = marketMode.value === 'commodity' ? '24小时交易' : (d.phase_label || ''); isTradingDay.value = d.trading_day ?? false
      _rememberMarketDate(dataDate.value)
      stopAutoRefresh(); if (tradingHours.value) startAutoRefresh()
      if (!_isCmd && klData.value.length && enabledStrategies.value.length > 0) { postJSON('/api/strategy/signals', { kline: klData.value, strategies: enabledStrategies.value }, 60000).then(sigData => { if (mySeq !== klineSeq) return; sigs.value = sigData.signals || []; if (markersInstance) renderMarkers() }).catch(() => {}) } else if (_isCmd) { sigs.value = (d.signals || []).slice(-30) } else { sigs.value = [] }
      if (klData.value.length) { try { sessionStorage.setItem('kline_queried', '1') } catch (e) {}; const last = klData.value[klData.value.length - 1], prev = klData.value[klData.value.length - 2]; latestClose.value = last.close; latestChg.value = prev ? +(last.close - prev.close).toFixed(2) : 0; latestPct.value = prev && prev.close ? (latestChg.value / prev.close * 100).toFixed(2) : '0.00'; stockName.value = d.name || stockInfo.value?.['股票简称'] || stockInfo.value?.['name'] || stockCode.value; addToHistory(stockCode.value, stockName.value); klineStore.setKlineData({ stockCode: stockCode.value, stockName: stockName.value, klineData: [...klData.value], signals: [...sigs.value], latestClose: latestClose.value, latestChg: latestChg.value, latestPct: latestPct.value, summary: summary.value, stockInfo: stockInfo.value, activeIndicators: [...activeIndicators.value] }); await nextTick(); if (chartMode.value === 'intraday') { loadIntraday() } else { initChart(() => { if (mySeq !== klineSeq) return; renderAll(); showToast(`加载 ${klData.value.length} 条K线数据`, 'success'); fetchSignalScore(); if (showChan.value) loadChan() }) }; klineCacheSet(cacheKey, { kline: klData.value, summary: summary.value, stockInfo: stockInfo.value, name: stockName.value, is_realtime: isRealtime.value, trading_hours: tradingHours.value, data_time: dataTime.value, data_date: dataDate.value, phase_label: phaseLabel.value, trading_day: isTradingDay.value }) } else { klData.value = []; sigs.value = []; summary.value = null; klineStore.setKlineData({ stockCode: stockCode.value, stockName: stockName.value, klineData: [], signals: [], latestClose: 0, latestChg: 0, latestPct: '0.00', summary: null, stockInfo: stockInfo.value, activeIndicators: [...activeIndicators.value] }); await nextTick(); initChart(() => { if (mySeq === klineSeq) renderAll() }); showToast('该股票暂无K线数据（可能停牌或代码有误）', 'warning') }
    } catch (e) { if (mySeq === klineSeq) { showToast('加载失败: ' + e.message, 'error'); console.error('[Kline] 加载异常:', e); klData.value = []; chanData.value = null; _chanMarkers = []; sigs.value = []; summary.value = null; backtestResult.value = null; accuracyResult.value = null; accuracyLoading.value = false; signalScore.value = null; backtestInfo.value = null; if (chartMode.value === 'kline') { try { await nextTick(); initChart(() => renderAll()) } catch (e2) {} } } }
    finally { if (mySeq === klineSeq) { loading.value = false; chartLoading.value = false } }
  }

  async function runBacktest() { if (!klData.value.length) { showToast('请先加载K线数据', 'warning'); return };
    // T703：策略回测跑的是 A 股 43 个选股/择时策略，商品不适用
    if (_isCommodityCode(stockCode.value)) { showToast('商品暂不支持策略回测（策略库为 A 股专有）；可看 K 线技术指标与信号标记', 'info'); return }; if (!strategies.value.length) { showToast('策略列表未加载', 'warning'); return }; loading.value = true; try { const allStrategyIds = strategies.value.map(s => s.id);
      // DM-860：全历史（5914 根）× 27 策略后端实测 55.6s，而 postJSON 默认超时 30s ⇒ 必然 AbortError，
      //   用户看到「回测失败」但后端其实算完了。这里显式放宽到 120s（后端已并行化，正常 5~15s）。
      const d = await postJSON('/api/stock/backtest', { kline: klData.value, strategies: allStrategyIds }, 120000); if (d.error) { showToast(apiErrHint(d, '策略回测失败'), 'error'); loading.value = false; return }; backtestResult.value = d.strategies || {}; backtestInfo.value = d.backtest_info || null; klineStore.setBacktestResult(d); const total = Object.keys(d.strategies || {}).length, withTrades = Object.values(d.strategies || {}).filter(s => s.total_trades > 0).length; if (withTrades === 0) { showToast(`回测完成: ${total}个策略，但数据范围内未触发交易`, 'info') } else { focusBacktest('strategy'); showToast(`回测完成: ${total}个策略，${withTrades}个有交易`, 'success') } } catch (e) { showToast('回测失败: ' + friendlyErr(e), 'error') } finally { loading.value = false } }

  let chanRefreshTimer = null
  function startAutoRefresh() { stopAutoRefresh(); refreshTimer = setInterval(() => { if (stockCode.value && chartMode.value === 'kline') refreshLastBar() }, 15000); chanRefreshTimer = setInterval(() => { if (stockCode.value && chartMode.value === 'kline' && showChan.value) loadChan(true, true) }, 60000) }
  let _refreshBusy = false
  let _lastRefreshSignalTs = 0   // DM-130：盘中增量刷新后重算策略信号用节流
  async function refreshLastBar() { if (_refreshBusy) return; if (!stockCode.value || !klData.value.length || chartMode.value !== 'kline' || !cSeries) return; const last = klData.value[klData.value.length - 1]; if (!last) return; _refreshBusy = true; const reqCode = stockCode.value, reqKtype = ktype.value; try { const _cmdMode = /^(hf_|nf_|gds_)/i.test(String(reqCode));
      const d = await fetchJSON(_cmdMode ? `/api/commodity/kline?code=${reqCode}&ktype=${reqKtype}&limit=5` : `/api/stock/kline?code=${reqCode}&ktype=${reqKtype}&limit=5`, 10000, 0); if (reqCode !== stockCode.value || reqKtype !== ktype.value) return; if (!d || !d.kline || !d.kline.length) return; const fresh = d.kline, newest = fresh[fresh.length - 1]; if (!newest) return; const tOf = x => String(x?.time || '').slice(0, 10); if (tOf(newest) === tOf(last)) { if (newest.close === last.close && newest.high === last.high && newest.low === last.low) return; for (const [k, v] of Object.entries(newest)) { if (k === 'time' || v == null) continue; last[k] = v }; applyIncrementalBar(last) } else if (tOf(newest) > tOf(last)) { let changed = false; for (const k of fresh) { if (tOf(k) <= tOf(last)) continue; klData.value.push(k); klineMap[formatTime(k.time)] = k; applyIncrementalBar(k); changed = true }; if (!changed) return } else { return }; const nl = klData.value[klData.value.length - 1]; latestClose.value = nl.close; const prev = klData.value.length > 1 ? klData.value[klData.value.length - 2] : null; latestChg.value = prev ? +(nl.close - prev.close).toFixed(2) : 0; latestPct.value = prev && prev.close ? (latestChg.value / prev.close * 100).toFixed(2) : '0.00'; if (stockInfo.value) { stockInfo.value['最新价'] = nl.close; stockInfo.value['今开'] = nl.open; stockInfo.value['最高'] = nl.high; stockInfo.value['最低'] = nl.low; stockInfo.value['昨收'] = prev ? prev.close : stockInfo.value['昨收']; stockInfo.value['成交量'] = nl.volume; stockInfo.value['涨跌额'] = latestChg.value; stockInfo.value['涨跌幅'] = latestPct.value }; renderMarkers();
    // DM-130：盘中新走出一根K后旧信号不重算→最新一根无买卖点标记、共振votes滞后。节流>8s才重算（15s轮询天然每轮触发一次）
    if (enabledStrategies.value.length > 0 && Date.now() - _lastRefreshSignalTs > 8000) { _lastRefreshSignalTs = Date.now(); detectSignalsByStrategies() }
   } catch (e) {} finally { _refreshBusy = false } }
  function applyIncrementalBar(bar) { const t = formatTime(bar.time); try { cSeries.update({ time: t, open: bar.open, high: bar.high, low: bar.low, close: bar.close }) } catch (e) {}; if (vSeries) { try { vSeries.update({ time: t, value: bar.volume, color: bar.close >= bar.open ? 'rgba(239,68,68,.3)' : 'rgba(34,197,94,.3)' }) } catch (e) {} }; for (const p in maSeries) { if (!maSeries[p]) continue; const key = 'ma' + p; if (bar[key] != null) { try { maSeries[p].update({ time: t, value: bar[key] }) } catch (e) {} } }; const upd = (s, v) => { if (s && v != null) { try { s.update({ time: t, value: v }) } catch (e) {} } }; upd(bbSeries.upper, bar.bb_upper); upd(bbSeries.mid, bar.bb_mid); upd(bbSeries.lower, bar.bb_lower); upd(sarSeries, bar.sar); upd(macdMacdSeries, bar.macd); upd(macdSignalSeries, bar.macd_signal); if (macdHistSeries && bar.macd_hist != null) { try { macdHistSeries.update({ time: t, value: bar.macd_hist, color: bar.macd_hist >= 0 ? 'rgba(239,68,68,.5)' : 'rgba(34,197,94,.5)' }) } catch (e) {} }; upd(kSeries, bar.k); upd(dSeries, bar.d); upd(jSeries, bar.j); upd(rsiSeries, bar.rsi); upd(cciSeries, bar.cci); upd(wrSeries, bar.wr14); upd(dmiPlusSeries, bar.plus_di); upd(dmiMinusSeries, bar.minus_di); upd(dmiAdxSeries, bar.adx); upd(obvSeries, bar.obv) }
  function stopAutoRefresh() { if (refreshTimer) { clearInterval(refreshTimer); refreshTimer = null }; if (chanRefreshTimer) { clearInterval(chanRefreshTimer); chanRefreshTimer = null } }

  function switchKtype(k) { if (k === ktype.value && chartMode.value === 'kline') return; ktype.value = k; try { localStorage.setItem('kline_ktype', k) } catch (e) {}; if (chartMode.value === 'intraday') { chartMode.value = 'kline'; try { localStorage.setItem('kline_chart_mode', 'kline') } catch (e) {}; destroyIntraday() }; chanData.value = null; _chanMarkers = []; if (chanBiSeries) { chanBiSeries.setData([]); chanZsHigh.setData([]); chanZsLow.setData([]) }; loadKline() }
  function switchMode(m) { if (m === chartMode.value) return; chartMode.value = m; try { localStorage.setItem('kline_chart_mode', m) } catch (e) {}; if (m === 'intraday') { stopAutoRefresh(); destroyChart(); if (stockCode.value) { loadIntraday() } else { showToast('请输入股票代码查询分时', 'warning') } } else { destroyIntraday(); if (klData.value.length && stockCode.value) { nextTick(() => initChart(() => renderAll())); if (tradingHours.value) startAutoRefresh() }; chanLoading.value = false } }
  function destroyChart() {
    if (resizeObserver) { resizeObserver.disconnect(); resizeObserver = null }
    if (chart) {
      try { if (chanRectPrimitive && _chanRectAttached) _chanRectAttached.detachPrimitive(chanRectPrimitive); if (chanMarkersPrimitive && _chanMarkersAttached) _chanMarkersAttached.detachPrimitive(chanMarkersPrimitive) } catch (e) {}
      chart.remove(); chart = null
    }
    chanRectPrimitive = null; _chanRectAttached = null; chanMarkersPrimitive = null; _chanMarkersAttached = null
    cSeries = null; vSeries = null; markersInstance = null
    Object.keys(maSeries).forEach(k => { maSeries[k] = null }); bbSeries = { upper: null, mid: null, lower: null }; sarSeries = null
    crosshairVisible.value = false
    for (const k of Object.keys(paneStates)) { paneStates[k].ready = false; paneStates[k].paneIndex = -1; paneStates[k].series = [] }
    nextFreePaneIdx = 1
    macdMacdSeries = macdSignalSeries = macdHistSeries = null; kSeries = dSeries = jSeries = null; rsiSeries = cciSeries = wrSeries = null; dmiPlusSeries = dmiMinusSeries = dmiAdxSeries = null; obvSeries = null
  }

  function intradayTimeToTs(t) { if (!intradayDate) return t; const hh = t.slice(0, 2), mm = t.slice(2, 4); const iso = `${intradayDate.slice(0, 4)}-${intradayDate.slice(4, 6)}-${intradayDate.slice(6, 8)}T${hh}:${mm}:00+08:00`; const ts = Date.parse(iso); return isNaN(ts) ? t : Math.floor(ts / 1000) }
  // T284：残值占位态识别 —— 后端 `quote_stale=true` / `no_points_reason='stale_quote'`
  function _intradayStaleOf(d) {
    if (!d || typeof d !== 'object') return null
    if (d.quote_stale === true || d.no_points_reason === 'stale_quote') {
      const pts = Array.isArray(d.points) ? d.points : []
      const last = pts.length ? pts[pts.length - 1] : null
      // T286：残值态后端已清空 `points`（占位点不再是「今日成交」的载体），残值价改由
      //   `stale_price` 显式给出；仍保留「点 → stale_price → pre_close」三级回落，
      //   以兼容旧后端 / 旧缓存里的占位点形态。
      const price = (last && last.price != null) ? last.price
        : (d.stale_price != null ? d.stale_price : d.pre_close)
      const date = d.data_date || ''
      const priceTxt = (price != null && price !== '') ? ` ${price} 元` : ''
      return {
        date,
        price: (price == null) ? null : price,
        note: date
          ? `数据已停更（最后成交 ${date}${priceTxt}），分时不代表今日行情`
          : `数据已停更（最后成交${priceTxt || ' —'}），分时不代表今日行情`,
      }
    }
    return null
  }

  // 清掉上一只票残留的分时线，只留常驻提示（不渲占位点）
  function applyIntradayStale(stale, name) {
    const code = stockCode.value || ''
    // T285：同一只票、同一条提示（停更日与文案都一样）⇒ 轮询重复命中的不是「新事件」，
    //   不再弹 toast（否则停牌股每 30s 弹一条）；提示块本身保持常驻，不清不重建。
    const sameTip = intradayStaleCode === code && !!intradayStale.value
      && intradayStale.value.note === stale.note
    intradayStale.value = stale
    intradayStaleCode = code
    if (name) stockName.value = name
    intradayRaw = null
    intradayVisible.value = false
    intradayDate = ''
    intradayHistorical.value = false
    refreshIntradayLabel()
    if (intradayPriceSeries) intradayPriceSeries.setData([])
    if (intradayAvgSeries) intradayAvgSeries.setData([])
    if (intradayVolSeries) intradayVolSeries.setData([])
    if (chartMode.value === 'intraday' && !sameTip) showToast(stale.note, 'warning')
  }

  // T285：分时轮询的统一入口 —— **残值态与正常态都必须挂**。
  //   病灶：残值分支 `applyIntradayStale(...); return` 落在 `setInterval` 之前 ⇒
  //   首次进入即残值的票永不重拉，复牌/恢复交易后「数据已停更」不会自动解除
  //   （只能切到 K线 再切回来）。
  function _ensureIntradayTimer() {
    if (chartMode.value !== 'intraday') return
    if (intradayTimer) clearInterval(intradayTimer)
    intradayTimer = setInterval(() => {
      if (chartMode.value === 'intraday' && stockCode.value) loadIntraday(true)
    }, 30000)
  }

  async function loadIntraday(forceRefresh = false) {
    if (!stockCode.value) return
    const code = stockCode.value
    const mySeq = ++intradaySeq
    // 切股才清残值提示（同一只票的轮询刷新不清，防提示块闪断）
    if (intradayStaleCode && intradayStaleCode !== code) { intradayStale.value = null; intradayStaleCode = '' }
    if (!forceRefresh) {
      const cached = await klineCacheGet(`${code}_intraday`)
      if (cached && cached.data && cached.data.points && cached.data.points.length) {
        const _cstale = _intradayStaleOf(cached.data)
        if (_cstale) { applyIntradayStale(_cstale, cached.data.name); _ensureIntradayTimer(); return }
        intradayStale.value = null; intradayStaleCode = ''
        intradayRaw = cached.data.points
        intradayDate = cached.data.date || ''
        intradayPreClose = cached.data.pre_close || 0
        intradayHistorical.value = cached.data.points_is_historical === true
        refreshIntradayLabel()
        if (cached.data.name) stockName.value = cached.data.name
        if (chartMode.value !== 'intraday') return
        await nextTick()
        initIntradayChart()
        // T287：缓存命中成功路径也必须挂轮询 —— 否则 T287 修好缓存后，分时页会
        //   「读缓存 → 画图 → 永不轮询」，把「白等一次请求」换成「停在旧分时」。
        _ensureIntradayTimer()
        return
      }
    }
    try {
      let d
      if (_isCommodityCode(code)) {
        // 商品分时：走商品接口，并把结构映射成下游期望的 points/date/pre_close/name
        const r = await fetchJSON(`/api/commodity/intraday?code=${encodeURIComponent(code)}`, 20000, 1)
        if (mySeq !== intradaySeq) return
        const pts = (r && r.points) || []
        if (!pts.length) { showToast((r && r.name ? r.name : '该品种') + ' 暂无分时数据（24h 交易或源未返回）', 'info'); return }
        d = { points: pts.map(p => ({ time: p.time, price: p.price, avg: null, volume: null })),
              date: r.date, pre_close: r.prev_close, name: r.name, points_is_historical: false }
      } else {
        d = await fetchJSON(`/api/stock/intraday?code=${encodeURIComponent(code)}`, 20000, 1)
      }
      if (mySeq !== intradaySeq) return
      // T284：全 0 量占位点（退市/换码旧码）**先于**「有点」判定 —— 否则会画成今日分时线
      const _stale = _intradayStaleOf(d)
      if (_stale) { applyIntradayStale(_stale, d.name); _ensureIntradayTimer(); return }
      if (d.error || !d.points || !d.points.length) {
        if (d.error) { showToast(d.error, 'error'); return }
        const _np = d.no_points_reason
        if (d.code_not_found === true) { showToast('该代码查无此股（可能已退市或换码），请核对代码', 'warning'); return }
        if (_np === 'no_points_today') { showToast('今日暂无分时点（未开盘或停牌），可稍后重试', 'warning'); return }
        if (_np === 'data_unavailable') { showToast('分时源本次未返回数据（疑似源故障），可稍后重试', 'warning'); return }
        showToast('分时数据获取失败', 'error')
        return
      }
      // T285：恢复正常行情 ⇒ 残值提示必须一并解除（模板 v-if 同步消失）
      intradayStale.value = null
      intradayStaleCode = ''
      intradayRaw = d.points
      intradayDate = d.date || ''
      intradayPreClose = d.pre_close || 0
      intradayHistorical.value = d.points_is_historical === true
      refreshIntradayLabel()
      if (d.name) stockName.value = d.name
      klineCacheSet(`${code}_intraday`, { points: d.points, date: d.date, pre_close: d.pre_close, name: d.name,
        points_is_historical: d.points_is_historical === true, data_date: d.data_date || '', market_date: d.market_date || '' })
      if (chartMode.value !== 'intraday') return
      await nextTick()
      initIntradayChart()
      _ensureIntradayTimer()
    } catch (e) { if (mySeq === intradaySeq) showToast('分时加载失败: ' + e.message, 'error') }
  }
  let _initIntradayTries = 0
  function initIntradayChart() { const container = intradayRef.value; if (!container) return; if (chartMode.value !== 'intraday') { _initIntradayTries = 0; return }; const rect = container.getBoundingClientRect(); if (rect.width <= 10 || rect.height <= 10) { if (_initIntradayTries < 20) { _initIntradayTries++; setTimeout(initIntradayChart, 50) } else { _initIntradayTries = 0 }; return }; _initIntradayTries = 0; if (intradayChart) { intradayChart.resize(rect.width, rect.height) } else { const iT = getChartThemeOptions(); const iC = getCrosshairThemeOptions(); intradayChart = createChart(container, { width: rect.width, height: rect.height, layout: { ...iT.layout, type: ColorType.Solid }, grid: iT.grid, crosshair: { mode: CrosshairMode.Normal, ...iC }, rightPriceScale: { ...iT.rightPriceScale, minimumWidth: 76 }, timeScale: { ...iT.timeScale, timeVisible: true, secondsVisible: false } }); intradayPriceSeries = intradayChart.addSeries(LineSeries, { color: '#4d6bfe', lineWidth: 2 }); intradayAvgSeries = intradayChart.addSeries(LineSeries, { color: '#f59e0b', lineWidth: 1, lineStyle: 2, crosshairMarkerVisible: false }); intradayVolSeries = intradayChart.addSeries(HistogramSeries, { color: 'rgba(77,107,254,.35)', priceFormat: { type: 'volume' }, priceScaleId: '' }); intradayChart.priceScale('').applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } }); intradayChart.subscribeCrosshairMove((param) => { if (!param || !param.time || !param.point) { intradayVisible.value = false; return }; const key = typeof param.time === 'number' ? param.time : String(param.time); const pt = intradayMap[key]; if (!pt) { intradayVisible.value = false; return }; const pct = (intradayPreClose > 0 && !intradayHistorical.value) ? ((pt.price - intradayPreClose) / intradayPreClose * 100) : null; intradayData.value = { name: stockName.value || stockCode.value, time: pt.time.slice(0, 2) + ':' + pt.time.slice(2), price: pt.price, avg: pt.avg, pct: pct == null ? null : +pct.toFixed(2), volume: pt.volume, preClose: intradayPreClose }; const cRect = container.getBoundingClientRect(); const x = param.point.x, y = param.point.y; const tw = 160; intradayStyle.value = { left: (x > cRect.width / 2 ? x - tw - 15 : x + 15) + 'px', top: Math.max(10, Math.min(y - 60, cRect.height - 160)) + 'px' }; intradayVisible.value = true }); intradayResizeObserver = new ResizeObserver(entries => { const { width, height } = entries[0].contentRect; if (intradayChart && width > 0 && height > 0) intradayChart.resize(width, height) }); intradayResizeObserver.observe(container) }; renderIntraday() }
  function renderIntraday() { if (!intradayChart || !intradayRaw) return; const pts = intradayRaw; intradayMap = {}; const priceData = [], avgData = [], volData = []; pts.forEach(p => { const ts = intradayTimeToTs(p.time); intradayMap[ts] = p; priceData.push({ time: ts, value: p.price }); avgData.push({ time: ts, value: p.avg || p.price }); volData.push({ time: ts, value: p.volume, color: intradayHistorical.value ? 'rgba(148,163,184,.45)' : (p.price >= intradayPreClose ? 'rgba(239,68,68,.45)' : 'rgba(34,197,94,.45)') }) }); intradayPriceSeries.setData(priceData); intradayAvgSeries.setData(avgData); intradayVolSeries.setData(volData); intradayChart.timeScale().fitContent() }
  function destroyIntraday() { if (intradayTimer) { clearInterval(intradayTimer); intradayTimer = null }; if (intradayResizeObserver) { intradayResizeObserver.disconnect(); intradayResizeObserver = null }; if (intradayChart) { intradayChart.remove(); intradayChart = null }; intradayPriceSeries = null; intradayAvgSeries = null; intradayVolSeries = null; intradayRaw = null; intradayVisible.value = false; intradayHistorical.value = false }

  // ── 路由/store 监听 ──
  watch(() => route.query.code, (newCode) => { marketMode.value = route.query.market === 'commodity' ? 'commodity' : 'stock'; if (newCode) { const codeStr = String(newCode); const isIndex = /^sh000|^sz399/.test(codeStr); stockCode.value = isIndex ? codeStr : codeStr.replace(/^(sz|sh|bj)/, ''); if (klineStore.activeIndicators && klineStore.activeIndicators.length > 0) { activeIndicators.value = [...klineStore.activeIndicators] }; loadKline() } else if (klineStore.stockCode && !stockCode.value) { const codeStr = klineStore.stockCode; const isIndex = /^sh000|^sz399/.test(codeStr); stockCode.value = isIndex ? codeStr : codeStr.replace(/^(sz|sh|bj)/, ''); if (klineStore.activeIndicators && klineStore.activeIndicators.length > 0) { activeIndicators.value = [...klineStore.activeIndicators] }; loadKline() } }, { immediate: true })
  watch(activeIndicators, async (newVal, oldVal) => { klineStore.setActiveIndicators([...activeIndicators.value]); await nextTick(); if (klData.value.length && chart) { refreshIndicators(); renderPanes() } }, { deep: true })

  // ── 生命周期 ──
  onMounted(async () => { /* M76：历史下拉的外点守卫前置到**挂载同步前缀** —— 原在 `await loadStrategies()` 之后注册，冷启动期间点下拉外收不起来（守卫迟到·DM-403 对偶形态）。守卫只依赖点击时 DOM，与加载无关。 */ _closeHistoryOnDocClick = (e) => { const wrapper = document.querySelector('.code-input-wrapper'); if (wrapper && !wrapper.contains(e.target)) { showHistory.value = false } }; document.addEventListener('click', _closeHistoryOnDocClick); await nextTick(); document.addEventListener('keydown', onSideViewKeydown); window.addEventListener('resize', onViewResize); try { showChan.value = localStorage.getItem('kline_show_chan') === '1' } catch (e) {}; await loadStrategies(); if (!route.query.code && klineStore.stockCode) { stockCode.value = klineStore.stockCode; stockName.value = klineStore.stockName; klData.value = klineStore.klineData || []; sigs.value = klineStore.signals || []; summary.value = klineStore.summary; latestClose.value = klineStore.latestClose; latestChg.value = klineStore.latestChg; latestPct.value = klineStore.latestPct; stockInfo.value = klineStore.stockInfo; backtestResult.value = klineStore.backtestResult; if (klineStore.activeIndicators && klineStore.activeIndicators.length > 0) { activeIndicators.value = [...klineStore.activeIndicators] }; if (klData.value.length) { initChart(() => { renderAll(); detectSignalsByStrategies() }) } } })
  onActivated(() => { nextTick(() => { if (chartMode.value === 'kline') { if (!chart && klData.value.length) { initChart(() => renderAll()) } else if (chart && klData.value.length && !document.querySelector('.chart-wrap canvas')) { try { chart.remove() } catch (e) {}; chart = null; initChart(() => renderAll()) } } else if (chartMode.value === 'intraday') { if (!intradayChart && intradayRaw) initIntradayChart() } }); if (tradingHours.value) { stopAutoRefresh(); startAutoRefresh() } })
  onDeactivated(() => { stopAutoRefresh(); if (intradayTimer) { clearInterval(intradayTimer); intradayTimer = null } })
  onUnmounted(() => { document.removeEventListener('keydown', onSideViewKeydown); window.removeEventListener('resize', onViewResize); if (_closeHistoryOnDocClick) { document.removeEventListener('click', _closeHistoryOnDocClick); _closeHistoryOnDocClick = null }; if (_renderMarkersTimer) { clearTimeout(_renderMarkersTimer); _renderMarkersTimer = null }; stopAutoRefresh(); destroyIntraday(); if (_markerTimer) { clearTimeout(_markerTimer); _markerTimer = null }; if (resizeObserver) { resizeObserver.disconnect(); resizeObserver = null }; if (chart) { chart.remove(); chart = null }; cSeries = null; vSeries = null; markersInstance = null; maSeries = {}; bbSeries = { upper: null, mid: null, lower: null }; sarSeries = null; resetCustomMaSeries(); macdMacdSeries = null; macdSignalSeries = null; macdHistSeries = null; kSeries = null; dSeries = null; jSeries = null; rsiSeries = null; cciSeries = null; wrSeries = null; dmiPlusSeries = null; dmiMinusSeries = null; dmiAdxSeries = null; obvSeries = null })

  // ── 返回所有模板需要的绑定 ──
  // ── T699（2026-11-21）：显式平移/缩放 API（给可见按钮与键盘用）──
  //   为什么必须有：拖动/滚轮/触控板手势在不同设备上表现不一（触控板手势可能被系统或扩展吃掉、
  //   不少用户不知道要「按住左键拖」），因此需要一条**看得见、点得到、位移量确定**的路径。
  //   位移单位 = 可见 K 线根数（8 根 ≈ 一次明确的翻页）。
  function panByBars(bars) {
    if (!chart || !bars) return false
    try {
      const ts = chart.timeScale()
      const range = ts.getVisibleLogicalRange && ts.getVisibleLogicalRange()
      if (!range || !(range.to > range.from)) return false
      ts.setVisibleLogicalRange({ from: range.from + bars, to: range.to + bars })
      return true
    } catch (e) { return false }
  }
  function zoomByBars(factor) {
    if (!chart || !factor) return false
    try {
      const ts = chart.timeScale()
      const range = ts.getVisibleLogicalRange && ts.getVisibleLogicalRange()
      if (!range) return false
      const span = range.to - range.from
      const mid = (range.from + range.to) / 2
      const half = Math.max(5, span * factor / 2)
      ts.setVisibleLogicalRange({ from: mid - half, to: mid + half })
      return true
    } catch (e) { return false }
  }
  function fitChart() {
    try { if (!chart) return false; chart.timeScale().fitContent(); return true } catch (e) { return false }
  }

  return {
    stockCode, stockName, latestClose, latestChg, latestPct, loading, chartLoading,
    dataTime, dataDate, phaseLabel, isTradingDay, klData, sigs, summary,
    backtestResult, backtestInfo, accuracyResult, accuracyLoading,
    accuracyTotalStrategies, accuracyDateRange, stockInfo,
    ktype, chartMode, showStrategyPanel, showBacktestPanel, showAccuracyPanel,
    strategies, strategyCategories, enabledStrategies, depStrategyMap,
    stockHistory, showHistory, addToHistory, selectFromHistory, clearHistory,
    jumpToAnalysis, signalScore, signalFilter, showAllSignals,
    crosshairVisible, crosshairData, crosshairStyle,
    chartRef, intradayRef, intradayVisible, intradayData, intradayStyle,
    intradayDateLabel, intradayStale, intradayHistorical, activeIndicators, isRealtime, tradingHours,
    backtestTotalCount, filteredBacktestResult, hasBacktestNoTrade,
    sortedAccuracyResult, bestStrategy, categorySummary, smartAnalysis, indicatorCaveat,
    sideViews, activeSideView, btTab, smartTab, switchSideView,
    filteredSignals, displayedSignals, isAllSelected, isPartialSelected,
    toggleSelectAll, onStrategyChange, getStrategyCategory, accuracyScoreClass,
    selectOnlyStrategy, formatDate, fmtP, emptyText, formatVolume, formatAmount,
    chartAreaHeight, toggleIndicator, toggleChan, chanLoading, chanTitle, chanSummary,
    showChan, chanData, clearStockCache, loadKline, runBacktest, runAccuracyTest,
    exportBacktest, exportAccuracy, shortIndicator, todayStr, isToday,
    isCommodity, marketMode,  // T703：供工具栏/侧栏区分股票与商品
    switchMode, switchKtype,  // DM-124：漏返 switchKtype/switchMode → KlineView 解构 undefined → 模板 @switch-ktype 绑 undefined，周期/分时切换完全失效（DM-115 十五轮"周期切换"误判为 CDP 环境问题的真根因）
    panByBars, zoomByBars, fitChart,   // T699：可见按钮/键盘的平移缩放入口
    fmtRawTime,
  }
}

import { defineStore } from 'pinia'

// 简单的localStorage持久化辅助函数
const STORAGE_KEY = 'kline-store-v2'

function loadFromStorage() {
  try {
    const saved = localStorage.getItem(STORAGE_KEY)
    if (saved) {
      return JSON.parse(saved)
    }
  } catch (e) {
    console.warn('Failed to load kline store from localStorage:', e)
  }
  return null
}

function saveToStorage(state) {
  try {
    const toSave = {
      stockCode: state.stockCode,
      stockName: state.stockName,
      latestClose: state.latestClose,
      latestChg: state.latestChg,
      latestPct: state.latestPct,
      summary: state.summary,
      stockInfo: state.stockInfo,
      activeIndicators: state.activeIndicators,
      enabledStrategies: state.enabledStrategies,
      strategiesInitialized: state.strategiesInitialized
    }
    localStorage.setItem(STORAGE_KEY, JSON.stringify(toSave))
  } catch (e) {
    console.warn('Failed to save kline store to localStorage:', e)
  }
}

// 初始化时从localStorage加载
const savedState = loadFromStorage()

export const useKlineStore = defineStore('kline', {
  state: () => ({
    stockCode: savedState?.stockCode || '',
    stockName: savedState?.stockName || '',
    klineData: [],
    signals: [],
    summary: savedState?.summary || null,
    latestClose: savedState?.latestClose || 0,
    latestChg: savedState?.latestChg || 0,
    latestPct: savedState?.latestPct || '0.00',
    stockInfo: savedState?.stockInfo || null,
    backtestResult: null,
    activeIndicators: savedState?.activeIndicators || ['ma5', 'ma10', 'ma20'],
    enabledStrategies: savedState?.enabledStrategies ?? null,
    strategiesInitialized: savedState?.strategiesInitialized ?? false
  }),
  actions: {
    setKlineData({ stockCode, stockName, klineData, signals, latestClose, latestChg, latestPct, summary, stockInfo, activeIndicators }) {
      this.stockCode = stockCode || ''
      this.stockName = stockName || ''
      this.klineData = klineData || []
      this.signals = signals || []
      this.summary = summary || null
      this.latestClose = latestClose || 0
      this.latestChg = latestChg || 0
      this.latestPct = latestPct || '0.00'
      this.stockInfo = stockInfo || null
      if (activeIndicators) {
        this.activeIndicators = [...activeIndicators]
      }
      // 保存到localStorage
      saveToStorage(this.$state)
    },
    setBacktestResult(result) {
      this.backtestResult = result
    },
    setActiveIndicators(indicators) {
      this.activeIndicators = [...indicators]
      saveToStorage(this.$state)
    },
    setEnabledStrategies(strategies) {
      this.enabledStrategies = [...strategies]
      this.strategiesInitialized = true
      saveToStorage(this.$state)
    }
  }
})
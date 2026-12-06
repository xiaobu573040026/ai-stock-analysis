// ═══════════════════════════════════════════════════════════════════
// useChartTheme.js — 将 CSS 主题变量映射到 lightweight-charts 配置
// 2026-08-26 DM-106 后：应安桥要求移除暗黑主题模式，仅保留浅色主题。
// ═══════════════════════════════════════════════════════════════════
import { ref, onMounted, onUnmounted, watch } from 'vue'

/** 仅浅色主题（暗黑模式已移除，此函数保留签名以兼容旧引用） */
function getCurrentTheme() {
  return 'light'
}

/** A股蜡烛颜色配置（红涨绿跌） */
const CANDLE_COLORS = {
  upColor: '#ef4444',
  downColor: '#22c55e',
  borderUpColor: '#ef4444',
  borderDownColor: '#22c55e',
  wickUpColor: '#ef4444',
  wickDownColor: '#22c55e',
}

/** 成交量颜色（A股：红涨绿跌，半透明） */
const VOLUME_UP_COLOR = 'rgba(239,68,68,.35)'
const VOLUME_DOWN_COLOR = 'rgba(34,197,94,.35)'

/** 返回 createChart 配置（浅色固定） */
export function getChartThemeOptions() {
  return {
    layout: {
      background: { type: 'solid', color: '#f8f9ff' },
      textColor: '#374151',
    },
    grid: {
      vertLines: { color: '#f3f4f6' },
      horzLines: { color: '#f3f4f6' },
    },
    rightPriceScale: {
      borderColor: '#e6e9f2',
    },
    timeScale: {
      borderColor: '#e6e9f2',
    },
  }
}

/** 返回主题对应的十字准星配置（浅色固定） */
export function getCrosshairThemeOptions() {
  return {
    vertLine: {
      color: 'rgba(77,107,254,.25)',
      labelBackgroundColor: '#fff',
    },
    horzLine: {
      color: 'rgba(77,107,254,.25)',
      labelBackgroundColor: '#fff',
    },
  }
}

/** 蜡烛图颜色（A股红涨绿跌） */
export function getCandleColors() {
  return { ...CANDLE_COLORS }
}

/** 成交量柱颜色 */
export function getVolumeColors() {
  return { up: VOLUME_UP_COLOR, down: VOLUME_DOWN_COLOR }
}

/**
 * useChartTheme composable — 浅色主题（暗黑模式已移除，保留接口兼容）
 * @param {object|null} chartRef - lightweight-charts 图表实例的 ref
 * @returns {{ theme: Ref<string>, applyThemeToChart: Function }}
 */
export function useChartTheme(chartRef) {
  const theme = ref('light')
  let observer = null

  function applyThemeToChart(chart) {
    if (!chart) return
    try {
      const opts = getChartThemeOptions()
      const crosshairOpts = getCrosshairThemeOptions()
      chart.applyOptions({
        layout: opts.layout,
        grid: opts.grid,
        rightPriceScale: { ...opts.rightPriceScale },
        timeScale: { ...opts.timeScale },
        crosshair: crosshairOpts,
      })
    } catch (e) {
      console.warn('[ChartTheme] applyOptions failed:', e)
    }
  }

  onMounted(() => {
    // 暗黑模式已移除，不再需要 MutationObserver 监听 data-theme
  })

  onUnmounted(() => {
    if (observer) {
      observer.disconnect()
      observer = null
    }
  })

  // 主题变化时自动更新图表（固定浅色，保留机制）
  if (chartRef) {
    watch(theme, () => {
      applyThemeToChart(chartRef.value)
    })
  }

  return { theme, applyThemeToChart, getCurrentTheme }
}

<template>
  <div class="kline-layout">
    <KlineToolbar
      v-model:stockCode="stockCode" v-model:showHistory="showHistory"
      :stock-name="stockName" :latest-close="latestClose" :latest-chg="latestChg" :latest-pct="latestPct"
      :loading="loading" :kl-data-length="klData.length" :trading-hours="tradingHours"
      :accuracy-loading="accuracyLoading" :data-date="dataDate" :phase-label="phaseLabel"
      :is-trading-day="isTradingDay" :chart-mode="chartMode" :ktype="ktype"
      :active-indicators="activeIndicators" :show-chan="showChan" :chan-loading="chanLoading"
      :chan-title="chanTitle" :summary="summary" :stock-history="stockHistory" :is-commodity="isCommodity"
      :today-str="todayStr"
      @load-kline="loadKline" @run-backtest="runBacktest" @run-accuracy-test="runAccuracyTest"
      @jump-to-analysis="jumpToAnalysis" @clear-history="clearHistory"
      @select-from-history="selectFromHistory" @switch-mode="switchMode"
      @switch-ktype="switchKtype" @toggle-indicator="toggleIndicator"
      @toggle-chan="toggleChan" @clear-stock-cache="clearStockCache"
    />
    <div class="kline-body">
      <div class="chart-area">
        <div class="chart-wrap" ref="chartRef" v-show="chartMode==='kline'" :style="{ height: chartAreaHeight + 'px' }">
          <div v-if="showChan && chanSummary" class="chan-summary-float"><i class="fas fa-dragon"></i> {{ chanSummary }}</div>
          <div class="chart-drag-hint" title="拖动 / Shift+滚轮 / 触控板横滑 / ←→ 键 = 平移；滚轮或双指捏合 = 缩放">拖动 · Shift+滚轮 · ←→ 平移 | 滚轮 缩放</div>
          <div v-if="chartLoading" class="kline-loading-mask"><span class="kline-loading-spin"></span> 加载中...</div>
          <div v-else-if="!klData.length" class="kline-empty"><i class="fas fa-chart-line"></i><span>{{ emptyText }}</span></div>
          <div class="crosshair-tooltip" :class="{visible: crosshairVisible}" :style="crosshairStyle">
            <div class="tooltip-header"><span class="tooltip-stock-name">{{ stockName || '--' }}</span><span class="tooltip-date">{{ crosshairData.time }}</span></div>
            <div class="tooltip-body">
              <div class="tooltip-row"><span class="tooltip-label">开盘</span><span class="tooltip-value">{{ fmtP(crosshairData.open) }}</span></div>
              <div class="tooltip-row"><span class="tooltip-label">最高</span><span class="tooltip-value profit-pos">{{ fmtP(crosshairData.high) }}</span></div>
              <div class="tooltip-row"><span class="tooltip-label">最低</span><span class="tooltip-value profit-neg">{{ fmtP(crosshairData.low) }}</span></div>
              <div class="tooltip-row"><span class="tooltip-label">收盘</span><span class="tooltip-value" :class="crosshairData.close>=crosshairData.open?'profit-pos':'profit-neg'">{{ fmtP(crosshairData.close) }}</span></div>
              <div class="tooltip-row"><span class="tooltip-label">成交量</span><span class="tooltip-value">{{ formatVolume(crosshairData.volume) }}</span></div>
              <div class="tooltip-row" v-if="crosshairData.changePct !== undefined"><span class="tooltip-label">涨跌幅</span><span class="tooltip-value" :class="crosshairData.changePct>=0?'profit-pos':'profit-neg'">{{ crosshairData.changePct>=0?'+':'' }}{{ crosshairData.changePct }}%</span></div>
            </div>
            <!-- T152：信号来自「建议停用」策略时补角标（复用 depStrategyMap 单一真相源，与策略面板/信号列表/密码本口径一致；纯前端条件渲染，可逆） -->
            <div class="tooltip-signal" v-if="crosshairData.signal"><span class="tooltip-signal-badge" :class="crosshairData.signal.type">{{ crosshairData.signal.type==='buy'?'买':'卖' }}</span><span class="tooltip-signal-name">{{ crosshairData.signal.indicator }}</span><span v-if="depStrategyMap[crosshairData.signal.strategy]" class="tooltip-signal-dep" :title="depStrategyMap[crosshairData.signal.strategy]">建议停用</span></div>
          </div>
        </div>
        <!-- M100：指标面板口径提示（窗口含无涨跌幅交易日 / 历史不足 20 根 ⇒ MA/BOLL/RSI 参考性弱；不改数值） -->
        <div class="chart-caveat" v-if="chartMode==='kline' && indicatorCaveat"><i class="fas fa-info-circle"></i> {{ indicatorCaveat }}</div>
        <div class="chart-footer" v-if="klData.length && chartMode==='kline'">
          <span class="chart-info"><i class="fas fa-chart-bar"></i> {{ klData.length }}条K线</span>
          <span class="chart-info"><i class="fas fa-bell"></i> {{ sigs.length }}个信号</span>
          <span class="chart-info"><i class="fas fa-sliders-h"></i> {{ activeIndicators.length }}个指标</span>
          <span class="chart-info" v-if="backtestResult"><i class="fas fa-check-circle"></i> {{ Object.keys(backtestResult).length }}个策略回测</span>
        </div>
        <div class="chart-wrap intraday-wrap" ref="intradayRef" v-show="chartMode==='intraday'">
          <div class="intraday-date-bar" v-if="intradayDateLabel"><i class="fas fa-calendar-day"></i> {{ intradayDateLabel }}<template v-if="isToday(intradayDate) && phaseLabel">· {{ phaseLabel }}</template><template v-if="intradayHistorical"> · 非今日行情</template></div>
          <!-- T284：残值占位态（退市/换码旧码）—— 源只回一根量为 0 的点，不得画成今日分时线 -->
          <div class="intraday-stale" v-if="intradayStale">
            <i class="fas fa-circle-pause"></i>
            <div class="intraday-stale-body">
              <div class="intraday-stale-title">{{ intradayStale.note }}</div>
              <div class="intraday-stale-sub">该标的今日无成交（停牌 / 退市 / 换码均可能），不代表今日走势；可切到「K线」查看历史日K与停更披露</div>
            </div>
          </div>
          <div class="intraday-tooltip" :class="{visible: intradayVisible}" :style="intradayStyle">
            <div class="tooltip-header"><span class="tooltip-stock-name">{{ intradayData.name }}</span><span class="tooltip-date">{{ intradayData.time }}</span></div>
            <div class="tooltip-body">
              <div class="tooltip-row"><span class="tooltip-label">价格</span><span class="tooltip-value" :class="intradayData.price>=intradayData.preClose?'profit-pos':'profit-neg'">{{ fmtP(intradayData.price) }}</span></div>
              <div class="tooltip-row"><span class="tooltip-label">均价</span><span class="tooltip-value">{{ fmtP(intradayData.avg) }}</span></div>
              <div class="tooltip-row"><span class="tooltip-label">涨跌幅</span><span class="tooltip-value" :class="intradayData.pct==null?'':(intradayData.pct>=0?'profit-pos':'profit-neg')">{{ intradayData.pct==null ? '--' : ((intradayData.pct>=0?'+':'') + intradayData.pct + '%') }}</span></div>
              <div class="tooltip-row"><span class="tooltip-label">成交量</span><span class="tooltip-value">{{ formatVolume(intradayData.volume) }}</span></div>
            </div>
          </div>
        </div>
      </div>
      <KlineSidePanel :side-views="sideViews" :active-side-view="activeSideView" @switch-side-view="switchSideView">
        <template #quote>
          <KlineQuotePanel :stock-info="stockInfo" :stock-name="stockName" :stock-code="stockCode" :latest-close="latestClose" :latest-chg="latestChg" :latest-pct="latestPct" :kline-date="dataDate" :format-volume="formatVolume" :format-amount="formatAmount" />
        </template>
        <template #smart>
          <KlineSmartPanel :smart-tab="smartTab" :smart-analysis="smartAnalysis" :strategies="strategies" :strategy-categories="strategyCategories" :enabled-strategies="enabledStrategies" :is-all-selected="isAllSelected" :is-partial-selected="isPartialSelected" @update:smart-tab="v => smartTab = v" @toggle-select-all="toggleSelectAll" @toggle-strategy="toggleStrategyById" />
        </template>
        <template #backtest>
          <KlineBacktestPanel :bt-tab="btTab" :show-backtest-panel="showBacktestPanel" :show-accuracy-panel="showAccuracyPanel" :backtest-result="backtestResult" :backtest-info="backtestInfo" :backtest-total-count="backtestTotalCount" :filtered-backtest-result="filteredBacktestResult" :best-strategy="bestStrategy" :category-summary="categorySummary" :accuracy-date-range="accuracyDateRange" :sorted-accuracy-result="sortedAccuracyResult" :sigs="sigs" :filtered-signals="filteredSignals" :displayed-signals="displayedSignals" :signal-filter="signalFilter" :show-all-signals="showAllSignals" :loading="loading" :dep-strategy-map="depStrategyMap" :get-strategy-category="getStrategyCategory" :accuracy-score-class="accuracyScoreClass" :format-date="formatDate" :short-indicator="shortIndicator" :fmt-p="fmtP" @update:bt-tab="v => btTab = v" @update:signal-filter="v => signalFilter = v" @update:show-all-signals="v => showAllSignals = v" @toggle-backtest-panel="showBacktestPanel = !showBacktestPanel" @export-backtest="exportBacktest" @export-accuracy="exportAccuracy" @select-only-strategy="selectOnlyStrategy" />
        </template>
      </KlineSidePanel>
    </div>
  </div>
</template>

<script setup>
import { useKline } from '../composables/useKline'
import KlineToolbar from '../components/kline/KlineToolbar.vue'
import KlineSidePanel from '../components/kline/KlineSidePanel.vue'
import KlineQuotePanel from '../components/kline/KlineQuotePanel.vue'
import KlineSmartPanel from '../components/kline/KlineSmartPanel.vue'
import KlineBacktestPanel from '../components/kline/KlineBacktestPanel.vue'

const {
  stockCode, stockName, latestClose, latestChg, latestPct, loading, chartLoading,
  dataDate, phaseLabel, isTradingDay, klData, sigs, summary,
  backtestResult, backtestInfo, accuracyLoading, accuracyDateRange,
  showBacktestPanel, showAccuracyPanel,
  stockInfo, chartMode, ktype,
  strategies, strategyCategories, enabledStrategies, depStrategyMap,
  stockHistory, showHistory, clearHistory, selectFromHistory,
  jumpToAnalysis, signalFilter, showAllSignals,
  crosshairVisible, crosshairData, crosshairStyle,
  chartRef, intradayRef, intradayVisible, intradayData, intradayStyle,
  intradayDateLabel, intradayStale, intradayHistorical, activeIndicators, tradingHours,
  backtestTotalCount, filteredBacktestResult, bestStrategy, categorySummary,
  sortedAccuracyResult, smartAnalysis, indicatorCaveat,
  sideViews, activeSideView, btTab, smartTab, switchSideView,
  filteredSignals, displayedSignals, isAllSelected, isPartialSelected,
  toggleSelectAll, onStrategyChange, getStrategyCategory, accuracyScoreClass,
  selectOnlyStrategy, formatDate, fmtP, emptyText, formatVolume, formatAmount,
  chartAreaHeight, toggleIndicator, toggleChan, chanLoading, chanTitle, chanSummary,
  showChan, clearStockCache, loadKline, runBacktest, runAccuracyTest,
  exportBacktest, exportAccuracy, shortIndicator, todayStr, isToday, switchMode, switchKtype,
  isCommodity,   // T703：商品模式（hf_/nf_/gds_）
  panByBars, zoomByBars, fitChart,   // T699：可见平移/缩放控件 + 键盘
} = useKline()

function toggleStrategyById(id) {
  const idx = enabledStrategies.value.indexOf(id)
  if (idx >= 0) enabledStrategies.value.splice(idx, 1)
  else enabledStrategies.value.push(id)
  onStrategyChange()
}
</script>

<style scoped>
.kline-layout { display: flex; flex-direction: column; backdrop-filter: blur(14px) saturate(140%); -webkit-backdrop-filter: blur(14px) saturate(140%); min-height: 100%; background: rgba(255,255,255,.72); }
.kline-body { display: flex; align-items: stretch; }
.chart-area { flex: 1; min-width: 0; display: flex; flex-direction: column; background: linear-gradient(180deg, #fdfdff, #f8fafd); }
.chan-summary-float { position: absolute; top: 8px; left: 10px; z-index: 25; display: inline-flex; align-items: center; gap: 6px; font-size: 11px; font-weight: 600; color: #b45309; background: rgba(255,251,235,.94); border: 1px solid rgba(245,158,11,.38); border-radius: 999px; padding: 3px 12px; backdrop-filter: blur(8px) saturate(150%); pointer-events: none; box-shadow: 0 2px 10px rgba(180,83,9,.14); white-space: nowrap; }
.chan-summary-float i { color: #d97706; }
.kline-loading-mask { position: absolute; inset: 0; z-index: 30; display: flex; align-items: center; justify-content: center; gap: 8px; background: rgba(248,249,255,.82); color: var(--text2); font-size: 13px; }
.kline-loading-spin { width: 18px; height: 18px; border: 2px solid rgba(79,110,247,.25); border-top-color: var(--primary, #4f6ef7); border-radius: 50%; animation: klineSpin .8s linear infinite; }
@keyframes klineSpin { to { transform: rotate(360deg) } }
.chart-drag-hint { position: absolute; top: 8px; right: 70px; z-index: 14; font-size: 10px; color: #94a3b8; background: rgba(255,255,255,.82); border-radius: 4px; padding: 2px 6px; pointer-events: none; }
/* T701：图表容器禁止文字选中 —— 外部用户脚本会强注入 `user-select:text !important`，
   拖拽平移时会顺手选中一片文字（蓝色高亮），这里用更高的类特异性压回去。 */
.chart-wrap, .chart-wrap * { -webkit-user-select: none !important; user-select: none !important; }
.chart-wrap { position: relative; flex-shrink: 0; background: rgba(255,255,255,.72); border: 1px solid var(--border2); border-radius: 10px; overflow: hidden; }
/* T2c：分时图原为固定 520px，与 K 线主图（useKline mainPaneFactor = max(480, innerHeight-190)）不一致 ——
   大屏切到分时图会骤变矮、小屏又偏高。改为同口径自适应高度，切换时不再跳变。 */
.intraday-wrap { height: max(480px, calc(100vh - 190px)); }
.intraday-date-bar { position: absolute; top: 8px; left: 8px; z-index: 20; display: inline-flex; align-items: center; gap: 5px; font-size: 11px; font-weight: 600; color: var(--primary); background: rgba(255,255,255,.9); border: 1px solid rgba(77,107,254,.25); border-radius: 6px; padding: 3px 9px; backdrop-filter: blur(6px); pointer-events: none; }
.intraday-date-bar i { font-size: 10px; }
/* T284：残值占位态常驻提示（不遮挡交互，窄屏自适应，禁固定宽度） */
.intraday-stale { position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); z-index: 25; display: flex; align-items: flex-start; gap: 10px; max-width: min(520px, calc(100% - 24px)); box-sizing: border-box; padding: 14px 16px; border: 1px solid var(--border); border-radius: 10px; background: rgba(255,255,255,.96); box-shadow: 0 6px 20px rgba(0,0,0,.08); backdrop-filter: blur(6px); pointer-events: none; }
.intraday-stale > i { font-size: 16px; color: var(--text3); margin-top: 2px; }
.intraday-stale-title { font-size: 13px; font-weight: 600; color: var(--text); line-height: 1.5; }
.intraday-stale-sub { margin-top: 4px; font-size: 11.5px; color: var(--text3); line-height: 1.5; }
.kline-empty { position: absolute; inset: 0; z-index: 25; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; color: var(--text3); font-size: 13px; background: linear-gradient(180deg, #fdfdff, #f8fafd); }
.kline-empty i { font-size: 34px; opacity: .3; color: var(--primary); }
.crosshair-tooltip, .intraday-tooltip { position: absolute; z-index: 100; background: rgba(255,255,255,0.96); border: 1px solid var(--border); border-radius: 8px; box-shadow: 0 4px 16px rgba(0,0,0,.12); pointer-events: none; opacity: 0; transform: translateY(4px); transition: opacity 0.1s, transform 0.1s; min-width: 150px; backdrop-filter: blur(8px); }
.crosshair-tooltip.visible, .intraday-tooltip.visible { opacity: 1; transform: translateY(0); }
.crosshair-tooltip { min-width: 160px; }
.tooltip-header { padding: 6px 10px; background: linear-gradient(135deg, var(--bg), var(--bg)); border-bottom: 1px solid var(--border); border-radius: 8px 8px 0 0; display: flex; justify-content: space-between; align-items: center; }
.tooltip-stock-name { font-size: 12px; font-weight: 700; color: var(--text); }
.tooltip-date { font-size: 10px; color: var(--text3); font-family: Consolas, monospace; }
.tooltip-body { padding: 6px 10px; }
.tooltip-row { display: flex; justify-content: space-between; align-items: center; padding: 2px 0; }
.tooltip-label { font-size: 10px; color: var(--text3); }
.tooltip-value { font-size: 11px; font-weight: 600; font-family: Consolas, monospace; color: var(--text); }
.tooltip-value.profit-pos { color: #ef4444; }
.tooltip-value.profit-neg { color: #22c55e; }
.tooltip-signal { padding: 4px 10px; border-top: 1px solid var(--border); display: flex; align-items: center; gap: 6px; }
.tooltip-signal-badge { font-size: 9px; font-weight: 700; padding: 1px 5px; border-radius: 3px; }
.tooltip-signal-badge.buy { background: #dcfce7; color: #16a34a; }
.tooltip-signal-badge.sell { background: #fee2e2; color: #dc2626; }
.tooltip-signal-name { font-size: 10px; color: var(--text2); }
/* T152：建议停用角标（与 KlineSmartPanel `.strategy-dep-badge` 同款配色/语义） */
.tooltip-signal-dep { font-size: 9px; font-weight: 700; color: #b45309; background: rgba(217,119,6,.14); border: 1px solid rgba(217,119,6,.35); border-radius: 5px; padding: 0 4px; margin-left: 4px; flex-shrink: 0; cursor: help; white-space: nowrap; }
/* M100：指标面板口径提示（同 M97 `.range-note` / M99 `.irr-note` 视觉语言）——窄屏自动换行，不撑破布局 */
.chart-caveat { display: flex; align-items: flex-start; gap: 5px; padding: 4px 10px; font-size: 10px; line-height: 1.5; color: var(--text2); background: var(--bg-tertiary); border-top: 1px solid var(--border2); flex-shrink: 0; word-break: break-word; }
.chart-caveat i { font-size: 10px; margin-top: 2px; flex-shrink: 0; color: var(--primary); }
.chart-footer { display: flex; align-items: center; gap: 12px; padding: 4px 10px; background: var(--bg); border-top: 1px solid var(--border); font-size: 10px; color: var(--text3); flex-shrink: 0; }
.chart-info { display: flex; align-items: center; gap: 3px; }
.chart-info i { font-size: 9px; }
/* M70：窄屏（≤768）右栏 KlineSidePanel 的 .right-panel 在自身媒体查询里变 width:100%，
   但 .kline-body 仍是 row ⇒ chart-area(flex:1;min-width:0) 被压到 **0px**（实测 375 时
   chart-wrap 宽仅 2px：整页看不到 K 线，连空态提示都被 overflow:hidden 裁没）。
   改 column 使图表与右栏上下堆叠（可逆：删掉即回退）。 */
@media (max-width: 768px) {
  .kline-body { flex-direction: column; }
  .chart-area { min-height: 60vh; }
}
</style>

<template>
  <div>
    <div class="bt-tabs">
      <button class="bt-tab" :class="{on: btTab==='strategy'}" @click="$emit('update:btTab','strategy')"><i class="fas fa-chart-bar"></i> 策略回测</button>
      <button class="bt-tab" :class="{on: btTab==='accuracy'}" @click="$emit('update:btTab','accuracy')"><i class="fas fa-bullseye"></i> 信号回测</button>
      <button class="bt-tab" :class="{on: btTab==='signals'}" @click="$emit('update:btTab','signals')"><i class="fas fa-bell"></i> 信号列表</button>
    </div>
    <template v-if="btTab === 'strategy'">
      <div class="panel backtest-panel" v-if="backtestResult && filteredBacktestResult.length > 0">
        <div class="panel-hd" @click="$emit('toggleBacktestPanel')" style="cursor:pointer;">
          <i class="fas fa-chart-bar"></i> 策略回测
          <span class="bt-filter-info">(共{{ backtestTotalCount }}个策略，有效{{ filteredBacktestResult.length }}个)</span>
          <button class="bt-btn-export" @click.stop="$emit('exportBacktest')" title="导出"><i class="fas fa-download"></i></button>
          <i class="fas" :class="showBacktestPanel?'fa-chevron-up':'fa-chevron-down'" style="margin-left:auto;"></i>
        </div>
        <div class="panel-bd backtest-content" v-show="showBacktestPanel">
          <div class="bt-overview">
            <div class="bt-overview-item" v-if="backtestInfo"><span class="bt-overview-label"><i class="fas fa-calendar-days"></i> 回测区间</span><span class="bt-overview-val">{{ backtestInfo.start_date }} ~ {{ backtestInfo.end_date }}</span></div>
            <div class="bt-overview-item" v-if="backtestInfo"><span class="bt-overview-label"><i class="fas fa-calendar-day"></i> 交易天数</span><span class="bt-overview-val">{{ backtestInfo.total_days }}天</span></div>
            <div class="bt-overview-item"><span class="bt-overview-label"><i class="fas fa-trophy"></i> 最优策略</span><span class="bt-overview-val bt-ov-best">{{ filteredBacktestResult[0]?.strategy_name }}</span></div>
            <div class="bt-overview-item"><span class="bt-overview-label"><i class="fas fa-rocket"></i> 最高收益</span><span class="bt-overview-val bt-ov-hl">{{ filteredBacktestResult[0]?.total_return_pct>=0?'+':'' }}{{ filteredBacktestResult[0]?.total_return_pct }}%</span></div>
            <div class="bt-overview-item" v-if="bestStrategy"><span class="bt-overview-label"><i class="fas fa-star"></i> 推荐策略</span><span class="bt-overview-val bt-ov-best"><i class="fas fa-circle-check"></i> {{ bestStrategy.strategy_name }}</span></div>
          </div>
          <div class="bt-category-summary" v-if="categorySummary.length > 0">
            <div class="bt-category-title"><i class="fas fa-layer-group"></i> 分类表现</div>
            <div class="bt-category-grid">
              <div v-for="cat in categorySummary" :key="cat.name" class="bt-category-item" :class="cat.avgReturn>=0?'cat-pos':'cat-neg'">
                <span class="bt-category-name">{{ cat.name }}</span>
                <span class="bt-category-count">{{ cat.count }}个</span>
                <span class="bt-category-return">{{ cat.avgReturn>=0?'+':'' }}{{ cat.avgReturn }}%</span>
              </div>
            </div>
          </div>
          <div class="bt-table-wrap" v-if="filteredBacktestResult.length">
            <table class="bt-table">
              <thead><tr><th>#</th><th>策略</th><th>总收益</th><th>年化</th><th>胜率</th><th>交易</th><th>回撤</th><th>盈亏比</th></tr></thead>
              <tbody>
                <tr v-for="(strat, index) in filteredBacktestResult" :key="strat.key">
                  <td><span class="bt-rank" :class="index < 3 ? 'rank-' + (index + 1) : ''">{{ index + 1 }}</span></td>
                  <td class="bt-name"><button class="bt-btn-only-mini" @click="$emit('selectOnlyStrategy', strat.key)" title="只选此策略">单选</button>{{ strat.strategy_name }}<span v-if="depStrategyMap && depStrategyMap[strat.key]" class="bt-dep-badge" :title="depStrategyMap[strat.key]">建议停用</span><span class="bt-cat">{{ getStrategyCategory(strat.key) }}</span></td>
                  <td class="bt-num" :class="strat.total_return_pct>=0?'profit-pos':'profit-neg'">{{ strat.total_return_pct>=0?'+':'' }}{{ strat.total_return_pct }}%</td>
                  <td class="bt-num" :class="strat.annualized_return>=0?'profit-pos':'profit-neg'">{{ strat.annualized_return }}%</td>
                  <td class="bt-num" :class="strat.win_rate>=50?'profit-pos':'profit-neg'">{{ strat.win_rate }}%</td>
                  <td class="bt-num">{{ strat.total_trades }}</td>
                  <td class="bt-num profit-neg">{{ strat.max_drawdown }}%</td>
                  <td class="bt-num">{{ strat.profit_loss_ratio === Infinity ? '∞' : strat.profit_loss_ratio }}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
      <div v-else class="side-empty"><i class="fas fa-chart-bar"></i><span>暂无策略回测数据，可点击工具栏「信号回测」生成</span></div>
    </template>
    <template v-if="btTab === 'accuracy'">
      <div class="panel accuracy-panel" v-if="sortedAccuracyResult.length > 0">
        <div class="panel-hd">
          <i class="fas fa-bullseye"></i> 信号回测
          <button class="bt-btn-export" @click.stop="$emit('exportAccuracy')" title="导出"><i class="fas fa-download"></i></button>
          <i class="fas" :class="showAccuracyPanel?'fa-chevron-up':'fa-chevron-down'" style="margin-left:auto;"></i>
        </div>
        <div class="bt-overview" v-if="accuracyDateRange">
          <div class="bt-overview-item"><span class="bt-overview-label"><i class="fas fa-calendar-days"></i> 回测区间</span><span class="bt-overview-val">{{ accuracyDateRange.start }} ~ {{ accuracyDateRange.end }}</span></div>
          <div class="bt-overview-item"><span class="bt-overview-label"><i class="fas fa-layer-group"></i> 有效策略</span><span class="bt-overview-val">{{ sortedAccuracyResult.length }}</span></div>
          <div class="bt-overview-item"><span class="bt-overview-label"><i class="fas fa-trophy"></i> 最高评分</span><span class="bt-overview-val bt-ov-buy">{{ sortedAccuracyResult[0]?.overall_score }}%</span></div>
          <div class="bt-overview-item"><span class="bt-overview-label"><i class="fas fa-medal"></i> 最优策略</span><span class="bt-overview-val">{{ sortedAccuracyResult[0]?.name }}</span></div>
        </div>
        <div class="panel-bd accuracy-content" v-show="showAccuracyPanel">
          <div class="bt-table-wrap">
            <table class="bt-table">
              <thead><tr><th>#</th><th>策略</th><th>综合评分</th><th>买入准确</th><th>卖出准确</th><th>买入/卖出次</th><th>1日收益</th></tr></thead>
              <tbody>
                <tr v-for="(data, index) in sortedAccuracyResult" :key="data.key">
                  <td><span class="bt-rank" :class="index < 3 ? 'rank-' + (index + 1) : ''">{{ index + 1 }}</span></td>
                  <td class="bt-name"><button class="bt-btn-only-mini" @click="$emit('selectOnlyStrategy', data.key)" title="只选此策略">单选</button>{{ data.name }}<span v-if="depStrategyMap && depStrategyMap[data.key]" class="bt-dep-badge" :title="depStrategyMap[data.key]">建议停用</span></td>
                  <td class="bt-num" :class="accuracyScoreClass(data.overall_score)">{{ data.overall_score }}%</td>
                  <td class="bt-num" :class="(data.buy?.weighted_accuracy||0)>=55?'profit-pos':'profit-neg'">{{ data.buy?.weighted_accuracy ?? '--' }}%</td>
                  <td class="bt-num" :class="(data.sell?.weighted_accuracy||0)>=55?'profit-pos':'profit-neg'">{{ data.sell?.weighted_accuracy ?? '--' }}%</td>
                  <td class="bt-num">{{ data.buy?.total ?? '--' }} / {{ data.sell?.total ?? '--' }}</td>
                  <td class="bt-num" :class="(data.buy?.avg_return?.[1]||0)>=0?'profit-pos':'profit-neg'">{{ (data.buy?.avg_return?.[1]||0)>=0?'+':'' }}{{ data.buy?.avg_return?.[1] ?? '--' }}%</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      </div>
      <div v-else class="side-empty"><i class="fas fa-bullseye"></i><span>暂无信号回测数据，可点击工具栏「信号回测」生成</span></div>
    </template>
    <template v-if="btTab === 'signals'">
      <div class="panel sig-panel">
        <div class="panel-hd">
          <i class="fas fa-bell"></i> 信号列表 <span class="sig-count">{{ filteredSignals.length }}/{{ sigs.length }}</span>
          <div class="sig-filters">
            <button class="sig-filter-btn" :class="signalFilter==='all'?'active':''" @click="$emit('update:signalFilter','all')">全部</button>
            <button class="sig-filter-btn buy" :class="signalFilter==='buy'?'active':''" @click="$emit('update:signalFilter','buy')">买入</button>
            <button class="sig-filter-btn sell" :class="signalFilter==='sell'?'active':''" @click="$emit('update:signalFilter','sell')">卖出</button>
          </div>
        </div>
        <div class="bt-overview" v-if="sigs.length">
          <div class="bt-overview-item"><span class="bt-overview-label"><i class="fas fa-bell"></i> 信号总数</span><span class="bt-overview-val">{{ sigs.length }}</span></div>
          <div class="bt-overview-item"><span class="bt-overview-label"><i class="fas fa-arrow-trend-up"></i> 买入信号</span><span class="bt-overview-val bt-ov-buy">{{ sigs.filter(s => s.type === 'buy').length }}</span></div>
          <div class="bt-overview-item"><span class="bt-overview-label"><i class="fas fa-arrow-trend-down"></i> 卖出信号</span><span class="bt-overview-val bt-ov-sell">{{ sigs.filter(s => s.type === 'sell').length }}</span></div>
          <div class="bt-overview-item"><span class="bt-overview-label"><i class="fas fa-calendar-day"></i> 最早日期</span><span class="bt-overview-val">{{ sigs.length ? formatDate(sigs[0].date) : '--' }}</span></div>
          <div class="bt-overview-item"><span class="bt-overview-label"><i class="fas fa-calendar-day"></i> 最新日期</span><span class="bt-overview-val">{{ sigs.length ? formatDate(sigs[sigs.length - 1].date) : '--' }}</span></div>
        </div>
        <div class="panel-bd sig-list">
          <div v-for="(s,i) in displayedSignals" :key="i" class="sig-row" :class="[s.type, { 'sig-row-dep': depStrategyMap && depStrategyMap[s.strategy] }]">
            <span class="sig-date">{{ formatDate(s.date) }}</span>
            <span class="sig-name">{{ shortIndicator(s.indicator) }}</span>
            <span v-if="depStrategyMap && depStrategyMap[s.strategy]" class="sig-dep-badge" :title="depStrategyMap[s.strategy]">建议停用</span>
            <span class="sig-price">{{ fmtP(s.price) }}</span>
            <span class="sig-type" :class="s.type">{{ s.type==='buy'?'买':'卖' }}</span>
          </div>
          <div v-if="!showAllSignals && filteredSignals.length > 50" class="sig-load-more" @click="$emit('update:showAllSignals', true)"><i class="fas fa-chevron-down"></i> 加载全部 {{ filteredSignals.length }} 条信号</div>
          <div v-if="showAllSignals && filteredSignals.length > 50" class="sig-load-more" @click="$emit('update:showAllSignals', false)"><i class="fas fa-chevron-up"></i> 收起，只显示最近50条</div>
          <div v-if="!sigs.length&&!loading" class="empty-tip"><i class="fas fa-bell-slash"></i><span>暂无信号数据 —— 请先查询股票，并在「智能分析」页勾选启用策略</span></div>
        </div>
      </div>
    </template>
  </div>
</template>

<script setup>
defineProps({
  btTab: String, showBacktestPanel: Boolean, showAccuracyPanel: Boolean,
  backtestResult: Object, backtestInfo: Object, backtestTotalCount: Number,
  filteredBacktestResult: Array, bestStrategy: Object, categorySummary: Array,
  accuracyDateRange: Object, sortedAccuracyResult: Array,
  sigs: Array, filteredSignals: Array, displayedSignals: Array,
  signalFilter: String, showAllSignals: Boolean, loading: Boolean,
  depStrategyMap: Object,
  getStrategyCategory: Function, accuracyScoreClass: Function,
  formatDate: Function, shortIndicator: Function, fmtP: Function,
})
defineEmits([
  'update:btTab', 'update:signalFilter', 'update:showAllSignals',
  'toggleBacktestPanel', 'exportBacktest', 'exportAccuracy',
  'selectOnlyStrategy',
])
</script>

<style scoped>
.bt-tabs { display: flex; gap: 2px; padding: 6px 6px 4px; background: #fafbfc; position: sticky; top: 0; z-index: 5; border-bottom: 1px solid var(--border); margin-bottom: 8px; }
.bt-tab { flex: 1; display: inline-flex; align-items: center; justify-content: center; gap: 4px; padding: 6px 8px; border-radius: 8px; border: 1px solid transparent; background: transparent; color: var(--text2); font-size: 11px; font-weight: 600; cursor: pointer; white-space: nowrap; transition: all .15s; }
.bt-tab:hover { background: rgba(77,107,254,.08); color: var(--primary); }
.bt-tab.on { background: linear-gradient(135deg, rgba(77,107,254,.14), rgba(124,58,237,.10)); color: var(--primary); border-color: rgba(77,107,254,.2); font-weight: 700; }
.panel { background: rgba(255,255,255,.72); margin: 4px 6px; border-radius: 12px; border: 1px solid var(--border); box-shadow: 0 1px 3px rgba(0,0,0,.06), 0 1px 2px rgba(0,0,0,.04); overflow: hidden; transition: all 0.2s ease; }
.panel:hover { box-shadow: 0 4px 12px rgba(0,0,0,.08), 0 2px 4px rgba(0,0,0,.04); transform: translateY(-1px); }
.panel-hd { padding: 10px 14px; font-size: 12px; font-weight: 600; color: var(--text); background: linear-gradient(135deg, var(--bg), var(--bg)); display: flex; align-items: center; gap: 8px; border-bottom: 1px solid var(--border); cursor: pointer; }
.panel-hd i { color: #3b82f6; font-size: 13px; }
.sig-count { margin-left: auto; background: var(--border); padding: 1px 6px; border-radius: 8px; font-size: 10px; color: var(--text2); }
.panel-bd { padding: 8px; }
.bt-filter-info { font-size: 10px; color: #9ca3af; font-weight: 400; }
.bt-btn-export { background: none; border: none; color: #3b82f6; cursor: pointer; font-size: 11px; padding: 4px 8px; margin-left: 8px; border-radius: 6px; transition: all 0.15s; }
.bt-btn-export:hover { background: #eff6ff; }
.bt-overview { display: flex; flex-wrap: wrap; align-items: center; gap: 4px 14px; padding: 4px 10px; margin-bottom: 6px; background: linear-gradient(135deg, #f8f9ff, #eef2ff); border: 1px solid var(--border); border-radius: 8px; font-size: 10.5px; }
.bt-overview-item { display: flex; align-items: center; gap: 4px; }
.bt-overview-label { font-size: 9.5px; color: var(--text3); font-weight: 500; display: inline-flex; align-items: center; gap: 3px; white-space: nowrap; }
.bt-overview-label i { font-size: 9px; }
.bt-overview-val { font-size: 11.5px; font-weight: 700; color: var(--text); }
.bt-overview-val.bt-ov-buy { color: #dc2626; }
.bt-overview-val.bt-ov-sell { color: #16a34a; }
.bt-overview-val.bt-ov-best { color: #4f6ef7; font-size: 12px; display: inline-flex; align-items: center; gap: 3px; }
.bt-overview-val.bt-ov-best i { font-size: 10px; color: #f59e0b; }
.bt-overview-val.bt-ov-hl { color: #dc2626; font-size: 15px; font-weight: 800; letter-spacing: .02em; }
.bt-category-summary { margin-bottom: 12px; }
.bt-category-title { font-size: 12px; font-weight: 700; color: #374151; margin-bottom: 8px; }
.bt-category-grid { display: flex; flex-wrap: wrap; gap: 6px; }
.bt-category-item { display: flex; align-items: center; gap: 6px; padding: 4px 10px; border-radius: 999px; font-size: 11px; border: 1px solid; transition: all 0.15s; }
.bt-category-item.cat-pos { background: rgba(220,38,38,.06); border-color: rgba(220,38,38,.2); }
.bt-category-item.cat-neg { background: rgba(22,163,74,.06); border-color: rgba(22,163,74,.2); }
.bt-category-item:hover { filter: brightness(1.03); }
.bt-category-name { color: #1e293b; font-weight: 600; }
.bt-category-count { color: var(--text3); font-size: 10px; }
.bt-category-return { font-weight: 800; font-size: 12px; }
.bt-category-item.cat-pos .bt-category-return { color: #dc2626; }
.bt-category-item.cat-neg .bt-category-return { color: #16a34a; }
.bt-table-wrap { overflow-x: auto; }
.bt-table { width: 100%; border-collapse: collapse; font-size: 11px; }
.bt-table th { text-align: left; padding: 5px 6px; font-size: 10px; font-weight: 600; color: var(--text3); background: #f8f9ff; border-bottom: 1px solid var(--border); white-space: nowrap; }
.bt-table td { padding: 5px 6px; border-bottom: 1px dashed #eef0f4; white-space: nowrap; }
.bt-table tbody tr { transition: background .12s; }
.bt-table tbody tr:hover { background: rgba(79,110,247,.05); }
.bt-table .bt-name { font-weight: 600; color: var(--text); white-space: nowrap; }
.bt-table .bt-cat { font-size: 9px; color: var(--text3); font-weight: 400; margin-left: 4px; }
.bt-table .bt-num { text-align: right; font-variant-numeric: tabular-nums; }
.bt-table th:nth-child(n+3) { text-align: right; }
.bt-rank { display: inline-flex; align-items: center; justify-content: center; width: 18px; height: 18px; border-radius: 50%; font-size: 10px; font-weight: 700; background: var(--bg); color: var(--text3); }
.bt-rank.rank-1 { background: linear-gradient(135deg,#f59e0b,#fbbf24); color: #fff; }
.bt-rank.rank-2 { background: linear-gradient(135deg,#94a3b8,#cbd5e1); color: #fff; }
.bt-rank.rank-3 { background: linear-gradient(135deg,#b45309,#d97706); color: #fff; }
/* DM-111：单选按钮与策略名固定间距、垂直居中——避免挤在一起显得歪歪扭扭 */
.bt-btn-only-mini { font-size: 9.5px; color: var(--primary); background: rgba(79,110,247,.08); border: 1px solid rgba(79,110,247,.2); border-radius: 6px; padding: 1px 7px; cursor: pointer; margin-right: 8px; vertical-align: middle; flex-shrink: 0; }
.bt-btn-only-mini:hover { background: rgba(79,110,247,.15); }
.bt-name { display: inline-flex; align-items: center; white-space: nowrap; }
.accuracy-content { max-height: 400px; overflow-y: auto; }
.sig-panel { display: flex; flex-direction: column; }
.sig-panel .panel-bd { padding: 8px; }
.sig-filters { display: flex; gap: 4px; margin-left: auto; }
.sig-filter-btn { padding: 2px 8px; border-radius: 3px; font-size: 10px; cursor: pointer; border: 1px solid #d1d5db; background: rgba(255,255,255,.72); color: var(--text2); }
.sig-filter-btn.active { background: #3b82f6; color: #fff; border-color: var(--primary); }
.sig-filter-btn.buy.active { background: #16a34a; border-color: #16a34a; }
.sig-filter-btn.sell.active { background: #dc2626; border-color: #dc2626; }
.sig-list { max-height: 350px; overflow-y: auto; flex-shrink: 0; }
.sig-row { display: flex; align-items: center; gap: 6px; padding: 5px 8px; border-radius: 4px; margin-bottom: 2px; font-size: 10px; transition: background 0.1s; }
.sig-row:hover { filter: brightness(0.95); }
.sig-row.buy { background: #f0fdf4; border-left: 2px solid #22c55e; }
.sig-row.sell { background: #fef2f2; border-left: 2px solid #ef4444; }
.sig-date { color: var(--text3); width: 56px; font-family: Consolas, monospace; font-size: 10px; flex-shrink: 0; }
.sig-name { flex: 1; color: #1e293b; font-size: 10px; font-weight: 500; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sig-price { font-family: Consolas, monospace; font-weight: 600; width: 52px; text-align: right; flex-shrink: 0; }
.sig-type { padding: 2px 6px; border-radius: 3px; font-size: 9px; font-weight: 700; flex-shrink: 0; }
.sig-type.buy { background: #dcfce7; color: #16a34a; }
.sig-type.sell { background: #fee2e2; color: #dc2626; }
.sig-load-more { text-align: center; padding: 8px; font-size: 11px; color: #3b82f6; cursor: pointer; border-top: 1px solid var(--border); transition: all 0.15s; font-weight: 500; }
.sig-load-more:hover { background: #eff6ff; }
.sig-load-more i { margin-right: 4px; }
.empty-tip { text-align: center; color: #9ca3af; padding: 30px; font-size: 12px; display: flex; flex-direction: column; align-items: center; gap: 8px; }
.empty-tip i { font-size: 24px; opacity: 0.3; }
.side-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 48px 16px; color: var(--text3); font-size: 12px; }
.side-empty i { font-size: 26px; opacity: .5; }
.profit-pos { color: #ef4444; }
.profit-neg { color: #22c55e; }
/* T62：建议停用策略标记（纯前端条件渲染，可逆） */
.bt-dep-badge { font-size: 9px; font-weight: 700; color: #b45309; background: rgba(217,119,6,.12); border: 1px solid rgba(217,119,6,.3); border-radius: 6px; padding: 0 5px; margin-left: 5px; cursor: help; white-space: nowrap; }
.sig-row-dep { opacity: .72; }
.sig-dep-badge { font-size: 8.5px; font-weight: 700; color: #b45309; background: rgba(217,119,6,.14); border-radius: 5px; padding: 0 4px; flex-shrink: 0; cursor: help; white-space: nowrap; }
.score-high { color: #22c55e; }
.score-medium { color: #f59e0b; }
.score-low { color: #ef4444; }
</style>

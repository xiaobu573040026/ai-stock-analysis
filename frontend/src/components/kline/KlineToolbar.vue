<template>
  <div class="kline-toolbar">
    <div class="toolbar-left">
      <div class="code-input-wrapper">
        <input type="text" :value="stockCode" @input="$emit('update:stockCode', $event.target.value)" :placeholder="isCommodity ? '品种代码' : '股票代码'" @keydown.enter="$emit('loadKline', true)" class="code-input">
        <button class="btn btn-icon" @click="$emit('update:showHistory', !showHistory)" title="历史记录">
          <i class="fas fa-history"></i>
        </button>
        <!-- M79：空态不再「点了没反应」——原 `v-if="showHistory && stockHistory.length > 0"`
             使无历史时点按钮下拉不出现、无 toast、图标无变化（DM-403 家族「入口有、内容无、零提示」）。
             改为按 showHistory 门控 + 空态分支渲「暂无历史记录」（可逆：条件渲染）。 -->
        <div class="history-dropdown" v-if="showHistory">
          <div class="history-header">
            <span>历史记录</span>
            <button class="btn btn-sm btn-outline" v-if="stockHistory.length > 0" @click.stop="$emit('clearHistory')" title="清空历史查询记录">清空</button>
          </div>
          <div class="history-list" v-if="stockHistory.length > 0">
            <div class="history-item" v-for="item in stockHistory" :key="item.code" @click="$emit('selectFromHistory', item)">
              <span class="history-code">{{ item.code }}</span>
              <span class="history-name">{{ item.name }}</span>
              <span class="history-time">{{ item.time }}</span>
            </div>
          </div>
          <div class="history-empty" v-else>
            <i class="fas fa-clock-rotate-left"></i>
            <span class="history-empty-title">暂无历史记录</span>
            <span class="history-empty-hint">查询股票后会自动记录，方便快速切回</span>
          </div>
        </div>
      </div>
      <button class="btn btn-primary" @click="$emit('loadKline', true)" :disabled="loading">
        <AppIcon :name="loading?'zap':'search'" :size="13" :class="loading?'app-spin':''" /> {{ loading?'加载中...':'查询' }}
      </button>
      <button class="btn btn-warning" @click="$emit('runBacktest')" :disabled="loading || !klDataLength || isCommodity"
            :title="isCommodity ? '商品暂不支持策略回测（策略库为 A 股专有）' : '用 43 个内置策略对该标的做历史回测'">
        <i class="fas fa-chart-bar"></i> 策略回测{{ tradingHours ? '(不含今日)' : '' }}
      </button>
      <button class="btn btn-success" @click="$emit('runAccuracyTest')" :disabled="accuracyLoading || !klDataLength || isCommodity"
            :title="isCommodity ? '商品暂不支持信号回测（口径为 A 股策略胜率）' : '统计各策略的信号历史胜率'">
        <i class="fas" :class="accuracyLoading?'fa-spinner fa-spin':'fa-bullseye'"></i> 信号回测{{ tradingHours ? '(不含今日)' : '' }}
      </button>
      <button class="btn btn-ai" @click="$emit('jumpToAnalysis')" :disabled="!klDataLength" title="跳转到AI分析：自动创建或复用该股票的历史会话">
        <i class="fas fa-robot"></i> AI分析
      </button>
      <span class="stock-info" v-if="stockName">
        <b class="stock-title">{{ stockName }}</b>
        <span class="stock-code-badge">{{ stockCode }}</span>
        <span class="price-box">
          <span class="current-price">{{ fmtClose }}</span>
          <span class="change-box" :class="chgColor">
            <span class="change-value">{{ chgSign }}{{ fmtChg }}</span>
            <span class="change-pct">{{ fmtPct }}%</span>
          </span>
        </span>
      </span>
      <span class="trading-status" v-if="stockName">
        <span class="status-badge" :class="(phaseLabel==='盘中'||phaseLabel==='24小时交易')?'status-live':'status-closed'">
          <i class="fas" :class="(phaseLabel==='盘中'||phaseLabel==='24小时交易')?'fa-circle':'fa-moon'"></i>
          {{ phaseLabel || (tradingHours ? '盘中' : '已收盘') }}
        </span>
        <span class="data-time-badge" v-if="dataDate" :class="{ 'data-stale': klineStale }" :title="klineStale ? 'K线数据日远早于今日（可能停牌或代码已更换）' : '数据最新交易日（今日未出则回退盘中快照）'">
          <i class="fas fa-calendar-day"></i> 交易日 {{ dataDate }}
          <!-- T188：原文案「今日未出（回退盘中）」在 K 线长期断更（停牌 / 北交所旧码换码）时严重误导
               —— 实测 430047 数据日 2025-09-30、今日 2026-10-15，却说成「今日未出」。此处按差距分级。 -->
          <template v-if="klineStale">· 数据已停更</template>
          <template v-else-if="isTradingDay && dataDate !== todayStr()">· 今日未出（回退盘中）</template>
        </span>
      </span>
    </div>
    <div class="toolbar-center">
      <div class="indicator-group period-group">
        <span class="group-label">周期:</span>
        <button class="btn btn-sm" :class="chartMode==='intraday'?'btn-on':'btn-off'" @click="emitMode('intraday')" :disabled="loading || !stockCode">分时</button>
        <button v-for="p in [['day','日K'],['week','周K'],['month','月K']]" :key="p[0]"
          class="btn btn-sm" :class="chartMode==='kline'&&ktype===p[0]?'btn-on':'btn-off'"
          @click="emitKtype(p[0])" :disabled="loading">{{ p[1] }}</button>
      </div>
      <!-- T146：窄屏（≤768px / 触屏）「指标」折叠开关 —— 默认折叠「均线/指标/其他」三组 chips，
           把首屏剩余高度让给图表；展开状态用 localStorage 记忆（纯前端条件渲染，可逆）。 -->
      <button class="btn btn-sm ind-toggle" :class="indicatorsExpanded ? 'btn-on' : 'btn-off'"
        @click="toggleIndicators" :aria-expanded="indicatorsExpanded ? 'true' : 'false'"
        title="显示 / 隐藏 均线·指标·其他·缠论 参数">
        <i class="fas fa-sliders-h"></i> 指标<i class="fas" :class="indicatorsExpanded ? 'fa-chevron-up' : 'fa-chevron-down'"></i>
      </button>
      <div class="ind-collapsible" :class="{ 'is-open': indicatorsExpanded }">
      <div class="indicator-group">
        <span class="group-label">均线:</span>
        <button v-for="ma in [5,10,20,30,60]" :key="'ma'+ma"
          class="btn btn-sm" :class="activeIndicators.includes('ma'+ma)?'btn-on':'btn-off'"
          @click="$emit('toggleIndicator','ma'+ma)">MA{{ma}}</button>
      </div>
      <div class="indicator-group">
        <span class="group-label">指标:</span>
        <button class="btn btn-sm" :class="activeIndicators.includes('macd')?'btn-on':'btn-off'" @click="$emit('toggleIndicator','macd')">MACD</button>
        <button class="btn btn-sm" :class="activeIndicators.includes('kdj')?'btn-on':'btn-off'" @click="$emit('toggleIndicator','kdj')">KDJ</button>
        <button class="btn btn-sm" :class="activeIndicators.includes('rsi')?'btn-on':'btn-off'" @click="$emit('toggleIndicator','rsi')">RSI</button>
        <button class="btn btn-sm" :class="activeIndicators.includes('boll')?'btn-on':'btn-off'" @click="$emit('toggleIndicator','boll')">BOLL</button>
        <button class="btn btn-sm" :class="activeIndicators.includes('cci')?'btn-on':'btn-off'" @click="$emit('toggleIndicator','cci')">CCI</button>
      </div>
      <div class="indicator-group">
        <span class="group-label">其他:</span>
        <button class="btn btn-sm" :class="activeIndicators.includes('wr')?'btn-on':'btn-off'" @click="$emit('toggleIndicator','wr')">WR</button>
        <button class="btn btn-sm" :class="activeIndicators.includes('sar')?'btn-on':'btn-off'" @click="$emit('toggleIndicator','sar')">SAR</button>
        <button class="btn btn-sm" :class="activeIndicators.includes('dmi')?'btn-on':'btn-off'" @click="$emit('toggleIndicator','dmi')">DMI</button>
        <button class="btn btn-sm" :class="activeIndicators.includes('obv')?'btn-on':'btn-off'" @click="$emit('toggleIndicator','obv')">OBV</button>
        <button class="btn btn-sm" :class="activeIndicators.includes('vol')?'btn-on':'btn-off'" @click="$emit('toggleIndicator','vol')">成交量</button>
      </div>
      <div class="indicator-group">
        <span class="group-label">缠论:</span>
        <button class="btn btn-sm" :class="showChan?'btn-on':'btn-off'" @click="$emit('toggleChan')" :disabled="chanLoading || chartMode==='intraday' || isIndexCode(stockCode) || isCommodity"
          :title="isCommodity ? '缠论为 A 股日线专有结构，商品未适配' : chanTitle">{{ chanLoading ? '缠论…' : '缠论' }}</button>
      </div>
      </div>
    </div>
    <div class="toolbar-right">
      <button class="btn btn-sm btn-outline" @click="$emit('clearStockCache')" title="清除当前股票的浏览器缓存数据，重新获取最新">
        <i class="fas fa-broom"></i> 清缓存
      </button>
    </div>
  </div>
</template>

<script setup>
import { computed, ref } from 'vue'
import AppIcon from '../AppIcon.vue'
import { isStaleKlineDate } from '../../utils/quoteState'

function isIndexCode(c) { const s = String(c || ''); return /^(sh00\d{4}|sz399\d{3})$/.test(s) }

const props = defineProps({
  /** T703：当前标的是大宗商品（hf_/nf_/gds_）→ 股票专有的回测/缠论入口需置灰 */
  isCommodity: { type: Boolean, default: false },
  stockCode: String, stockName: String, latestClose: [Number, String], latestChg: Number, latestPct: String,
  loading: Boolean, klDataLength: Number, tradingHours: Boolean, accuracyLoading: Boolean,
  dataDate: String, phaseLabel: String, isTradingDay: Boolean,
  chartMode: String, ktype: String, activeIndicators: Array,
  showChan: Boolean, chanLoading: Boolean, chanTitle: String,
  summary: Object, stockHistory: Array, showHistory: Boolean, todayStr: Function,
})
// ── DM-130：行情展示健壮化（F 项）——最新价/涨跌额保留 2 位小数（浮点误差 168.5000000001 → 168.50），
// 值缺失/null 时降级 '--'，杜绝裸显 "null" / "undefined%" / 一长串小数位 的用户可见脏数据 ──
const fmtClose = computed(() => { const v = props.latestClose; if (v == null || isNaN(Number(v))) return '--'; return Number(v).toFixed(2) })
const fmtChg = computed(() => { const v = props.latestChg; if (v == null || isNaN(Number(v))) return '--'; return Number(v).toFixed(2) })
const chgSign = computed(() => { const v = props.latestChg; return v != null && v > 0 ? '+' : '' })
const fmtPct = computed(() => { const v = props.latestPct; if (v == null || v === '' || isNaN(Number(v))) return '--'; return Number(v).toFixed(2) })
const chgColor = computed(() => { const v = props.latestChg; if (v == null || isNaN(Number(v))) return ''; return v >= 0 ? 'profit-pos' : 'profit-neg' })
// T188：K 线断更判定 —— 阈值为 `utils/quoteState.js::isStaleKlineDate` 的唯一真相源
// （15 自然日；与 KlineQuotePanel 的披露条共用同一函数）。用于把「今日未出（回退盘中）」
// 与「数据已停更」两种语义分开，避免把「断更一年」误导成「今天还没出」。
const klineStale = computed(() => isStaleKlineDate(props.dataDate))
const emit = defineEmits([
  'update:stockCode', 'update:showHistory', 'loadKline', 'runBacktest', 'runAccuracyTest',
  'jumpToAnalysis', 'clearHistory', 'selectFromHistory', 'switchMode', 'switchKtype',
  'toggleIndicator', 'toggleChan', 'clearStockCache',
])
// DM-115: 周期/分时切换改用命名函数（内联 $emit 事件在 v-for 下间歇失效——Vue 3.5 编译产物
// onClick:l=>$emit(...) 的闭包捕获问题；命名函数作为稳定事件处理器，彻底规避）
function emitKtype(k) { emit('switchKtype', k) }
function emitMode(m) { emit('switchMode', m) }

// T146：窄屏「指标」折叠（≤768px / 触屏 默认折叠「均线/指标/其他」三组，把首屏让给图表）。
// 展开状态用 localStorage 记忆 → 用户偏好跨会话保持。可逆（纯前端条件渲染 + 断点）。
const IND_LS_KEY = 'kline.indicatorsExpanded'
const indicatorsExpanded = ref(false)
try { if (localStorage.getItem(IND_LS_KEY) === '1') indicatorsExpanded.value = true } catch (e) {}
function toggleIndicators() {
  indicatorsExpanded.value = !indicatorsExpanded.value
  try { localStorage.setItem(IND_LS_KEY, indicatorsExpanded.value ? '1' : '0') } catch (e) {}
}
</script>

<style scoped>
.kline-toolbar { display: flex; align-items: center; gap: 10px; padding: 8px 14px; border-bottom: 1px solid var(--border); flex-shrink: 0; flex-wrap: wrap; background: var(--header-grad); box-shadow: 0 1px 2px rgba(0,0,0,.04); }
/* M70：.kline-toolbar 有 flex-wrap，但 .toolbar-left 自身不换行 → 作为 flex item 的 min-content
   宽 = 各按钮之和（实测 375 溢出 178px，最右「AI分析」被 main.tab-content(overflow:hidden) 裁掉、
   用户点不到）。补 flex-wrap 使其内部换行（可逆）。 */
.toolbar-left { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.toolbar-center { display: flex; gap: 8px; flex-wrap: wrap; }
.toolbar-right { display: flex; align-items: center; gap: 8px; margin-left: auto; }
/* T146：窄屏「指标」折叠 —— 开关仅窄屏可见；窄屏默认收起「均线/指标/其他」三组，
   展开时（.is-open）恢复常显。把首屏纵向空间让给图表。可逆（断点 + 条件渲染）。 */
.ind-toggle { display: none; }
.ind-collapsible { display: flex; gap: 8px; flex-wrap: wrap; }
@media (max-width: 768px), (pointer: coarse) {
  .ind-toggle { display: inline-flex; }
  .ind-collapsible { display: none; width: 100%; }
  .ind-collapsible.is-open { display: flex; }
  /* T146：窄屏进一步压缩工具栏行距 / 内边距，把首屏纵向空间让给图表（可逆）。 */
  .kline-toolbar { padding: 6px 10px; gap: 6px; }
  .toolbar-left, .toolbar-center { gap: 6px; }
  .toolbar-right { margin-left: 0; }
}
.indicator-group { display: flex; align-items: center; gap: 3px; padding: 2px 6px; background: var(--bg); border-radius: 6px; border: 1px solid var(--border); }
.group-label { font-size: 10px; color: var(--text3); font-weight: 600; }
.code-input { width: 110px; padding: 7px 12px; border: 1px solid var(--border); border-radius: 8px; font-size: 13px; transition: all .2s; background: var(--input-bg); color: var(--text); }
.code-input:focus { outline: none; border-color: var(--primary); box-shadow: 0 0 0 3px rgba(77,107,254,.12); background: var(--input-bg-focus); }
.code-input-wrapper { position: relative; display: flex; align-items: center; gap: 2px; }
.code-input-wrapper .btn-icon { padding: 7px 8px; border: 1px solid var(--border); border-radius: 8px; background: var(--input-bg); cursor: pointer; color: var(--text2); }
.code-input-wrapper .btn-icon:hover { background: var(--bg-tertiary); color: var(--primary); }
.history-dropdown { position: absolute; top: 100%; left: 0; width: 280px; max-height: 350px; background: var(--glass-strong); border: 1px solid var(--border); border-radius: 8px; box-shadow: var(--shadow-md); z-index: 1000; overflow: hidden; backdrop-filter: blur(16px) saturate(150%); }
.history-header { display: flex; justify-content: space-between; align-items: center; padding: 8px 12px; border-bottom: 1px solid var(--border); font-size: 12px; color: var(--text2); }
.history-list { max-height: 300px; overflow-y: auto; }
.history-item { display: flex; align-items: center; padding: 8px 12px; cursor: pointer; transition: background .15s; gap: 8px; }
.history-item:hover { background: var(--primary-light); }
.history-code { font-weight: 600; color: var(--primary); min-width: 60px; }
.history-name { flex: 1; color: var(--text); font-size: 13px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.history-time { font-size: 11px; color: var(--text3); }
/* M79：历史下拉空态（无记录时给出可见反馈，替代原先的零反应） */
.history-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; padding: 22px 16px; color: var(--text3); text-align: center; }
.history-empty i { font-size: 22px; color: var(--text3); opacity: .55; }
.history-empty-title { font-size: 13px; font-weight: 600; color: var(--text2); }
.history-empty-hint { font-size: 11px; color: var(--text3); line-height: 1.5; }
.btn { padding: 7px 14px; border-radius: 8px; font-size: 12px; cursor: pointer; border: 1px solid; transition: all .2s; font-weight: 500; display: inline-flex; align-items: center; gap: 5px; }
.btn-primary { background: linear-gradient(135deg, #818cf8, var(--primary)); color: #fff; border-color: var(--primary); box-shadow: 0 4px 10px rgba(77,107,254,.28); }
.btn-primary:hover { background: linear-gradient(135deg, var(--primary), #7d9bff); transform: translateY(-1px); box-shadow: 0 6px 14px rgba(77,107,254,.4); }
.btn-warning { background: linear-gradient(135deg, #f59e0b, #d97706); color: #fff; border-color: #f59e0b; box-shadow: 0 2px 4px rgba(245,158,11,.3); }
.btn-warning:hover { background: linear-gradient(135deg, #d97706, #b45309); transform: translateY(-1px); }
.btn-success { background: linear-gradient(135deg, #22c55e, #16a34a); color: #fff; border-color: #22c55e; box-shadow: 0 2px 4px rgba(34,197,94,.3); }
.btn-success:hover { background: linear-gradient(135deg, #16a34a, #15803d); transform: translateY(-1px); }
.btn-ai { background: linear-gradient(135deg, #4d6bfe, #6d8bff); color: #fff; border-color: #4d6bfe; box-shadow: 0 2px 4px rgba(77,107,254,.3); }
.btn-ai:hover { background: linear-gradient(135deg, #3b5bf0, #4d6bfe); transform: translateY(-1px); }
.btn-sm { padding: 4px 10px; font-size: 11px; border-radius: 6px; font-weight: 500; }
.btn-on { background: linear-gradient(135deg, var(--primary), var(--primary)); color: #fff; border-color: var(--primary); box-shadow: 0 4px 10px rgba(77,107,254,.28); font-weight: 600; }
.btn-off { background: var(--input-bg); color: var(--text2); border: 1px solid var(--border); box-shadow: 0 1px 2px rgba(0,0,0,.05); }
.btn-off:hover { background: var(--bg-tertiary); border-color: var(--text3); color: var(--text); }
.stock-info { display: flex; align-items: center; gap: 10px; padding: 6px 12px; background: var(--glass-bg); border-radius: 8px; border: 1px solid var(--border); }
.stock-title { font-size: 14px; font-weight: 700; color: var(--text); }
.stock-code-badge { font-size: 11px; color: var(--success); background: var(--fall-bg); padding: 2px 6px; border-radius: 4px; font-weight: 500; }
.trading-status { display: flex; align-items: center; }
.status-badge { display: flex; align-items: center; gap: 4px; font-size: 11px; font-weight: 600; padding: 3px 8px; border-radius: 4px; }
.status-live { color: var(--danger); background: var(--rise-bg); animation: pulse-live 1.5s ease-in-out infinite; }
.status-live i { font-size: 8px; }
.status-closed { color: var(--text2); background: var(--bg-tertiary); }
.data-time-badge { display: inline-flex; align-items: center; gap: 4px; font-size: 11px; font-weight: 500; color: var(--text2); padding: 3px 8px; border-radius: 4px; background: rgba(77,107,254,.08); border: 1px solid rgba(77,107,254,.18); white-space: nowrap; }
.data-time-badge i { font-size: 10px; color: var(--primary); }
/* T188：K线断更态（数据日远早于今日）—— 由蓝转黄，与「今日未出」的正常回退区分开 */
.data-time-badge.data-stale { color: #92400e; background: rgba(245,158,11,.10); border-color: rgba(245,158,11,.38); }
.data-time-badge.data-stale i { color: #d97706; }
@keyframes pulse-live { 0%, 100% { opacity: 1; } 50% { opacity: 0.6; } }
.price-box { display: flex; align-items: center; gap: 8px; }
.current-price { font-size: 18px; font-weight: 700; font-family: Consolas, monospace; }
.change-box { display: flex; flex-direction: column; align-items: flex-start; padding: 2px 6px; border-radius: 4px; }
.change-box.profit-pos { background: var(--rise-bg); }
.change-box.profit-neg { background: var(--fall-bg); }
.change-value { font-size: 12px; font-weight: 600; font-family: Consolas, monospace; }
.change-pct { font-size: 10px; font-weight: 500; }
.profit-pos { color: var(--rise); }
.profit-neg { color: var(--fall); }
</style>

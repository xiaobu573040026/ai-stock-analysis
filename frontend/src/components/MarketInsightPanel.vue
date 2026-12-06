<template>
  <div class="mi-wrap">
    <!-- 头部：股票名 + 现价涨跌 -->
    <div class="mi-hd">
      <div class="mi-name">{{ stock?.name || '深度分析' }}</div>
      <!-- T265：现价不可用（实时源缺失 / 停牌 price=0）时**不再**渲「¥0.00 +0.00%」——
           后端该情形下 quote 各字段为 null 且 quote_available=false；此处显式退化为灰字。
           （旧后端无 quote_available 字段 ⇒ `!== false` 兼容，行为不变。） -->
      <div class="mi-quote" v-if="data && !data.no_data && data.quote_available !== false">
        <span class="mi-price" :class="{ 'mi-price-stale': data.quote_stale === true }">{{ fmtPrice(data.quote?.price) }}</span>
        <!-- T269：残值价（停牌/退市/换码，零成交）时**不渲涨跌幅** —— 后端 changePercent 由
             price/prev_close 推得为 0.00%，渲出来等于告诉用户「今天平盘」。改渲「残值价」chip。 -->
        <span class="mi-chg" v-if="data.quote_stale !== true" :class="numCls(data.quote?.changePercent)">{{ fmtPct(data.quote?.changePercent) }}</span>
        <span class="mi-stale-chip" v-else :title="QUOTE_STALE_HINT">{{ QUOTE_STALE_LABEL }}</span>
      </div>
      <div class="mi-quote-na" v-else-if="data && !data.no_data">现价暂不可用</div>
    </div>

    <!-- T269：残值价披露条（与 T189 的「数据已停更」同族，但说明的是**头部那个价**的来历） -->
    <div class="mi-stale-bar" v-if="data && !data.no_data && data.quote_stale === true">
      <i class="fas fa-triangle-exclamation"></i>
      <span>数据已停更：当前无成交，现价为停牌/退市前最后价<template v-if="data.data_date">（数据日 {{ data.data_date }}）</template>，涨跌幅不适用</span>
    </div>

    <!-- 加载骨架 -->
    <div v-if="loading" class="mi-sk-wrap">
      <div class="mi-sk" v-for="i in 4" :key="i"></div>
    </div>

    <!-- M51：失败态（显式区别于"真·无数据"）+ 重试入口 -->
    <div v-else-if="err" class="mi-err">
      <i class="fas fa-exclamation-triangle"></i>
      <div class="mi-err-msg">{{ err }}</div>
      <button class="mi-retry" @click="retry"><i class="fas fa-sync-alt"></i> 重试</button>
    </div>

    <!-- T263：数据可用性空态（后端 no_data=True）——不再渲染「现价 0.00 + 全 '--' + 暂无法评估」
         的半成品面板：查无此股/行情暂不可用应是中性空态，不是「分析过的结论」。 -->
    <div v-else-if="data && data.no_data" class="mi-empty mi-nodata">
      <i class="fas" :class="data.no_data_reason === 'code_not_found' ? 'fa-search' : 'fa-exclamation-triangle'"></i>
      <div>{{ data.no_data_reason === 'code_not_found' ? '未找到该代码对应的股票' : '该股行情数据暂不可用' }}</div>
      <div class="mi-empty-sub">{{ data.advice?.reason || '请核对代码或稍后重试' }}</div>
      <button v-if="data.no_data_reason !== 'code_not_found'" class="mi-retry" @click="retry">
        <i class="fas fa-sync-alt"></i> 重试
      </button>
    </div>

    <!-- 空态：区分「未选中股票」与「已选中但无数据」 -->
    <div v-else-if="!data" class="mi-empty">
      <i class="fas" :class="stock ? 'fa-inbox' : 'fa-mouse-pointer'"></i>
      <div>{{ stock ? '暂无该股洞察数据' : '点击左侧榜单中的股票' }}</div>
      <div class="mi-empty-sub">{{ stock ? '稍后重试或检查数据源' : '查看深度分析与异动归因' }}</div>
    </div>

    <!-- 内容 -->
    <template v-else>
      <!-- 关键指标 -->
      <div class="mi-sec">
        <div class="mi-sec-hd"><i class="fas fa-chart-line"></i> 关键指标</div>
        <div class="mi-kv">
          <div class="mi-kv-item"><span class="k">均线</span><span class="v" :class="data.key_indicators?.ma_bull ? 'up' : ''">{{ data.key_indicators?.ma_text || '--' }}</span></div>
          <div class="mi-kv-item"><span class="k">RSI(14)</span><span class="v" :class="rsiCls">{{ fmtN(data.key_indicators?.rsi) }}</span></div>
          <div class="mi-kv-item"><span class="k">MACD柱</span><span class="v" :class="numCls(data.key_indicators?.macd_hist)">{{ fmtN(data.key_indicators?.macd_hist) }}</span></div>
          <div class="mi-kv-item"><span class="k">量/5日均量</span><span class="v">{{ fmtN(data.key_indicators?.vol_ratio_5d) }}x</span></div>
          <!-- T269：残值价时换手率/量比是「零成交」而非「今日真实 0」⇒ 渲 --（与头部同口径） -->
          <div class="mi-kv-item"><span class="k">换手率</span><span class="v">{{ data.quote_stale === true ? '--' : fmtPercent(data.quote?.turnover) }}</span></div>
          <div class="mi-kv-item"><span class="k">量比</span><span class="v">{{ data.quote_stale === true ? '--' : fmtN(data.quote?.volume_ratio) }}</span></div>
        </div>
      </div>

      <!-- T275：残值价态（quote_stale）**不渲趋势/建议** —— 这两节由停更日前的 K 线指标
           算出（300029 数据日 2026-07-09 仍渲「短期偏强 / 持有 中高」），与上方「数据已停更」
           披露条自相矛盾。改为单块中性说明，后端 `advice.action` 同步置「暂不评估」。 -->
      <template v-if="data.quote_stale !== true">
        <!-- 趋势判断 -->
        <div class="mi-sec">
          <div class="mi-sec-hd"><i class="fas fa-arrows-up-down"></i> 趋势判断</div>
          <div class="mi-trend" :class="trendCls">
            <i :class="trendIcon"></i> {{ data.trend?.verdict || '--' }}
          </div>
        </div>

        <!-- 买卖建议 -->
        <div class="mi-sec">
          <div class="mi-sec-hd"><i class="fas fa-lightbulb"></i> 买卖建议 <span class="mi-risk" v-if="data.advice?.risk">风险:{{ data.advice.risk }}</span></div>
          <div class="mi-advice">
            <span class="mi-advice-action" :class="adviceCls">{{ data.advice?.action || '--' }}</span>
            <span class="mi-advice-reason">{{ data.advice?.reason || '' }}</span>
          </div>
        </div>
      </template>

      <!-- T275：残值态替代块（不评判方向） -->
      <div v-else class="mi-sec">
        <div class="mi-sec-hd"><i class="fas fa-circle-info"></i> 趋势判断与买卖建议</div>
        <div class="mi-stale-note">
          <div class="mi-stale-note-t">暂不评估</div>
          <div class="mi-stale-note-s">{{ staleNote }}</div>
        </div>
      </div>

      <!-- 异动归因 -->
      <div class="mi-sec">
        <div class="mi-sec-hd"><i class="fas fa-bullseye"></i> 异动归因 <span class="mi-ref">仅供参考</span></div>
        <div v-if="data.attribution && data.attribution.length" class="mi-attr">
          <div class="mi-attr-item" :class="attrCls(a)" v-for="(a, i) in data.attribution" :key="i">
            <span class="mi-attr-src" :class="attrCls(a)">{{ a.source }}</span>
            <span class="mi-attr-text">{{ a.text }}</span>
            <span class="mi-attr-cf">置信{{ a.confidence || 1 }}</span>
          </div>
        </div>
        <div v-else class="mi-attr-none">暂无显著异动原因，行情平稳</div>
      </div>

      <div class="mi-updated" v-if="data.updated">
        <!-- M6：把「指标所在 bar 的日期」显式标出——updated 是服务端刷新时刻（凌晨/盘前也会显示"刚更新"），
             data_date 才能说明 RSI/MACD 等指标取自哪根 K 线（盘中含当日实时价）。 -->
        <!-- T189：数据日「断更披露」—— 阈值/文案复用 `utils/quoteState.js` 唯一真相源（同 T188 K线面）。
             长期停牌 / 换码股的指标 bar 日远早于今日（实测 430047→2025-09-30、830799→2025-04-30）时，
             不再静默显示一个旧「数据日」（与 K 线面板同口径，杜绝两处各写一份日后漂移）。 -->
        <span v-if="data.data_date" class="mi-date" :class="{ 'data-stale': miStale }"
              :title="miStale ? STALE_KLINE_HINT : ('关键指标（均线/RSI/MACD/量比）取自 ' + data.data_date + ' 这根K线；盘中已并入当日实时价')">数据日 {{ data.data_date }}<template v-if="miStale"> · {{ STALE_KLINE_LABEL }}</template></span>
        <span>更新于 {{ data.updated }}</span>
      </div>
    </template>
  </div>
</template>

<script setup>
import { ref, computed, watch } from 'vue'
import api from '../api'
import { formatPrice as fmtPrice, fmtPct, fmtPercent } from '../utils/format'
// T189：数据日断更判据/文案的唯一真相源（同 T188 K线面，杜绝两处各写一份）
import { isStaleKlineDate, STALE_KLINE_LABEL, STALE_KLINE_HINT,
         QUOTE_STALE_LABEL, QUOTE_STALE_HINT } from '../utils/quoteState'

const props = defineProps({ stock: { type: Object, default: null } })

const data = ref(null)
const loading = ref(false)
const err = ref('')       // M51：失败态（与"真·无数据"区分）
let reqId = 0

async function load() {
  const s = props.stock
  if (!s || !s.code) { data.value = null; err.value = ''; return }
  const myReq = ++reqId
  loading.value = true
  try {
    const d = await api(`/api/market/stock_insight?code=${encodeURIComponent(s.code)}`)
    if (myReq !== reqId) return
    // M51：api() 恒 resolve —— 内部失败（WAF/超时/网络/500）与后端 {error} 体都落在这里，
    // 必须**显式消费 d.error**；否则失败与"真·无数据"都落到 data=null → 逐字渲同一个空态。
    if (d && d.error) { err.value = String(d.error); data.value = null; return }
    err.value = ''
    data.value = d && d.code ? d : null
  } catch (e) {
    // api() 恒 resolve，此分支理论不可达；保留作 api 语义变更时的兜底
    if (myReq === reqId) { err.value = (e && e.message) || '洞察数据加载失败'; data.value = null }
  } finally {
    if (myReq === reqId) loading.value = false
  }
}
function retry() { load() }
watch(() => props.stock, () => { load() }, { immediate: true })

// fmtPrice/fmtPct 已统一从 ../utils/format 导入（DM-103 格式化去重）
// fmtPrice/fmtPct 已统一从 ../utils/format 导入（DM-103 格式化去重）
function fmtN(v) { if (v === undefined || v === null || isNaN(v)) return '--'; return Number(v).toFixed(2) }
function numCls(v) { if (v === undefined || v === null || isNaN(v)) return ''; return v >= 0 ? 'up' : 'dn' }
const rsiCls = computed(() => {
  const r = data.value?.key_indicators?.rsi
  if (r === undefined || r === null || isNaN(r)) return ''
  if (r > 70) return 'up'
  if (r < 30) return 'dn'
  return ''
})
const trendCls = computed(() => {
  const v = data.value?.trend?.verdict || ''
  if (v.includes('强') || v.includes('多') || v.includes('涨')) return 'up'
  if (v.includes('弱') || v.includes('空') || v.includes('跌')) return 'dn'
  return ''
})
const trendIcon = computed(() => (trendCls.value === 'up' ? 'fas fa-arrow-trend-up' : trendCls.value === 'dn' ? 'fas fa-arrow-trend-down' : 'fas fa-equals'))
const adviceCls = computed(() => {
  const a = data.value?.advice?.action || ''
  if (a.includes('买') || a.includes('加')) return 'up'
  if (a.includes('卖') || a.includes('减')) return 'dn'
  return 'neutral'
})
function attrCls(a) {
  const t = a.text || ''
  if (t.includes('利好') || t.includes('净流入') || t.includes('增长') || t.includes('上')) return 'bull'
  if (t.includes('利空') || t.includes('净流出') || t.includes('下滑') || t.includes('下')) return 'bear'
  return ''
}

// T189：数据日（指标所在 bar 日）远早于今日 ⇒ 断更（长期停牌 / 换码）。判据唯一真相源同上。
const miStale = computed(() => isStaleKlineDate(data.value?.data_date))
// T275：残值态中性块文案 —— **只在后端已是「暂不评估」时**才复用其 reason（带真实数据日）；
// 旧后端（advice 仍是「观望/等待方向明确」）不得把方向性文案挂在「暂不评估」标题下，
// 改用统一兜底（数据日可读）。判据与 quote_stale 结构一致，不依赖 advice 文本本身。
const staleNote = computed(() => {
  const a = data.value?.advice || {}
  if (a.action === '暂不评估' && a.reason) return a.reason
  const d = data.value?.data_date
  return d ? `指标取自 ${d} 的 K 线（已停更），不代表当前可交易信号`
           : '指标取自停更日的 K 线，不代表当前可交易信号'
})
</script>

<style scoped>
.mi-wrap { display: flex; flex-direction: column; gap: 10px; height: 100%; min-height: 0; overflow-y: auto; background: rgba(255,255,255,.42); border: 1px solid rgba(255,255,255,.65); border-radius: 16px; box-shadow: 0 8px 32px rgba(31,38,135,.07); padding: 14px; scrollbar-width: thin; scrollbar-color: rgba(79,110,247,.35) transparent; }
.mi-wrap::-webkit-scrollbar { width: 6px; }
.mi-wrap::-webkit-scrollbar-thumb { background: rgba(79,110,247,.35); border-radius: 3px; }
.mi-hd { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; padding-bottom: 10px; border-bottom: 1px solid rgba(255,255,255,.7); }
.mi-name { font-size: 15px; font-weight: 800; color: #1a1a2e; }
.mi-quote { display: flex; align-items: baseline; gap: 8px; }
.mi-price { font-size: 20px; font-weight: 800; font-variant-numeric: tabular-nums; }
.mi-chg { font-size: 12.5px; font-weight: 700; }
/* T265：现价不可用（实时源缺失/停牌）—— 灰字占位，替代「¥0.00」 */
.mi-quote-na { font-size: 11px; font-weight: 600; color: #a5a5b0; }
/* T269：残值价 —— 价格降饱和（旧价不得以「今日实时价」的强调色出现）+ 琥珀 chip */
.mi-price.mi-price-stale { color: #8c8c9a; }
.mi-stale-chip { padding: 1px 7px; border-radius: 999px; font-size: 10px; font-weight: 700;
  background: rgba(245,158,11,.12); color: #92400e; border: 1px solid rgba(245,158,11,.4);
  cursor: help; white-space: nowrap; }
.mi-stale-bar { display: flex; align-items: flex-start; gap: 6px; padding: 7px 9px; border-radius: 8px;
  background: rgba(245,158,11,.10); border: 1px solid rgba(245,158,11,.30);
  font-size: 11px; line-height: 1.5; color: #92400e; }
.mi-stale-bar i { font-size: 11px; margin-top: 2px; flex-shrink: 0; }
.mi-stale-bar span { min-width: 0; word-break: break-word; }

.mi-sec { display: flex; flex-direction: column; gap: 7px; }
.mi-sec-hd { font-size: 12px; font-weight: 700; color: #3a3a4e; display: flex; align-items: center; gap: 6px; }
.mi-sec-hd i { color: #4f6ef7; font-size: 11px; }
.mi-risk { margin-left: auto; font-size: 10px; color: #8c8c9a; font-weight: 500; }
.mi-ref { margin-left: auto; font-size: 10px; color: #8c8c9a; font-weight: 500; }

.mi-kv { display: grid; grid-template-columns: 1fr 1fr; gap: 5px; }
.mi-kv-item { display: flex; align-items: baseline; justify-content: space-between; gap: 4px; padding: 6px 8px; background: rgba(248,249,252,.85); border-radius: 7px; border: 1px solid rgba(255,255,255,.6); min-width: 0; }
.mi-kv-item .k { font-size: 10.5px; color: #8c8c9a; flex-shrink: 0; }
.mi-kv-item .v { font-size: 12px; font-weight: 700; color: #1a1a2e; font-variant-numeric: tabular-nums; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }

.mi-trend { padding: 9px 12px; border-radius: 8px; font-size: 12.5px; font-weight: 700; text-align: center; }
.mi-trend.up { background: rgba(225,29,72,.08); color: var(--rise); }
.mi-trend.dn { background: rgba(16,142,68,.08); color: var(--fall); }
.mi-trend:not(.up):not(.dn) { background: rgba(140,140,154,.1); color: #5a5a6e; }

.mi-advice { display: flex; align-items: center; gap: 10px; }
.mi-advice-action { padding: 6px 12px; border-radius: 7px; font-size: 13px; font-weight: 800; color: #fff; flex-shrink: 0; }
.mi-advice-action.up { background: linear-gradient(135deg, #ef4444, #f87171); }
.mi-advice-action.dn { background: linear-gradient(135deg, #22c55e, #4ade80); }
.mi-advice-action.neutral { background: linear-gradient(135deg, #64748b, #94a3b8); }
.mi-advice-reason { font-size: 12px; color: #5a5a6e; line-height: 1.5; }

/* T275：残值价态替代块 —— 中性灰、无方向色（不得让「停更数据」看起来像结论） */
.mi-stale-note { padding: 10px 12px; border-radius: 8px; background: rgba(140,140,154,.08);
  border: 1px dashed rgba(140,140,154,.35); }
.mi-stale-note-t { font-size: 12.5px; font-weight: 800; color: #5a5a6e; margin-bottom: 3px; }
.mi-stale-note-s { font-size: 11.5px; color: #8c8c9a; line-height: 1.55; word-break: break-word; }

.mi-attr { display: flex; flex-direction: column; gap: 5px; }
.mi-attr-item { display: flex; align-items: center; gap: 8px; padding: 6px 9px; background: rgba(248,249,252,.85); border-radius: 7px; border-left: 3px solid #cbd5e1; }
.mi-attr-item.bull { border-left-color: var(--rise); }
.mi-attr-item.bear { border-left-color: var(--fall); }
.mi-attr-src { font-size: 10px; font-weight: 700; padding: 1px 6px; border-radius: 4px; flex-shrink: 0; background: #eef0f6; color: #5a5a6e; }
.mi-attr-src.bull { background: rgba(225,29,72,.1); color: var(--rise); }
.mi-attr-src.bear { background: rgba(16,142,68,.1); color: var(--fall); }
.mi-attr-text { flex: 1; min-width: 0; font-size: 12px; color: #3a3a4e; }
.mi-attr-cf { font-size: 10px; color: #8c8c9a; flex-shrink: 0; }
.mi-attr-none { padding: 14px; text-align: center; font-size: 12px; color: #8c8c9a; background: rgba(248,249,252,.7); border-radius: 8px; }

.mi-updated { display: flex; align-items: center; justify-content: flex-end; gap: 8px; font-size: 10px; color: #a5a5b0; margin-top: 2px; }
/* M6：数据日期胶囊（与"更新于"区分：前者=指标所属K线日，后者=服务端刷新时刻） */
.mi-date { padding: 1px 7px; border-radius: 999px; background: rgba(79,110,247,.08); color: #4f6ef7; font-weight: 700; border: 1px solid rgba(79,110,247,.18); }
/* T189：断更态（数据日远早于今日）—— 由蓝转琥珀，与「正常数据日」区分 */
.mi-date.data-stale { background: rgba(245,158,11,.10); color: #92400e; border-color: rgba(245,158,11,.38); }

.mi-empty { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; color: #8c8c9a; font-size: 13px; }
.mi-empty i { font-size: 26px; color: #c7c7d0; }
.mi-empty-sub { font-size: 11px; color: #a5a5b0; }

/* M51：失败态（与既有 .card-error 同色系 #f59e0b），含重试入口 */
.mi-err { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; color: #f59e0b; font-size: 13px; text-align: center; padding: 0 12px; }
.mi-err i { font-size: 26px; color: #f59e0b; }
.mi-err-msg { line-height: 1.5; word-break: break-word; }
.mi-retry { display: inline-flex; align-items: center; gap: 6px; padding: 6px 14px; border: 1px solid rgba(245,158,11,.5); border-radius: 8px; background: rgba(245,158,11,.08); color: #d97706; font-size: 12px; font-weight: 700; cursor: pointer; }
.mi-retry:hover { background: rgba(245,158,11,.16); }

.mi-sk-wrap { display: flex; flex-direction: column; gap: 10px; }
.mi-sk { height: 56px; border-radius: 10px; background: linear-gradient(100deg, rgba(255,255,255,.35) 30%, rgba(255,255,255,.85) 50%, rgba(255,255,255,.35) 70%); background-size: 200% 100%; animation: miShimmer 1.3s infinite; }
@keyframes miShimmer { from { background-position: 200% 0 } to { background-position: -200% 0 } }

.up { color: var(--rise); }
.dn { color: var(--fall); }
</style>

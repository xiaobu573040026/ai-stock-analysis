<template>
  <ErrorBoundary>
  <div class="mkt">
    <header class="mkt-hd">
      <div class="mkt-hd-left"><i class="fas fa-chart-pie"></i> 大盘信息</div>
      <!-- 市场概览统计（DM-111：与"大盘信息"标题合并一行，彩色数字美化：涨红跌绿） -->
      <div class="mkt-ov" v-if="!loading">
        <div class="ov-item up"><span class="ov-k">上涨</span><span class="ov-v">{{ movers.up }}</span></div>
        <div class="ov-item dn"><span class="ov-k">下跌</span><span class="ov-v">{{ movers.down }}</span></div>
        <div class="ov-item flat"><span class="ov-k">平盘</span><span class="ov-v">{{ movers.flat }}</span></div>
        <div class="ov-item up"><span class="ov-k">涨停</span><span class="ov-v">{{ movers.limit_up }}</span></div>
        <div class="ov-item dn"><span class="ov-k">跌停</span><span class="ov-v">{{ movers.limit_down }}</span></div>
        <div class="ov-item amount"><span class="ov-k">总成交额</span><span class="ov-v">{{ fmtAmount(movers.total_amount) }}</span></div>
        <div class="ov-item" :class="movers.avg_pct>=0?'up':'dn'"><span class="ov-k">平均涨幅</span><span class="ov-v">{{ movers.avg_pct>=0?'+':'' }}{{ movers.avg_pct }}%</span></div>
        <!-- DM-111：右侧补位——赚钱效应（上涨占比）+ 涨/跌超5% 极值情绪 -->
        <div class="ov-item" :class="(movers.total && movers.up/movers.total*100)>=50?'up':'dn'" title="上涨家数占总家数比例"><span class="ov-k">赚钱效应</span><span class="ov-v">{{ movers.total ? (movers.up/movers.total*100).toFixed(1)+'%' : '--' }}</span></div>
        <div class="ov-item up" title="涨跌幅超过5%的个股数（含涨停）"><span class="ov-k">涨超5%</span><span class="ov-v">{{ (movers.dist?.gt5||0)+(movers.dist?.gt7||0) }}只</span></div>
        <div class="ov-item dn" title="跌幅超过5%的个股数（含跌停）"><span class="ov-k">跌超5%</span><span class="ov-v">{{ (movers.dist?.lt5||0)+(movers.dist?.lt7||0) }}只</span></div>
      </div>
      <div class="mkt-hd-right">
        <span class="mkt-updated" :class="{ flash: updating }" :title="'服务端刷新时刻（不代表数据所属交易日）'">{{ fmtShort(updated) }}<template v-if="updating"> 更新中…</template></span>
        <!-- M55：分离「刷新时刻」(updated) 与「数据所属交易日」(data_date)——凌晨/盘前二者会分叉，
             只显 updated 会让用户以为「刚更新过 = 数据是新的」。 -->
        <span v-if="dataDate" class="mkt-datadate" :title="'下方行情数据所属交易日（服务端刷新时刻：' + fmtShort(updated) + '）'">数据日 {{ dataDate }}</span>
        <!-- M52：非首次（自动/手动）刷新失败轻量提示——首屏失败走下方 .mkt-err banner，二者互斥 -->
        <span v-if="refreshErr" class="mkt-stale" :title="'最近一次刷新失败，当前显示的是 ' + (updated ? fmtShort(updated) : '上一次') + ' 的数据；点击右侧刷新按钮重试'">
          <i class="fas fa-triangle-exclamation"></i> 刷新失败 · 显示 {{ updated ? fmtShort(updated) : '上次' }} 数据
        </span>
        <button class="mkt-btn" @click="load" :disabled="loading"><i class="fas" :class="loading||updating?'fa-spinner fa-spin':'fa-sync-alt'"></i></button>
        <label class="mkt-auto"><input type="checkbox" v-model="autoRefresh" /> 自动</label>
      </div>
    </header>

    <!-- 断网/失败错误空态（带重试） -->
    <div v-if="error" class="mkt-err">
      <span><i class="fas fa-exclamation-triangle"></i> {{ error }}</span>
      <button class="mkt-btn" @click="load" title="重新加载"><i class="fas fa-sync-alt"></i> 重试</button>
    </div>

    <!-- 主体：左指数列表 + 右排行榜分页 -->
    <div class="mkt-body" ref="mktBodyRef">
      <div class="mkt-main-row">
        <!-- 左侧：指数列�?-->
        <div class="mkt-left">
          <div class="mkt-panel-title"><i class="fas fa-chart-line"></i> 主要指数</div>
          <MarketIndexBar v-if="!loading" :indices="indices" :prev-amounts="prevAmounts" @jump="jumpKline" @analysis="jumpAnalysis" />
          <div v-else class="mkt-sk mkt-sk-idx"></div>
        </div>
        <!-- 右侧：排行榜分页（左对齐�? 深度分析面板（右列） -->
        <div class="mkt-right">
          <div class="mkt-rank-col">
            <MarketRanks v-if="!loading" :movers="movers" @jump="jumpKline" @select="onSelect" @analysis="jumpAnalysis" @similar="jumpSimilar" @probe="jumpProbe" @evolve="jumpEvolve" />
            <div v-else class="mkt-sk mkt-sk-rank"></div>
          </div>
          <div class="mkt-insight-col">
            <MarketInsightPanel :stock="selectedStock" />
          </div>
        </div>
      </div>

      <!-- 下方：行业热力图 + 宽度/情绪/分布 三独立卡（同行对齐） -->
      <div class="mkt-heat-row">
        <div class="mkt-heat-main" v-if="!loading"><MarketHeatmap :sectors="sectors" /></div>
        <div v-else class="mkt-sk mkt-sk-heatmap"></div>
        <MarketBreadth v-if="!loading" :movers="movers" />
        <div v-else class="mkt-sk mkt-sk-side"></div>
      </div>
    </div>
  </div>
  </ErrorBoundary>
</template>

<script setup>
import { ref, onMounted, onUnmounted, onActivated, onDeactivated, watch } from 'vue'
import ErrorBoundary from '../components/common/ErrorBoundary.vue'
import { useRouter } from 'vue-router'
import api from '../api'
import MarketIndexBar from '../components/MarketIndexBar.vue'
import MarketHeatmap from '../components/MarketHeatmap.vue'
import MarketBreadth from '../components/MarketBreadth.vue'
import MarketRanks from '../components/MarketRanks.vue'
import { useScrollRestore } from '../composables/useScrollRestore'
import MarketInsightPanel from '../components/MarketInsightPanel.vue'
import { fmtShort, fmtVol } from '../utils/format'

const router = useRouter()
const loading = ref(false)
const updating = ref(false)  // 无感刷新中（不闪白，按钮转圈 + 时间提示�?
const error = ref('')        // 首屏（无数据）断网/接口失败错误提示 → 整页 banner
const refreshErr = ref(false) // M52：非首次（自动/手动）刷新失败 → 头部轻量 stale 提示（与 banner 互斥）
const autoRefresh = ref(false)
const updated = ref('')
const dataDate = ref('')  // M55：数据所属交易日（区别于 updated=刷新时刻）
const indices = ref([])
const sectors = ref([])
const mktBodyRef = ref(null)
useScrollRestore(mktBodyRef)
const movers = ref({ gainers: [], losers: [], amount_top: [], vol_top: [], up: 0, down: 0, flat: 0, limit_up: 0, limit_down: 0, total: 0, dist: {}, total_amount: 0, avg_pct: 0, limit_up_stocks: [], amp_stocks: [], strong_stocks: [], weak_stocks: [] })
const prevAmounts = ref({})
const selectedStock = ref(null)
let timer = null

function onSelect(s) { selectedStock.value = s }

onMounted(() => { let savedAuto = null; try { savedAuto = localStorage.getItem('mkt_auto') } catch (e) {}; if (savedAuto === 'true') autoRefresh.value = true; load() })
// keep-alive 适配：切走暂停自动刷新（不空转）、切回恢复静默刷新
onUnmounted(() => {})
onDeactivated(() => { if (timer) { clearInterval(timer); timer = null } })
onActivated(() => { if (autoRefresh.value && !timer) timer = setInterval(load, 30000) })
watch(autoRefresh, (v) => { try { localStorage.setItem('mkt_auto', String(v)) } catch (e) {}; if (timer) { clearInterval(timer); timer = null }; if (v) timer = setInterval(load, 30000) })

async function load() {
  // 无感刷新：首次（无数据）显示骨架屏；刷新时静默更新，不闪�?
  const first = !indices.value.length
  if (first) loading.value = true
  updating.value = true
  error.value = ''
  let anyFail = false
  try {
    // allSettled：三接口独立降级——单接口失败不整体空白，其余正常部分照常渲染
    const [idxRes, movRes, secRes] = await Promise.allSettled([
      api('/api/market/indices'),
      api('/api/market/top_movers?limit=50'),
      api('/api/market/sectors')
    ])
    // DM-123：判定必须用 length，不能用 truthy —— JS 里空数组 [] 是 truthy，
    // 数据源全挂时后端返回 {indices: [], updated: ...}（无 error 字段），
    // 原写法会走「成功」分支：既用空数组覆盖掉上一次的有效数据（自动刷新时页面由有变空），
    // 又让 anyFail 保持 false，下面那句「数据加载失败」永不触发 → 用户只看到空白页，毫无提示。
    if (idxRes.status === 'fulfilled' && idxRes.value.indices?.length) {
      prevAmounts.value = {}
      for (const i of indices.value) if (i.code) prevAmounts.value[i.code] = i.amount || 0
      indices.value = idxRes.value.indices
      updated.value = idxRes.value.updated || ''
      dataDate.value = idxRes.value.data_date || ''
    } else anyFail = true
    // total 为 0 必然是异常（正常 5000+），与上面两处判据保持一致的严格性
    if (movRes.status === 'fulfilled' && !movRes.value.error && movRes.value.total) movers.value = movRes.value
    else anyFail = true
    if (secRes.status === 'fulfilled' && secRes.value.sectors?.length) sectors.value = secRes.value.sectors
    else anyFail = true
  } catch {
    anyFail = true
  } finally {
    loading.value = false
    updating.value = false
    if (anyFail) {
      // M52：首屏失败（无旧数据可显示）→ 既有整页 banner；
      // 非首次刷新失败 → 页面仍保留旧数据，改为头部轻量 stale 提示，不再静默。
      // （与 DM-123 一致：失败分支不清空 indices/movers/sectors，旧值语义保留）
      if (first) error.value = '数据加载失败，请检查网络后重试'
      else if (indices.value.length || movers.value.total || sectors.value.length) refreshErr.value = true
    } else {
      refreshErr.value = false   // 刷新成功即清除上次失败提示
    }
  }
}

function jumpKline(code) { if (code) router.push({ path: '/kline', query: { code } }) }
function jumpAnalysis(code, name) { if (code) router.push({ path: '/analysis', query: { code, name: name || '' } }) }
// U245：右键「找同类股」—— 与本页其它跳转同构
function jumpSimilar(code) { if (code) router.push({ path: '/similar', query: { code } }) }
function jumpProbe(code) { if (code) router.push({ path: '/similar', query: { code, mode: 'probe' } }) }
function jumpEvolve(code) { if (code) router.push({ path: '/evolve', query: { code } }) }
// T158：大数短格式收敛到 utils/format.js 单一真相源
function fmtAmount(a) { return (!a || a <= 0) ? '--' : fmtVol(a) }
</script>

<style scoped>
.mkt { display: flex; flex-direction: column; height: 100%; overflow: hidden; background: var(--bg); font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif; }
.mkt-hd { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 10px; padding: 8px 20px; background: var(--glass); backdrop-filter: blur(16px) saturate(160%); -webkit-backdrop-filter: blur(16px) saturate(160%); border-bottom: 1px solid var(--glass-border); flex-shrink: 0; }
.mkt-hd-left { font-size: 16px; font-weight: 700; color: var(--text); white-space: nowrap; }
.mkt-hd-left i { color: var(--primary); margin-right: 8px; }
.mkt-hd-right { display: flex; align-items: center; gap: 10px; margin-left: auto; }
.mkt-updated { font-size: 12px; color: var(--text3); font-variant-numeric: tabular-nums; transition: color .3s; }
.mkt-updated.flash { color: var(--primary); }
/* M52：非首次刷新失败 → 头部轻量 stale 提示（琥珀警示色，与整页红色 .mkt-err banner 区分层级） */
.mkt-stale { display: inline-flex; align-items: center; gap: 5px; font-size: 12px; font-weight: 600; color: #b45309; background: rgba(245,158,11,.12); border: 1px solid rgba(245,158,11,.38); border-radius: 7px; padding: 3px 9px; white-space: nowrap; }
.mkt-stale i { font-size: 11px; color: #d97706; }
.mkt-datadate { display: inline-flex; align-items: center; font-size: 12px; font-weight: 600; color: var(--text3); background: rgba(100,116,139,.10); border: 1px solid rgba(100,116,139,.28); border-radius: 7px; padding: 3px 9px; white-space: nowrap; font-variant-numeric: tabular-nums; }
.mkt-err { display: flex; align-items: center; justify-content: center; gap: 12px; margin: 8px 20px 0; padding: 10px 14px; border-radius: 10px; background: var(--rise-bg); border: 1px solid rgba(239,68,68,.25); color: var(--danger); font-size: 13px; }
.mkt-err .mkt-btn { color: var(--danger); border-color: rgba(239,68,68,.35); width: auto; padding: 0 12px; gap: 6px; }
.mkt-btn { width: 32px; height: 32px; border: 1px solid var(--border); border-radius: 8px; background: var(--glass-bg); cursor: pointer; color: var(--text2); display: flex; align-items: center; justify-content: center; transition: all .15s; }
.mkt-btn:hover { border-color: var(--primary); color: var(--primary); }
.mkt-auto { display: flex; align-items: center; gap: 4px; font-size: 12px; color: var(--text3); cursor: pointer; }
.mkt-auto input { accent-color: var(--primary); }

/* 市场概览条（一�?KPI�?*/
/* DM-111：市场统计条并入标题行，紧凑彩色数字（A股红涨绿跌） */
.mkt-ov { display: flex; align-items: stretch; gap: 4px; flex-wrap: wrap; margin: 0; padding: 0; flex: 1; min-width: 0; }
.ov-item { background: var(--glass-bg); border: 1px solid var(--glass-border); border-radius: 8px; padding: 3px 9px; display: flex; flex-direction: column; align-items: flex-start; justify-content: center; line-height: 1.2; white-space: nowrap; }
.ov-k { font-size: 10px; color: var(--text3); }
.ov-v { font-size: 14px; font-weight: 700; font-variant-numeric: tabular-nums; color: var(--text); }
/* 涨红跌绿 + 强调色 */
.ov-item.up .ov-v { color: #e11d48; }
.ov-item.dn .ov-v { color: #16a34a; }
.ov-item.flat .ov-v { color: #6b7280; }
.ov-item.amount .ov-v { color: #d97706; }

.mkt-body { flex: 1; min-height: 0; overflow-y: auto; padding: 10px 20px 16px; display: flex; flex-direction: column; gap: 12px; }

/* 主体 grid：左指数列表 280px + 右榜�?分析（flex:1 占满剩余，内部滚动） */
.mkt-main-row { display: grid; grid-template-columns: 280px minmax(0, 1fr); grid-template-rows: minmax(0, 1fr); gap: 12px; align-items: stretch; min-height: 420px; flex: 1 1 auto; }
/* min-height 基础化：960/1024 等视口下 heatRow 4�?820px 会把 mainRow 挤出�?0（审计复现）——保�?420，超高时 tab-content 滚动 */
.mkt-left { display: flex; flex-direction: column; gap: 6px; min-height: 0; overflow-y: auto; scrollbar-width: thin; scrollbar-color: var(--scrollbar-thumb) transparent; }
.mkt-left::-webkit-scrollbar { width: 6px; }
.mkt-left::-webkit-scrollbar-thumb { background: var(--scrollbar-thumb); border-radius: 3px; }
.mkt-right { min-width: 0; display: flex; flex-direction: row; gap: 12px; min-height: 0; }
/* 榜单列（左对齐） + 深度分析列（右） */
.mkt-rank-col { flex: 0 0 55%; min-width: 0; min-height: 0; display: flex; flex-direction: column; background: var(--glass-bg); border: 1px solid var(--glass-border); border-radius: 16px; box-shadow: 0 8px 32px rgba(31,38,135,.07); overflow: hidden; }
.mkt-insight-col { flex: 1; min-width: 0; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }
.mkt-panel-title { font-size: 13px; font-weight: 700; color: var(--text); padding: 2px 4px 6px; }
.mkt-panel-title i { color: var(--primary); margin-right: 6px; }

/* 下方：热力图 + 宽度/情绪/分布 三卡�? 卡同行等高；禁止压缩防溢出重叠，body 滚动查看�?*/
.mkt-heat-row { display: grid; grid-template-columns: minmax(0, 1.7fr) repeat(3, minmax(210px, 1fr)); gap: 12px; align-items: stretch; min-height: 0; flex-shrink: 0; }
.mkt-heat-main { min-width: 0; }
.mkt-sk-side { grid-column: 2 / -1; }

/* 加载骨架�?*/
.mkt-sk { background: linear-gradient(100deg, var(--bg-tertiary) 30%, var(--bg-secondary) 50%, var(--bg-tertiary) 70%); background-size: 200% 100%; animation: mktShimmer 1.3s infinite; border-radius: 16px; border: 1px solid var(--border); }
.mkt-sk-ov { height: 44px; }
.mkt-sk-idx { height: 320px; }
.mkt-sk-rank { height: 420px; }
.mkt-sk-heatmap { height: 380px; }
.mkt-sk-side { height: 380px; }
@keyframes mktShimmer { from { background-position: 200% 0 } to { background-position: -200% 0 } }
@media (prefers-reduced-motion: reduce) { .mkt-sk { animation: none } }
/* 矮屏保护：main 区保持最低高度，热力图区溢出时由 body 滚动查看（防压缩重叠�?*/
@media (max-height: 950px) {
}
@media (max-width: 1500px) {
  .mkt-heat-row { grid-template-columns: repeat(4, minmax(0, 1fr)); }
  .mkt-heat-main { grid-column: 1 / -1; }
}
@media (max-width: 1300px) {
  /* M85 附带修复：基样式 `grid-template-rows: minmax(0,1fr)` 只声明了**第 1 行**；
     折成单列后第 2 行（.mkt-right，min-height 420）是隐式 auto 行 ⇒ 1fr 行被挤成 **0 高**
     ⇒ `.mkt-left`（主要指数 = MarketIndexBar）高度塌成 0、内容被 overflow 裁掉且被排行榜绘制覆盖，
     **任何 ≤1300px 视口下「主要指数」整块不可见**（实测 390/768/1024/1280 四视口 .mkt-left 均 0 高）。
     显式给两行 auto：左列按内容（受 max-height 400 约束）可见，右列照旧。可逆。 */
  .mkt-main-row { grid-template-columns: 1fr; grid-template-rows: auto auto; }
  .mkt-left { max-height: 400px; overflow-y: auto; }
  .mkt-right { flex-direction: column; }
  .mkt-rank-col { flex: auto; min-height: 420px; }
  .mkt-insight-col { min-height: 340px; }
}
@media (max-width: 1200px) {
  .mkt-heat-row { grid-template-columns: 1fr; }
  .mkt-sk-side { grid-column: auto; }
}
/* T202：删除 ≤800 媒体块里对 `.mkt-ov` 的固定列声明 —— 该元素基线是 `display:flex; flex-wrap:wrap`
   （见上方 :186），全仓从无 `display:grid` ⇒ 该声明**恒不生效**（[A级] 实测 320/375/1440
   计算样式 display=flex）。同族一条见下方 ≤1024 块，一并删除（防后人误读为「7 列在生效」）。可逆。 */
/* 1024px laptop: compact spacing, tighter grid */
@media (max-width: 1024px) {
  .mkt-hd { padding: 8px 14px; }
  .mkt-body { padding: 8px 14px 12px; }
  .mkt-ov { gap: 6px; padding: 6px 14px; }
  .ov-item { padding: 5px 8px; }
  .ov-v { font-size: 13px; }
  /* M73：原 `grid-template-columns: 240px minmax(0,1fr)` 在此处**重新引入 2 列**，
     覆盖掉上面 @media(max-width:1300px) 的 `1fr` 单列折叠（同层单类选择器，后者源序在后即胜出）
     ⇒ 375 宽下右侧榜单列被挤成 **65px 竖条**、8 个 tab 竖排并把榜单表格压成 0 高（M73 纵向裁剪矩阵实测）。
     仅保留高度微调、不再重设列（可逆）。 */
  .mkt-main-row { min-height: 380px; }
  .mkt-heat-row { gap: 8px; }
}
</style>

<template>
  <div class="astock-layout">
    <!-- DM-115: 左右布局——左栏过滤面板 + 右区行情表格 -->
    <aside class="astock-side">
      <!-- 品牌（紧凑，不花哨） -->
      <div class="astock-brand-mini">
        <div class="brand-logo"><i class="fas fa-landmark"></i></div>
        <div>
          <div class="brand-title">A股市场</div>
          <div class="brand-sub">沪深京 A 股全览</div>
        </div>
      </div>

      <!-- 统计 -->
      <div class="astock-stats" v-if="total">
        <div class="stat"><span class="stat-num">{{ total }}</span><span class="stat-label">总家数</span></div>
        <div class="stat"><span class="stat-num up">{{ upCount }}</span><span class="stat-label">上涨</span></div>
        <div class="stat"><span class="stat-num dn">{{ downCount }}</span><span class="stat-label">下跌</span></div>
        <div class="stat"><span class="stat-num gold">{{ limitUp }}</span><span class="stat-label">涨停</span></div>
        <div class="stat"><span class="stat-num dn">{{ limitDown }}</span><span class="stat-label">跌停</span></div>
      </div>

      <!-- 板块分类：选项框（DM-115: 竖排按钮改下拉，带数量角标） -->
      <div class="astock-side-title"><i class="fas fa-layer-group"></i> 板块分类</div>
      <div class="astock-field">
        <select v-model="market" @change="switchMarket(market)">
          <option v-for="t in tabs" :key="t.key" :value="t.key">{{ t.label }}（{{ t.count }}）</option>
        </select>
      </div>

      <!-- 搜索（M43：整框可点 —— 点容器任意处含图标条带/padding 均聚焦输入框；纯行为、无视觉变更） -->
      <div class="astock-search" @click="e => { const i = e.currentTarget.querySelector('input'); if (i) i.focus() }">
        <i class="fas fa-search"></i>
        <input v-model="searchInput" placeholder="搜索代码/名称" @input="onSearch" />
      </div>

      <!-- 行业过滤 -->
      <div class="astock-side-title"><i class="fas fa-industry"></i> 行业</div>
      <div class="astock-field">
        <select v-model="industryFilter" @change="applyFilter">
          <option value="">全部行业</option>
          <option v-for="ind in industryOptions" :key="ind" :value="ind">{{ stripIndCode(ind) }}</option>
        </select>
      </div>

      <!-- 排序：字段下拉 + 升降序切换 -->
      <div class="astock-side-title"><i class="fas fa-arrow-down-wide-short"></i> 排序</div>
      <div class="astock-sort-row">
        <div class="astock-field">
          <select v-model="sort" @change="order='desc'">
            <option v-for="s in sortOptions" :key="s.key" :value="s.key">{{ s.label }}</option>
          </select>
        </div>
        <button class="sort-dir" @click="order = order==='desc' ? 'asc' : 'desc'" :title="order==='desc' ? '降序（当前）' : '升序（当前）'">
          <i class="fas" :class="order==='desc' ? 'fa-arrow-down' : 'fa-arrow-up'"></i>
        </button>
      </div>

      <!-- 刷新 -->
      <button class="astock-refresh" @click="load(true)" :disabled="loading" title="刷新行情"><i class="fas" :class="loading?'fa-spinner fa-spin':'fa-sync-alt'"></i> {{ loading ? '加载中...' : '刷新行情' }}</button>
      <span class="astock-err" v-if="errMsg"><i class="fas fa-exclamation-triangle"></i> {{ errMsg }}</span>
    </aside>

    <main class="astock-main">
      <div class="astock-body" ref="bodyRef" @scroll.passive="onScroll">
        <table class="astock-table">
          <thead>
            <tr>
              <th class="num">#</th>
              <th @click="toggleSort('code')">代码</th>
              <th>名称</th>
              <th @click="toggleSort('pct')">涨跌幅</th>
              <th class="num" @click="toggleSort('price')">现价</th>
              <th class="num" @click="toggleSort('change')">涨跌额</th>
              <th class="num" @click="toggleSort('amount')">成交额</th>
              <th class="num" @click="toggleSort('turnover')">换手率</th>
              <th>板块</th>
              <th>行业</th>
              <th class="ctx-th"></th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="padTop > 0" class="pad-tr" aria-hidden="true"><td colspan="11" :style="{ height: padTop + 'px', padding: 0, border: 0 }"></td></tr>
            <tr v-for="(s, i) in visibleStocks" :key="s.code" :title="s.name"
                @contextmenu.prevent="openCtx($event, s)" @pointerdown.right="openCtx($event, s)" data-ctx-touch>
              <td class="num gray">{{ startIndex + i + 1 }}</td>
              <td class="mono">{{ s.code }}</td>
              <td class="name">{{ s.name }}</td>
              <td class="num" :class="s.pct>=0?'up':'dn'"><span class="pct-badge" :class="s.pct>=0?'up-b':'dn-b'">{{ fmtPct(s.pct) }}</span></td>
              <td class="num" :class="s.pct>=0?'up':'dn'">{{ s.price ? s.price.toFixed(2) : '--' }}</td>
              <td class="num" :class="s.pct>=0?'up':'dn'">{{ s.change>=0?'+':'' }}{{ s.change != null ? s.change.toFixed(2) : '--' }}</td>
              <td class="num gray">{{ fmtAmount(s.amount) }}</td>
              <td class="num gray">{{ s.turnover ? s.turnover.toFixed(2)+'%' : '--' }}</td>
              <td><span class="board-tag" :class="'b-'+boardKey(s)">{{ s.board }}</span></td>
              <td class="ind-cell" :title="s.industry">{{ shortInd(s.industry) }}</td>
              <td class="ctx-td"></td>
            </tr>
            <tr v-if="padBottom > 0" class="pad-tr" aria-hidden="true"><td colspan="11" :style="{ height: padBottom + 'px', padding: 0, border: 0 }"></td></tr>
            <tr v-if="!filteredStocks.length && !loading"><td colspan="11" class="empty">暂无数据{{ search || industryFilter ? '（无匹配结果）' : '，请先加载' }}</td></tr>
          </tbody>
        </table>
      </div>
      <div class="astock-foot" v-if="loading"><i class="fas fa-spinner fa-spin"></i> 加载全市场行情（首次约 25 秒，之后秒开）...</div>
      <div class="astock-foot" v-else-if="dataTime"><i class="fas fa-clock"></i> <template v-if="dataDate">数据日 {{ dataDate }} · </template>刷新于 {{ dataTime }}（盘中每 90 秒自动更新，盘后 5 分钟）</div>
    </main>
  </div>

  <!-- T321：A股全览右键菜单 -->
  <Teleport to="body">
    <div v-if="ctxMenu.show" class="ast-ctx" :style="{ left: ctxMenu.x + 'px', top: ctxMenu.y + 'px' }"
         @click="ctxMenu.show = false">
      <div class="ast-ctx-item" @click="copyCode(ctxMenu.stock?.code)"><i class="fas fa-layer-group"></i> 复制代码</div>
      <div class="ast-ctx-item" @click="jumpKline(ctxMenu.stock?.code)"><i class="fas fa-chart-line"></i> K线图表</div>
      <div class="ast-ctx-item" @click="jumpSimilar(ctxMenu.stock?.code)"><i class="fas fa-search"></i> 找同类股</div>
      <div class="ast-ctx-item" @click="jumpProbe(ctxMenu.stock?.code)"><i class="fas fa-clock-rotate-left"></i> 历史回测</div>
      <div class="ast-ctx-item" @click="jumpEvolve(ctxMenu.stock?.code)"><i class="fas fa-dna"></i> 策略进化</div>
      <div class="ast-ctx-item" @click="jumpAnalysis(ctxMenu.stock?.code)"><i class="fas fa-robot"></i> AI 分析</div>
      <div class="ast-ctx-div"></div>
      <div class="ast-ctx-item" @click="addFav(ctxMenu.stock)"><i class="fas fa-star"></i> 加自选</div>
    </div>
  </Teleport>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import api, { showToast } from '../api'
import { friendlyErr } from '../utils/errmsg'
// T174：本地 fmtPct 收敛到 utils/format 单一真相源
import { fmtVol, fmtPct } from '../utils/format'
import { fitMenuSoon } from '../utils/ctxAnchor'

// T321：右键菜单（A股全览每行）
const router = useRouter()

// T323：右键「复制代码」
async function copyCode(code) {
  if (!code) return
  const txt = String(code).trim()
  if (!txt) return
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(txt)
    } else {
      const ta = document.createElement('textarea')
      ta.value = txt
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      document.body.removeChild(ta)
    }
    showToast('已复制 ' + txt, 'success')
  } catch (e) {
    showToast('复制失败，请手动选中代码', 'error')
  }
}
const ctxMenu = ref({ show: false, x: 0, y: 0, stock: null })
function openCtx(e, s) {
  const W = 190, H = 250, pad = 6
  let x = e.clientX, y = e.clientY
  if (x + W > window.innerWidth - pad) x = window.innerWidth - W - pad
  if (y + H > window.innerHeight - pad) y = window.innerHeight - H - pad
  ctxMenu.value = { show: true, x: Math.max(pad, x), y: Math.max(pad, y), stock: s }
  fitMenuSoon(() => document.querySelector('.ast-ctx'))
}
function hideCtx() { ctxMenu.value.show = false }
if (typeof document !== 'undefined') {
  document.addEventListener('click', hideCtx)
  document.addEventListener('contextmenu', (e) => {
    if (ctxMenu.value.show && !e.target.closest('.ast-ctx') && !e.target.closest('[data-ctx-touch]')) hideCtx()
  }, true)
}
function jumpKline(code) { if (code) router.push({ path: '/kline', query: { code } }) }
function jumpSimilar(code) { if (code) router.push({ path: '/similar', query: { code } }) }
function jumpProbe(code) { if (code) router.push({ path: '/similar', query: { code, mode: 'probe' } }) }
function jumpEvolve(code) { if (code) router.push({ path: '/evolve', query: { code } }) }
function jumpAnalysis(code) { if (code) router.push({ path: '/analysis', query: { code } }) }
async function addFav(s) {
  if (!s || !s.code) return
  // T653：原 POST /api/favorites —— 该路由只注册 GET，恒 405；且 api() 非 2xx 不抛异常
  // 而是返回 {error,status} 对象被直接丢弃 ⇒ 用户点「加自选」毫无反应、什么也没加。
  // 改打正确的 /api/favorites/add，并按返回状态给出可见反馈。
  try {
    const r = await api('/api/favorites/add', { method: 'POST', body: JSON.stringify({ code: s.code, name: s.name }) })
    if (r && r.status === 409) showToast('已在自选列表中', 'info')
    else if (r && r.error) showToast('加自选失败：' + r.error, 'error')
    else showToast(`已加入自选 ${s.name || s.code}`, 'success')
  } catch (e) { showToast('加自选失败（网络）', 'error') }
}

const sortOptions = [
  { key: 'pct', label: '涨幅' }, { key: 'price', label: '价格' },
  { key: 'change', label: '涨跌' }, { key: 'amount', label: '成交额' }, { key: 'turnover', label: '换手' },
]
const market = ref('all')
const sort = ref('pct')
const order = ref('desc')
const searchInput = ref('')  // DM-115: 输入实时绑定，300ms 防抖后写入 search（4672 行过滤有成本，防抖避免每字符卡顿）
const search = ref('')
let searchDebounce = null
const industryFilter = ref('')
const allStocks = ref([])
const loading = ref(false)
const errMsg = ref('')
const dataTime = ref('')  // DM-115: 后端数据更新时间戳（5 分钟缓存）
const dataDate = ref('')  // M55：数据所属交易日（区别于 dataTime=刷新时刻）

const total = computed(() => allStocks.value.length)
const upCount = computed(() => allStocks.value.filter(s => s.pct > 0).length)
const downCount = computed(() => allStocks.value.filter(s => s.pct < 0).length)
// ── DM-130：涨停家数精确口径（G 项）——原 pct>=9.9 近似会把创业板 20cm 涨停(pct≈20)计为
// 涨停、却漏 ST 5% 涨停(pct≈5)；按板块+是否 ST 取各自涨停阈值。容差 ±0.5% 吸收低价股
// 四舍五入到分（昨收低时真实涨停 pct 可能仅 9.5x）与复权尾差 ──
function limitThreshold(s) {
  const c = String(s.code || '')
  if (/^688/.test(c) || /^30/.test(c)) return 20                    // 科创板 / 创业板（含创业 ST）
  if (/^(8|4|92)/.test(c)) return 30                                // 北交所
  if (/ST/i.test(String(s.name || ''))) return 5                    // 主板 / 深主板 ST
  return 10                                                          // 主板
}
function isLimitUp(s) {
  const pct = Number(s.pct)
  if (!Number.isFinite(pct)) return false
  const thr = limitThreshold(s)
  return pct >= thr - 0.5 && pct <= thr + 0.5
}
const limitUp = computed(() => allStocks.value.filter(isLimitUp).length)
// 跌停统计（与涨停同板块阈值，负向取绝对值匹配）
function isLimitDown(s) {
  const pct = Number(s.pct)
  if (!Number.isFinite(pct)) return false
  const thr = limitThreshold(s)
  return pct <= -(thr - 0.5) && pct >= -(thr + 0.5)
}
const limitDown = computed(() => allStocks.value.filter(isLimitDown).length)
// DM-115: tab 角标——各板块家数（纯前端统计，零请求；默认全 0）
const boardCounts = computed(() => {
  const m = { all: 0, sh: 0, sz_main: 0, sz_gem: 0, kcb: 0, bj: 0 }
  m.all = allStocks.value.length
  allStocks.value.forEach(s => {
    const k = boardKey(s)
    if (m[k] !== undefined) m[k] += 1
  })
  return m
})
const tabs = computed(() => [
  { key: 'all', label: '全部', icon: 'fas fa-th-large', count: boardCounts.value.all },
  { key: 'sh', label: '沪A', icon: 'fas fa-building', count: boardCounts.value.sh },
  { key: 'sz_main', label: '深A主', icon: 'fas fa-city', count: boardCounts.value.sz_main },
  { key: 'sz_gem', label: '创业板', icon: 'fas fa-rocket', count: boardCounts.value.sz_gem },
  { key: 'kcb', label: '科创板', icon: 'fas fa-microchip', count: boardCounts.value.kcb },
  { key: 'bj', label: '北交所', icon: 'fas fa-tower-observation', count: boardCounts.value.bj },
])

const industryOptions = computed(() => {
  const set = new Set()
  allStocks.value.forEach(s => { if (s.industry) set.add(s.industry) })
  return [...set].sort()
})

const filteredStocks = computed(() => {
  let arr = allStocks.value
  // DM-115: 板块 tab 切换为纯前端过滤（不再请求后端，秒切）
  if (market.value !== 'all') arr = arr.filter(s => boardKey(s) === market.value)
  if (search.value.trim()) {
    const q = search.value.trim().toLowerCase()
    arr = arr.filter(s => s.code.includes(q) || s.name.toLowerCase().includes(q))
  }
  if (industryFilter.value) arr = arr.filter(s => s.industry === industryFilter.value)
  const reverse = order.value !== 'asc'
  arr = [...arr]
  arr.sort((a, b) => sort.value === 'code' ? (reverse ? String(b.code).localeCompare(String(a.code)) : String(a.code).localeCompare(String(b.code))) : (reverse ? (b[sort.value] || 0) - (a[sort.value] || 0) : (a[sort.value] || 0) - (b[sort.value] || 0)))
  return arr
})

function boardKey(s) {
  const c = String(s.code || '')
  if (c.startsWith('688')) return 'kcb'
  // DM-122：北交所须先于沪市判定——920 段会被 startsWith('9') 误判为沪市。
  // 口径与同文件 limitThreshold() 的 /^(8|4|92)/ 对齐。
  if (c.startsWith('4') || c.startsWith('8') || c.startsWith('92')) return 'bj'
  if (c.startsWith('6') || c.startsWith('9')) return 'sh'
  if (c.startsWith('3')) return 'sz_gem'
  if (c.startsWith('0') || c.startsWith('2')) return 'sz_main'
  return 'sh'
}
function stripIndCode(ind) {
  if (!ind) return '--'
  return String(ind).replace(/^[A-Z]\d+\s*/, '')
}
/** 列表单元格专用：8 字 + 省略号（完整名在 td 的 title 里）。
 *  ⚠ 只能用于「有 title 兜底」的单元格，**不能**用于下拉选项 —— 选项里截断会让多个不同行业显示成同一串文字。 */
function shortInd(ind) {
  if (!ind) return '--'
  let s = stripIndCode(ind)
  // T705（2026-11-21 实测）：行业列在 1440px 下分到 199px，而「计算机、通信和其他电子设备制造业」
  // （22 字）需要 202px ⇒ 差 3px 就被 ellipsis 吃掉尾部，屏幕上看到「计算机、通信和其他电子…」。
  // 光靠 ellipsis 的体验很差：截断位置取决于列宽，且老年模式放大字体后更糟。
  // 改法：**主动**截到 8 字 + 省略号（行业名前 8 字已足够区分：计算机/通信/医药/银行/电力…），
  // 完整名仍在 td 的 title 里（hover 可见）。这样列宽需求稳定，不再依赖表格自动分配。
  if (s.length > 9) s = s.slice(0, 8) + '…'
  return s
}
// T158：大数短格式收敛到 utils/format.js 单一真相源（原本地万档 1 位、且缺「万亿」档）
function fmtAmount(v) { return v ? fmtVol(v) : '--' }
// T174：本地 fmtPct 已删 → SSOT（判据 Number.isFinite，空值/Infinity 不拼 '%'）
function switchMarket(k) { market.value = k }  // DM-115: select v-model 已绑定，纯前端过滤秒切
function toggleSort(k) {  // DM-115: 表头点击排序（select 下拉选字段的等价入口，重构时误删导致点击无效）
  if (sort.value === k) order.value = order.value === 'asc' ? 'desc' : 'asc'
  else { sort.value = k; order.value = 'desc' }
}
function onSearch() {  // DM-115: 300ms 防抖——4672 行过滤/重渲染有成本，输入流畅优先
  clearTimeout(searchDebounce)
  searchDebounce = setTimeout(() => { search.value = searchInput.value.trim().toLowerCase() }, 300)
}
// 2026-10-09（前端状态审计）：补卸载清理。原实现只有防抖，未清 pending 定时器——
// 组件卸载（切到别的 tab）后仍会触发一次回调，访问已销毁组件的 ref。
// 本文件其余定时器都有对应 clear，这里是唯一漏网的。
onUnmounted(() => { clearTimeout(searchDebounce); window.removeEventListener('resize', measureView) })
function applyFilter() { /* v-model + computed 自动过滤 */ }

async function load(force = false) {
  // T325：当天已缓存且非强制刷新 → 直接读本地（不再请求接口）
  if (!force) {
    const c = readPoolCache()
    if (c) {
      allStocks.value = c.stocks
      dataTime.value = c.updated || ''
      dataDate.value = c.data_date || ''
      errMsg.value = ''
      return
    }
  }
  loading.value = true
  try {
    // DM-115: 一次拉全量（market=all），板块/搜索/行业/排序全部前端过滤
    // 后端结果缓存 300s，浏览器刷新/重复访问直接命中缓存秒开
    const d = await api(`/api/market/all?market=all&page=1&pageSize=10000&sort=pct&order=desc`, { timeout: 60000 })
    if (d.error) {
      // 超时/失败给用户可见反馈，不再静默
      errMsg.value = d.error === '请求已取消' ? '加载超时（数据源较慢），请点刷新重试' : d.error
      return
    }
    errMsg.value = ''
    allStocks.value = d.stocks || []
    dataTime.value = d.updated || ''
    dataDate.value = d.data_date || ''
    if (allStocks.value.length) writePoolCache(d)   // T325：写当日缓存
  } catch (e) { errMsg.value = friendlyErr(e, '加载失败') } finally { loading.value = false }
}

// ── T325：股票池按交易日本地缓存（每交易日只请求一次，之后读 localStorage 秒开）──
const POOL_CACHE_KEY = 'astock_pool_v1'
const POOL_CACHE_VERSION = 1

function _todayStr() {
  const d = new Date()
  return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0')
}
function readPoolCache() {
  try {
    const raw = localStorage.getItem(POOL_CACHE_KEY)
    if (!raw) return null
    const c = JSON.parse(raw)
    if (c.v !== POOL_CACHE_VERSION) return null
    if (c.date !== _todayStr()) return null
    if (!Array.isArray(c.stocks) || !c.stocks.length) return null
    return c
  } catch (e) { return null }
}
function writePoolCache(d) {
  try {
    localStorage.setItem(POOL_CACHE_KEY, JSON.stringify({
      v: POOL_CACHE_VERSION, date: _todayStr(),
      stocks: d.stocks, updated: d.updated || '', data_date: d.data_date || '',
    }))
  } catch (e) { /* 超配额就跳过，不影响主流程 */ }
}

// ── T324：虚拟滚动（实测行高 39px、容器 731px）──
const ROW_H = 39
const OVERSCAN = 6
const bodyRef = ref(null)
const scrollTop = ref(0)
const viewHeight = ref(731)

const startIndex = computed(() => Math.max(0, Math.floor(scrollTop.value / ROW_H) - OVERSCAN))
const endIndex = computed(() => {
  const total = filteredStocks.value.length
  const n = Math.ceil(viewHeight.value / ROW_H) + OVERSCAN * 2
  return Math.min(total, startIndex.value + n)
})
const visibleStocks = computed(() => filteredStocks.value.slice(startIndex.value, endIndex.value))
const padTop = computed(() => startIndex.value * ROW_H)
const padBottom = computed(() => Math.max(0, (filteredStocks.value.length - endIndex.value) * ROW_H))

function onScroll(e) { scrollTop.value = e.target.scrollTop }
function measureView() {
  if (bodyRef.value) viewHeight.value = bodyRef.value.clientHeight || 731
}

onMounted(() => {
  load()
  measureView()
  window.addEventListener('resize', measureView)
})
</script>

<style scoped>
/* DM-115: 左右布局——左栏过滤面板 + 右区表格 */
.astock-layout { display: flex; height: calc(100vh - 100px); overflow: hidden; background: #f3f5fb; font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif; }
/* ── 左栏 ── */
.astock-side { width: 300px; flex-shrink: 0; display: flex; flex-direction: column; gap: 10px; padding: 14px; background: #fff; border-right: 1px solid #e3e8f2; overflow-y: auto; }
.astock-brand-mini { display: flex; align-items: center; gap: 10px; padding-bottom: 10px; border-bottom: 1px solid #eef1f8; }
.brand-logo { width: 38px; height: 38px; border-radius: 10px; background: linear-gradient(135deg, #4d6bfe, #7c3aed); color: #fff; display: flex; align-items: center; justify-content: center; font-size: 17px; flex-shrink: 0; }
.brand-title { font-size: 17px; font-weight: 800; letter-spacing: .5px; color: var(--text); }
.brand-sub { font-size: 10.5px; color: var(--text3); margin-top: 1px; }
/* 统计卡 */
.astock-stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 6px; }
.stat { text-align: center; padding: 6px 2px; background: #f6f8fd; border-radius: 8px; border: 1px solid #eef1f8; }
.stat-num { font-size: 14px; font-weight: 800; font-variant-numeric: tabular-nums; display: block; color: var(--text); }
.stat-num.up { color: #e11d48; }
.stat-num.dn { color: #16a34a; }
.stat-num.gold { color: #d97706; }
.stat-label { font-size: 9.5px; color: var(--text3); }
/* 左栏区块标题 */
.astock-side-title { display: flex; align-items: center; gap: 6px; font-size: 12px; font-weight: 700; color: var(--text); margin-top: 2px; }
.astock-side-title i { color: var(--primary); font-size: 11px; }
/* 下拉选项框（板块/行业/排序字段） */
.astock-field { display: flex; align-items: center; background: #f4f6fb; border: 1px solid #d8deea; border-radius: 9px; padding: 7px 10px; }
.astock-field select { border: none; outline: none; background-color: transparent; font-size: 12.5px; color: var(--text); flex: 1; cursor: pointer; font-weight: 600; background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='10' height='6' viewBox='0 0 10 6'%3E%3Cpath d='M1 1l4 4 4-4' stroke='%235a6a8a' stroke-width='1.6' fill='none' stroke-linecap='round' stroke-linejoin='round'/%3E%3C/svg%3E"); background-repeat: no-repeat; background-position: right 6px center; background-size: 10px; padding-right: 20px; }
/* 搜索 */
.astock-search { display: flex; align-items: center; gap: 7px; background: #f4f6fb; border: 1px solid #d8deea; border-radius: 9px; padding: 7px 11px; }
.astock-search i { font-size: 12px; color: var(--text); }
.astock-search input { border: none; outline: none; background: transparent; font-size: 12.5px; flex: 1; color: var(--text); }
/* 排序行（下拉 + 升降序按钮） */
.astock-sort-row { display: flex; gap: 6px; align-items: center; }
.astock-sort-row .astock-field { flex: 1; }
.sort-dir { width: 34px; height: 34px; flex-shrink: 0; border-radius: 9px; border: 1px solid #d8deea; background: #f4f6fb; color: var(--primary); cursor: pointer; font-size: 13px; }
.sort-dir:hover { background: rgba(77,107,254,.1); }
/* 刷新 */
.astock-refresh { display: flex; align-items: center; justify-content: center; gap: 6px; padding: 8px 12px; border-radius: 9px; border: 1px solid #dde3f0; background: linear-gradient(135deg, #4d6bfe, #7d9bff); color: #fff; cursor: pointer; font-size: 12px; font-weight: 600; transition: all .15s; }
.astock-refresh:hover { box-shadow: 0 4px 12px rgba(77,107,254,.3); transform: translateY(-1px); }
.astock-refresh:disabled { opacity: .55; cursor: not-allowed; transform: none; }
.astock-err { font-size: 11.5px; color: #d64545; font-weight: 600; line-height: 1.4; }
/* ── 右区 ── */
.astock-main { flex: 1; min-width: 0; display: flex; flex-direction: column; padding: 14px 16px; gap: 8px; overflow: hidden; }
.astock-body { flex: 1; min-height: 0; overflow-y: auto; background: #fff; border-radius: 12px; border: 1px solid #e3e8f2; box-shadow: 0 4px 16px rgba(15,23,42,.05); }
.astock-table { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.astock-table thead th { position: sticky; top: 0; z-index: 5; background: #f4f6fd; padding: 10px 12px; text-align: left; font-size: 11px; font-weight: 600; color: #1e293b; border-bottom: 1px solid #dfe6f5; cursor: pointer; white-space: nowrap; user-select: none; }
.astock-table thead th:hover { color: var(--primary); }
.astock-table th.num, .astock-table td.num { text-align: right; }
.astock-table td { padding: 7px 12px; border-bottom: 1px solid #f0f3fa; white-space: nowrap; }
.astock-table tbody tr { transition: background .1s; height: 39px; }
.astock-table tbody tr.pad-tr { height: auto; }
.astock-table tbody tr.pad-tr td { border: 0; padding: 0; }
.astock-table tbody tr:nth-child(even) { background: #fafbff; }
.astock-table tbody tr:hover { background: rgba(77,107,254,.06); }
.astock-table .mono { font-family: Consolas, monospace; font-size: 12px; color: #1e293b; }
.astock-table .name { font-weight: 600; color: #1e293b; max-width: 110px; overflow: hidden; text-overflow: ellipsis; }
.astock-table .gray { color: #1e293b; }
.astock-table .up { color: #e11d48; font-weight: 700; font-variant-numeric: tabular-nums; }
.astock-table .dn { color: #16a34a; font-weight: 700; font-variant-numeric: tabular-nums; }
.astock-table .empty { text-align: center; color: #1e293b; padding: 48px; }
.pct-badge { display: inline-block; min-width: 68px; text-align: center; padding: 2px 8px; border-radius: 6px; font-weight: 700; }
.pct-badge.up-b { background: rgba(225,29,72,.1); color: #e11d48; }
.pct-badge.dn-b { background: rgba(22,163,74,.1); color: #16a34a; }
.board-tag { font-size: 10.5px; padding: 2px 9px; border-radius: 999px; font-weight: 600; }
.board-tag.b-sh { background: rgba(220,38,38,.08); color: #dc2626; }
.board-tag.b-sz_main { background: rgba(22,163,74,.08); color: #16a34a; }
.board-tag.b-sz_gem { background: rgba(217,119,6,.08); color: #d97706; }
.board-tag.b-kcb { background: rgba(124,58,237,.08); color: #7c3aed; }
.board-tag.b-bj { background: rgba(100,116,139,.1); color: #1e293b; }
.ind-cell { font-size: 11px; color: #1e293b; max-width: 140px; overflow: hidden; text-overflow: ellipsis; }
.astock-foot { font-size: 11.5px; color: var(--primary); padding: 2px 4px; }
/* DM-115: 窄屏响应式——左栏变顶部横排，表格保底可横滚 */
@media (max-width: 820px) {
  .astock-layout { flex-direction: column; }
  .astock-side { width: 100%; max-height: 42%; border-right: none; border-bottom: 1px solid #e3e8f2; }
  .astock-main { padding: 10px; }
}

/* T321：A股全览右键菜单 */
.ast-ctx { position: fixed; z-index: 3000; min-width: 168px; background: #fff; border: 1px solid #e8edf5;
  border-radius: 10px; box-shadow: 0 8px 28px rgba(30,41,59,.16); padding: 5px; }
.ast-ctx-item { display: flex; align-items: center; gap: 8px; padding: 7px 10px; font-size: 12.5px;
  color: #334155; border-radius: 6px; cursor: pointer; white-space: nowrap; }
.ast-ctx-item:hover { background: #f1f5fb; color: var(--primary); }
.ast-ctx-item i { width: 14px; font-size: 12px; color: #94a3b8; }
.ast-ctx-item:hover i { color: var(--primary); }
.ast-ctx-div { height: 1px; background: #f1f5f9; margin: 4px 6px; }

</style>

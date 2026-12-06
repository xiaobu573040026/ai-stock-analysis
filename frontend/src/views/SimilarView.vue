<template>
  <div class="sim-root">
    <!-- ═══════ 顶部第一行：模式 + 输入 ═══════ -->
    <header class="sim-top">
      <div class="sim-modes">
        <button v-for="m in modes" :key="m.key" class="sim-mode"
                :class="{ active: mode === m.key }" @click="switchMode(m.key)">
          <AppIcon :name="m.icon" :size="15" />
          <span>{{ m.label }}</span>
        </button>
      </div>

      <div class="sim-input">
        <template v-if="mode === 'stock'">
          <input v-model.trim="q" placeholder="代码或名称，如 600036 / 招商银行 / 茅台"
                 @keyup.enter="runStock" />
          <button class="sim-go" :disabled="loading || !q" @click="runStock">
            {{ loading ? '查询中' : '找相似' }}
          </button>
        </template>
        <template v-else-if="mode === 'pattern'">
          <div class="sim-pattern-picker">
            <button v-for="p in patternList" :key="p" class="sim-pattern-chip"
                    :class="{ on: pattern === p }" @click="pickPattern(p)">{{ p }}</button>
          </div>
          <button class="sim-go" :disabled="loading || !pattern" @click="runPattern">
            {{ loading ? '扫描中' : '全市场选' }}
          </button>
        </template>
        <template v-else>
          <input v-model.trim="q" placeholder="目标股代码，如 600036" @keyup.enter="runProbe" />
          <button class="sim-go" :disabled="loading || !q" @click="runProbe">
            {{ loading ? '回测中' : '回测' }}
          </button>
        </template>
      </div>

      <div class="sim-idx" v-if="indexInfo">候选 {{ indexInfo.count }} · 更新 {{ indexInfo.built_at_str }}</div>
    </header>

    <!-- ═══════ 顶部第二行：条件条 ═══════ -->
    <div class="sim-toolbar" v-if="mode !== 'probe'">
      <div class="sim-toolbar-group" v-if="mode === 'stock'">
        <span class="sim-tb-label">权重</span>
        <div v-for="w in weightDefs" :key="w.key" class="sim-w-row">
          <label>{{ w.label }}</label>
          <input type="range" min="0" max="100" v-model.number="w.v" @change="runStock" />
          <span class="sim-w-val">{{ w.v }}%</span>
        </div>
        <button class="sim-reset" @click="resetWeights" title="恢复默认">默认</button>
      </div>

      <div class="sim-toolbar-group">
        <span class="sim-tb-label">行业</span>
        <select class="sim-industry-select" v-model="industry">
          <option value="">全部行业</option>
          <option v-for="ind in industries" :key="ind" :value="ind">{{ ind }}</option>
        </select>
      </div>

      <div class="sim-toolbar-group" v-if="results.length">
        <span class="sim-tb-label">排序</span>
        <button v-for="s in sortKeys" :key="s.key" class="sim-sort-chip"
                :class="{ on: sortKey === s.key }" @click="toggleSort(s.key)">
          {{ s.label }}<i v-if="sortKey === s.key" class="sim-sort-arrow">{{ sortDir === 'desc' ? '↓' : '↑' }}</i>
        </button>
      </div>
    </div>

    <!-- ═══════ 主体两栏 ═══════ -->
    <div class="sim-body">
      <!-- 左：结果列表（全宽） -->
      <main class="sim-mid">
        <div class="sim-mid-hd">
          <span class="sim-mid-title">{{ midTitle }}</span>
          <span class="sim-mid-count" v-if="results.length">{{ results.length }} 只</span>
        </div>

        <div v-if="loading" class="sim-state"><div class="sim-spin"></div><span>计算中…</span></div>
        <div v-else-if="error" class="sim-state err">{{ error }}</div>
        <div v-else-if="!results.length && !queried" class="sim-state"><span>{{ modeHint }}</span></div>
        <div v-else-if="!results.length" class="sim-state">
          <b>没有匹配结果</b><span>条件可能过窄，试试放宽行业筛选或换形态。</span>
        </div>

        <div v-else class="sim-list">
          <div class="sim-list-head">
            <span class="c-rank">#</span>
            <span class="c-name">股票</span>
            <span class="c-score sortable" v-if="mode === 'stock'" @click="toggleSort('score')">
              相似度<i v-if="sortKey === 'score'" class="sim-sort-arrow">{{ sortDir === 'desc' ? '↓' : '↑' }}</i>
            </span>
            <span class="c-lab">形态</span>
            <span class="c-chg sortable" @click="toggleSort('chg20')">
              近20日<i v-if="sortKey === 'chg20'" class="sim-sort-arrow">{{ sortDir === 'desc' ? '↓' : '↑' }}</i>
            </span>
            <span class="c-vol sortable" @click="toggleSort('vol_ratio')">
              量比<i v-if="sortKey === 'vol_ratio'" class="sim-sort-arrow">{{ sortDir === 'desc' ? '↓' : '↑' }}</i>
            </span>
            <span class="c-ind">行业</span>
          </div>
          <button v-for="(r, i) in sortedResults" :key="r.code" class="sim-row"
                  :class="{ active: cur && cur.code === r.code }" @click="pick(r)"
                  @contextmenu.prevent="openCtx($event, r)" @pointerdown.right="openCtx($event, r)">
            <span class="c-rank">{{ i + 1 }}</span>
            <span class="c-name"><b>{{ r.name || r.code }}</b><em>{{ r.code }}</em></span>
            <span class="c-score" v-if="mode === 'stock'">
              <i class="score-ring" :style="{ background: scoreColor(r.score) }">{{ r.score.toFixed(0) }}</i>
            </span>
            <span class="c-lab"><i class="lab">{{ r.label || '—' }}</i></span>
            <span class="c-chg" :class="(r.chg20 || 0) >= 0 ? 'up' : 'dn'">{{ pctSigned(r.chg20) }}</span>
            <span class="c-vol">{{ fmtNum(r.vol_ratio) }}</span>
            <span class="c-ind">{{ r.industry || '—' }}</span>
          </button>
        </div>
      </main>

      <!-- 右：详情 -->
      <aside class="sim-right">
        <template v-if="mode === 'probe'">
          <div v-if="probe" class="sim-panel">
            <h4>历史回测 · {{ probe.target.name }}</h4>
            <div class="probe-cur">
              <span>当前形态：</span><i class="lab">{{ probe.target.label || '—' }}</i>
              <span class="probe-date">{{ probe.target.date }}</span>
            </div>
            <div class="probe-table">
              <div class="probe-row probe-head"><span>后续</span><span>上涨</span><span>下跌</span><span>平均</span></div>
              <div v-for="p in probe.periods" :key="p.n" class="probe-row">
                <span>{{ p.n }} 日</span>
                <span class="up">{{ p.up }} 次</span>
                <span class="dn">{{ p.down }} 次</span>
                <span :class="p.avg >= 0 ? 'up' : 'dn'">{{ pctSigned(p.avg) }}</span>
              </div>
            </div>
            <p class="probe-note">基于 {{ probe.windows_count }} 个最相似历史片段，样本越多越可信。</p>
          </div>
          <div v-else-if="!loading && !error" class="sim-state">
            <span>输入目标股后点「回测」，看它当前形态在历史里走完后通常怎么走。</span>
          </div>
        </template>

        <template v-else>
          <template v-if="mode === 'pattern' && cur">
            <div class="sim-panel">
              <div class="sim-cmp-hd">
                <span class="chip chip-b">{{ cur.name || cur.code }}</span>
                <span class="sim-cmp-score">{{ cur.code }}</span>
              </div>
              <table class="sim-table">
                <tbody>
                  <tr><td>最新价</td><td>{{ fmt(cur.last) }}</td></tr>
                  <tr><td>近 5 日</td><td :class="(cur.chg5 || 0) >= 0 ? 'up' : 'dn'">{{ pctSigned(cur.chg5) }}</td></tr>
                  <tr><td>近 20 日</td><td :class="(cur.chg20 || 0) >= 0 ? 'up' : 'dn'">{{ pctSigned(cur.chg20) }}</td></tr>
                  <tr><td>量能比</td><td>{{ fmtNum(cur.vol_ratio) }}</td></tr>
                  <tr><td>RSI14</td><td>{{ cur.rsi == null ? '—' : cur.rsi.toFixed(1) }}</td></tr>
                  <tr><td>形态</td><td>{{ cur.label || '—' }}</td></tr>
                  <tr><td>行业</td><td>{{ cur.industry || '—' }}</td></tr>
                </tbody>
              </table>
            </div>
          </template>
          <div v-else-if="!cur" class="sim-state">
            <span>点左侧任意一只，看它和目标的走势叠加与维度得分。</span>
          </div>
          <template v-else>
            <div class="sim-panel">
              <div class="sim-cmp-hd">
                <span class="chip chip-a">{{ target.name || target.code }}</span>
                <span class="vs">VS</span>
                <span class="chip chip-b">{{ cur.name || cur.code }}</span>
                <span class="sim-cmp-score" v-if="mode === 'stock'">{{ cur.score.toFixed(1) }}</span>
              </div>
              <div class="sim-legend">
                <span><i class="ln ln-a"></i>{{ target.name || target.code }}</span>
                <span><i class="ln ln-b"></i>{{ cur.name || cur.code }}</span>
              </div>
              <svg class="sim-chart" :viewBox="`0 0 ${W} ${H}`" preserveAspectRatio="none"
                   @mousemove="onMove" @mouseleave="hover = null">
                <defs>
                  <linearGradient id="ga" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stop-color="#4d6bfe" stop-opacity=".18" /><stop offset="100%" stop-color="#4d6bfe" stop-opacity="0" />
                  </linearGradient>
                  <linearGradient id="gb" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="0%" stop-color="#f59e0b" stop-opacity=".16" /><stop offset="100%" stop-color="#f59e0b" stop-opacity="0" />
                  </linearGradient>
                </defs>
                <g v-for="g in gridLines" :key="g.y">
                  <line :x1="0" :y1="g.y" :x2="W" :y2="g.y" class="grid" />
                  <text :x="4" :y="g.y - 4" class="axis">{{ g.label }}</text>
                </g>
                <path :d="pathAarea" fill="url(#ga)" />
                <path :d="pathBarea" fill="url(#gb)" />
                <path :d="pathA" class="line a" />
                <path :d="pathB" class="line b" />
                <line v-if="hover" :x1="hover.x" :y1="0" :x2="hover.x" :y2="H" class="hover-line" />
                <circle v-if="hover" :cx="hover.x" :cy="hover.ya" r="3.2" class="dot a" />
                <circle v-if="hover" :cx="hover.x" :cy="hover.yb" r="3.2" class="dot b" />
              </svg>
            </div>

            <div class="sim-panel" v-if="mode === 'stock' && cur.dims">
              <h4>维度得分</h4>
              <div v-for="d in dimDefs" :key="d.key" class="dim-row">
                <span class="dim-name">{{ d.label }}</span>
                <span class="dim-bar"><i :style="{ width: (cur.dims[d.key] || 0) + '%' }" :class="{ good: (cur.dims[d.key] || 0) >= 70 }"></i></span>
                <span class="dim-val">{{ (cur.dims[d.key] || 0).toFixed(0) }}</span>
              </div>
            </div>

            <div class="sim-panel">
              <h4>关键指标</h4>
              <div class="sim-table-scroll">
                <table class="sim-table">
                  <thead><tr><th></th><th>{{ target.name || target.code }}</th><th>{{ cur.name || cur.code }}</th></tr></thead>
                  <tbody>
                    <tr v-for="row in metricRows" :key="row.k">
                      <td>{{ row.k }}</td><td>{{ row.a }}</td><td :class="row.cls">{{ row.b }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <div class="sim-panel" v-if="groupStat">
              <h4>相似群体</h4>
              <div class="sim-group">
                <span>近 20 日平均</span>
                <b class="sg-v" :class="groupStat.avg_chg20 >= 0 ? 'up' : 'dn'">{{ pctSigned(groupStat.avg_chg20) }}</b>
                <span class="sg-d">{{ groupStat.up }} 涨 / {{ groupStat.down }} 跌</span>
              </div>
            </div>
          </template>
        </template>
      </aside>
    </div>
  </div>

  <!-- T322：相似股结果右键菜单 -->
  <Teleport to="body">
    <div v-if="ctxMenu.show" class="sim-ctx" :style="{ left: ctxMenu.x + 'px', top: ctxMenu.y + 'px' }"
         @click="ctxMenu.show = false">
      <div class="sim-ctx-item" @click="copyCode(ctxMenu.stock?.code)"><i class="fas fa-layer-group"></i> 复制代码</div>
      <div class="sim-ctx-item" @click="goKline(ctxMenu.stock?.code)"><i class="fas fa-chart-line"></i> K线图表</div>
      <div class="sim-ctx-item" @click="jumpEvolve(ctxMenu.stock?.code)"><i class="fas fa-dna"></i> 策略进化</div>
      <div class="sim-ctx-item" @click="jumpAnalysis(ctxMenu.stock?.code)"><i class="fas fa-robot"></i> AI 分析</div>
      <div class="sim-ctx-div"></div>
      <div class="sim-ctx-item" @click="addFav(ctxMenu.stock)"><i class="fas fa-star"></i> 加自选</div>
    </div>
  </Teleport>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import api, { showToast } from '../api'
import AppIcon from '../components/AppIcon.vue'
import { fitMenuSoon } from '../utils/ctxAnchor'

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
const route = useRoute()

const modes = [
  { key: 'stock', label: '按股票找相似', icon: 'search' },
  { key: 'pattern', label: '形态选股', icon: 'radar' },
  { key: 'probe', label: '历史回测', icon: 'chart-bar' }
]
const patternList = ['放量上攻', '放量下杀', '缩量上涨', '缩量回调', '超买区', '超卖区', '均线缠绕', '区间震荡', '趋势延续']
const dimDefs = [
  { key: 'shape', label: '形态综合' }, { key: 'dtw', label: 'DTW 对齐' },
  { key: 'trend', label: '趋势位置' }, { key: 'vol', label: '波动水平' },
  { key: 'energy', label: '量能节奏' }, { key: 'rsi', label: '强弱位置' }
]
const sortKeys = [
  { key: 'score', label: '相似度' }, { key: 'chg20', label: '近20日' },
  { key: 'vol_ratio', label: '量比' }
]

const mode = ref('stock')
const q = ref('')
const pattern = ref('')
const loading = ref(false)
const error = ref('')
const queried = ref(false)
const indexInfo = ref(null)
const target = ref({})
const results = ref([])
const cur = ref(null)
const curveB = ref(null)
const groupStat = ref(null)
const probe = ref(null)
const industry = ref('')
const sortKey = ref('score')
const sortDir = ref('desc')
let pollTimer = null
let _pollN = 0

const weightDefs = ref([
  { key: 'shape', label: '形态', v: 50 }, { key: 'trend', label: '趋势', v: 15 },
  { key: 'vol', label: '波动', v: 15 }, { key: 'energy', label: '量能', v: 10 }
])

const midTitle = computed(() => {
  if (mode.value === 'stock') return target.value.name ? (target.value.name || target.value.code) + ' 的相似股' : '相似股结果'
  if (mode.value === 'pattern') return (pattern.value || '') + ' · 全市场'
  return '历史形态回测'
})
const modeHint = computed(() => {
  if (mode.value === 'stock') return '输入代码/名称（支持「茅台」这类简称）后点「找相似」。'
  if (mode.value === 'pattern') return '选一个形态标签，点「全市场选」。'
  return '输入目标股代码，点「回测」。'
})

const industries = computed(() => {
  const s = new Set()
  results.value.forEach(r => { if (r.industry) s.add(r.industry) })
  return Array.from(s).sort()
})

const sortedResults = computed(() => {
  const list = industry.value ? results.value.filter(r => r.industry === industry.value) : results.value.slice()
  const k = sortKey.value
  const desc = sortDir.value === 'desc'
  return list.slice().sort((a, b) => desc
    ? ((b[k] ?? -1e9) - (a[k] ?? -1e9))
    : ((a[k] ?? -1e9) - (b[k] ?? -1e9)))
})

function fmt(v) { if (v == null || v === '') return '—'; const n = Number(v); return Number.isFinite(n) ? n.toFixed(n >= 100 ? 2 : 3) : String(v) }
function fmtNum(v) { if (v == null) return '—'; const n = Number(v); return Number.isFinite(n) ? n.toFixed(2) : '—' }
function pct(v) { if (v == null) return '—'; const n = Number(v); return Number.isFinite(n) ? (n * 100).toFixed(2) + '%' : '—' }
function pctSigned(v) { if (v == null) return '—'; const n = Number(v); if (!Number.isFinite(n)) return '—'; return (n >= 0 ? '+' : '') + (n * 100).toFixed(1) + '%' }
function scoreColor(s) { if (s >= 80) return '#16a34a'; if (s >= 65) return '#4d6bfe'; return '#94a3b8' }

function weightsPayload() { const o = {}; weightDefs.value.forEach(w => { o[w.key] = w.v / 100 }); return o }
function switchMode(m) { mode.value = m; error.value = ''; if (m !== 'stock') { cur.value = null; target.value = {}; groupStat.value = null } }
function pickPattern(p) { pattern.value = p }
function toggleSort(k) { if (sortKey.value === k) sortDir.value = sortDir.value === 'desc' ? 'asc' : 'desc'; else { sortKey.value = k; sortDir.value = 'desc' } }

async function loadStatus() {
  try { const s = await api('/api/similar/status', { timeout: 8000 }); if (s && !s.error) indexInfo.value = s; return s }
  catch (e) { return null }
}

async function runStock() {
  if (!q.value || loading.value) return
  loading.value = true; error.value = ''
  try {
    const w = weightsPayload()
    const qs = new URLSearchParams({ code: q.value, limit: '50' })
    Object.entries(w).forEach(([k, v]) => qs.set(k, String(v)))
    const r = await api('/api/similar?' + qs.toString(), { timeout: 15000, _retries: 1 })
    if (r && r.building) { pollUntilReady(() => runStock()); return }
    if (!r || r.error) { error.value = (r && r.error) || '查询失败'; return }
    target.value = r.target; results.value = r.results || []; groupStat.value = r.group || null; queried.value = true
    industry.value = ''; sortKey.value = 'score'; sortDir.value = 'desc'
    cur.value = results.value[0] || null
    if (cur.value) await pick(cur.value)
  } catch (e) { error.value = '查询失败：' + (e && e.message ? e.message : e) }
  finally { loading.value = false }
}

async function runPattern() {
  if (!pattern.value || loading.value) return
  loading.value = true; error.value = ''; queried.value = true; target.value = {}; groupStat.value = null
  try {
    const r = await api('/api/similar/by_pattern', { method: 'POST', body: JSON.stringify({ label: pattern.value, limit: 100 }), timeout: 15000, _retries: 1 })
    if (!r || r.error) { error.value = (r && r.error) || '扫描失败（形态选股接口尚未就绪）'; return }
    results.value = r.results || []; cur.value = null
    industry.value = ''; sortKey.value = 'vol_ratio'; sortDir.value = 'asc'
  } catch (e) { error.value = '扫描失败：' + (e && e.message ? e.message : e) }
  finally { loading.value = false }
}

async function runProbe() {
  if (!q.value || loading.value) return
  loading.value = true; error.value = ''; queried.value = true; probe.value = null
  try {
    const r = await api('/api/similar/history_probe', { method: 'POST', body: JSON.stringify({ code: q.value }), timeout: 20000, _retries: 1 })
    if (!r || r.error) { error.value = (r && r.error) || '回测失败（接口尚未就绪）'; return }
    probe.value = r
  } catch (e) { error.value = '回测失败：' + (e && e.message ? e.message : e) }
  finally { loading.value = false }
}

function pollUntilReady(after) {
  if (pollTimer) clearInterval(pollTimer)
  _pollN = 0
  pollTimer = setInterval(async () => {
    _pollN += 1
    const s = await loadStatus()
    if (s && s.ready && !s.building) { clearInterval(pollTimer); pollTimer = null; after(); return }
    if (_pollN > 40) { clearInterval(pollTimer); pollTimer = null; loading.value = false; error.value = '索引长时间未就绪，稍后重试。' }
  }, 1500)
}

async function pick(r) {
  cur.value = r; hover.value = null
  if (mode.value !== 'stock') return
  curveB.value = null
  try {
    const c = await api(`/api/similar/curve?code=${encodeURIComponent(r.code)}`, { timeout: 8000 })
    if (c && !c.error && !c.building) curveB.value = c
  } catch (e) {}
}
function resetWeights() { weightDefs.value = [{ key: 'shape', label: '形态', v: 50 }, { key: 'trend', label: '趋势', v: 15 }, { key: 'vol', label: '波动', v: 15 }, { key: 'energy', label: '量能', v: 10 }]; runStock() }
function goKline(code) { router.push({ path: '/kline', query: { code } }) }

// T322：相似股结果右键菜单
const ctxMenu = ref({ show: false, x: 0, y: 0, stock: null })
function openCtx(e, r) {
  const W = 180, H = 190, pad = 6
  let x = e.clientX, y = e.clientY
  if (x + W > window.innerWidth - pad) x = window.innerWidth - W - pad
  if (y + H > window.innerHeight - pad) y = window.innerHeight - H - pad
  ctxMenu.value = { show: true, x: Math.max(pad, x), y: Math.max(pad, y), stock: r }
  fitMenuSoon(() => document.querySelector('.sim-ctx'))
}
function jumpEvolve(code) { if (code) router.push({ path: '/evolve', query: { code } }) }
function jumpAnalysis(code) { if (code) router.push({ path: '/analysis', query: { code } }) }
async function addFav(r) {
  if (!r || !r.code) return
  // T653：原 POST /api/favorites —— 该路由只注册 GET，恒 405；且 api() 非 2xx 不抛异常
  // 而是返回 {error,status} 对象被直接丢弃 ⇒ 右键「加自选」毫无反应、什么也没加。
  // 改打正确的 /api/favorites/add，并按返回状态给出可见反馈。
  try {
    const res = await api('/api/favorites/add', { method: 'POST', body: JSON.stringify({ code: r.code, name: r.name }) })
    if (res && res.status === 409) showToast('已在自选列表中', 'info')
    else if (res && res.error) showToast('加自选失败：' + res.error, 'error')
    else showToast(`已加入自选 ${r.name || r.code}`, 'success')
  } catch (e) { showToast('加自选失败（网络）', 'error') }
}
if (typeof document !== 'undefined') {
  document.addEventListener('click', () => { ctxMenu.value.show = false })
  document.addEventListener('contextmenu', (e) => {
    if (ctxMenu.value.show && !e.target.closest('.sim-ctx') && !e.target.closest('.sim-row')) ctxMenu.value.show = false
  }, true)
}

// T322：相似股结果右键菜单

// ── 图表 ──
const W = 720, H = 240, PAD_T = 14, PAD_B = 20
const curveA = computed(() => (target.value && target.value.curve) || [])
const curves = computed(() => { const a = curveA.value; const b = (curveB.value && curveB.value.curve) || []; const n = Math.min(a.length, b.length); return { a: a.slice(0, n), b: b.slice(0, n), n } })
function buildPath(arr) {
  const n = arr.length; if (n < 2) return ''
  const lo = Math.min(...arr), hi = Math.max(...arr), span = hi - lo || 1
  const xs = i => (i / (n - 1)) * W, ys = v => PAD_T + (1 - (v - lo) / span) * (H - PAD_T - PAD_B)
  let d = `M ${xs(0).toFixed(1)} ${ys(arr[0]).toFixed(1)}`
  for (let i = 1; i < n; i++) d += ` L ${xs(i).toFixed(1)} ${ys(arr[i]).toFixed(1)}`
  return d
}
function buildArea(arr) { const p = buildPath(arr); return p ? p + ` L ${W} ${H - PAD_B} L 0 ${H - PAD_B} Z` : '' }
const pathA = computed(() => buildPath(curves.value.a))
const pathB = computed(() => buildPath(curves.value.b))
const pathAarea = computed(() => buildArea(curves.value.a))
const pathBarea = computed(() => buildArea(curves.value.b))
const gridLines = computed(() => {
  const all = [...curves.value.a, ...curves.value.b]; if (!all.length) return []
  const lo = Math.min(...all), hi = Math.max(...all), span = hi - lo || 1, out = []
  for (let k = 0; k <= 4; k++) { const v = lo + span * k / 4; out.push({ y: Math.round(PAD_T + (1 - (v - lo) / span) * (H - PAD_T - PAD_B)), label: v.toFixed(2) }) }
  return out
})
const hover = ref(null)
function onMove(ev) {
  const a = curves.value; if (!a.n) return
  const box = ev.currentTarget.getBoundingClientRect()
  const ratio = Math.max(0, Math.min(1, (ev.clientX - box.left) / box.width))
  const i = Math.round(ratio * (a.n - 1))
  const all = [...a.a, ...a.b], lo = Math.min(...all), hi = Math.max(...all), span = hi - lo || 1
  const yOf = v => PAD_T + (1 - (v - lo) / span) * (H - PAD_T - PAD_B)
  hover.value = { i, x: (i / (a.n - 1)) * W, va: a.a[i], vb: a.b[i], ya: yOf(a.a[i]), yb: yOf(a.b[i]) }
}

const metricRows = computed(() => {
  if (!cur.value || !target.value) return []
  const t = target.value, c = cur.value
  return [
    { k: '最新价', a: fmt(t.last), b: fmt(c.last) },
    { k: '近 5 日', a: pctSigned(t.chg5), b: pctSigned(c.chg5) },
    { k: '近 20 日', a: pctSigned(t.chg20), b: pctSigned(c.chg20) },
    { k: '日波动率', a: pct(t.ret_std), b: pct(c.ret_std) },
    { k: '量能比', a: fmtNum(t.vol_ratio), b: fmtNum(c.vol_ratio) },
    { k: '偏离20日线', a: pct(t.ma_pos), b: pct(c.ma_pos), cls: 'hl' },
    { k: 'RSI14', a: t.rsi == null ? '—' : t.rsi.toFixed(1), b: c.rsi == null ? '—' : c.rsi.toFixed(1) },
    { k: '行业', a: t.industry || '—', b: c.industry || '—' }
  ]
})

onMounted(async () => {
  const c = route.query.code
  const m = route.query.mode
  // T337（2026-11-05）：先同步填输入框，再 await loadStatus。
  // 原实现把 await loadStatus() 放最前 —— 状态接口慢时输入框几秒空白，
  // 用户以为「跳转没带代码」。输入框赋值不依赖任何网络，必须最先做。
  if (c) q.value = String(c)
  const _statusPromise = loadStatus()
  // 支持右键直达：?mode=probe → 历史回测，?mode=pattern → 形态选股（默认按股票）
  if (m === 'probe') {
    mode.value = 'probe'
    if (c) runProbe()
  } else if (m === 'pattern') {
    mode.value = 'pattern'
    pattern.value = patternList[0]
  } else if (c) {
    runStock()
  }
  await _statusPromise
})
onUnmounted(() => { if (pollTimer) clearInterval(pollTimer) })
watch(() => mode.value, (m) => { if (m === 'pattern' && !pattern.value) pattern.value = patternList[0] })
</script>

<style scoped>
.sim-root { display: flex; flex-direction: column; height: 100%; min-height: 0; }
.sim-top { display: flex; align-items: center; gap: 12px; padding: 9px 14px; flex-wrap: wrap; }
.sim-modes { display: flex; gap: 4px; background: var(--bg-secondary); padding: 3px; border-radius: 9px; flex-shrink: 0; }
.sim-mode { display: flex; align-items: center; gap: 6px; padding: 6px 12px; border: none; background: none; border-radius: 7px; font-size: 12.5px; font-weight: 600; color: var(--text3); cursor: pointer; transition: all .15s; }
.sim-mode.active { background: #fff; color: var(--primary); box-shadow: var(--shadow-sm); }
.sim-input { display: flex; gap: 8px; align-items: center; flex: 1; min-width: 260px; }
.sim-input input { flex: 1; min-width: 0; height: 34px; padding: 0 12px; border: 1px solid var(--border); border-radius: 8px; font-size: 13px; background: var(--bg-secondary); }
.sim-input input:focus { outline: none; border-color: var(--primary); background: #fff; }
.sim-go { height: 34px; padding: 0 16px; border: none; border-radius: 8px; background: var(--primary-grad); color: #fff; font-size: 13px; font-weight: 600; cursor: pointer; white-space: nowrap; }
.sim-go:disabled { opacity: .45; cursor: not-allowed; }
.sim-pattern-picker { display: flex; gap: 5px; flex-wrap: wrap; }
.sim-pattern-chip { padding: 5px 11px; border: 1px solid var(--border); background: #fff; border-radius: 999px; font-size: 12px; color: var(--text2); cursor: pointer; white-space: nowrap; transition: all .12s; }
.sim-pattern-chip.on { background: var(--primary); border-color: var(--primary); color: #fff; }
.sim-idx { font-size: 11px; color: var(--text3); white-space: nowrap; }

/* 第二行：条件条 */
.sim-toolbar { display: flex; align-items: center; gap: 18px; padding: 7px 14px; border-bottom: 1px solid var(--border2); flex-wrap: wrap; }
.sim-toolbar-group { display: flex; align-items: center; gap: 8px; }
.sim-tb-label { font-size: 11px; color: var(--text3); }
.sim-w-row { display: flex; align-items: center; gap: 5px; }
.sim-w-row label { font-size: 11px; color: var(--text2); }
.sim-w-row input[type=range] { -webkit-appearance: none; appearance: none; width: 90px; height: 3px; border-radius: 3px; background: var(--border); cursor: pointer; }
.sim-w-row input[type=range]::-webkit-slider-thumb { -webkit-appearance: none; width: 11px; height: 11px; border-radius: 50%; background: var(--primary); border: 2px solid #fff; box-shadow: 0 0 0 1px rgba(77,107,254,.35); }
.sim-w-val { font-size: 10.5px; color: var(--text3); font-variant-numeric: tabular-nums; width: 30px; }
.sim-reset { border: none; background: none; font-size: 10.5px; color: var(--primary); cursor: pointer; padding: 0; }
.sim-industry-select { height: 28px; padding: 0 8px; border: 1px solid var(--border); border-radius: 7px; font-size: 12px; color: var(--text2); background: #fff; max-width: 220px; }
.sim-sort-chip { padding: 4px 10px; border: 1px solid var(--border); background: #fff; border-radius: 999px; font-size: 11.5px; color: var(--text2); cursor: pointer; transition: all .12s; }
.sim-sort-chip.on { background: var(--primary-light); border-color: var(--primary); color: var(--primary); }
.sim-sort-arrow { font-style: normal; margin-left: 2px; }

/* 主体两栏 */
.sim-body { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(0, 1fr) 380px; gap: 12px; padding: 12px 14px; }
.sim-right { min-height: 0; overflow-y: auto; display: flex; flex-direction: column; gap: 8px; }
.sim-panel { background: var(--card); border: 1px solid var(--border); border-radius: 11px; padding: 10px 12px; box-shadow: var(--shadow); }
.sim-panel h4 { margin: 0 0 10px; font-size: 12.5px; font-weight: 650; color: var(--text2); }

.sim-mid { min-height: 0; display: flex; flex-direction: column; background: var(--card); border: 1px solid var(--border); border-radius: 11px; box-shadow: var(--shadow); overflow: hidden; }
.sim-mid-hd { display: flex; align-items: baseline; justify-content: space-between; padding: 10px 13px; border-bottom: 1px solid var(--border2); }
.sim-mid-title { font-size: 13.5px; font-weight: 650; }
.sim-mid-count { font-size: 11.5px; color: var(--text3); }
.sim-state { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; padding: 30px; font-size: 12.5px; color: var(--text3); text-align: center; line-height: 1.7; }
.sim-state.err { color: var(--danger); }
.sim-state b { color: var(--text2); font-size: 13.5px; }
.sim-spin { width: 20px; height: 20px; border-radius: 50%; border: 2px solid var(--border); border-top-color: var(--primary); animation: spin .9s linear infinite; }
@keyframes spin { to { transform: rotate(360deg) } }

.sim-list { flex: 1; overflow-y: auto; padding-bottom: 10px; }
.sim-list-head, .sim-row { display: grid; grid-template-columns: 34px minmax(0, 1.6fr) 68px 82px 72px 56px minmax(0, 1.2fr); gap: 8px; align-items: center; padding: 0 14px; }
.sim-list-head { position: sticky; top: 0; background: var(--bg-secondary); padding: 8px 14px; font-size: 11px; color: var(--text3); z-index: 2; }
.sim-list-head .sortable { cursor: pointer; user-select: none; }
.sim-list-head .sortable:hover { color: var(--primary); }
.sim-row { width: 100%; height: 48px; border: none; background: none; border-bottom: 1px solid var(--border2); cursor: pointer; text-align: left; font-size: 12.5px; color: var(--text2); }
.sim-row:hover { background: var(--bg-secondary); }
.sim-row.active { background: var(--primary-lighter); }
.c-rank { color: var(--text3); font-size: 11px; font-variant-numeric: tabular-nums; }
.c-name { display: flex; align-items: baseline; gap: 6px; min-width: 0; }
.c-name b { font-weight: 600; color: var(--text); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.c-name em { font-style: normal; font-size: 10.5px; color: var(--text3); font-variant-numeric: tabular-nums; }
.c-score { display: flex; justify-content: flex-start; }
.score-ring { width: 32px; height: 32px; border-radius: 50%; display: grid; place-items: center; font-size: 10.5px; font-weight: 700; color: #fff; font-variant-numeric: tabular-nums; }
.lab { font-style: normal; padding: 2px 8px; border-radius: 5px; background: var(--bg-tertiary); color: var(--text3); font-size: 10.5px; white-space: nowrap; }
.c-chg { font-weight: 600; font-variant-numeric: tabular-nums; text-align: right; }
.c-chg.up { color: var(--rise); } .c-chg.dn { color: var(--fall); }
.c-vol { font-variant-numeric: tabular-nums; text-align: right; }
.c-ind { color: var(--text3); font-size: 11px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.sim-cmp-hd { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }
.chip { padding: 2px 9px; border-radius: 999px; font-size: 12px; font-weight: 600; }
.chip-a { background: rgba(77,107,254,.12); color: #3450d6; }
.chip-b { background: rgba(245,158,11,.14); color: #b45309; }
.vs { font-size: 10.5px; color: var(--text3); }
.sim-cmp-score { margin-left: auto; font-weight: 700; color: var(--primary); }
.sim-legend { display: flex; gap: 12px; font-size: 11px; color: var(--text2); margin-bottom: 4px; }
.sim-legend span { display: inline-flex; align-items: center; gap: 5px; }
.ln { width: 14px; height: 3px; border-radius: 2px; display: inline-block; }
.ln-a { background: #4d6bfe; } .ln-b { background: #f59e0b; }
.sim-chart { width: 100%; height: 140px; display: block; cursor: crosshair; }
.grid { stroke: var(--border2); stroke-width: 1; }
.axis { font-size: 9.5px; fill: #94a3b8; }
.line { fill: none; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.line.a { stroke: #4d6bfe; } .line.b { stroke: #f59e0b; }
.hover-line { stroke: #cbd5e1; stroke-width: 1; stroke-dasharray: 3 3; }
.dot.a { fill: #4d6bfe; } .dot.b { fill: #f59e0b; }

.dim-row { display: grid; grid-template-columns: 58px 1fr 26px; align-items: center; gap: 8px; margin-bottom: 4px; }
.dim-name { font-size: 11px; color: var(--text3); }
.dim-bar { height: 6px; border-radius: 3px; background: var(--bg-tertiary); overflow: hidden; }
.dim-bar i { display: block; height: 100%; border-radius: 3px; background: linear-gradient(90deg, #b6c4ff, #6d8cff); transition: width .35s; }
.dim-bar i.good { background: linear-gradient(90deg, #86efac, #16a34a); }
.dim-val { text-align: right; font-size: 11px; color: var(--text2); font-variant-numeric: tabular-nums; }
.sim-table-scroll { max-height: 240px; overflow-y: auto; }
.sim-table { width: 100%; border-collapse: collapse; font-size: 11.5px; table-layout: fixed; }
.sim-table th, .sim-table td { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sim-table th { text-align: left; font-weight: 600; color: var(--text3); padding: 0 0 5px; border-bottom: 1px solid var(--border2); position: sticky; top: 0; background: var(--card); }
.sim-table td { padding: 4px 0; border-bottom: 1px solid var(--border2); color: var(--text2); font-variant-numeric: tabular-nums; }
.sim-table tr:last-child td { border-bottom: none; }
.sim-table td:first-child { color: var(--text3); width: 84px; }
.sim-table td.hl { font-weight: 600; color: var(--text); }
.sim-group { display: flex; align-items: baseline; gap: 8px; font-size: 12px; color: var(--text3); }
.sg-v { font-size: 15px; font-variant-numeric: tabular-nums; }
.sg-v.up { color: var(--rise); } .sg-v.dn { color: var(--fall); }
.sg-d { margin-left: auto; }

.probe-cur { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--text2); margin-bottom: 10px; }
.probe-date { margin-left: auto; font-size: 11px; color: var(--text3); }
.probe-table { border: 1px solid var(--border2); border-radius: 8px; overflow: hidden; margin-bottom: 8px; }
.probe-row { display: grid; grid-template-columns: 1fr 1fr 1fr 1fr; padding: 7px 10px; font-size: 12px; border-bottom: 1px solid var(--border2); font-variant-numeric: tabular-nums; }
.probe-row:last-child { border-bottom: none; }
.probe-head { background: var(--bg-secondary); font-weight: 600; color: var(--text3); font-size: 11px; }
.probe-row .up { color: var(--rise); } .probe-row .dn { color: var(--fall); }
.probe-note { font-size: 11px; color: var(--text3); line-height: 1.6; }

/* T322：相似股右键菜单 */
.sim-ctx { position: fixed; z-index: 3000; min-width: 160px; background: #fff; border: 1px solid #e8edf5;
  border-radius: 10px; box-shadow: 0 8px 28px rgba(30,41,59,.16); padding: 5px; }
.sim-ctx-item { display: flex; align-items: center; gap: 8px; padding: 7px 10px; font-size: 12.5px;
  color: #334155; border-radius: 6px; cursor: pointer; white-space: nowrap; }
.sim-ctx-item:hover { background: #f1f5fb; color: var(--primary); }
.sim-ctx-item i { width: 14px; font-size: 12px; color: #94a3b8; }
.sim-ctx-item:hover i { color: var(--primary); }
.sim-ctx-div { height: 1px; background: #f1f5f9; margin: 4px 6px; }


/* T322：相似股右键菜单 */
.sim-ctx { position: fixed; z-index: 3000; min-width: 160px; background: #fff; border: 1px solid #e8edf5;
  border-radius: 10px; box-shadow: 0 8px 28px rgba(30,41,59,.16); padding: 5px; }
.sim-ctx-item { display: flex; align-items: center; gap: 8px; padding: 7px 10px; font-size: 12.5px;
  color: #334155; border-radius: 6px; cursor: pointer; white-space: nowrap; }
.sim-ctx-item:hover { background: #f1f5fb; color: var(--primary); }
.sim-ctx-item i { width: 14px; font-size: 12px; color: #94a3b8; }
.sim-ctx-item:hover i { color: var(--primary); }
.sim-ctx-div { height: 1px; background: #f1f5f9; margin: 4px 6px; }

</style>

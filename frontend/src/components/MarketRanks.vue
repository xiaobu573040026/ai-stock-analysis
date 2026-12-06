<template>
  <div class="mr-wrap">
    <!-- Tab 条（M77：M73 改单行横向滚动后，375 宽 8 个 tab 仅 3 个可见、其余滚出视口且**零暗示**
         → 外层 .mr-tabs-wrap 托两枚渐隐遮罩 .mr-fade-l/.mr-fade-r，仅当对应方向还有未显示内容时出现） -->
    <div class="mr-tabs-wrap" :class="{ 'fade-l': fadeL, 'fade-r': fadeR }">
      <div class="mr-tabs" ref="tabsEl" @scroll="onTabsScroll">
        <button v-for="t in tabDefs" :key="t.id" class="mr-tab" :class="{ on: tab === t.id }" @click="switchTab(t.id)">
          <i :class="t.icon"></i> {{ t.label }} <span class="mr-tab-count">{{ countOf(t) }}</span>
        </button>
      </div>
      <span class="mr-fade mr-fade-l" aria-hidden="true"></span>
      <span class="mr-fade mr-fade-r" aria-hidden="true"></span>
    </div>
    <!-- 当前榜表格（表头 sticky，垂直滚动） -->
    <div class="mr-table">
      <div class="mr-tbody">
        <!-- M70：表头原为 .mr-tbody 的**兄弟**、被 .mr-table(overflow:hidden) 裁掉（实测 375 溢出 406px：
             「振幅/成交额/量(股)」等列名不可见，而 .mr-tbody 可横向滚动 ⇒ 表头与数据列错位）。
             移入 .mr-tbody 内 + position:sticky ⇒ 表头与行共用同一横向滚动容器，滚动同步、列名对齐。 -->
        <div class="mr-th">
          <span class="c-code">代码</span><span class="c-name">名称</span><span class="c-price">现价</span><span class="c-pct">涨跌幅</span>
          <span class="c-extra">{{ curCol.label }}</span><span class="c-amount">成交额</span><span class="c-amp">振幅</span><span class="c-vol">量(股)</span>
        </div>
        <!-- M80：触屏可达性 —— 桌面右键是唯一入口，触屏无右键（且实测长按不触发 contextmenu）⇒
             行尾补一个常显的「更多操作」按钮 `.mr-more`（复用同一 ctxMenu），并给行加触摸长按接线 -->
        <div class="mr-tr" v-for="(s, i) in curList" :key="s.code"
          :class="{ selected: selectedCode === s.code }"
          @click="selectRow(s)"
          @contextmenu.prevent="showCtx($event, s)" @pointerdown.right="showCtx($event, s)"
          @touchstart.passive="onRowTouchStart($event, s)"
          @touchmove.passive="onRowTouchMove"
          @touchend="onRowTouchEnd"
          @touchcancel="onRowTouchEnd">
          <span class="c-code">{{ shortCode(s.code) }}</span>
          <span class="c-name">{{ s.name }}</span>
          <span class="c-price">{{ fmtPrice(s.price) }}</span>
          <span class="c-pct" :class="s.pct >= 0 ? 'up' : 'dn'">{{ fmtPct(s.pct) }}</span>
          <span class="c-extra" :class="extraClass(s, i)">{{ extraText(s) }}</span>
          <span class="c-amount">{{ fmtAmount(s.amount) }}</span>
          <span class="c-amp">{{ s.amp != null ? s.amp.toFixed(2) + '%' : '--' }}</span>
          <span class="c-vol">{{ fmtVol(s.vol) }}</span>
          <button class="mr-more" type="button" aria-label="更多操作" title="更多操作"
                  @click.stop="showCtxFromEl($event, s)"><i class="fas fa-ellipsis-h"></i></button>
        </div>
        <div class="mr-empty" v-if="!curList.length">暂无数据</div>
      </div>
    </div>

    <!-- 右键上下文菜单：K线图表 / AI 分析 / 添加自选 -->
    <div v-if="ctxMenu.show" class="mr-ctx" :style="{ left: ctxMenu.x + 'px', top: ctxMenu.y + 'px' }">
      <div class="mr-ctx-item" @click="copyCode(ctxMenu.value.stock?.code)"><i class="fas fa-layer-group"></i> 复制代码</div>
      <div class="mr-ctx-item" @click="ctxKline"><i class="fas fa-chart-line"></i> K线图表</div>
      <div class="mr-ctx-item" @click="ctxSimilar"><i class="fas fa-search"></i> 找同类股</div>
        <div class="mr-ctx-item" @click="ctxEvolve"><i class="fas fa-dna"></i> 策略进化</div>
        <div class="mr-ctx-item" @click="ctxProbe"><i class="fas fa-clock-rotate-left"></i> 历史回测</div>
      <div class="mr-ctx-item" @click="ctxAnalysis"><i class="fas fa-robot"></i> AI 分析</div>
      <div class="mr-ctx-item" @click="ctxAddFav"><i class="fas fa-star"></i> 添加自选</div>
    </div>

    <!-- 轻量 Toast -->
    <transition name="toast-fade">
      <div v-if="toast.show" class="mr-toast" :class="toast.type">{{ toast.msg }}</div>
    </transition>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, nextTick, watch } from 'vue'
import api from '../api'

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
// T174：本地 fmtPrice（本地 toLocaleString 分叉）+ fmtPct 收敛到 utils/format 单一真相源
import { fmtVol, fmtPct, fmtQuotePrice as fmtPrice } from '../utils/format'
// M68：把 api() 失败对象渲成带行动指引的文案（4xx 改输入 / 5xx 可重试）
import { apiErrHint } from '../utils/errmsg'
// M85 审查轮：长按后「吞合成 click」改用全局共享的**布尔标记**（单一来源，与 utils/ctxTouch.js 同源）。
//   原为本地时间窗（`suppressClickUntil` 从长按触发点起算 600ms）⇒ 按住 >1.1s 时失效
//   （实测 1600ms → 误选行）；共享标记与按住时长无关。
import { armCtxClickSuppress, consumeCtxClickSuppress } from '../utils/ctxTouch'
import { fitMenuSoon } from '../utils/ctxAnchor'

const props = defineProps({
  movers: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['jump', 'select', 'analysis', 'similar', 'probe', 'evolve'])
const jump = code => emit('jump', code)
const select = s => emit('select', s)

// ── Tab 定义（配置驱动，新增榜只需加一行） ──
const tabDefs = [
  { id: 'gainers',  label: '涨幅榜',  icon: 'fas fa-arrow-up',   list: () => props.movers.gainers || [],          col: { label: '涨跌额', get: s => s.change }, cls: s => s.change >= 0 ? 'up' : 'dn' },
  { id: 'losers',   label: '跌幅榜',  icon: 'fas fa-arrow-down', list: () => props.movers.losers || [],           col: { label: '涨跌额', get: s => s.change }, cls: s => s.change >= 0 ? 'up' : 'dn' },
  { id: 'amount',   label: '成交额榜', icon: 'fas fa-coins',    list: () => props.movers.amount_top || [],       col: { label: '量(股)', get: s => s.vol }, cls: () => '' },
  { id: 'vol',      label: '量比榜',  icon: 'fas fa-fire',      list: () => props.movers.vol_top || [],          col: { label: '量(股)', get: s => s.vol }, cls: () => '' },
  { id: 'amp',      label: '振幅榜',  icon: 'fas fa-wave-square', list: () => props.movers.amp_stocks || [],      col: { label: '振幅', get: s => s.amp }, cls: () => '' },
  { id: 'limitup',  label: '涨停股',  icon: 'fas fa-bolt',      list: () => props.movers.limit_up_stocks || [],  col: { label: '涨停', get: () => '涨停' }, cls: () => 'up' },
  { id: 'strong',   label: '强势股',  icon: 'fas fa-rocket',    list: () => props.movers.strong_stocks || [],    col: { label: '涨跌幅', get: s => s.pct }, cls: s => 'up' },
  { id: 'weak',     label: '弱势股',  icon: 'fas fa-shield-alt', list: () => props.movers.weak_stocks || [],     col: { label: '涨跌幅', get: s => s.pct }, cls: s => 'dn' },
]
// DM-101：裸读 localStorage 未保护——隐私模式/存储损坏抛 SecurityError 会崩整页
let _initTab = 'gainers'
try { _initTab = localStorage.getItem('mkt_rank_tab') || 'gainers' } catch (e) {}
const tab = ref(_initTab)
if (!tabDefs.some(t => t.id === tab.value)) tab.value = 'gainers'
function switchTab(id) {
  tab.value = id
  try { localStorage.setItem('mkt_rank_tab', id) } catch (e) {}
  hideCtx()
  nextTick(updateTabsFade)   // M77：激活态字重变化会微调 tab 宽度 ⇒ 重算遮罩
}
const curTab = computed(() => tabDefs.find(t => t.id === tab.value) || tabDefs[0])
const curList = computed(() => curTab.value.list() || [])
const curCol = computed(() => curTab.value.col)
const countOf = t => {
  const l = t.list() || []
  return l.length ? l.length : ''
}

// ── M77：Tab 条横向滚动暗示（两端渐隐遮罩）──────────────────────
// M73 把 .mr-tabs 由 flex-wrap 改为 nowrap+overflow-x:auto 后，窄列（375 宽）下 8 个 tab 只有 3 个
// 可见、其余滚出视口且**零暗示**（用户根本不知道右边还有 5 个榜单）。此处在滚动容器外挂两枚渐隐
// 遮罩，仅当对应方向还有未显示内容时显示（滚到端点即隐去、回到端点即恢复）；纯展示层，
// pointer-events:none 不拦点击、不改变任何既有交互。
const tabsEl = ref(null)
const fadeL = ref(false)
const fadeR = ref(false)
function updateTabsFade() {
  const el = tabsEl.value
  if (!el) { fadeL.value = false; fadeR.value = false; return }
  const max = el.scrollWidth - el.clientWidth
  fadeL.value = el.scrollLeft > 1
  fadeR.value = max > 1 && el.scrollLeft < max - 1
}
function onTabsScroll() { updateTabsFade() }
let tabsRO = null

function extraText(s) {
  const g = curTab.value.col.get(s)
  if (g === '涨停') return '涨停'
  if (g === undefined || g === null || isNaN(g)) return '--'
  if (curTab.value.id === 'amp') return g.toFixed(2) + '%'
  if (curTab.value.id === 'amount' || curTab.value.id === 'vol') return fmtVol(g)
  return (g >= 0 ? '+' : '') + Number(g).toFixed(2)
}
function extraClass(s, i) {
  const c = curTab.value.cls ? curTab.value.cls(s) : ''
  return c || (s.pct >= 0 ? 'up' : 'dn')
}
// T174：fmtPrice → SSOT `fmtQuotePrice`；fmtPct → SSOT（判据收紧为 Number.isFinite）。原两处本地实现已删。
// T158：收敛到 utils/format.js 单一真相源（原本地 fmtVol 万档 0 位、且与自选/详情不一致）
function fmtAmount(a) { return (!a || a <= 0) ? '--' : fmtVol(a) }
function shortCode(c) { return (c || '').replace(/^(sh|sz|bj)/, '') }

// ── 选中联动（单击选中 → 右侧深度分析面板） ──
const selectedCode = ref(null)
function selectRow(s) {
  // M80：长按弹出 ctxMenu 后，浏览器会补发一个合成 click —— 不应同时触发「选中」。
  // M85 审查轮：改判共享布尔标记（与按住时长无关；原时间窗在按住 >1.1s 时失效致误选）。
  if (consumeCtxClickSuppress()) return
  selectedCode.value = s.code
  select(s)
}

// ── 右键上下文菜单 ──
const ctxMenu = ref({ show: false, x: 0, y: 0, stock: null })
// M80：把定位逻辑抽成 openCtxAt，供「右键」「行尾按钮」「触屏长按」三入口共用
function openCtxAt(x, y, s) {
  const MENU_W = 150, MENU_H = 76
  const pad = 6
  if (x + MENU_W > window.innerWidth - pad) x = window.innerWidth - MENU_W - pad
  if (y + MENU_H > window.innerHeight - pad) y = window.innerHeight - MENU_H - pad
  ctxMenu.value = { show: true, x: Math.max(pad, x), y: Math.max(pad, y), stock: s }
  fitMenuSoon(() => document.querySelector('.mr-ctx'))
}
function showCtx(e, s) { openCtxAt(e.clientX, e.clientY, s) }   // 右键（桌面主路径）
// M80：行尾「更多操作」按钮 —— 菜单贴按钮下缘左对齐（触屏/鼠标皆可点）
function showCtxFromEl(e, s) {
  const r = e.currentTarget.getBoundingClientRect()
  openCtxAt(r.left, r.bottom + 4, s)
}
function hideCtx() { ctxMenu.value.show = false }

// ── M80：触屏长按（≥500ms）→ 打开同一 ctxMenu ────────────────────
// 实测（tools/research/m80_ctx_touch_probe.cjs · coarse 指针 + CDP 触摸模拟）：
//   `input.dispatchTouchEvent` 长按 750ms 时 `contextmenu` 触发数 = 0、`.mr-ctx` 不出现
//   ⇒ 触屏**不能指望**浏览器把长按翻成 contextmenu（iOS Safari 更是从不触发），必须自实现。
const LP_MS = 500, LP_MOVE_TOL = 10
let lpTimer = null, lpStart = null, lpStock = null, lpFired = false
function onRowTouchStart(e, s) {
  if (e.target && e.target.closest && e.target.closest('.mr-more')) return   // 按钮自身走 @click.stop
  if (!e.touches || e.touches.length !== 1) return
  const t = e.touches[0]
  lpStart = { x: t.clientX, y: t.clientY }
  lpStock = s
  lpFired = false
  clearTimeout(lpTimer)
  lpTimer = setTimeout(() => {
    lpFired = true
    armCtxClickSuppress()   // M85：武装共享「吞下一次 click」布尔标记（不触发 selectRow；与按住时长无关）
    openCtxAt(lpStart.x, lpStart.y, lpStock)
  }, LP_MS)
}
function onRowTouchMove(e) {
  if (!lpStart || !e.touches || !e.touches.length) return
  const t = e.touches[0]
  if (Math.abs(t.clientX - lpStart.x) > LP_MOVE_TOL || Math.abs(t.clientY - lpStart.y) > LP_MOVE_TOL) {
    clearTimeout(lpTimer); lpTimer = null   // 滑动 = 不是长按（避免横向滚动误弹菜单）
  }
}
function onRowTouchEnd() { clearTimeout(lpTimer); lpTimer = null }
function ctxEvolve() {
  const s = ctxMenu.value.stock
  hideCtx()
  if (s && s.code) emit('evolve', s.code)
}
function ctxSimilar() {
function ctxProbe() {
  const s = ctxMenu.value.stock
  hideCtx()
  if (s && s.code) emit('probe', s.code)
}
  const s = ctxMenu.value.stock
  hideCtx()
  if (s && s.code) emit('similar', s.code)
}
function ctxKline() {
  const s = ctxMenu.value.stock
  hideCtx()
  if (s) jump(s.code)
}
function ctxAnalysis() {
  const s = ctxMenu.value.stock
  hideCtx()
  if (s) emit('analysis', s.code, s.name)
}
let favPending = false
async function ctxAddFav() {
  const s = ctxMenu.value.stock
  hideCtx()
  if (!s || favPending) return
  favPending = true
  try {
    const d = await api('/api/favorites/add', {
      method: 'POST',
      body: JSON.stringify({ code: s.code, name: s.name, remark: '来自榜单' }),
    })
    if (d.status === 409) showToast('该股票已在自选中', 'warn')
    else if (d.error) showToast('添加失败：' + apiErrHint(d, '未知错误'), 'err')
    else showToast('已加入自选 ✓', 'ok')
  } catch (e) {
    showToast('添加失败，请重试', 'err')
  }
  setTimeout(() => { favPending = false }, 1000)
}

// ── 轻量 Toast ──
const toast = ref({ show: false, msg: '', type: 'ok' })
let toastTimer = null
function showToast(msg, type = 'ok') {
  toast.value = { show: true, msg, type }
  if (toastTimer) clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { toast.value.show = false }, 2200)
}

// 点外部关闭菜单 + Esc 关闭
function onDocClick(e) {
  if (ctxMenu.value.show && !e.target.closest('.mr-ctx') && !e.target.closest('.mr-tr')) hideCtx()
}
function onDocCtxMenu() { ctxMenu.value.show = false }   // 捕获阶段：任何右键先关闭本菜单，元素 handler 再打开新菜单（防双菜单叠放）
function onKeydown(e) { if (e.key === 'Escape') hideCtx() }
onMounted(() => {
  document.addEventListener('click', onDocClick); document.addEventListener('contextmenu', onDocCtxMenu, true); document.addEventListener('keydown', onKeydown)
  // M77：滚动暗示初始化 + 跟随窗口/容器宽度变化（ResizeObserver 覆盖容器尺寸，watch 覆盖 tab 计数宽度变化）
  nextTick(updateTabsFade)
  window.addEventListener('resize', updateTabsFade)
  if (typeof ResizeObserver !== 'undefined' && tabsEl.value) { tabsRO = new ResizeObserver(updateTabsFade); tabsRO.observe(tabsEl.value) }
})
onUnmounted(() => {
  document.removeEventListener('click', onDocClick); document.removeEventListener('contextmenu', onDocCtxMenu, true); document.removeEventListener('keydown', onKeydown)
  window.removeEventListener('resize', updateTabsFade)
  if (tabsRO) { tabsRO.disconnect(); tabsRO = null }
  if (toastTimer) clearTimeout(toastTimer)
  clearTimeout(lpTimer)   // M80：清长按计时器
})
// M77：movers 整体替换（数据加载）会改变 tab 计数宽度 ⇒ 重算遮罩
watch(() => props.movers, () => nextTick(updateTabsFade))
</script>

<style scoped>
.mr-wrap { display: flex; flex-direction: column; gap: 8px; height: 100%; min-height: 0; position: relative; }
/* M73：窄屏纵向裁剪——8 个 tab 在窄列下 `flex-wrap:wrap` 竖排成 549px 高（实测），
   把 .mkt-rank-col(overflow:hidden) 撑爆、底部 tab 与整个榜单表格被裁且不可达。
   改为**单行横向滚动**：容器 nowrap+overflow-x:auto，tab 不收缩、文字不换行（可逆）。 */
/* M77：滚动容器外包一层 .mr-tabs-wrap（承载两端渐隐遮罩），滚动/裁剪仍在内层 .mr-tabs */
.mr-tabs-wrap { position: relative; flex-shrink: 0; }
.mr-tabs { display: flex; gap: 4px; flex-wrap: nowrap; overflow-x: auto; overflow-y: hidden; }
/* M77：横向滚动暗示——两端渐隐（仅对应方向还有未显示内容时出现；到端点自动隐去，见 .fade-l/.fade-r）。
   纯展示层：pointer-events:none 不拦截 tab 点击。白色贴合面板底色（--glass-bg≈白） */
.mr-fade { position: absolute; top: 0; bottom: 0; width: 26px; pointer-events: none; opacity: 0; transition: opacity .18s; z-index: 2; }
.mr-fade-l { left: 0; background: linear-gradient(to right, #fff, rgba(255,255,255,0)); }
.mr-fade-r { right: 0; background: linear-gradient(to left, #fff, rgba(255,255,255,0)); }
.mr-tabs-wrap.fade-l .mr-fade-l { opacity: 1; }
.mr-tabs-wrap.fade-r .mr-fade-r { opacity: 1; }
.mr-tab { flex: 0 0 auto; white-space: nowrap; padding: 5px 10px; border: 1px solid rgba(255,255,255,.65); border-radius: 8px; background: rgba(255,255,255,.45); color: #5a5a6e; font-size: 12px; cursor: pointer; display: flex; align-items: center; gap: 4px; transition: all .15s; }
.mr-tab i { font-size: 10px; }
.mr-tab:hover { border-color: #4f6ef7; color: #4f6ef7; }
.mr-tab.on { background: linear-gradient(135deg, #4d6bfe, #7d9bff); border-color: transparent; color: #fff; font-weight: 600; }
.mr-tab-count { font-size: 10px; opacity: .85; }

/* 表格：表头 sticky + 垂直滚动 */
.mr-table { flex: 1; min-height: 0; display: flex; flex-direction: column; overflow: hidden; }
.mr-th { display: flex; align-items: center; padding: 8px 14px; font-size: 11px; color: #8c8c9a; font-weight: 600; border-bottom: 1px solid rgba(255,255,255,.7); background: rgba(248,249,252,.92); position: sticky; top: 0; z-index: 2; }
.mr-tbody { flex: 1; min-height: 0; overflow-y: auto; overflow-x: auto; display: block; scrollbar-width: thin; scrollbar-color: rgba(79,110,247,.35) transparent; }
.mr-tbody::-webkit-scrollbar { width: 6px; }
.mr-tbody::-webkit-scrollbar-thumb { background: rgba(79,110,247,.35); border-radius: 3px; }
.mr-tbody::-webkit-scrollbar-thumb:hover { background: rgba(79,110,247,.6); }
.mr-tbody::-webkit-scrollbar-track { background: transparent; }
.mr-tr { display: flex; align-items: center; padding: 9px 14px; font-size: 12.5px; border-bottom: 1px solid rgba(244,246,250,.9); cursor: pointer; transition: background .1s; position: relative; }
.mr-tr:hover { background: rgba(240,244,255,.85); }
.mr-tr.selected { background: rgba(79,110,247,.10); box-shadow: inset 3px 0 0 #4f6ef7; }
.c-code { width: 55px; font-family: monospace; color: #5a5a6e; flex-shrink: 0; }
.c-name { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 600; color: #2a2a3e; }
.c-price { width: 66px; text-align: right; color: #1a1a2e; font-variant-numeric: tabular-nums; flex-shrink: 0; }
.c-pct { width: 70px; text-align: right; font-weight: 700; flex-shrink: 0; }
.c-extra { width: 70px; text-align: right; font-weight: 600; flex-shrink: 0; }
.c-amount { width: 70px; text-align: right; color: #8c8c9a; flex-shrink: 0; }
.c-amp { width: 64px; text-align: right; color: #f59e0b; font-weight: 600; flex-shrink: 0; }
.c-vol { width: 62px; text-align: right; color: #8c8c9a; flex-shrink: 0; }
/* M80：行尾「更多操作」入口（触屏可达）—— 表格横向滚动时用 sticky 钉在可见右缘
   （实测三态 scrollLeft 下 rect 恒为可见行盒右缘 [333,357]，任意滚动位置都在视口内）；
   fine 指针默认隐藏、行 hover 才显（桌面零视觉变化，右键仍是主路径）；coarse 指针恒显。
   命中区 32×32（用 ::before 外扩；按钮内侧缩 5px，避免 ::before 右扩被 .mr-tbody 的
   overflow-x 裁掉导致有效命中区 <32，过 M8 触屏命中护栏）。 */
.mr-more { position: sticky; right: 5px; flex: 0 0 auto; width: 22px; height: 22px; display: flex; align-items: center; justify-content: center; border: none; border-radius: 6px; background: transparent; color: #9aa0b4; font-size: 11px; cursor: pointer; opacity: 0; pointer-events: none; transition: opacity .12s, background .12s, color .12s; }
.mr-more::before { content: ''; position: absolute; inset: -5px; }
.mr-tr:hover .mr-more { opacity: 1; pointer-events: auto; }
.mr-more:hover { background: rgba(79,110,247,.14); color: #4f6ef7; }
.mr-more:active { background: rgba(79,110,247,.22); }
@media (pointer: coarse) { .mr-more { opacity: 1; pointer-events: auto; } }
.up { color: var(--rise); }
.dn { color: var(--fall); }
.mr-empty { text-align: center; padding: 30px; color: #bfbfc7; font-size: 12px; }

/* 右键菜单 */
.mr-ctx { position: fixed; z-index: 9999; min-width: 148px; background: rgba(255,255,255,.92); backdrop-filter: blur(14px) saturate(160%); border: 1px solid rgba(255,255,255,.8); border-radius: 10px; box-shadow: 0 8px 32px rgba(31,38,135,.14); padding: 4px; animation: ctxIn .12s ease; }
@keyframes ctxIn { from { opacity: 0; transform: scale(.96) } to { opacity: 1; transform: scale(1) } }
.mr-ctx-item { display: flex; align-items: center; gap: 8px; padding: 8px 12px; font-size: 12.5px; color: #3a3a4e; border-radius: 7px; cursor: pointer; transition: all .12s; }
.mr-ctx-item i { width: 14px; text-align: center; color: #4f6ef7; font-size: 11px; }
.mr-ctx-item:hover { background: rgba(79,110,247,.12); color: #4f6ef7; }
.mr-ctx-item:active { background: rgba(79,110,247,.2); }

/* M85 附带修复②「toast 卡体抢触点」的家族面（T199）：M85 只修了**全局** `Toast.vue` 的
   `.toast-card`（auto → none）；**页面本地** `.mr-toast`（`position: fixed; z-index: 10000`）未盘点
   ⇒ 存续期（2200ms）内覆盖区内的顶栏控件点不动（实测 coarse 390 + CDP 触摸）：`.mr-toast` 矩形
   [239,18]-[372,56] 压住顶栏「大盘信息 / 老年模式」，被遮落点摸 → 0 次；就地置 none → 2 次
   （其余本地浮层早已 none，唯 `.mr-toast` 缺失）。[T199 复核者重建注释 · 语义与在途一致] */
/* T213：T199 只治了「摸不摸得到」（触点），**视觉遮挡仍在** —— `.app-header` 的
   `.header-right{margin-left:auto}` 把顶栏右侧控件（老年模式 / 路由 tab）钉在**任何宽度**的右沿，
   而 toast 也钉右上角 ⇒ 存续期（2200ms）内看着盖住按钮（用户点的是「看不见的按钮」）。
   真链路实测（headless Edge + CDP，`tools/research/t213_toast_occlusion_probe.cjs`）：
   375 重叠 1882px² / 320 重叠 1882px² / 1440 重叠 2944px² / 375+老年模式 1534px²
   —— **证伪「只有窄屏才遮」**：`.header-right{margin-left:auto}` ⇒ 宽屏同样相交。
   收口：下移到顶栏下沿**之下**。64px = 顶栏最高 min-height 52px（`style.css`；窄屏另设 46px）+ 12 余量。 */
.mr-toast { position: fixed; top: 64px; right: 18px; z-index: 10000; pointer-events: none; padding: 9px 16px; border-radius: 8px; color: #fff; font-size: 12.5px; font-weight: 600; box-shadow: 0 8px 24px rgba(0,0,0,.16); }
.mr-toast.ok { background: #16a34a; }
.mr-toast.warn { background: #d97706; }
.mr-toast.err { background: #dc2626; }
.toast-fade-enter-active, .toast-fade-leave-active { transition: all .25s; }
.toast-fade-enter-from, .toast-fade-leave-to { opacity: 0; transform: translateY(-8px); }
</style>

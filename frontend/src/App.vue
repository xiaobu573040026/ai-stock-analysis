<template>
  <div class="app-container">
    <!-- 路由切换加载条（DM-078：懒加载大 chunk 如 AI分析 1.1MB 时给用户即时反馈，防"点了没反应"） -->
    <div v-show="routeLoading" class="route-loading-bar"></div>
    <header class="app-header">
      <div class="header-left">
        <!-- 品牌 Logo：深蓝紫渐变圆角底 + K线蜡烛 + 金色上升趋势线 -->
        <svg class="logo-mark" viewBox="0 0 48 48" width="34" height="34" aria-hidden="true">
          <defs>
            <linearGradient id="lgMark" x1="0" y1="0" x2="1" y2="1">
              <stop offset="0" stop-color="#4f6ef7" />
              <stop offset="1" stop-color="#7c3aed" />
            </linearGradient>
          </defs>
          <rect x="1.5" y="1.5" width="45" height="45" rx="12" fill="url(#lgMark)" />
          <rect x="1.5" y="1.5" width="45" height="45" rx="12" fill="none" stroke="rgba(255,255,255,.25)" stroke-width="1" />
          <!-- 三根 K 线蜡烛（A股：右侧红涨） -->
          <rect x="9.5" y="26" width="5.5" height="9" rx="1.2" fill="#fff" opacity=".95" />
          <path d="M12.2 23.5v2.5M12.2 35v2.5" stroke="#fff" stroke-width="1.6" />
          <rect x="19" y="19.5" width="5.5" height="12.5" rx="1.2" fill="#fca5a5" />
          <path d="M21.7 17v2.5M21.7 32v2.5" stroke="#fca5a5" stroke-width="1.6" />
          <rect x="28.5" y="13" width="5.5" height="16.5" rx="1.2" fill="#fff" opacity=".95" />
          <path d="M31.2 10.5v2.5M31.2 29.5v2.5" stroke="#fff" stroke-width="1.6" />
          <!-- 金色上升趋势线 + 箭头 -->
          <path d="M8 35 L17.5 29.5 L27.5 24 L40 16" stroke="#fbbf24" stroke-width="2.4" stroke-linecap="round" fill="none" />
          <path d="M36 14.5 l4 -1.6 -1.2 4" stroke="#fbbf24" stroke-width="2.4" fill="none" stroke-linecap="round" stroke-linejoin="round" />
        </svg>
        <span class="app-title">智能交易分析系统</span>
      </div>
      <!-- 标签页导航（与标题合并同一行） -->
      <nav class="tab-nav" ref="navRef">
        <router-link v-for="item in visibleNavItems" :key="item.path" :to="item.path" class="tab-btn" :title="item.title"
          data-nav="1"
          @mouseenter="maybePrefetch(item)" @focus="maybePrefetch(item)" @touchstart.passive="maybePrefetch(item)">
          <AppIcon :name="item.icon" :size="15" />
          <span>{{ item.title }}</span>
        </router-link>
        <!-- U244（2026-10-22 用户「顶部页面选项卡应当动态调整」）：放不下的项收进「更多」 -->
        <div v-if="hiddenNavItems.length" class="nav-more">
          <button class="tab-btn nav-more-btn" :class="{ 'nav-more-hot': hiddenNavActive }"
                  :title="hiddenNavActive ? ('当前页「' + curNavTitle + '」在此菜单内') : '更多页面'"
                  @click.stop="moreOpen = !moreOpen">
            <span class="nav-more-dots">⋯</span><span>更多</span>
            <span class="nav-more-count">{{ hiddenNavItems.length }}</span>
          </button>
          <transition name="navpop">
            <div v-if="moreOpen" class="nav-more-menu" @click="moreOpen = false">
              <router-link v-for="it in hiddenNavItems" :key="it.path" :to="it.path" class="nav-more-item"
                           :class="{ active: isActivePath(it.path) }">
                <AppIcon :name="it.icon" :size="14" />
                <span>{{ it.title }}</span>
              </router-link>
            </div>
          </transition>
        </div>
      </nav>
      <div class="header-right">
        <!-- 跨板块后台 AI 分析指示器 -->
        <span v-if="analysisStore.runningTasks > 0" class="ai-running-badge" @click="goAnalysis" title="后台 AI 分析仍在进行，点击查看">
          <i class="fas fa-robot"></i> <span class="badge-text">AI 分析中</span> <span class="ai-running-pulse"></span>
        </span>
        <!-- 老年模式开关（问题4：放大 + 高对比度，localStorage 持久化） -->
        <button class="elder-toggle" :class="{on: elderMode}" @click="toggleElder" :title="elderMode ? '退出老年模式' : '老年模式：放大字体、增强对比度'">
          <i class="fas" :class="elderMode ? 'fa-eye' : 'fa-eye-low-vision'"></i>
          <span class="elder-toggle-label">{{ elderMode ? '标准模式' : '老年模式' }}</span>
        </button>
      </div>
    </header>
    <main class="tab-content">
      <!-- 标签页缓存（UX 迭代）：keep-alive 保活全部页面——切走不销毁、切回秒显不白屏、数据不丢。
           旧实现裸 router-view：切走即销毁组件 → 切回重建 → 白屏+重新请求+任务中断。 -->
      <router-view v-slot="{ Component }">
        <!-- DM-105：max 8→10（后加 MCP 页再 +1，避免 LRU 淘汰导致页面状态丢失） -->
        <keep-alive :max="12">
          <component :is="Component" />
        </keep-alive>
      </router-view>
    </main>
    <footer class="bottom-status">
      <span class="status-item" :class="networkOk ? 'status-ok' : 'status-err'">
        <AppIcon :name="networkOk ? 'wifi' : 'wifi-off'" :size="13" />
        {{ networkOk ? '网络正常 ✓' : '网络异常 ✗' }}
      </span>
      <span class="status-sep">|</span>
      <span class="status-item status-ok"><AppIcon name="server" :size="13" /> 后端: localhost:8080</span>
      <span class="status-sep">|</span>
      <span class="status-item" :title="'构建版本；与后端 /api/health 一致。旧标签页会显示旧版本号'" style="opacity:.65">v{{ appVer }}</span>
    </footer>
    <Toast ref="toastRef" />

  </div>
</template>
<script setup>
import { ref, computed, nextTick, onMounted, onUnmounted, watch } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import api, { onToast } from './api'
import Toast from './components/Toast.vue'
import AppIcon from './components/AppIcon.vue'
import { useAnalysisStore } from './stores/analysis'

const router = useRouter()
const route = useRoute()   // U244：顶部选项卡判活 + 切页收下拉都要读当前路由
const analysisStore = useAnalysisStore()

// ── 路由切换加载反馈（DM-078）：beforeEach 置亮 → afterEach 延迟熄灭（最短显示 300ms 防闪烁） ──
const routeLoading = ref(false)
let routeLoadingTimer = null
router.beforeEach((to, from, next) => {
  if (routeLoadingTimer) { clearTimeout(routeLoadingTimer); routeLoadingTimer = null }
  routeLoading.value = true
  next()
})
router.afterEach(() => {
  if (routeLoadingTimer) clearTimeout(routeLoadingTimer)
  routeLoadingTimer = setTimeout(() => { routeLoading.value = false }, 300)
})
const toastRef = ref(null)
const networkOk = ref(true)
// 老年模式（问题4）：放大 + 高对比度。启动即恢复 localStorage 记忆。
let savedElder = '0'
try { savedElder = localStorage.getItem('elder_mode') || '0' } catch (e) {}
const elderMode = ref(savedElder === '1')
if (elderMode.value) document.documentElement.classList.add('elder-mode')
let networkTimer = null
let toastUnsub = null  // Toast 监听解绑（QA S1）

function toggleElder() {
  elderMode.value = !elderMode.value
  document.documentElement.classList.toggle('elder-mode', elderMode.value)
  try { localStorage.setItem('elder_mode', elderMode.value ? '1' : '0') } catch (e) {}
  toastRef.value?.addToast(elderMode.value ? '已开启老年模式：字体放大 + 高对比度' : '已退出老年模式', 'info')
}

function goAnalysis() { router.push('/analysis') }

// ── DM-079 / M88：AI 分析大 chunk（1.1MB + onig.wasm 456KB）预取策略 ──
// M88 实测问题：原实现 `requestIdleCallback(..., {timeout:8000})` 在【任何路由】空闲/超时即预取，
//   ① 8s 强制超时会在首屏临界窗口强拉 1.5MB；② 慢网下直接挤占首屏带宽
//   （限速 600kbps 实测：/market 首屏 `.mib-item` 内容 2.5~4.9s，其中 indices 请求被推到 3.5s；
//    阻断预取的对照相位仅 1.8s）。修正为：意图预取（悬停/聚焦/触摸 AI 分析）+ 空闲预取加双门控。
const PREFETCH_BLOCK_ROUTES = ['Market', 'AStock', 'Kline', 'Selection', 'Monitor', 'Favorites']
let analysisPrefetched = false
function prefetchAnalysis() {
  if (analysisPrefetched) return
  analysisPrefetched = true
  import('./views/AnalysisView.vue').catch(() => {})
}
// 意图预取：鼠标悬停 / 键盘聚焦 / 触屏按下 AI 分析入口时立即预热（此时用户即将导航，无首屏风险）
function maybePrefetch(item) { if (item && item.path === '/analysis') prefetchAnalysis() }
// 空闲预取（有门控）：慢网/省流量不预取；数据重页不预取；只在真正空闲时执行（不传 timeout，绝不抢首屏）
function idlePrefetchAnalysis() {
  try {
    const c = navigator.connection || navigator.mozConnection || navigator.webkitConnection
    if (c && (c.saveData || /slow-2g|2g|3g/.test(c.effectiveType || ''))) return
    // M88：路由门控必须在「初始导航解析完成」后判定——否则 currentRoute 仍是 START_LOCATION
    // （name=undefined），会被漏判成「非数据重页」而放行预取（限速相位实测踩到该竞态）。
    router.isReady().then(() => {
      const name = router.currentRoute.value && router.currentRoute.value.name
      if (name === 'Analysis') return prefetchAnalysis()        // 已在 AI 分析页：本就要它
      if (PREFETCH_BLOCK_ROUTES.includes(name)) return          // 数据重页：不抢首屏带宽
      const idle = window.requestIdleCallback || (fn => setTimeout(fn, 200))
      idle(prefetchAnalysis)
    }).catch(() => {})
  } catch (e) {}
}

const navItems = [
  { path: '/favorites', title: '自选股票', icon: 'bookmark' },
  { path: '/market', title: '大盘信息', icon: 'globe' },
  { path: '/astock', title: 'A股市场', icon: 'landmark' },
  { path: '/commodity', title: '大宗商品', icon: 'coins' },
  { path: '/kline', title: 'K线图表', icon: 'chart' },
  { path: '/similar', title: '找同类股', icon: 'search' },
  { path: '/selection', title: '智能选股', icon: 'magnet' },
  { path: '/analysis', title: 'AI分析', icon: 'ai' },
  { path: '/trading', title: '交易计算', icon: 'calculator' },
  { path: '/premarket', title: '盘前资讯', icon: 'news' },
  { path: '/monitor', title: '信号监测', icon: 'radar' },
  { path: '/evolve', title: '策略进化', icon: 'dna' },
  { path: '/help', title: '帮助中心', icon: 'book' },
  { path: '/mcp', title: 'MCP 服务', icon: 'mcp' }
]

/* ── U244：顶部选项卡动态收展 ──
   原实现 `.tab-nav{overflow-x:auto}`：溢出时横向滚动且**滚动条隐藏** ⇒ 用户根本不知道
   右边还有页面（1440 宽下 13 个 tab 已经开始挤）。现改为按容器宽度动态算可见数量，
   放不下的收进「⋯ 更多」下拉；当前路由若被收起，按钮高亮并在 title 里报当前页名。
   宽度测量用一次性缓存（tab 是 flex-shrink:0 + nowrap，宽度不随容器变），
   只有字体档位（老年模式）变化时重新测。 */
const navRef = ref(null)
const visibleCount = ref(navItems.length)
const moreOpen = ref(false)
const visibleNavItems = computed(() => navItems.slice(0, visibleCount.value))
const hiddenNavItems = computed(() => navItems.slice(visibleCount.value))
const curNavTitle = computed(() => {
  const it = navItems.find(x => isActivePath(x.path))
  return it ? it.title : ''
})
const hiddenNavActive = computed(() => {
  const idx = navItems.findIndex(x => isActivePath(x.path))
  return idx >= visibleCount.value
})
let _navWidths = []

function isActivePath(path) {
  const cur = route.path || '/'
  return cur === path || (path !== '/' && cur.startsWith(path + '/'))
}

async function layoutNav(remeasure = false) {
  const nav = navRef.value
  if (!nav) return
  await nextTick()
  if (remeasure || !_navWidths.length) {
    const els = nav.querySelectorAll('.tab-btn[data-nav]')
    // 只有当前渲染的是**全量**时才采宽度（被裁剪后量不到隐藏项的宽度）
    if (els.length === navItems.length) {
      _navWidths = Array.from(els).map(el => el.offsetWidth)
    }
  }
  if (!_navWidths.length) { visibleCount.value = navItems.length; return }
  const total = nav.clientWidth
  const moreW = 96          // 「更多」按钮（含计数徽标）估算宽
  let acc = 0
  let n = 0
  for (let k = 0; k < _navWidths.length; k++) {
    const need = _navWidths[k]
    const willOverflow = acc + need > total - (k < _navWidths.length - 1 ? moreW : 0)
    if (willOverflow) break
    acc += need
    n++
  }
  visibleCount.value = Math.max(1, Math.min(n, navItems.length))
}

let _navResizeObs = null


async function checkNetwork() {
  const d = await api('/api/health', { timeout: 3000, _retries: 0 })
  networkOk.value = !d.error
}

// 版本检测：后端 version 与本地记录不同 → 自动刷新加载新代码（杜绝"页面还是旧版"问题）
// 2026-08-17 强化：原实现只在页面加载时检测一次——用户 Chrome 开着旧标签页时后端已多次重启，
// 旧标签页永远不刷新 → 一直跑旧 JS → 图表空白。改为定时 + 可见性变化双触发：
// ① 每 30s 检测一次（后台标签页也能更新）② 切回标签页（visibilitychange）立即检测。
const appVer = ref('')

async function checkVersion() {
  const d = await api('/api/health', { _retries: 0 })
  if (d.error) return
  const ver = d.version || ''
  appVer.value = ver
  appVer.value = ver
  // 版本徽章已移除（2026-08-24：头部合并一行后不占空间），版本检测仍保留用于"旧标签页自动刷新"
  if (!ver) return
  let old = null
  try { old = localStorage.getItem('app_version') } catch (e) {}
  if (old && old !== ver) {
    try { localStorage.setItem('app_version', ver) } catch (e) {}
    // DM-078：不打断用户操作——页面不可见（后台标签页）或正聚焦输入框时延后刷新，
    // 等下次 visibilitychange/定时检测再触发（保留"旧标签页自动更新"核心目标）
    const ae = document.activeElement
    const typing = ae && ['INPUT', 'TEXTAREA', 'SELECT'].includes(ae.tagName)
    if (document.hidden || typing) return
    toastRef.value?.addToast('系统已更新，正在自动刷新...', 'info')
    setTimeout(() => location.reload(), 1000)
  } else if (!old) {
    try { localStorage.setItem('app_version', ver) } catch (e) {}
  }
}

let versionTimer = null

onMounted(() => {
  checkNetwork()
  networkTimer = setInterval(checkNetwork, 120000)
  checkVersion()
  // 版本定时检测（60s）：旧标签页在后端更新后自动刷新（彻底解决"页面还是旧版"导致的空白）
  // DM-078：30s→60s，降低检测频率减少无谓请求
  versionTimer = setInterval(checkVersion, 60000)
  // 切回标签页立即检测（用户从别处切回来时马上更新，不等 30s）
  document.addEventListener('visibilitychange', () => { if (!document.hidden) checkVersion() })
  // DM-111：bfcache 恢复（Chrome 后台标签页被冻结后切回）也立即验版本——覆盖"Chrome 一直旧版"场景
  window.addEventListener('pageshow', () => checkVersion())
  // Toast 监听：保存解绑函数，onUnmounted 必须调用（QA S1：不解绑会导致 listener 累积 → 提示重复堆叠）
  toastUnsub = onToast((msg, type) => { toastRef.value?.addToast(msg, type) })
  // M88：AI 分析大 chunk 预取改为「意图 + 空闲双门控」（详见上方 prefetchAnalysis/idlePrefetchAnalysis 注释）；
  // 触发时机从「挂载即预取」后移到 window load 之后，避免与首屏资源争抢。
  if (document.readyState === 'complete') idlePrefetchAnalysis()
  else window.addEventListener('load', idlePrefetchAnalysis, { once: true })
  // 代码块复制按钮：v-html 内容无法绑定 Vue 事件，用 document 级委托
  document.addEventListener('click', (e) => {
    const btn = e.target.closest?.('.code-copy')
    if (!btn) return
    const block = btn.closest('.code-block')
    const code = block?.querySelector('code')?.innerText || ''
    if (!code) return
    const done = () => {
      const orig = btn.textContent
      btn.textContent = '已复制 ✓'
      setTimeout(() => { btn.textContent = orig }, 1500)
    }
    if (navigator.clipboard?.writeText) navigator.clipboard.writeText(code).then(done).catch(done)
    else done()
  })
  // U244：顶部选项卡动态收展 —— 首帧后算一次，之后随容器宽度变化重算
  layoutNav(true)
  try {
    if (window.ResizeObserver && navRef.value) {
      _navResizeObs = new ResizeObserver(() => { layoutNav() })
      _navResizeObs.observe(navRef.value)
    }
  } catch (e) {}
  window.addEventListener('resize', _onNavResize)
  // 点页面任意处收起「更多」下拉（按钮自身已 stopPropagation）
  document.addEventListener('click', _closeNavMore)
  // 字体档位变化（老年模式）⇒ tab 宽变 ⇒ 重新量
  watch(elderMode, () => { _navWidths = []; layoutNav(true) })
  // 切页后收起下拉
  watch(() => route.path, () => { moreOpen.value = false })
})
function _onNavResize() { layoutNav() }
function _closeNavMore() { if (moreOpen.value) moreOpen.value = false }
onUnmounted(() => { if (networkTimer) clearInterval(networkTimer); if (versionTimer) clearInterval(versionTimer); if (toastUnsub) toastUnsub()
  window.removeEventListener('resize', _onNavResize)
  document.removeEventListener('click', _closeNavMore)
  if (_navResizeObs) { _navResizeObs.disconnect(); _navResizeObs = null } })
</script>

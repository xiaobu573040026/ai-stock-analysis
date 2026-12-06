<template>
  <div class="mon-layout">
    <!-- 左侧：自选股信号状态 -->
    <div class="mon-left">
      <div class="mon-left-hd">
        <span class="mon-title"><i class="fas fa-satellite-dish"></i> 缠论信号监测</span>
        <span class="mon-updated" v-if="updated">更新于 {{ updated }}</span>
        <!-- M58：区分「刷新时刻」与「数据所属交易日」——凌晨/盘前/停牌时二者分叉，用户据此判信号是否隔日 -->
        <!-- T189：数据日断更披露——信号所依据 bar 日远早于今日（监控集全为长期停牌股 / 换码旧码）时，
             不再静默显示旧值；阈值/文案复用 `utils/quoteState.js` 唯一真相源（同 T188）。 -->
        <span class="mon-datadate" v-if="dataDate" :class="{ 'data-stale': monStale }" :title="monStale ? STALE_KLINE_HINT : `信号所依据K线的最新交易日（刷新于 ${updated}）`">数据日 {{ dataDate }}<template v-if="monStale"> · {{ STALE_KLINE_LABEL }}</template></span>
      </div>
      <div class="mon-toolbar">
        <button class="btn btn-sm btn-primary" @click="runScan" :disabled="scanning">
          <i class="fas fa-sync-alt" :class="scanning ? 'fa-spin' : ''"></i> {{ scanning ? '扫描中...' : '立即扫描' }}
        </button>
        <button class="btn btn-sm btn-outline" @click="toggleNotify">
          <i class="fas fa-bell"></i> {{ notifyEnabled ? '通知已开' : '开启通知' }}
        </button>
        <span class="mon-badge" v-if="newCount > 0" title="新信号数">{{ newCount }}</span>
      </div>
      <div class="mon-stock-list" ref="monListRef">
        <!-- M4：自选列表「读取失败」错误态（区别于"真·无自选"），点击重试 -->
        <div v-if="favErr && !favoritesStore.list.length" class="mon-empty mon-empty-err" @click="reloadFavorites" title="点击重试加载自选列表">
          <i class="fas fa-triangle-exclamation"></i>
          <span>自选列表加载失败：{{ favErr }}</span>
          <span class="mon-retry">点击重试</span>
        </div>
        <div v-else-if="!favoritesStore.list.length" class="mon-empty">暂无自选股，请先添加</div>
        <!-- T247：现价刷新失败 stale 提示（DM-348 家族 MonitorView 面）——失败保留旧价时可区分，点击重试 -->
        <div v-if="priceErr && favoritesStore.list.length" class="mon-price-err" @click="refreshPrices" title="现价刷新失败，当前显示旧价，点击重试">
          <i class="fas fa-clock-rotate-left"></i> 现价刷新失败·显示旧价（点击重试）
        </div>
        <div v-for="f in favoritesStore.list" :key="f.code" class="mon-stock"
             :class="{ 'has-sig': sigMap[f.code] }" data-ctx-touch
             @contextmenu.prevent="showCtx($event, f.code, f.name)" @pointerdown.right="showCtx($event, f.code, f.name)" title="右键：跳转K线/AI分析">
          <div class="mon-stock-info">
            <span class="mon-stock-name">{{ f.name }}</span>
            <span class="mon-stock-code">{{ shortCode(f.code) }}</span>
            <span class="mon-stock-price" v-if="f._price != null">
              <!-- T163 补漏：停牌/未开盘（尚无成交）→ 涨跌幅置 -- + 中性标记，不再冒充 +0.00%
                   （复用 store 已写的 f._noTrade，与 FavoritesView 列表行同判据，杜绝两处漂移） -->
              <span :class="f._noTrade ? 'notrade' : ((f._changePct||0)>=0?'up':'dn')">{{ Number(f._price).toFixed(2) }}</span>
              <span :class="f._noTrade ? 'notrade' : ((f._changePct||0)>=0?'up':'dn')">{{ f._noTrade ? '--' : ((f._changePct||0)>=0?'+':'') + Number(f._changePct||0).toFixed(2) + '%' }}</span>
              <span v-if="f._noTrade" class="mon-notrade" :class="{ 'mon-stale': f._staleQuote }" :title="f._staleQuote ? QUOTE_STALE_HINT : NO_TRADE_HINT">{{ f._staleQuote ? QUOTE_STALE_LABEL : NO_TRADE_LABEL }}</span>
            </span>
          </div>
          <div class="mon-stock-tail">
            <div v-if="sigMap[f.code]" class="mon-stock-sig" :style="{ color: sigStyle(sigMap[f.code].type).color }">
              {{ sigMap[f.code].type }} <span class="mon-sig-price">{{ sigMap[f.code].price }}</span>
            </div>
            <div v-else class="mon-stock-sig mon-no-sig">—</div>
          </div>
        </div>
      </div>
      <div class="mon-note">
        <i class="fas fa-info-circle"></i> 盘中信号基于动态K线，收盘后以最终K线为准，可能出现盘中信号收盘后消失。
      </div>
    </div>

    <!-- 右侧：信号时间线 -->
    <div class="mon-right">
      <div class="mon-right-hd">
        <span class="mon-title">信号记录</span>
        <span class="mon-count">{{ signalLog.length }} 条</span>
        <!-- M64：整轮扫描失败（scanErr）时这两枚计数来自**上一次成功扫描** —— 与顶部「信号扫描失败」同屏会自相矛盾
             （用户同时看到"扫描失败"与"0 只分析失败 / N 只为上次结果"，不知信哪个）。
             故整轮失败时置**中性/未知态**（隐藏两枚胶囊），由顶部错误条显式接管右栏；下次成功扫描自动恢复。 -->
        <!-- M4：本轮未跑完、展示的是上次结果（M48 stale 字段）——原前端零消费，用户误以为是实时 -->
        <span v-if="staleCount && !scanErr" class="mon-stale" :title="`${staleCount} 只本轮未完成，展示的是上次结果`">
          <i class="fas fa-clock-rotate-left"></i> {{ staleCount }} 只为上次结果
        </span>
        <!-- M50：per-stock 分析失败 → 常驻胶囊（hover 看明细 / 点击重试），替代每 30s 重复 toast -->
        <button v-if="failCount && !scanErr" class="mon-fail" :title="failDetail || '部分自选股分析失败'" @click="runScan">
          <i class="fas fa-triangle-exclamation"></i> {{ failCount }} 只分析失败
        </button>
        <button class="btn btn-sm btn-outline" @click="clearLog" title="清空本地记录"><i class="fas fa-trash"></i></button>
      </div>
      <!-- M4：整轮扫描失败时顶部错误条（保留已有记录） -->
      <div v-if="scanErr && signalLog.length" class="mon-scan-err" @click="runScan" title="点击重试扫描">
        <i class="fas fa-triangle-exclamation"></i> 信号扫描失败：{{ scanErr }}（当前显示上次结果，点击重试）
      </div>
      <div class="mon-timeline" ref="monTimelineRef">
        <!-- M4：扫描失败且无既有记录 → 错误空态（区别于"真·暂无信号"） -->
        <div v-if="scanErr && !signalLog.length" class="mon-empty mon-empty-lg mon-empty-err" @click="runScan" title="点击重试扫描">
          <i class="fas fa-triangle-exclamation"></i>
          <span>信号扫描失败：{{ scanErr }}<br>（点击此处重试）</span>
        </div>
        <div v-else-if="!signalLog.length" class="mon-empty mon-empty-lg">
          <i class="fas fa-chart-line"></i>
          <span>暂无缠论信号。系统每 30 秒自动扫描自选股，<br>出现买卖点时会弹出通知并记录在此。</span>
        </div>
        <div v-for="sig in signalLog" :key="sig._fp" class="mon-sig-card" data-ctx-touch @contextmenu.prevent="showCtx($event, sig.code, sig.name)" @pointerdown.right="showCtx($event, sig.code, sig.name)" title="右键：跳转K线/AI分析">
          <div class="mon-sig-top">
            <span class="mon-sig-type" :class="sigStyle(sig.type).cls">{{ sig.type }}</span>
            <span class="mon-sig-name">{{ sig.name || sig.code }}</span>
            <span class="mon-sig-time">{{ fmtTime(sig.time) }}</span>
          </div>
          <div class="mon-sig-bottom">
            <span class="mon-sig-price">@ {{ sig.price }}</span>
            <span v-if="sig.change_pct !== undefined && sig.change_pct !== null" class="mon-sig-pct" :class="sig.change_pct >= 0 ? 'up' : 'down'">
              {{ sig.change_pct >= 0 ? '+' : '' }}{{ sig.change_pct }}%
            </span>
            <span class="mon-sig-code">{{ sig.code }}</span>
          </div>
        </div>
      </div>
    </div>

    <!-- 右键菜单：K线图表 / AI分析 / 删除自选 -->
    <div v-if="ctxMenu.show" class="mon-ctx" :style="{ left: ctxMenu.x + 'px', top: ctxMenu.y + 'px' }">
      <div class="mon-ctx-item" @click="copyCode(ctxMenu.value.code)"><i class="fas fa-layer-group"></i> 复制代码</div>
      <div class="mon-ctx-item" @click="ctxKline"><i class="fas fa-chart-line"></i> K线图表</div>
      <div class="mon-ctx-item" @click="ctxSimilar"><i class="fas fa-search"></i> 找同类股</div>
      <div class="mon-ctx-item" @click="ctxProbe"><i class="fas fa-clock-rotate-left"></i> 历史回测</div>
      <div class="mon-ctx-item" @click="ctxEvolve"><i class="fas fa-dna"></i> 策略进化</div>
      <div class="mon-ctx-item" @click="ctxAnalysis"><i class="fas fa-robot"></i> AI 分析</div>
      <div class="mon-ctx-item mon-ctx-danger" @click="ctxRemoveFav"><i class="fas fa-trash"></i> 删除自选</div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onActivated, onDeactivated, onUnmounted } from 'vue'
import { useRouter } from 'vue-router'
import { useFavoritesStore } from '../stores/favorites'
import api, { showToast } from '../api'
import { friendlyErr } from '../utils/errmsg'
// T163 补漏：停牌/未开盘（尚无成交）标记文案的唯一真相源（与 FavoritesView 共用，杜绝两处各写一份）
import { NO_TRADE_LABEL, NO_TRADE_HINT, QUOTE_STALE_LABEL, QUOTE_STALE_HINT } from '../utils/quoteState'
// T189：追加数据日断更判据/文案（同一 SSOT，同 T163 共用做法）
import { isStaleKlineDate, STALE_KLINE_LABEL, STALE_KLINE_HINT } from '../utils/quoteState'
import { useScrollRestore } from '../composables/useScrollRestore'
import { requestNotifyPermission, notifyEnabled as _notifyEnabled, processSignals, loadSignalLog, sigStyle as _sigStyle, recordSignal } from '../utils/chanNotify'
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
const favoritesStore = useFavoritesStore()

const updated = ref('')
const dataDate = ref('')        // M58：数据所属交易日（信号所依据 K 线最新 bar 日，区别于 updated 刷新时刻）
// T189：数据日（信号所依据 bar 日）远早于今日 ⇒ 断更（长期停牌 / 换码）。判据唯一真相源同上。
const monStale = computed(() => isStaleKlineDate(dataDate.value))
const scanning = ref(false)
const signalLog = ref([])
const sigMap = ref({})          // code → 最新信号
const newCount = ref(0)         // 本次会话新信号数
const scanErr = ref('')         // M4：整轮扫描失败原因（区别于"真·无信号"）
const favErr = ref('')          // M4：自选列表加载失败原因（区别于"真·无自选"）
const priceErr = ref('')        // T247：现价刷新失败原因（区别于"真·无自选"；失败保留旧价 → 左侧 stale 提示）
const staleCount = ref(0)       // M4：本轮用「上次结果」兜底的股票数（M48 stale 字段）
const failCount = ref(0)        // M50：本轮分析失败股票数（常驻胶囊，替代"每 30s 重复弹 toast"）
const failDetail = ref('')      // M50：失败原因明细（去重后，供胶囊 hover/title）
let lastErrFp = ''              // M50：上次已提示的失败集合指纹（未变化不重复弹 toast）
const notifyOn = ref(_notifyEnabled())
const monListRef = ref(null)
const monTimelineRef = ref(null)
useScrollRestore(monListRef)
useScrollRestore(monTimelineRef)

let scanTimer = null

const sigStyle = _sigStyle
function notifyEnabled() { return notifyOn.value }
function shortCode(c) { return String(c || '').replace(/^(sh|sz|bj)/, '') }
function fmtTime(t) { return String(t || '').slice(0, 10) }

// ── 右键菜单：跳转 K线图表 / AI 分析（点击不再跳转，统一右键操作） ──
const ctxMenu = ref({ show: false, x: 0, y: 0, code: '', name: '' })
function showCtx(e, code, name) {
  const MENU_W = 150, MENU_H = 84
  const pad = 6
  let x = e.clientX, y = e.clientY
  if (x + MENU_W > window.innerWidth - pad) x = window.innerWidth - MENU_W - pad
  if (y + MENU_H > window.innerHeight - pad) y = window.innerHeight - MENU_H - pad
  ctxMenu.value = { show: true, x: Math.max(pad, x), y: Math.max(pad, y), code: code || '', name: name || '' }
  fitMenuSoon(() => document.querySelector('.mon-ctx'))
}
function hideCtx() { ctxMenu.value.show = false }
function ctxSimilar() {
function ctxEvolve() {
  const c = ctxMenu.value.code
  hideCtx()
  if (c) router.push({ path: '/evolve', query: { code: c } })
}
function ctxProbe() {
  const c = ctxMenu.value.code
  hideCtx()
  if (c) router.push({ path: '/similar', query: { code: c, mode: 'probe' } })
}
  const c = ctxMenu.value.code
  hideCtx()
  if (c) router.push({ path: '/similar', query: { code: c } })
}
function ctxKline() {
  const c = ctxMenu.value.code
  hideCtx()
  if (c) router.push({ path: '/kline', query: { code: c } })
}
// DM-082：移除列表项点击跳转 K线（用户要求），右键菜单仍可跳转
function ctxAnalysis() {
  const c = ctxMenu.value.code
  const n = ctxMenu.value.name
  hideCtx()
  if (c) router.push({ path: '/analysis', query: { code: c, name: n } })
}
async function ctxRemoveFav() {
  const c = ctxMenu.value.code
  const n = ctxMenu.value.name || c
  hideCtx()
  if (!c) return
  if (!confirm(`确定从自选中删除「${n}」？`)) return
  const r = await favoritesStore.remove(c)
  if (r.error) { showToast(r.error, 'error') } else {
    showToast(`已删除 ${n}`, 'success')
    await favoritesStore.load()
    await refreshPrices()
  }
}
function onDocClick(e) {
  if (ctxMenu.value.show && !e.target.closest('.mon-ctx')) hideCtx()
}
function onKeydown(e) { if (e.key === 'Escape') hideCtx() }

async function runScan() {
  if (scanning.value) return
  scanning.value = true
  try {
    const d = await api('/api/monitor/chan_signals', { method: 'GET' })
    // M4：api() 恒 resolve `{error}`（不 reject → 下面的 catch 不可达），必须显式消费。
    //   失败时**不覆盖**已有信号/记录（保留上次结果），只置错误态；原来静默把 error 当"零信号"→假空态。
    if (d && d.error) {
      scanErr.value = d.error
      showToast('信号扫描失败：' + d.error, 'error')
      return
    }
    scanErr.value = ''
    updated.value = d.updated || ''
    dataDate.value = d.data_date || ''   // M58：数据所属交易日（与 updated 语义不同，失败时保留旧值）
    const signals = d.signals || []
    // M48：stale 数组点名本轮未完成、用上次结果兜底的股票 → 前端提示（否则用户误以为是实时）
    staleCount.value = Array.isArray(d.stale) ? d.stale.length : 0
    // DM-111：分析失败（K线数据不足等）提示用户
    // M50：per-stock 失败 → ① 常驻胶囊（持续故障从「每 30s 弹一次」变成常驻状态）
    //       ② 指纹去重 toast（同一失败集合未变化不重复弹；清空后再次出现才再弹）
    const errors = d.errors || []
    const reasons = [...new Set(errors.map(e => e.error || '分析失败'))]
    failCount.value = errors.length
    failDetail.value = reasons.join('；')
    const _errFp = errors.length
      ? `${errors.length}#${errors.map(e => e.code || '').slice().sort().join(',')}#${reasons.slice().sort().join('|')}`
      : ''
    if (_errFp && _errFp !== lastErrFp) {
      showToast(`${errors.length} 只分析失败：${reasons.join('；')}`, 'warning')
    }
    lastErrFp = _errFp
    // 最新信号映射（每股取最新）
    const map = {}
    for (const s of signals) map[s.code] = s
    sigMap.value = map
    // 处理新信号（去重+记录）
    const { fresh, log } = processSignals(signals)
    signalLog.value = log
    if (fresh.length) {
      newCount.value += fresh.length
      for (const s of fresh) {
        showToast(`${s.name || s.code} 出现 ${s.type} 信号 @ ${s.price}`, s.type.includes('买') ? 'success' : 'warning')
        try {
          if (notifyOn.value) {
            new Notification(`${s.name || s.code} 缠论信号`, { body: `${s.type} @ ${s.price}（${s.time}）`, tag: 'chan-' + s._fp })
          }
        } catch (e) { /* 静默 */ }
      }
    }
  } catch (e) {
    // M4：网络异常（api 内部 throw）也归入错误态，不渲染成"暂无信号"
    scanErr.value = friendlyErr(e, '网络错误')
    showToast('信号扫描失败: ' + scanErr.value, 'error')
  } finally {
    scanning.value = false
  }
}

// T247：现价刷新失败静默（DM-348 家族 MonitorView 面）——api() 恒 resolve（不 reject），
//   `try/catch` 恒不可达；必须显式消费 favoritesStore.refreshPrices 返回的 {ok,error}。
//   失败时列表保留旧价 → 置 priceErr，左侧给轻量 stale 提示（失败 vs 旧价可区分，点击重试）。
async function refreshPrices() {
  const pr = await favoritesStore.refreshPrices()
  priceErr.value = (pr && pr.ok) ? '' : ((pr && pr.error) || '现价刷新失败')
  return pr
}

// M4：自选列表加载（供 onMounted / 左侧错误态重试统一调用）
async function reloadFavorites() {
  const r = await favoritesStore.load()
  favErr.value = (r && r.ok) ? '' : ((r && r.error) || '自选列表加载失败')
  if (favErr.value) showToast('自选列表加载失败：' + favErr.value, 'error')
  if (r && r.ok) { await refreshPrices() }
}

function toggleNotify() {
  if (notifyOn.value) {
    notifyOn.value = false
    showToast('系统通知已关闭（站内提示仍有效）', 'info')
    return
  }
  if (!('Notification' in window)) { showToast('当前浏览器不支持系统通知', 'warning'); return }
  Notification.requestPermission().then(p => {
    notifyOn.value = p === 'granted'
    showToast(notifyOn.value ? '系统通知已开启' : '通知权限被拒绝，将仅站内提示', notifyOn.value ? 'success' : 'info')
  })
}

function clearLog() {
  try { localStorage.removeItem('chan_signal_log') } catch (e) {}
  signalLog.value = []
  showToast('已清空信号记录', 'info')
}

onMounted(async () => {
  // M76：外点守卫（右键菜单关闭）必须注册在**挂载同步前缀** —— 原放在 `await runScan()` 之后，
  //   冷启动扫描（`/api/monitor/chan_signals` 可达数秒）期间菜单守卫**尚未上膛**
  //   ⇒ 右键开菜单后「点别处关不掉」（DM-403 家族的对偶形态：不是被自吞，而是守卫迟到）。
  document.addEventListener('click', onDocClick)
  document.addEventListener('keydown', onKeydown)
  await favoritesStore.load().then(r => {
    // M4：消费 load() 返回的 {ok,error} → 左侧空态区分"失败"与"真·无自选"
    favErr.value = (r && r.ok) ? '' : ((r && r.error) || '自选列表加载失败')
  })
  // DM-111：加载自选现价——左侧列表每只股票都显示价格（原只有有信号的显示）
  await refreshPrices()
  requestNotifyPermission()
  signalLog.value = loadSignalLog()
  await runScan()
  // 30s 轮询（页面可见时才扫）
  scanTimer = setInterval(() => { if (document.visibilityState === 'visible') { runScan(); refreshPrices() } }, 30000)
  // DM-079：keep-alive 下首挂 onMounted+onActivated 双触发 → 标记首挂由 onMounted 负责
  _mountedOnce = true
})

onUnmounted(() => {
  if (scanTimer) clearInterval(scanTimer)
  document.removeEventListener('click', onDocClick)
  document.removeEventListener('keydown', onKeydown)
})
// keep-alive 适配：切走暂停轮询（不空转），切回恢复 + 立即扫描
onDeactivated(() => {
  if (scanTimer) { clearInterval(scanTimer); scanTimer = null }
})
let _mountedOnce = false
onActivated(() => {
  if (!_mountedOnce) return  // DM-079：首挂跳过（onMounted 已扫），防双触发
  if (!scanTimer) {
    scanTimer = setInterval(() => { if (document.visibilityState === 'visible') { runScan(); refreshPrices() } }, 30000)
  }
  if (!scanning.value) runScan()
  // T248：切回（keep-alive 再激活）时立即刷新现价，避免长会话里价格静默过期（此前只补跑信号扫描）
  refreshPrices()
})
</script>

<style scoped>
.mon-layout { display: flex; gap: 12px; height: calc(100vh - 100px); padding: 10px; }
.mon-left { width: 320px; flex-shrink: 0; display: flex; flex-direction: column; background: rgba(255,255,255,.85); border: 1px solid var(--border); border-radius: 10px; min-height: 0; }
.mon-left-hd, .mon-right-hd { display: flex; align-items: center; gap: 8px; padding: 10px 14px 6px; }
.mon-title { font-weight: 700; font-size: 14px; }
.mon-updated { font-size: 11px; color: var(--text2); margin-left: auto; }
/* M58：数据日胶囊（与「更新于 <刷新时刻>」并列、语义不同——凌晨/盘前会分叉） */
.mon-datadate { font-size: 11px; color: #1d4ed8; background: #e0edff; border-radius: 8px; padding: 1px 8px; }
/* T189：断更态（数据日远早于今日）—— 由蓝转琥珀 */
.mon-datadate.data-stale { color: #92400e; background: rgba(245,158,11,.12); }
.mon-toolbar { display: flex; align-items: center; gap: 8px; padding: 4px 14px 8px; }
.mon-badge { background: #dc2626; color: #fff; border-radius: 10px; font-size: 11px; padding: 1px 8px; font-weight: 700; }
.mon-stock-list { flex: 1; overflow-y: auto; padding: 0 8px; }
.mon-stock { display: flex; align-items: center; justify-content: space-between; padding: 7px 10px; border-radius: 8px; cursor: pointer; border-bottom: 1px solid #f1f3f5; }
.mon-stock:hover { background: #f5f7ff; }
.mon-stock.has-sig { background: linear-gradient(90deg, rgba(220,38,38,.06), transparent); }
.mon-stock-info { display: flex; flex-direction: column; min-width: 0; }
.mon-stock-name { font-size: 13px; font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.mon-stock-code { font-size: 11px; color: var(--text2); }
.mon-stock-price { font-size: 11px; font-weight: 600; margin-top: 2px; display: flex; gap: 6px; flex-wrap: wrap; }
.mon-stock-price .up { color: #dc2626; }
.mon-stock-price .dn { color: #16a34a; }
/* T163 补漏：有价无成交 → 现价/涨跌幅弱化（涨跌幅置 --，不再冒充 +0.00%）+ 中性标记 */
.mon-stock-price .notrade { color: var(--text3, #94a3b8); }
.mon-notrade { flex: none; font-size: 10px; font-weight: 500; color: var(--warning, #d97706); background: rgba(217,119,6,.10); border: 1px solid rgba(217,119,6,.30); border-radius: 5px; padding: 1px 4px; line-height: 1.2; }
/* T276：残值价（零成交 ∧ 数据日 >15 天）—— 与自选列表 / 洞察页同口径，颜色比「尚无成交」更重 */
.mon-notrade.mon-stale { color: #92400e; background: rgba(146,64,14,.10); border-color: rgba(146,64,14,.35); font-weight: 700; }
.mon-stock-sig { font-size: 13px; font-weight: 700; }
/* M85：行尾容器（信号徽标 + 触屏「更多操作」按钮）——fine 指针下按钮 display:none，等效原布局 */
.mon-stock-tail { display: flex; align-items: center; gap: 6px; flex-shrink: 0; }
.mon-sig-price { font-size: 11px; font-weight: 400; }
.mon-no-sig { color: #d1d5db; }
.mon-note { padding: 6px 12px; font-size: 11px; color: var(--text3); border-top: 1px dashed var(--border); }
.mon-right { flex: 1; display: flex; flex-direction: column; background: rgba(255,255,255,.85); border: 1px solid var(--border); border-radius: 10px; min-height: 0; min-width: 0; }
.mon-count { font-size: 12px; color: var(--text2); }
.mon-timeline { flex: 1; overflow-y: auto; padding: 6px 14px 20px; }
.mon-empty { padding: 30px 10px; text-align: center; color: var(--text3); font-size: 13px; }
.mon-empty-lg { padding: 80px 20px; font-size: 13px; line-height: 1.8; }
.mon-empty i { font-size: 32px; display: block; margin-bottom: 10px; color: var(--text3); }
/* M4：错误空态/错误条（区别于"真·无数据"），与既有 .card-error 同色系 */
.mon-empty-err { cursor: pointer; color: #b45309; }
.mon-empty-err i { color: #f59e0b; }
.mon-retry { display: block; margin-top: 6px; font-size: 12px; color: var(--primary); text-decoration: underline; }
.mon-scan-err { margin: 0 14px 6px; padding: 6px 10px; border: 1px solid #fcd34d; background: #fffbeb; color: #92400e; border-radius: 8px; font-size: 12px; cursor: pointer; }
/* T247：现价刷新失败 stale 提示（DM-348 家族 MonitorView 面收口）——轻量 amber 条，点击重试 */
.mon-price-err { margin: 0 8px 4px; padding: 6px 10px; border: 1px solid #fcd34d; background: #fffbeb; color: #92400e; border-radius: 8px; font-size: 12px; cursor: pointer; }
.mon-price-err i { color: #f59e0b; margin-right: 4px; }
.mon-stale { font-size: 11px; color: #92400e; background: #fef3c7; border-radius: 8px; padding: 1px 8px; }
/* M50：per-stock 分析失败常驻胶囊（区别于一次性 toast：持续故障有常驻出口） */
.mon-fail { font-size: 11px; color: #b45309; background: #fef3c7; border: 1px solid #fcd34d; border-radius: 8px; padding: 1px 8px; cursor: pointer; }
.mon-fail:hover { background: #fde68a; }
.mon-fail i { color: #f59e0b; }
.mon-sig-card { padding: 10px 12px; border: 1px solid var(--border); border-radius: 8px; margin-bottom: 8px; cursor: default; transition: all .15s; }
.mon-sig-card:hover { border-color: var(--primary); box-shadow: 0 2px 10px rgba(77,107,254,.12); }
.mon-sig-top { display: flex; align-items: center; gap: 8px; }
.mon-sig-type { font-weight: 700; font-size: 14px; padding: 1px 10px; border-radius: 10px; }
.sig-buy { color: #dc2626; background: rgba(220,38,38,.1); }
.sig-sell { color: #16a34a; background: rgba(22,163,74,.1); }
.sig-neutral { color: #6b7280; background: rgba(107,114,128,.1); }
.mon-sig-name { font-weight: 600; font-size: 13px; }
.mon-sig-time { font-size: 11px; color: var(--text2); margin-left: auto; }
.mon-sig-bottom { display: flex; align-items: center; gap: 10px; margin-top: 4px; font-size: 12px; }
.mon-sig-price { font-weight: 700; font-family: Consolas, monospace; }
.mon-sig-pct.up { color: #dc2626; }
.mon-sig-pct.down { color: #16a34a; }
.mon-sig-code { color: var(--text2); font-size: 11px; margin-left: auto; }

/* 右键菜单 */
.mon-ctx { position: fixed; z-index: 9999; min-width: 148px; background: rgba(255,255,255,.94); backdrop-filter: blur(14px) saturate(160%); border: 1px solid rgba(255,255,255,.8); border-radius: 10px; box-shadow: 0 8px 32px rgba(31,38,135,.16); padding: 4px; animation: ctxIn .12s ease; }
@keyframes ctxIn { from { opacity: 0; transform: scale(.96) } to { opacity: 1; transform: scale(1) } }
.mon-ctx-item { display: flex; align-items: center; gap: 8px; padding: 8px 12px; font-size: 12.5px; color: #3a3a4e; border-radius: 7px; cursor: pointer; transition: all .12s; }
.mon-ctx-item i { width: 14px; text-align: center; color: #4f6ef7; font-size: 11px; }
.mon-ctx-item:hover { background: rgba(79,110,247,.12); color: #4f6ef7; }
.mon-ctx-item:active { background: rgba(79,110,247,.2); }
.mon-ctx-item.mon-ctx-danger { color: #dc2626; }
.mon-ctx-item.mon-ctx-danger:hover { background: rgba(220,38,38,.1); color: #dc2626; }

/* 移动端：左右上下分区，左栏自选列表限高 */
@media (max-width: 640px) {
  .mon-layout { flex-direction: column; height: auto; }
  .mon-left { width: 100%; max-height: 40vh; }
}
</style>

<template>
  <div class="pm-layout">
    <!-- 顶部条 -->
    <div class="pm-header">
      <div class="pm-title">
        <i class="fas fa-newspaper"></i> 盘前资讯
        <span class="pm-sub">自选股票新闻聚合 · 开盘前快速浏览</span>
      </div>
      <div class="pm-actions">
        <span class="pm-updated" v-if="updated"><i class="fas fa-clock"></i> 更新于 {{ updated }}<span v-if="stale" class="pm-stale">（后台更新中...）</span></span>
        <span class="pm-count" v-if="items.length"><i class="fas fa-file-lines"></i> {{ totalCount }} 条新闻 · {{ items.length }} 只</span>
        <button class="btn btn-sm btn-ai" @click="analyzeAll" :disabled="aiRunning || !items.length" :title="aiAllTitle">
          <i class="fas fa-wand-magic-sparkles" :class="aiRunning ? 'fa-spin' : ''"></i>
          {{ aiRunning ? `AI 解读 ${aiBatch.done}/${aiBatch.total}` : 'AI 解读全部' }}
        </button>
        <!-- DM-111：刷新按钮不再 disabled——原 :disabled="loading" 在 5 分钟静默刷新期间（loading 持续 10-20s）按钮被禁，用户点击"闪一下"无反应；改为永远可点 + 加载中点击给明确提示 -->
        <button class="btn btn-sm btn-outline" @click="refreshNow">
          <i class="fas fa-sync-alt" :class="loading?'fa-spin':''"></i> {{ loading ? '加载中...' : '刷新' }}
        </button>
      </div>
      <!-- DM-111：批量解读进度移到批量按钮自身（{done}/{total}），移除大提示条 -->
    </div>

    <div class="pm-body">
      <!-- 左侧：自选股筛选 -->
      <aside class="pm-sidebar">
        <div class="pm-side-hd"><i class="fas fa-star"></i> 自选股票 <span class="pm-side-n">{{ items.length }}</span></div>
        <div class="pm-stock-list">
          <!-- 骨架屏：首次聚合期间占位（静默刷新时列表保持旧数据，不闪骨架） -->
          <template v-if="loading && !items.length">
            <div v-for="i in 7" :key="'sk-side-' + i" class="pm-sk-row">
              <span class="pm-sk sk-name"></span>
              <span class="pm-sk sk-count"></span>
            </div>
          </template>
          <template v-else>
          <div class="pm-stock" :class="{on: curCode === ''}" @click="curCode = ''">
            <i class="fas fa-layer-group"></i> 全部股票
            <span class="pm-stock-count">{{ totalCount }}</span>
          </div>
          <template v-for="it in sortedItems" :key="it.code">
            <div class="pm-stock" :class="{on: curCode === it.code}" data-ctx-touch @click="curCode = it.code" @contextmenu.prevent="showStockCtx($event, it)" @pointerdown.right="showStockCtx($event, it)" title="右键：跳转K线/AI分析/删除自选">
              <span class="pm-stock-name">{{ it.name || shortCode(it.code) }}</span>
              <span class="pm-stock-op">
                <span class="pm-stock-count" :class="it.count ? '' : 'pm-zero'">{{ it.count }}</span>
                <!-- DM-111：解读中按钮右上角悬浮小条（思考过程状态），不占整行 -->
                <span v-if="aiState(it.code).status === 'loading'" class="pm-ai-think-tip">✦ 解读中</span>
                <button class="pm-ai-btn" :class="aiState(it.code).status"
                  :disabled="aiState(it.code).status === 'loading'"
                  :title="'AI 解读 ' + (it.name || it.code) + '（模型推理约30-60秒）'"
                  @click.stop="analyzeOne(it.code, it.name || shortCode(it.code))">
                  <i class="fas fa-wand-magic-sparkles" :class="aiState(it.code).status === 'loading' ? 'fa-spin' : ''"></i>
                </button>
              </span>
            </div>
            <div class="pm-stock-ai" v-if="aiState(it.code).status === 'done' && aiState(it.code).data">
              <span class="pm-ai-badge" :class="ratingClass(aiState(it.code).data.rating)">{{ ratingText(aiState(it.code).data.rating) }}</span>
              <span class="pm-ai-lite">{{ aiState(it.code).data.summary }}</span>
              <span class="pm-ai-at" v-if="aiMap[it.code]?.recAt" title="解读时间">{{ fmtClock(aiMap[it.code].recAt) }}</span>
            </div>
            <div class="pm-stock-ai pm-stock-ai-loading" v-else-if="aiState(it.code).status === 'loading'">
              <i class="fas fa-spinner fa-spin"></i>
              <span class="pm-ai-marquee"><span>{{ aiState(it.code).streamText || aiState(it.code).think || 'AI 解读中...' }}</span></span>
            </div>
            <div class="pm-stock-ai pm-stock-ai-err" v-else-if="aiState(it.code).status === 'error'">{{ aiState(it.code).errMsg || 'AI 解读暂不可用' }}</div>
          </template>
          </template>
        </div>
        <div v-if="!items.length && !loading" class="pm-side-empty">
          <i class="fas fa-star"></i>
          <span>暂无自选股票<br>请先在自选页添加</span>
        </div>
      </aside>

      <!-- 右侧：新闻流 -->
      <main class="pm-main" ref="pmMainRef">
        <!-- 骨架屏：首次聚合期间占位（静默刷新时保留旧新闻流，不闪骨架） -->
        <div v-if="loading && !newsList.length" class="pm-skeleton">
          <div v-for="i in 4" :key="'sk-news-' + i" class="pm-sk-card">
            <span class="pm-sk sk-title" :style="{ width: (68 + (i % 3) * 10) + '%' }"></span>
            <div class="pm-sk-meta">
              <span class="pm-sk sk-tag"></span>
              <span class="pm-sk sk-time"></span>
              <span class="pm-sk sk-src"></span>
            </div>
          </div>
        </div>
        <div v-else-if="error" class="pm-error">
          <i class="fas fa-exclamation-triangle"></i> {{ error }}
          <button class="btn btn-sm btn-outline" @click="loadNews(true)">重试</button>
        </div>
        <div v-else-if="!newsList.length" class="pm-empty"><i class="fas fa-newspaper"></i> 暂无新闻，点击右上角刷新</div>

        <div v-else class="pm-news-wrap">
          <div v-if="aiCards.length" class="pm-ai-area">
            <div class="pm-ai-hd-row"><i class="fas fa-wand-magic-sparkles"></i> AI 新闻解读
              <span class="pm-ai-hint">基于盘前新闻聚合 · 仅供参考</span></div>
            <div v-for="c in aiCards" :key="c.code" class="pm-ai-card" :class="c.data.rating">
              <div class="pm-ai-hd">
                <span class="pm-ai-name">{{ c.name }}</span>
                <span class="pm-ai-badge" :class="ratingClass(c.data.rating)">{{ ratingText(c.data.rating) }}</span>
                <span class="pm-ai-cache" v-if="c.cached"><i class="fas fa-database"></i> 缓存</span>
              </div>
              <div class="pm-ai-sum"><span class="pm-ai-sum-t">短线影响</span>{{ c.data.summary }}</div>
              <ul class="pm-ai-items">
                <li v-for="(itm, idx) in c.data.items || []" :key="idx">
                  <span class="pm-ai-arrow" :class="arrowClass(itm.impact)">{{ arrowChar(itm.impact) }}</span>
                  <div class="pm-ai-txt">
                    <div class="pm-ai-it-title">{{ itm.title }}</div>
                    <div class="pm-ai-it-meaning">{{ itm.meaning }}</div>
                  </div>
                </li>
              </ul>
            </div>
          </div>
          <div class="pm-news-list">
          <div v-for="(n, i) in newsList" :key="i" class="pm-news-card" data-ctx-touch @contextmenu.prevent="showCtx($event, n)" @pointerdown.right="showCtx($event, n)" :title="n.stockCode ? '右键：跳转K线/AI分析' : undefined">
            <a :href="n.url || '#'" target="_blank" rel="noopener" class="pm-news-title" :title="n.title">{{ n.title }}</a>
            <div class="pm-news-meta">
              <span class="pm-news-stock" v-if="n.stockName" :title="n.stockCode">{{ n.stockName }}</span>
              <span class="pm-news-senti" v-if="n.senti" :class="n.senti.type">{{ n.senti.tag }}</span>
              <span class="pm-news-time" v-if="n.time"><i class="fas fa-clock"></i> {{ n.time }}</span>
              <span class="pm-news-src" v-if="n.source">{{ n.source }}</span>
            </div>
          </div>
          </div>
        </div>
      </main>
    </div>
  </div>

  <!-- 新闻卡片/自选列表右键菜单（跳转K线/AI分析/删除自选） -->
  <Teleport to="body">
    <div v-if="ctxMenu.show" class="pm-ctx-menu" :style="{left: ctxMenu.x + 'px', top: ctxMenu.y + 'px'}" @click="ctxMenu.show = false">
      <div class="ctx-item" @click="copyCode(ctxMenu.stock?.stockCode)"><i class="fas fa-layer-group"></i> 复制代码</div>
      <div class="ctx-item" v-if="ctxMenu.stock?.stockCode" @click="jumpKline(ctxMenu.stock.stockCode)"><i class="fas fa-chart-line"></i> K线图表</div>
      <div class="ctx-item" v-if="ctxMenu.stock?.stockCode" @click="jumpAnalysis(ctxMenu.stock.stockCode)"><i class="fas fa-robot"></i> AI 分析</div>
      <div class="ctx-item" v-if="ctxMenu.stock?.stockCode" @click="jumpSimilar(ctxMenu.stock.stockCode)"><i class="fas fa-search"></i> 找同类股</div>
      <div class="ctx-item" v-if="ctxMenu.stock?.stockCode" @click="jumpProbe(ctxMenu.stock.stockCode)"><i class="fas fa-clock-rotate-left"></i> 历史回测</div>
      <div class="ctx-item" v-if="ctxMenu.stock?.stockCode" @click="jumpEvolve(ctxMenu.stock.stockCode)"><i class="fas fa-dna"></i> 策略进化</div>
      <div class="ctx-item ctx-danger" v-if="ctxMenu.source === 'fav'" @click="ctxRemoveFav(ctxMenu.stock)"><i class="fas fa-trash"></i> 删除自选</div>
      <div class="ctx-item" v-if="!ctxMenu.stock?.stockCode" :class="{ 'ctx-disabled': true }"><i class="fas fa-info-circle"></i> 无关联股票</div>
    </div>
  </Teleport>
</template>

<script setup>
import { ref, computed, reactive, onMounted, onUnmounted, onDeactivated, onActivated } from 'vue'
import { useRouter } from 'vue-router'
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

// ── 新闻卡片右键菜单 ──
const ctxMenu = ref({ show: false, x: 0, y: 0, stock: null, source: '' })
function showCtx(e, n) {
  const MENU_W = 150, MENU_H = 90, pad = 6
  let x = e.clientX, y = e.clientY
  if (x + MENU_W > window.innerWidth - pad) x = window.innerWidth - MENU_W - pad
  if (y + MENU_H > window.innerHeight - pad) y = window.innerHeight - MENU_H - pad
  ctxMenu.value = { show: true, x: Math.max(pad, x), y: Math.max(pad, y), stock: n, source: 'news' }
  fitMenuSoon(() => document.querySelector('.pm-ctx-menu'))
}
// 左侧自选列表右键（K线/AI分析/删除自选）
function showStockCtx(e, it) {
  const MENU_W = 150, MENU_H = 120, pad = 6
  let x = e.clientX, y = e.clientY
  if (x + MENU_W > window.innerWidth - pad) x = window.innerWidth - MENU_W - pad
  if (y + MENU_H > window.innerHeight - pad) y = window.innerHeight - MENU_H - pad
  ctxMenu.value = { show: true, x: Math.max(pad, x), y: Math.max(pad, y), stock: { stockCode: it.code, name: it.name }, source: 'fav' }
  fitMenuSoon(() => document.querySelector('.pm-ctx-menu'))
}
async function ctxRemoveFav(stock) {
  ctxMenu.value.show = false
  const code = stock?.stockCode
  if (!code) return
  const name = stock?.name || code
  if (!confirm(`确定从自选中删除「${name}」？`)) return
  const r = await favoritesStore.remove(code)
  if (r.error) { showToast(r.error, 'error') } else {
    showToast(`已删除 ${name}`, 'success')
    await favoritesStore.load()
    await loadNews(false)  // 刷新聚合列表
  }
}
function jumpKline(code) { if (code) router.push({ path: '/kline', query: { code } }) }
function jumpAnalysis(code) { if (code) router.push({ path: '/analysis', query: { code } }) }
function jumpSimilar(code) { if (code) router.push({ path: '/similar', query: { code } }) }   // U245
function jumpProbe(code) { if (code) router.push({ path: '/similar', query: { code, mode: 'probe' } }) }   // U246
function jumpEvolve(code) { if (code) router.push({ path: '/evolve', query: { code } }) }   // T320
function _pmCtxClose() { ctxMenu.value.show = false }
function _pmDocCtxMenu() { ctxMenu.value.show = false }
onMounted(() => { document.addEventListener('click', _pmCtxClose); document.addEventListener('contextmenu', _pmDocCtxMenu, true) })
onUnmounted(() => { document.removeEventListener('click', _pmCtxClose); document.removeEventListener('contextmenu', _pmDocCtxMenu, true) })
import api, { showToast } from '../api'
import { fmtShort, nowStr } from '../utils/format'
import { friendlyErr } from '../utils/errmsg'
import { useFavoritesStore } from '../stores/favorites'
import { useScrollRestore } from '../composables/useScrollRestore'
import { fitMenuSoon } from '../utils/ctxAnchor'
const favoritesStore = useFavoritesStore()
const pmMainRef = ref(null)
useScrollRestore(pmMainRef)

const items = ref([])       // [{code,name,count,news:[{title,time,source,url,senti}]}]
const updated = ref('')
const stale = ref(false)    // 后端返回 stale:true = 先行返回旧缓存，后台聚合更新中
const loading = ref(false)
const error = ref('')
const curCode = ref('')     // '' = 全部
let timer = null

const totalCount = computed(() => items.value.reduce((s, it) => s + (it.count || 0), 0))

// 过滤后的新闻流（全部或单股），统一带股票名
const newsList = computed(() => {
  const list = []
  for (const it of items.value) {
    if (curCode.value && it.code !== curCode.value) continue
    for (const n of (it.news || [])) {
      list.push({ ...n, stockCode: it.code, stockName: it.name || shortCode(it.code) })
    }
  }
  // 按时间倒序（字符串时间 YYYY-MM-DD HH:MM:SS 可直接比）
  return list.sort((a, b) => String(b.time || '').localeCompare(String(a.time || '')))
})

function shortCode(c) { return String(c || '').replace(/^(sh|sz|bj)/, '') }

// DM-111：刷新按钮入口——静默刷新（loading）中点击给明确反馈，不 silent 失败
function refreshNow() {
  if (loading.value) {
    showToast('正在获取最新新闻，稍候自动更新', 'info')
    return
  }
  loadNews(true)
}

// ═══ AI 解读记录与去重（DM-111）═══
const AI_RECORDS_KEY = 'ai_records'
function readAiRecords() { try { return JSON.parse(localStorage.getItem(AI_RECORDS_KEY) || '{}') } catch (e) { return {} } }
function writeAiRecord(code, rec) { try { const r = readAiRecords(); r[code] = rec; localStorage.setItem(AI_RECORDS_KEY, JSON.stringify(r)) } catch (e) {} }
// 每只股票最新新闻时间（做新闻指纹：有变化才需重新解读）
function newsTimeOf(code) {
  const it = items.value.find(x => x.code === code)
  const arr = (it && it.news) || []
  return arr.length ? String(arr[0].time || '') : ''
}
// 初始化解读状态：记录命中且新闻未变 → 已解读（done），未解读的排前面
function initAiStates() {
  const recs = readAiRecords()
  for (const it of items.value) {
    const rec = recs[it.code]
    const nt = newsTimeOf(it.code)
    if (rec && rec.newsTime && rec.newsTime === nt && nt) {
      const cached = readAiCache(it.code)
      aiMap[it.code] = {
        status: 'done',
        data: cached || { rating: rec.rating || 'neutral', summary: '（已解读）', items: [] },
        cached: true,
        recAt: rec.at || 0
      }
    }
  }
}
// 排序：未解读在前（保持原顺序），已解读在后
const sortedItems = computed(() => {
  const arr = [...items.value]
  arr.sort((a, b) => {
    const aDone = aiMap[a.code] && aiMap[a.code].status === 'done'
    const bDone = aiMap[b.code] && aiMap[b.code].status === 'done'
    if (aDone !== bDone) return aDone ? 1 : -1
    return 0
  })
  return arr
})
function fmtClock(ts) {
  if (!ts) return ''
  const d = new Date(ts)
  const p = n => (n < 10 ? '0' + n : String(n))
  return p(d.getHours()) + ':' + p(d.getMinutes())
}

async function loadNews(force = false) {
  if (loading.value && !force) return
  loading.value = true
  error.value = ''
  try {
    const d = await api('/api/news/premarket' + (force ? '?force=1' : ''), { cache: 'no-store' })
    if (d.error) { error.value = d.error }
    else {
      items.value = d.items || []
      initAiStates()
      updated.value = d.updated || fmtShort(nowStr())
      stale.value = !!d.stale   // 旧缓存先行：updated 旁标注"后台更新中"，下次刷新拿到新数据自动消失
      if (d.message && !d.items.length) error.value = d.message
      restoreAiCache()  // 刷新/重进后自动恢复已解读缓存（不覆盖进行中/已完成状态）
      // DM-111：force 手动刷新完成给明确反馈（force 重新聚合需 5-12s，用户等待期间需要收尾提示）
      if (force) showToast('新闻已更新：' + (d.items ? d.items.length : 0) + ' 只自选', 'success')
    }
  } catch (e) {
    error.value = '新闻获取失败：' + friendlyErr(e)
  } finally {
    loading.value = false
  }
}

// 从本地缓存恢复已解读结果：AI_CACHE_TTL(24h) 内的解读刷新页面直接显示，不用重新点解读
function restoreAiCache() {
  for (const it of items.value) {
    if (!it.code) continue
    const st = aiMap[it.code]
    if (st && st.status !== 'idle') continue   // 正在分析中/已完成的保持现状，不被缓存覆盖
    const d = readAiCache(it.code)
    if (d) aiMap[it.code] = { status: 'done', data: d, cached: true }
  }
}

// ---------- AI 新闻解读 ----------
// AI 解读结果本地缓存 24h（盘前场景"当天解读一次即可"）：刷新/重进页面自动恢复，不重复解析
// T344（2026-11-05）：24h → 30min，与后端 `news._AI_CACHE_TTL = 30*60` 对齐。
//   病灶：后端 `/api/news/premarket/analyze` 的缓存判据是「新闻指纹 `_news_key`（最新一条新闻时间）+30 分钟」——
//   新闻一变就重算。但前端这里是 **24 小时 + 只按 code** 的本地缓存，命中就直接 return、
//   **根本不发请求** ⇒ 后端的新鲜度校验被完全短路：今天 09:00 解读的结果，15:00（新闻已更新）
//   甚至明天 08:50 还在显示，用户看到的是「针对旧新闻的解读」。
//   修法：① TTL 降到 30 分钟；② key 并入日期（跨自然日必然失效，见 _pmAiKey）。
const AI_CACHE_TTL = 30 * 60 * 1000
const aiMap = reactive({})            // code -> { status:'idle'|'loading'|'done'|'error', data, cached }
const aiBatch = reactive({ total: 0, done: 0 })
const aiRunning = ref(false)

const RATING_TEXT = { buy: '利好', sell: '利空', neutral: '中性' }
const ratingText = r => RATING_TEXT[r] || '中性'
const ratingClass = r => (r === 'buy' || r === 'sell') ? r : 'neutral'
const aiState = code => aiMap[code] || { status: 'idle' }

// 解读结果缓存：v2 key（旧版无版本号缓存曾写入"中性+错误文案"污染数据，v2 一次性失效）
// T224：合法性判据由「中文文案清单」升为「结构化 ok 标记」——后端 done 帧带 `ok:true`、
// 错误帧带 `kind`（不落缓存），缓存读时判结构而非文案（后端改文案不再导致过滤静默失效）。
// T344：缓存 key 并入自然日 —— 跨天必定失效（旧格式 `pm_ai_v2_<code>` 由下方清理逻辑回收）
function _pmAiKey(code) {
  const d = new Date()
  const ymd = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0')
  return `pm_ai_v2_${ymd}_${code}`
}

function readAiCache(code) {
  try {
    const _k = _pmAiKey(code)
    const raw = localStorage.getItem(_k)
    if (!raw) return null
    const o = JSON.parse(raw)
    if (!o || Date.now() - o.time > AI_CACHE_TTL) { localStorage.removeItem(_k); return null }
    const d = o.data || null
    // 合法性校验：必须是完整解读结构（rating 合法 + 产出方显式声明的 ok 标记），防污染缓存复活
    if (!d || !d.rating || !['buy', 'sell', 'neutral'].includes(d.rating)) return null
    if (d.ok !== true) { localStorage.removeItem(_k); return null }
    return d
  } catch { return null }
}
function writeAiCache(code, data) {
  try { localStorage.setItem(_pmAiKey(code), JSON.stringify({ time: Date.now(), data })) } catch { /* 忽略 */ }
}

// 一次性清理旧版无版本号缓存（可能含"中性+错误文案"污染数据），新代码走 v2 key
// T344：同时回收「v2 但非今日」的 key —— 旧格式 `pm_ai_v2_<code>`（无日期段）与非当天的
//   `pm_ai_v2_<yyyy-mm-dd>_<code>` 都不该留（占空间且永不再命中）。
try {
  const stale = []
  const _d = new Date()
  const _ymd = _d.getFullYear() + '-' + String(_d.getMonth() + 1).padStart(2, '0') + '-' + String(_d.getDate()).padStart(2, '0')
  const _todayPrefix = 'pm_ai_v2_' + _ymd + '_'
  for (let i = 0; i < localStorage.length; i++) {
    const k = localStorage.key(i)
    if (!k) continue
    if (!k.startsWith('pm_ai_')) continue
    if (!k.startsWith('pm_ai_v2_')) { stale.push(k); continue }   // 无版本号的老缓存
    if (!k.startsWith(_todayPrefix)) stale.push(k)                // 旧格式或非当天
  }
  stale.forEach(k => localStorage.removeItem(k))
  if (stale.length) console.info('[盘前解读] 清理过期 AI 解读缓存', stale.length, '条')
} catch { /* 忽略 */ }

async function analyzeOne(code, name) {
  if (!code || aiState(code).status === 'loading') return
  const cached = readAiCache(code)
  if (cached) { aiMap[code] = { status: 'done', data: cached, cached: true }; return }
  aiMap[code] = { status: 'loading', data: null, cached: false, think: '', streamText: '' }
  // DM-111：SSE 流式——悬浮条显示 AI 思考过程、解读区显示流式正文；失败自动重试 1 次
  let lastErr = ''
  for (let attempt = 0; attempt <= 1; attempt++) {
    try {
      // DM-111：SSE 流式加 90s 超时兜底——后端挂起不响应时防永久 loading
      const _ac = new AbortController()
      const _at = setTimeout(() => _ac.abort(), 90000)
      const res = await fetch('/api/news/premarket/analyze', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code, name: name || '' }),
        signal: _ac.signal
      })
      clearTimeout(_at)
      // DM-122：读 body 的 error 字段——后端此端点错误已带 4xx（news.py 缺 code → 400），
      // 原写法只抛 `HTTP 400`，用户看不到真实原因。与 stores/analysis.js 的流式错误判断对齐。
      if (!res.ok) {
        const d = await res.json().catch(() => ({}))
        throw new Error(d.error || `HTTP ${res.status}`)
      }
      const reader = res.body.getReader()
      const dec = new TextDecoder()
      let buf = ''
      let doneData = null
      while (true) {
        const { done, value } = await reader.read()
        if (done) break
        buf += dec.decode(value, { stream: true })
        let bi
        while ((bi = buf.indexOf('\n\n')) >= 0) {
          const ev = buf.slice(0, bi); buf = buf.slice(bi + 2)
          const line = ev.split('\n').find(l => l.startsWith('data: '))
          if (!line) continue
          let msg = {}
          try { msg = JSON.parse(line.slice(6)) } catch (e) { continue }
          if (msg.type === 'status') { aiMap[code].think = msg.content }
          else if (msg.type === 'thinking') { aiMap[code].think += msg.content }
          else if (msg.type === 'stream') { aiMap[code].streamText += msg.content }
          else if (msg.type === 'done') { doneData = msg.data }
          else if (msg.type === 'error') { throw new Error(msg.content) }
        }
      }
      if (doneData) {
        writeAiCache(code, doneData)
        // DM-111：记录解读时间 + 当时新闻指纹（新新闻出现即重新解读）
        writeAiRecord(code, { at: Date.now(), newsTime: newsTimeOf(code), rating: doneData.rating || 'neutral' })
        aiMap[code] = { status: 'done', data: doneData, cached: false, recAt: Date.now() }
        return
      }
      throw new Error('连接中断')
    } catch (e) {
      lastErr = friendlyErr(e, '未知错误')
      if (attempt === 0) { aiMap[code].think = '重试中...'; await new Promise(r => setTimeout(r, 1000)) }
    }
  }
  aiMap[code] = { status: 'error', data: null, cached: false, errMsg: '解读失败：' + lastErr }
}

async function analyzeAll() {
  if (aiRunning.value) return
  // DM-111：批量只解读未解读的（记录命中且新闻未变 = 已解读，跳过）
  const recs = readAiRecords()
  const list = sortedItems.value.filter(it => {
    if (!it.code) return false
    if (aiMap[it.code] && aiMap[it.code].status === 'done') return false
    const rec = recs[it.code]
    if (rec && rec.newsTime && rec.newsTime === newsTimeOf(it.code)) return false
    return true
  })
  if (!list.length) { showToast('所有股票都已解读，无需重复解读', 'info'); return }
  aiRunning.value = true
  aiBatch.total = list.length
  aiBatch.done = 0
  let idx = 0
  const worker = async () => {
    while (idx < list.length) {
      const it = list[idx++]
      await analyzeOne(it.code, it.name || shortCode(it.code))
      aiBatch.done++
    }
  }
  await Promise.all([worker(), worker()])   // 并发 2
  aiRunning.value = false
  const ok = list.filter(it => aiMap[it.code] && aiMap[it.code].status === 'done').length
  const fail = list.length - ok
  showToast(`AI 解读完成：${ok} 只成功${fail ? '，' + fail + ' 只失败' : ''}`, fail ? 'warning' : 'success')
}

// 顶部批量按钮 title：悬停即见预估时长（运行中显示进度 + 预估）
const aiAllTitle = computed(() => {
  const n = items.value.filter(it => it.code).length
  if (!n) return 'AI 解读全部'
  const estMin = Math.max(1, Math.ceil(n / 2))
  return aiRunning.value
    ? `正在解读 ${aiBatch.done}/${aiBatch.total}，每只需 30-60 秒，共约 ${estMin} 分钟`
    : `每只需 30-60 秒，共约 ${estMin} 分钟`
})

const arrowChar = impact => {
  const s = String(impact || '').toLowerCase()
  if (/up|positive|利好|升|涨|↑/.test(s)) return '↑'
  if (/down|negative|利空|跌|降|↓/.test(s)) return '↓'
  return '→'
}
const arrowClass = impact => {
  const s = String(impact || '').toLowerCase()
  if (/up|positive|利好|升|涨|↑/.test(s)) return 'up'
  if (/down|negative|利空|跌|降|↓/.test(s)) return 'down'
  return 'flat'
}

// 当前筛选（或全部）已解读股票的完整卡片
const aiCards = computed(() => {
  const out = []
  const push = code => {
    const st = aiMap[code]
    if (!st || st.status !== 'done' || !st.data) return
    const it = items.value.find(x => x.code === code)
    out.push({ code, name: (it && it.name) || shortCode(code), data: st.data, cached: st.cached })
  }
  if (curCode.value) push(curCode.value)
  else for (const it of items.value) push(it.code)
  return out
})

onMounted(() => {
  loadNews()
  // 5 分钟静默刷新（页面可见时）
  timer = setInterval(() => { if (document.visibilityState === 'visible') loadNews() }, 300000)
})
// DM-078：keep-alive 切走时停定时器，切回时恢复（避免缓存页后台空转）
onDeactivated(() => { if (timer) { clearInterval(timer); timer = null } })
onActivated(() => {
  if (!timer) timer = setInterval(() => { if (document.visibilityState === 'visible') loadNews() }, 300000)
})
onUnmounted(() => { if (timer) clearInterval(timer) })
</script>

<style scoped>
.pm-layout { display: flex; flex-direction: column; height: 100%; min-height: 0; }
.pm-header { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 10px 18px; flex-shrink: 0; border-bottom: 1px solid var(--glass-border); background: rgba(255,255,255,.6); }
.pm-title { display: flex; align-items: center; gap: 8px; font-size: 15px; font-weight: 700; color: var(--text); }
.pm-title i { color: var(--primary); }
.pm-sub { font-size: 11px; font-weight: 400; color: var(--text3); }
.pm-actions { display: flex; align-items: center; gap: 10px; }
.pm-updated, .pm-count { font-size: 11px; color: var(--text2); display: inline-flex; align-items: center; gap: 4px; }
.pm-stale { color: #d97706; font-weight: 600; margin-left: 2px; }
.pm-updated i, .pm-count i { color: var(--primary); font-size: 10px; }
.pm-body { display: flex; flex: 1; min-height: 0; }
.pm-sidebar { width: 240px; flex-shrink: 0; border-right: 1px solid var(--glass-border); background: rgba(255,255,255,.5); display: flex; flex-direction: column; min-height: 0; }
.pm-side-hd { padding: 10px 14px 6px; font-size: 12px; font-weight: 700; color: var(--text2); display: flex; align-items: center; gap: 6px; }
.pm-side-hd i { color: var(--primary); }
.pm-side-n { background: var(--bg); border-radius: 8px; padding: 0 6px; font-size: 10px; }
.pm-stock-list { flex: 1; overflow-y: auto; padding: 0 8px 8px; }
.pm-stock { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 7px 10px; border-radius: 8px; cursor: pointer; font-size: 12px; color: var(--text2); margin-bottom: 2px; transition: all .15s; }
.pm-stock:hover { background: rgba(77,107,254,.08); color: var(--primary); }
.pm-stock.on { background: linear-gradient(135deg, rgba(77,107,254,.14), rgba(125,155,255,.10)); color: var(--primary); font-weight: 600; }
.pm-stock-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.pm-stock-count { background: rgba(77,107,254,.10); color: var(--primary); border-radius: 8px; padding: 0 7px; font-size: 10px; font-weight: 600; flex-shrink: 0; }
.pm-stock-count.pm-zero { background: var(--bg); color: var(--text3); }
.pm-side-empty { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 8px; color: var(--text3); font-size: 12px; text-align: center; }
.pm-side-empty i { font-size: 30px; opacity: .25; }
.pm-main { flex: 1; min-width: 0; overflow-y: auto; padding: 12px 16px 24px; }
.pm-error, .pm-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 60px 0; color: var(--text3); font-size: 13px; }
.pm-error i, .pm-empty i { font-size: 30px; opacity: .3; color: var(--primary); }

/* ---------- 骨架屏（参考 MarketView .mkt-sk shimmer 模式） ---------- */
.pm-sk { display: inline-block; border-radius: 6px; background: linear-gradient(100deg, rgba(226,232,240,.55) 30%, rgba(241,245,249,.95) 50%, rgba(226,232,240,.55) 70%); background-size: 200% 100%; animation: pmShimmer 1.3s infinite; }
@keyframes pmShimmer { from { background-position: 200% 0 } to { background-position: -200% 0 } }
@media (prefers-reduced-motion: reduce) { .pm-sk { animation: none } }
.pm-sk-row { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 7px 10px; margin-bottom: 2px; }
.sk-name { height: 12px; width: 58%; }
.sk-count { height: 14px; width: 28px; border-radius: 8px; }
.pm-skeleton { display: flex; flex-direction: column; gap: 8px; }
.pm-sk-card { background: rgba(255,255,255,.92); border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px; display: flex; flex-direction: column; gap: 10px; }
.sk-title { height: 14px; border-radius: 5px; }
.pm-sk-meta { display: flex; align-items: center; gap: 8px; }
.sk-tag { height: 12px; width: 44px; }
.sk-time { height: 12px; width: 88px; }
.sk-src { height: 12px; width: 56px; }
.pm-news-list { display: flex; flex-direction: column; gap: 8px; }
.pm-news-card { background: rgba(255,255,255,.92); border: 1px solid var(--border); border-radius: 10px; padding: 10px 14px; transition: all .15s; }
.pm-news-card:hover { border-color: rgba(77,107,254,.4); box-shadow: 0 4px 14px rgba(77,107,254,.10); }
.pm-news-title { font-size: 13.5px; font-weight: 600; color: var(--text); text-decoration: none; line-height: 1.5; display: block; }
.pm-news-title:hover { color: var(--primary); }
.pm-news-meta { display: flex; align-items: center; gap: 8px; margin-top: 6px; flex-wrap: wrap; }
.pm-news-stock { font-size: 11px; font-weight: 600; color: var(--primary); background: rgba(77,107,254,.08); border: 1px solid rgba(77,107,254,.2); border-radius: 6px; padding: 1px 7px; }
.pm-news-senti { font-size: 10px; font-weight: 700; border-radius: 6px; padding: 1px 7px; }
.pm-news-senti.buy { background: rgba(220,38,38,.1); color: #dc2626; }
.pm-news-senti.sell { background: rgba(34,197,94,.1); color: var(--fall); }
.pm-news-senti.neutral { background: var(--bg); color: var(--text3); }
.pm-news-time { font-size: 11px; color: var(--text3); display: inline-flex; align-items: center; gap: 4px; }
.pm-news-src { font-size: 10px; color: var(--text3); background: var(--bg); padding: 1px 6px; border-radius: 6px; }
/* ---------- AI 解读 ---------- */
.btn-ai { background: linear-gradient(135deg, #7c3aed, #4f46e5); color: #fff; border-color: transparent; }
.btn-ai:hover:not(:disabled) { filter: brightness(1.12); }
.btn-ai:disabled { opacity: .55; cursor: not-allowed; }
.pm-fade-enter-active, .pm-fade-leave-active { transition: opacity .25s; }
.pm-fade-enter-from, .pm-fade-leave-to { opacity: 0; }
.pm-stock-op { display: flex; align-items: center; gap: 6px; }
/* DM-111：解读中按钮旁悬浮小条 */
.pm-ai-think-tip { font-size: 10px; color: #7c3aed; background: rgba(124,58,237,.1); border: 1px solid rgba(124,58,237,.25); border-radius: 999px; padding: 1px 8px; white-space: nowrap; animation: pmThinkPulse 1.6s ease-in-out infinite; }
@keyframes pmThinkPulse { 0%,100% { opacity: .7 } 50% { opacity: 1 } }
.pm-ai-btn { width: 24px; height: 24px; border: none; border-radius: 7px; cursor: pointer; display: inline-flex; align-items: center; justify-content: center; font-size: 10px; background: rgba(124,58,237,.12); color: #7c3aed; transition: all .15s; flex-shrink: 0; }
.pm-ai-btn:hover:not(:disabled) { background: rgba(124,58,237,.22); transform: scale(1.05); }
.pm-ai-btn:disabled { opacity: .5; cursor: wait; }
.pm-ai-btn.done { background: #7c3aed; color: #fff; }
.pm-ai-btn.error { background: rgba(107,114,128,.15); color: var(--text3); }
.pm-stock-ai { margin: 0 0 4px 8px; padding: 6px 8px; border-radius: 8px; background: rgba(124,58,237,.07); border: 1px dashed rgba(124,58,237,.28); display: flex; align-items: center; gap: 6px; font-size: 11px; color: var(--text2); }
.pm-ai-at { font-size: 9.5px; color: #9ca3af; margin-left: auto; white-space: nowrap; font-variant-numeric: tabular-nums; }
.pm-ai-lite { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.pm-stock-ai-err { background: var(--bg); border-color: var(--border); color: var(--text3); font-style: italic; }
.pm-stock-ai-loading { background: rgba(124,58,237,.07); border-color: rgba(124,58,237,.28); color: #7c3aed; font-size: 10.5px; min-height: 20px; }
/* DM-111：单行跑马灯——流式内容左滚显示，不递增占空间 */
.pm-ai-marquee { flex: 1; min-width: 0; overflow: hidden; white-space: nowrap; }
.pm-ai-marquee > span { display: inline-block; padding-left: 100%; animation: pmMarquee 14s linear infinite; }
@keyframes pmMarquee { 0% { transform: translateX(0) } 100% { transform: translateX(-100%) } }
.pm-stock-ai-loading i { font-size: 10px; flex-shrink: 0; }
.pm-ai-badge { display: inline-flex; align-items: center; font-size: 10px; font-weight: 700; color: #fff; border-radius: 6px; padding: 1px 7px; line-height: 1.5; flex-shrink: 0; }
.pm-ai-badge.buy { background: #dc2626; }
.pm-ai-badge.sell { background: #16a34a; }
.pm-ai-badge.neutral { background: #6b7280; }
.pm-news-wrap { display: flex; flex-direction: column; gap: 12px; }
.pm-ai-area { display: flex; flex-direction: column; gap: 10px; }
.pm-ai-hd-row { display: flex; align-items: center; gap: 6px; font-size: 13px; font-weight: 700; color: var(--text); }
.pm-ai-hd-row i { color: #7c3aed; }
.pm-ai-hint { font-size: 11px; font-weight: 400; color: var(--text3); }
.pm-ai-card { background: #fff; border: 1px solid var(--border); border-left: 3px solid #6b7280; border-radius: 10px; padding: 12px 14px; box-shadow: 0 4px 14px rgba(0,0,0,.05); }
.pm-ai-card.buy { border-left-color: #dc2626; }
.pm-ai-card.sell { border-left-color: #16a34a; }
.pm-ai-hd { display: flex; align-items: center; gap: 8px; }
.pm-ai-name { font-size: 13px; font-weight: 700; color: var(--text); }
.pm-ai-cache { font-size: 10px; color: var(--text3); background: var(--bg); border-radius: 6px; padding: 1px 6px; display: inline-flex; align-items: center; gap: 3px; }
.pm-ai-sum { margin-top: 8px; font-size: 12.5px; color: var(--text2); line-height: 1.6; background: var(--bg); border-radius: 8px; padding: 6px 10px; }
.pm-ai-sum-t { font-size: 10px; font-weight: 700; color: #7c3aed; background: rgba(124,58,237,.1); border-radius: 5px; padding: 0 6px; margin-right: 6px; }
.pm-ai-items { list-style: none; margin: 10px 0 0; padding: 0; display: flex; flex-direction: column; gap: 8px; }
.pm-ai-items li { display: flex; gap: 8px; align-items: flex-start; }
.pm-ai-arrow { flex-shrink: 0; width: 20px; height: 20px; border-radius: 6px; display: inline-flex; align-items: center; justify-content: center; font-size: 12px; font-weight: 700; margin-top: 1px; }
.pm-ai-arrow.up { background: rgba(220,38,38,.12); color: #dc2626; }
.pm-ai-arrow.down { background: rgba(22,163,74,.12); color: #16a34a; }
.pm-ai-arrow.flat { background: var(--bg); color: var(--text3); }
.pm-ai-txt { flex: 1; min-width: 0; }
.pm-ai-it-title { font-size: 12.5px; font-weight: 600; color: var(--text); }
.pm-ai-it-meaning { font-size: 11.5px; color: var(--text2); margin-top: 2px; line-height: 1.55; }
@media (max-width: 640px) {
  .pm-sidebar { width: 130px; }
  .pm-sub { display: none; }
  .pm-updated { display: none; }
}
</style>

<!-- 新闻右键菜单全局样式（Teleport 到 body，不继承 scoped） -->
<style>
.pm-ctx-menu { position: fixed; z-index: 9999; background: #fff; backdrop-filter: blur(16px); border: 1px solid #e6e9f2; border-radius: 10px; box-shadow: 0 8px 24px rgba(0,0,0,.12); padding: 4px 0; min-width: 150px; }
.pm-ctx-menu .ctx-item { padding: 6px 14px; font-size: 12px; cursor: pointer; display: flex; align-items: center; gap: 8px; color: #1e293b; }
.pm-ctx-menu .ctx-item:hover { background: rgba(77,107,254,.08); color: #4d6bfe; }
.pm-ctx-menu .ctx-item i { width: 16px; text-align: center; color: #1e293b; }
.pm-ctx-menu .ctx-item.ctx-disabled { color: #9ca3af; cursor: default; }
.pm-ctx-menu .ctx-item.ctx-disabled:hover { background: transparent; color: #9ca3af; }
.pm-ctx-menu .ctx-item.ctx-danger { color: #dc2626; }
.pm-ctx-menu .ctx-item.ctx-danger:hover { background: rgba(220,38,38,.08); color: #dc2626; }
</style>

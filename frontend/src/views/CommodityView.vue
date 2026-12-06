<!-- 大宗商品（重设计 v2，2026-11-21）
     ① 信息分层：列表只留 7 列，其余细节收进右侧详情面板（原来 12 列，1750px 下也挤）。
     ② 刷新不跳行：默认后端顺序；用户点列头排序后锁定 code 顺序，5s 轮询只更新数值不重排。
     ③ 涨跌幅 = 文字 + 方向色 + 随幅度变化的底条；④ 日内区间条（低—高，游标落在现价）；
     ⑤ 30 日 sparkline（后端 spark 字段，复用日K 600s 缓存）；⑥ 内外价差带增值税还原说明；
     ⑦ 详情面板内置迷你分时（选中才拉接口）+ K线/AI 直达；⑧ 无「⋯」按钮：
        行点击→详情、双击→K线、右键→菜单（含 pointerdown.right 兜底，兼容拦截 contextmenu 的油猴脚本）；
     ⑨ 键盘 ↑↓ 切品种 / Enter 看K线 / 聚焦搜索后 Esc 退出。
-->
<template>
  <div class="cmd-page">
    <!-- ── 顶栏 ── -->
    <header class="cmd-head">
      <div class="cmd-title">
        <CommodityIcon code="hf_GC" :size="18" />
        <span>大宗商品</span>
        <span class="cmd-sub">国际 24h · 国内期货 <span v-if="fxRate">· USD/CNY <b>{{ fxRate }}</b></span></span>
      </div>
      <div class="cmd-actions">
        <span class="cmd-updated" v-if="updated">更新 {{ updated.slice(11) }}</span>
        <span class="cmd-live" :class="{ on: autoRefresh }" @click="toggleAuto"
              :title="autoRefresh ? '5 秒自动刷新中，点击暂停' : '已暂停，点击开启'">
          <CmdIcon :name="autoRefresh ? 'live' : 'pause'" :size="13" /> {{ autoRefresh ? '实时' : '已暂停' }}
        </span>
        <button class="cmd-btn" @click="load(true)" :disabled="loading" title="立即刷新">
          <CmdIcon name="refresh" :size="13" :class="{ spinning: loading }" /> 刷新
        </button>
      </div>
    </header>

    <!-- ── 概览条 ── -->
    <section class="cmd-glance" v-if="stats">
      <div class="cg-item">
        <CmdIcon name="scale" :size="13" class="cg-ic" /><span class="cg-k">涨跌</span>
        <span class="cg-v"><b class="up">{{ stats.up }}</b><i>/</i><b class="dn">{{ stats.down }}</b><i v-if="stats.flat">/{{ stats.flat }}</i></span>
      </div>
      <div class="cg-item cg-click" v-if="stats.strongest" @click="selectByCode(stats.strongest.code)" title="点击查看"> 
        <CmdIcon name="up" :size="13" class="cg-ic up" /><span class="cg-k">最强</span>
        <span class="cg-v"><em>{{ stats.strongest.name }}</em><b class="up">{{ fmtPct(stats.strongest.pct) }}</b></span>
      </div>
      <div class="cg-item cg-click" v-if="stats.weakest" @click="selectByCode(stats.weakest.code)" title="点击查看">
        <CmdIcon name="down" :size="13" class="cg-ic dn" /><span class="cg-k">最弱</span>
        <span class="cg-v"><em>{{ stats.weakest.name }}</em><b class="dn">{{ fmtPct(stats.weakest.pct) }}</b></span>
      </div>
      <div class="cg-groups">
        <button v-for="(g, name) in stats.by_group" :key="name" class="cg-g" :class="dirCls(g.avg_pct)"
                :title="`${name}：${g.up} 涨 / ${g.down} 跌（${g.n} 个品种）`"
                @click="toggleGroup(name)">
          <CommodityIcon :group="name" :size="11" /> {{ name }}<b>{{ fmtPct(g.avg_pct) }}</b><i>{{ g.up }}↑{{ g.down }}↓</i>
        </button>
      </div>
    </section>

    <!-- ── 主体：列表 + 详情 ── -->
    <div class="cmd-body">
      <div class="cmd-main">
        <!-- 筛选条 -->
        <div class="cmd-filter">
          <div class="cf-markets"><CmdIcon name="globe" :size="13" class="cf-ic" />
            <button v-for="m in markets" :key="m.v" class="cf-chip" :class="{ on: market === m.v }" @click="market = m.v">{{ m.t }}</button>
          </div>
          <div class="cf-groups"><CmdIcon name="filter" :size="13" class="cf-ic" />
            <button class="cf-chip cf-g" :class="{ on: !group }" @click="group = ''"><CmdIcon name="grid" :size="12" /> 全部分组</button>
            <button v-for="g in groups" :key="g" class="cf-chip cf-g" :class="{ on: group === g }" @click="toggleGroup(g)"><CommodityIcon :group="g" :size="12" /> {{ g }}</button>
          </div>
          <div class="cf-search">
            <CmdIcon name="search" :size="12" class="cf-s-ic" />
            <input ref="searchRef" v-model="search" placeholder="搜索品种 / 代码 / 交易所" @keydown.esc="search = ''" />
            <button v-if="search" class="cf-clear" @click="search = ''" title="清空">×</button>
          </div>
        </div>

        <div v-if="err" class="cmd-err"><CmdIcon name="warn" :size="14" /> {{ err }} <a @click="load(true)">重试</a></div>

        <div class="cmd-table-wrap">
          <table class="cmd-table">
            <thead>
              <tr>
                <th class="col-name" @click="sortBy('name')">品种 <CmdIcon v-if="sortKey==='name'" :name="sortDirIcon" :size="10" /></th>
                <th class="col-mkt">市场</th>
                <th class="num col-price" @click="sortBy('price')">现价 <CmdIcon v-if="sortKey==='price'" :name="sortDirIcon" :size="10" /></th>
                <th class="num col-pct" @click="sortBy('pct')">涨跌幅 <CmdIcon v-if="sortKey==='pct'" :name="sortDirIcon" :size="10" /></th>
                <th class="col-range" title="日内区间：低 → 高，游标为现价位置">日内区间</th>
                <th class="col-spark" title="近 30 个交易日收盘走势">30日</th>
                <th class="num col-prem" title="国内价相对「国际价折算 + 增值税还原」的偏离">内外价差</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="it in rows" :key="it.code" data-ctx-touch
                  :class="{ sel: current && current.code === it.code }"
                  @click="select(it)"
                  @dblclick="goKline(it)"
                  @contextmenu.prevent="openMenu($event, it)"
                  @pointerdown.right="openMenu($event, it)"
                  :title="`${it.name} ${it.unit}｜双击看K线｜右键更多`">
                <td class="col-name">
                  <CommodityIcon :code="it.code" :group="it.group" :size="15" class="row-ic" />
                  <span class="cn-name">{{ it.name }}</span>
                  <span class="cn-meta">{{ it.sym }}</span>
                  <span class="cn-unit">{{ it.unit }}</span>
                </td>
                <td class="col-mkt"><span class="mk" :class="it.market">{{ it.market === 'cn' ? '国内' : '国际' }}</span></td>
                <td class="num col-price">{{ fmt(it.price) }}</td>
                <td class="num col-pct" :class="dirCls(it.pct)">
                  <span class="pct-bar" :class="dirCls(it.pct)" :style="pctBarStyle(it.pct)"></span>
                  <span class="pct-txt">{{ fmtPct(it.pct) }}</span>
                </td>
                <td class="col-range">
                  <span class="rg-track" v-if="it.day_pos != null">
                    <i class="rg-mark" :style="{ left: (it.day_pos * 100).toFixed(1) + '%' }"></i>
                  </span>
                  <span v-else class="rg-na">--</span>
                </td>
                <td class="col-spark">
                  <svg v-if="it.spark && it.spark.length > 1" class="spark" viewBox="0 0 64 22" preserveAspectRatio="none">
                    <polyline :points="sparkPoints(it.spark)" :stroke="sparkColor(it.spark)" />
                  </svg>
                  <!-- 两阶段加载：lite 先出列表时 spark 还没回来 —— 用骨架占位，
                       避免显示 `--` 让人误以为「该品种没有走势数据」 -->
                  <span v-else-if="!sparksLoaded" class="spark-skeleton" title="30日走势加载中…"></span>
                  <span v-else class="rg-na">--</span>
                </td>
                <td class="num col-prem">
                  <span v-if="it.premium_pct != null" class="prem" :class="premCls(it.premium_pct)"
                        :title="`${it.anchor_name} ${it.anchor_price} ${it.anchor_unit} → 折算 ${fmt(it.anchor_fair)} ${it.unit}${it.vat ? '（含 ' + (it.vat * 100).toFixed(0) + '% 增值税还原）' : ''}`">
                    {{ fmtPct(it.premium_pct) }}
                  </span>
                  <span v-else class="rg-na">无锚</span>
                </td>
              </tr>
              <tr v-if="!rows.length && !loading">
                <td colspan="7" class="cmd-empty">
                  <CmdIcon name="inbox" :size="26" />
                  <div>{{ items.length ? '没有匹配的品种（试试清空搜索/分组）' : '暂无数据' }}</div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <div class="cmd-foot">
          <span>{{ rows.length }} / {{ items.length }} 个品种</span>
          <span class="cf-note" v-if="sortKey">已按{{ sortLabel }}排序，刷新时保持顺序（点列头可换向）</span>
          <span class="cf-note" v-else>默认按分组顺序，刷新不跳行</span>
          <span class="cf-keys"><CmdIcon name="kline" :size="11" /> ↑↓ 切换品种 · Enter 看K线 · 双击行 看K线 · 右键 更多</span>
        </div>
      </div>

      <!-- ── 详情面板 ── -->
      <aside class="cmd-side">
        <div v-if="!current" class="side-empty">
          <CmdIcon name="pointer" :size="26" />
          <div>点左侧任一品种</div>
          <div class="side-empty-sub">看现价 / 日内区间 / 内外价差 / 迷你分时</div>
        </div>
        <template v-else>
          <div class="side-hd">
            <div class="sh-row1">
              <CommodityIcon :code="current.code" :group="current.group" :size="20" />
              <span class="sh-name">{{ current.name }}</span>
              <span class="mk" :class="current.market">{{ current.market === 'cn' ? '国内' : '国际' }}</span>
            </div>
            <div class="sh-row2">{{ current.sym }} · {{ current.exchange }} · {{ current.unit }}</div>
          </div>

          <div class="side-price" :class="dirCls(current.pct)">
            <b>{{ fmt(current.price) }}</b>
            <span class="sp-chg">{{ fmtSigned(current.change) }}</span>
            <span class="sp-pct">{{ fmtPct(current.pct) }}</span>
            <span class="sp-base">较{{ current.pct_base === 'settle' ? '昨结' : '前收' }}</span>
          </div>

          <div class="side-kv">
            <div class="kv"><span>今开</span><b>{{ fmt(current.open) }}</b></div>
            <div class="kv"><span>最高</span><b class="up">{{ fmt(current.high) }}</b></div>
            <div class="kv"><span>最低</span><b class="dn">{{ fmt(current.low) }}</b></div>
            <div class="kv"><span>{{ current.pct_base === 'settle' ? '昨结' : '前收' }}</span><b>{{ fmt(current.pct_base === 'settle' ? current.prev_settle : current.prev_close) }}</b></div>
            <div class="kv"><span>成交量</span><b>{{ fmtVol(current.volume) }}</b></div>
            <div class="kv"><span>持仓量</span><b>{{ fmtVol(current.oi) }}</b></div>
          </div>

          <div class="side-block" v-if="current.day_pos != null">
            <div class="sb-hd"><span><CmdIcon name="target" :size="12" class="sb-ic" /> 日内位置</span><em>{{ fmt(current.low) }} — {{ fmt(current.high) }}</em></div>
            <span class="rg-track big">
              <i class="rg-mark" :style="{ left: (current.day_pos * 100).toFixed(1) + '%' }"></i>
            </span>
            <div class="sb-note">游标 = 现价在当日区间中的位置（{{ (current.day_pos * 100).toFixed(0) }}%）</div>
          </div>

          <div class="side-block" v-if="current.anchor_fair != null">
            <div class="sb-hd"><span><CmdIcon name="scale" :size="12" class="sb-ic" /> 内外价差</span><em :class="premCls(current.premium_pct)">{{ fmtPct(current.premium_pct) }}</em></div>
            <div class="prem-line">
              <span>国内 {{ fmt(current.price) }} {{ current.unit }}</span>
              <span>折算 {{ fmt(current.anchor_fair) }} {{ current.unit }}</span>
            </div>
            <div class="sb-note">
              锚：{{ current.anchor_name }} {{ fmt(current.anchor_price) }} {{ current.anchor_unit }}
              <template v-if="current.vat">· 已按 {{ (current.vat * 100).toFixed(0) }}% 增值税还原</template>
            </div>
          </div>
          <div class="side-block" v-else>
            <div class="sb-hd"><span><CmdIcon name="scale" :size="12" class="sb-ic" /> 内外价差</span><em class="mut">无对应国际锚</em></div>
            <div class="sb-note">{{ current.market === 'cn' ? '该品种暂无国际对标合约' : '国际品种本身即为基准价' }}</div>
          </div>

          <div class="side-block">
            <div class="sb-hd"><span><CmdIcon name="spark" :size="12" class="sb-ic" /> 今日分时</span><em v-if="intraday.length">{{ intraday.length }} 点</em></div>
            <div class="mini-chart" v-if="intraday.length > 1">
              <svg viewBox="0 0 240 74" preserveAspectRatio="none">
                <line v-if="intradayBaseLine != null" x1="0" :y1="intradayBaseLine" x2="240" :y2="intradayBaseLine" class="mc-base" />
                <polyline :points="intradayPoints" :stroke="intradayColor" />
              </svg>
              <div class="mc-axis"><span>{{ intraday[0].time }}</span><span>前收 {{ fmt(intradayPrevClose) }}</span><span>{{ intraday[intraday.length - 1].time }}</span></div>
            </div>
            <div class="sb-note" v-else>{{ intradayLoading ? '分时加载中…' : '该品种暂无分时数据' }}</div>
          </div>

          <div class="side-acts">
            <button class="act primary" @click="goKline(current)"><CmdIcon name="chart" :size="13" /> K线图表</button>
            <button class="act" @click="goAnalysis(current)"><CmdIcon name="robot" :size="13" /> AI 分析</button>
            <button class="act" @click="copyCode(current)"><CmdIcon name="layers" :size="13" /> 复制代码</button>
          </div>
        </template>
      </aside>
    </div>

    <!-- ── 右键菜单（位置由 fitMenuSoon 实测夹取，靠下也能完整显示）── -->
    <div v-if="menu.show" class="cmd-ctx" :style="{ left: menu.x + 'px', top: menu.y + 'px' }" @click.self="menu.show = false">
      <div class="cmd-ctx-hd">{{ menu.item?.name }} <span>{{ menu.item?.sym }}</span></div>
      <div class="cmd-ctx-item" @click="goKline(menu.item)"><CmdIcon name="chart" :size="13" /> K线图表</div>
      <div class="cmd-ctx-item" @click="goAnalysis(menu.item)"><CmdIcon name="robot" :size="13" /> AI 分析</div>
      <div class="cmd-ctx-item" @click="copyCode(menu.item)"><CmdIcon name="layers" :size="13" /> 复制代码</div>
      <div class="cmd-ctx-item" @click="copyName(menu.item)"><CmdIcon name="text" :size="13" /> 复制品种名</div>
      <div class="cmd-ctx-sep"></div>
      <div class="cmd-ctx-item" @click="load(true)"><CmdIcon name="refresh" :size="13" /> 刷新数据</div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, onActivated, onDeactivated, watch, nextTick } from 'vue'
import { useRouter } from 'vue-router'
import api, { showToast } from '../api'
import { fitMenuSoon } from '../utils/ctxAnchor'
import CommodityIcon from '../components/commodity/CommodityIcon.vue'
import CmdIcon from '../components/commodity/CmdIcon.vue'

const router = useRouter()

const items = ref([])
const groups = ref([])
const stats = ref(null)
const updated = ref('')
const fxRate = ref('')
const loading = ref(false)
const err = ref('')

const market = ref('')       // '' | 'cn' | 'intl'
const group = ref('')        // '' | 分组名
const search = ref('')
const sortKey = ref('')      // '' = 后端顺序（稳定）
const sortDesc = ref(true)
const lockedOrder = ref(null)  // 用户排序后锁定的 code 顺序，刷新时用它（防跳行）

const current = ref(null)
const intraday = ref([])
const intradayLoading = ref(false)
const intradayPrevClose = ref(null)
const _intradayCache = new Map()   // code -> { ts, points, prev }
const menu = ref({ show: false, x: 0, y: 0, item: null })
const autoRefresh = ref(true)
const searchRef = ref(null)
let timer = null

const markets = [{ v: '', t: '全部' }, { v: 'cn', t: '国内' }, { v: 'intl', t: '国际' }]

// ── 过滤 + 稳定排序 ──
const filtered = computed(() => {
  const q = search.value.trim().toLowerCase()
  return items.value.filter(it => {
    if (market.value && it.market !== market.value) return false
    if (group.value && it.group !== group.value) return false
    if (q) {
      const hay = `${it.name} ${it.sym} ${it.code} ${it.exchange || ''} ${it.group || ''}`.toLowerCase()
      if (!hay.includes(q)) return false
    }
    return true
  })
})

const rows = computed(() => {
  const list = filtered.value
  if (!sortKey.value || !lockedOrder.value) return list
  const idx = new Map(lockedOrder.value.map((c, i) => [c, i]))
  return [...list].sort((a, b) => (idx.has(a.code) ? idx.get(a.code) : 1e6) - (idx.has(b.code) ? idx.get(b.code) : 1e6))
})

const sortLabel = computed(() => ({ name: '名称', price: '现价', pct: '涨跌幅' }[sortKey.value] || ''))
const sortDirIcon = computed(() => (sortDesc.value ? 'down' : 'up'))

const maxAbsPct = computed(() => {
  const m = Math.max(1, ...items.value.map(x => Math.abs(Number(x.pct) || 0)))
  return m
})

// ── 格式化 ──
function fmt(v) {
  if (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) return '--'
  const n = Number(v)
  const abs = Math.abs(n)
  // 按量级定**固定**小数位（保留尾零），保证同一品种的现价/最高/最低/昨结宽度与精度一致
  const digits = abs >= 1000 ? 1 : abs >= 100 ? 2 : 3
  return n.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits })
}
function fmtSigned(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '--'
  const n = Number(v)
  return (n > 0 ? '+' : '') + n.toFixed(Math.abs(n) < 10 ? 3 : 2)
}
function fmtPct(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '--'
  const n = Number(v)
  return (n > 0 ? '+' : '') + n.toFixed(2) + '%'
}
function fmtVol(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return '--'
  const n = Number(v)
  if (n >= 1e8) return (n / 1e8).toFixed(2) + ' 亿'
  if (n >= 1e4) return (n / 1e4).toFixed(1) + ' 万'
  return String(Math.round(n))
}
function dirCls(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return 'flat'
  const n = Number(v)
  return n > 0 ? 'up' : n < 0 ? 'dn' : 'flat'
}
function premCls(v) {
  if (v === null || v === undefined) return 'flat'
  return Number(v) >= 0 ? 'up' : 'dn'
}

// ── 可视化 ──
function pctBarStyle(v) {
  const w = Math.min(100, (Math.abs(Number(v) || 0) / maxAbsPct.value) * 100)
  return { width: w.toFixed(1) + '%' }
}
function sparkPoints(arr) {
  if (!arr || arr.length < 2) return ''
  const w = 64, h = 22, pad = 1.5
  const min = Math.min(...arr), max = Math.max(...arr)
  const span = (max - min) || 1
  return arr.map((v, i) => {
    const x = (i / (arr.length - 1)) * w
    const y = pad + (h - pad * 2) * (1 - (v - min) / span)
    return `${x.toFixed(1)},${y.toFixed(1)}`
  }).join(' ')
}
function sparkColor(arr) {
  if (!arr || arr.length < 2) return 'var(--text3)'
  return arr[arr.length - 1] >= arr[0] ? 'var(--rise)' : 'var(--fall)'
}

// ── 分时（详情面板）──
const intradayPoints = computed(() => {
  const pts = intraday.value
  if (pts.length < 2) return ''
  const w = 240, h = 74, pad = 3
  const prices = pts.map(p => Number(p.price)).filter(n => !Number.isNaN(n))
  let min = Math.min(...prices), max = Math.max(...prices)
  const base = Number(intradayPrevClose.value)
  if (!Number.isNaN(base) && base > 0) { min = Math.min(min, base); max = Math.max(max, base) }
  const span = (max - min) || 1
  return pts.map((p, i) => {
    const x = (i / (pts.length - 1)) * w
    const y = pad + (h - pad * 2) * (1 - (Number(p.price) - min) / span)
    return `${x.toFixed(1)},${y.toFixed(1)}`
  }).join(' ')
})
const intradayBaseLine = computed(() => {
  const pts = intraday.value
  const base = Number(intradayPrevClose.value)
  if (pts.length < 2 || Number.isNaN(base) || base <= 0) return null
  const prices = pts.map(p => Number(p.price)).filter(n => !Number.isNaN(n))
  let min = Math.min(...prices, base), max = Math.max(...prices, base)
  const span = (max - min) || 1
  const h = 74, pad = 3
  return (pad + (h - pad * 2) * (1 - (base - min) / span)).toFixed(1)
})
const intradayColor = computed(() => {
  const pts = intraday.value
  if (pts.length < 2) return 'var(--text3)'
  const base = Number(intradayPrevClose.value)
  const last = Number(pts[pts.length - 1].price)
  if (Number.isNaN(base) || base <= 0) return 'var(--primary)'
  return last >= base ? 'var(--rise)' : 'var(--fall)'
})

async function loadIntraday(it) {
  if (!it) return
  const code = it.code
  const hit = _intradayCache.get(code)
  if (hit && Date.now() - hit.ts < 60000) {
    intraday.value = hit.points
    intradayPrevClose.value = hit.prev
    return
  }
  intradayLoading.value = true
  intraday.value = []
  intradayPrevClose.value = null
  try {
    const d = await api(`/api/commodity/intraday?code=${encodeURIComponent(code)}`, { timeout: 20000 })
    if (current.value && current.value.code !== code) return   // 期间切了品种
    if (d && !d.error) {
      const pts = d.points || []
      intraday.value = pts
      intradayPrevClose.value = d.prev_close
      _intradayCache.set(code, { ts: Date.now(), points: pts, prev: d.prev_close })
    }
  } catch (e) { /* 分时失败不影响主信息 */ } finally {
    intradayLoading.value = false
  }
}

// ── 数据加载（两阶段：先轻量出列表，再补 spark）──
function applySnapshot(d) {
  items.value = d.items || []
  groups.value = d.groups || []
  stats.value = d.stats || null
  updated.value = d.updated || ''
  fxRate.value = d.fx_usdcny || ''
  if (current.value) {
    const cur = items.value.find(x => x.code === current.value.code)
    if (cur) current.value = cur
  }
}

let _sparkBusy = false
const sparksLoaded = ref(false)
async function loadSparks() {
  if (_sparkBusy) return
  _sparkBusy = true
  try {
    const d = await api('/api/commodity/list', { timeout: 90000 })
    if (d && !d.error && Array.isArray(d.items)) {
      const m = new Map(d.items.map(x => [x.code, x.spark || []]))
      items.value = items.value.map(x => (m.has(x.code) ? { ...x, spark: m.get(x.code) } : x))
      if (current.value) {
        const cur = items.value.find(x => x.code === current.value.code)
        if (cur) current.value = cur
      }
      sparksLoaded.value = true
    }
  } catch (e) { /* spark 失败静默：列表本身不受影响 */ } finally {
    _sparkBusy = false
  }
}

async function load(force = false) {
  if (loading.value) return
  loading.value = true
  err.value = ''
  try {
    // ① 轻量快照：不拉 spark、国内品种不拉日K ⇒ 首屏快
    const d = await api('/api/commodity/list?lite=1', { timeout: 25000 })
    if (d && d.error) { err.value = d.error; return }
    applySnapshot(d)
    if (force) showToast(`已刷新 ${items.value.length} 个品种`, 'success')
    // ② 后台补 spark（只在首次 / 手动刷新时补，避免每 5s 都打这一发）
    if (!sparksLoaded.value || force) loadSparks()
  } catch (e) {
    err.value = '行情获取失败，请稍后重试'
  } finally {
    loading.value = false
  }
}

// ── 交互 ──
function select(it) {
  if (!it) return
  current.value = it
  try { localStorage.setItem('commodity_sel_code', it.code) } catch (e) {}
  loadIntraday(it)
}
function selectByCode(code) {
  const it = items.value.find(x => x.code === code)
  if (it) select(it)
}
function toggleGroup(g) {
  group.value = group.value === g ? '' : g
}
function sortBy(k) {
  if (sortKey.value === k) sortDesc.value = !sortDesc.value
  else { sortKey.value = k; sortDesc.value = k !== 'name' }
  // 锁定排序结果（刷新时按这个顺序，不跳行）
  const list = [...filtered.value].sort((a, b) => {
    if (k === 'name') {
      const cmp = String(a.name || '').localeCompare(String(b.name || ''), 'zh')
      return sortDesc.value ? -cmp : cmp
    }
    const av = Number(a[k] ?? -Infinity), bv = Number(b[k] ?? -Infinity)
    return sortDesc.value ? bv - av : av - bv
  })
  lockedOrder.value = list.map(x => x.code)
}
function goKline(it) {
  if (!it) return
  // 上金所现货（gds_*）只有实时行情，新浪不提供历史日K ⇒ 明确告知，避免跳过去看到空图
  if (/^gds_/i.test(it.code)) {
    showToast(`${it.name} 为上金所现货，数据源不提供历史K线；本页的分时与实时价可用`, 'info')
    return
  }
  router.push({ path: '/kline', query: { code: it.code, market: 'commodity' } })
}
function goAnalysis(it) {
  if (!it) return
  router.push({ path: '/analysis', query: { code: it.code, name: it.name, market: 'commodity' } })
}
async function copyCode(it) {
  if (!it) return
  try { await navigator.clipboard.writeText(it.code); showToast(`已复制 ${it.code}`, 'success') }
  catch (e) { showToast('复制失败', 'error') }
}
async function copyName(it) {
  if (!it) return
  try { await navigator.clipboard.writeText(it.name); showToast(`已复制 ${it.name}`, 'success') }
  catch (e) { showToast('复制失败', 'error') }
}
function openMenu(e, it) {
  current.value = it
  menu.value = { show: true, item: it, x: e.clientX, y: e.clientY }
  fitMenuSoon(() => document.querySelector('.cmd-ctx'))
}
function closeMenu() { menu.value.show = false }

// ── 自动刷新 ──
function toggleAuto() { autoRefresh.value = !autoRefresh.value; startTimer() }
function startTimer() {
  if (timer) { clearInterval(timer); timer = null }
  if (!autoRefresh.value) return
  timer = setInterval(() => { if (document.visibilityState === 'visible') load(false) }, 5000)
}

// ── 键盘 ──
function onKey(e) {
  const tag = (e.target && e.target.tagName) || ''
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return
  if (menu.value.show && e.key === 'Escape') { closeMenu(); return }
  if (!rows.value.length) return
  const cur = current.value ? rows.value.findIndex(x => x.code === current.value.code) : -1
  if (e.key === 'ArrowDown') { e.preventDefault(); select(rows.value[Math.min(rows.value.length - 1, cur + 1)]); scrollRowIntoView() }
  else if (e.key === 'ArrowUp') { e.preventDefault(); select(rows.value[Math.max(0, cur <= 0 ? 0 : cur - 1)]); scrollRowIntoView() }
  else if (e.key === 'Enter' && current.value) { e.preventDefault(); goKline(current.value) }
}
function scrollRowIntoView() {
  nextTick(() => {
    const el = document.querySelector('.cmd-table tbody tr.sel')
    if (el && el.scrollIntoView) el.scrollIntoView({ block: 'nearest' })
  })
}

// ── 生命周期（keep-alive 适配：轮询与全局监听必须随 activated/deactivated 启停）──
function _bind(on) {
  if (on) { document.addEventListener('click', closeMenu); document.addEventListener('keydown', onKey) }
  else { document.removeEventListener('click', closeMenu); document.removeEventListener('keydown', onKey) }
}
onMounted(() => { load(false); _bind(true); startTimer() })
onActivated(() => { load(false); _bind(true); startTimer() })
onDeactivated(() => { if (timer) { clearInterval(timer); timer = null } _bind(false) })
onUnmounted(() => { if (timer) clearInterval(timer); _bind(false) })

// 默认选中：优先「上次看过的品种」（localStorage 记住），否则第一个
watch(() => items.value.length, (n) => {
  if (!n || current.value) return
  let code = ''
  try { code = localStorage.getItem('commodity_sel_code') || '' } catch (e) {}
  const hit = code ? items.value.find(x => x.code === code) : null
  select(hit || items.value[0])
})
</script>

<style scoped>
/* ═══════ 页面骨架 ═══════ */
.cmd-page { display: flex; flex-direction: column; height: 100%; padding: 10px 14px 0; gap: 8px; background: var(--bg); min-height: 0; }

.cmd-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.cmd-title { display: flex; align-items: center; gap: 8px; font-size: 15px; font-weight: 700; color: var(--text); }
.cmd-title > i { color: var(--primary); }
.cmd-sub { font-size: 11px; font-weight: 400; color: var(--text3); }
.cmd-sub b { color: var(--text2); font-family: Consolas, monospace; }
.cmd-actions { display: flex; align-items: center; gap: 10px; }
.cmd-updated { font-size: 11px; color: var(--text3); font-family: Consolas, monospace; }
.cmd-live { font-size: 11px; color: var(--text3); cursor: pointer; user-select: none; display: inline-flex; align-items: center; gap: 4px; }
.cmd-live.on { color: var(--success); }
.cmd-btn { border: 1px solid var(--border); background: #fff; color: var(--text2); border-radius: 8px; padding: 5px 11px; font-size: 12px; cursor: pointer; transition: all .15s; }
.cmd-btn:hover:not(:disabled) { border-color: var(--primary); color: var(--primary); }
.cmd-btn:disabled { opacity: .6; cursor: default; }

/* ═══════ 概览条 ═══════ */
.cmd-glance { display: flex; align-items: center; gap: 14px; flex-wrap: wrap; padding: 8px 14px; background: linear-gradient(135deg, #fff, #f8faff); border: 1px solid var(--border); border-radius: 12px; box-shadow: 0 1px 3px rgba(15,23,42,.04); }
.cg-item { display: inline-flex; align-items: baseline; gap: 7px; }
.cg-k { font-size: 11px; color: var(--text3); }
.cg-v { font-size: 12px; color: var(--text2); display: inline-flex; align-items: baseline; gap: 4px; }
.cg-v em { font-style: normal; color: var(--text); font-weight: 600; }
.cg-v b { font-family: Consolas, monospace; font-size: 13px; }
.cg-v i { color: var(--text3); font-style: normal; }
.cg-click { cursor: pointer; border-radius: 6px; padding: 2px 4px; }
.cg-click:hover { background: var(--primary-lighter); }
.cg-groups { display: flex; gap: 6px; flex-wrap: wrap; margin-left: auto; }
.cg-g { border: 1px solid var(--border); background: #fff; border-radius: 999px; padding: 3px 10px; font-size: 11px; color: var(--text2); cursor: pointer; display: inline-flex; align-items: baseline; gap: 5px; transition: all .15s; }
.cg-g:hover { border-color: var(--primary); }
.cg-g b { font-family: Consolas, monospace; font-size: 12px; }
.cg-g i { color: var(--text3); font-style: normal; font-size: 10px; }
.cg-g.up b { color: var(--rise); }
.cg-g.dn b { color: var(--fall); }

/* ═══════ 主体 ═══════ */
.cmd-body { flex: 1; display: flex; gap: 10px; min-height: 0; padding-bottom: 10px; }
.cmd-main { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 8px; }

.cmd-filter { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.cf-markets, .cf-groups { display: flex; gap: 5px; flex-wrap: wrap; }
.cf-chip { border: 1px solid var(--border); background: #fff; color: var(--text2); border-radius: 999px; padding: 4px 12px; font-size: 12px; cursor: pointer; transition: all .15s; }
.cf-chip:hover { border-color: var(--primary); color: var(--primary); }
.cf-chip.on { background: var(--primary); border-color: var(--primary); color: #fff; font-weight: 600; }
.cf-chip.cf-g.on { background: var(--primary-light); color: var(--primary); }
.cf-search { position: relative; margin-left: auto; display: flex; align-items: center; }

.cf-search input { width: 210px; border: 1px solid var(--border); background: #fff; border-radius: 8px; padding: 5px 24px 5px 26px; font-size: 12px; color: var(--text); outline: none; }
.cf-search input:focus { border-color: var(--primary); box-shadow: 0 0 0 3px rgba(79,110,247,.12); }
.cf-clear { position: absolute; right: 6px; border: 0; background: transparent; color: var(--text3); font-size: 15px; line-height: 1; cursor: pointer; }

/* ═══════ 表格 ═══════ */
.cmd-table-wrap { flex: 1; min-height: 0; overflow: auto; background: #fff; border: 1px solid var(--border); border-radius: 12px; box-shadow: 0 1px 3px rgba(15,23,42,.04); }
/* table-layout:fixed + 明确列宽：避免"品种"列被自动拉宽后名字右侧一大片空白 */
.cmd-table { width: 100%; border-collapse: separate; border-spacing: 0; font-size: 12.5px; table-layout: fixed; }
.cmd-table thead th { position: sticky; top: 0; z-index: 2; background: var(--bg-secondary); color: var(--text3); font-weight: 500; text-align: left; padding: 8px 10px; white-space: nowrap; border-bottom: 1px solid var(--border); }
.cmd-table thead th.num { text-align: right; }
.cmd-table thead th:not(.col-name):not(.col-mkt):not(.col-range):not(.col-spark) { cursor: pointer; user-select: none; }
.cmd-table thead th i { font-size: 9px; margin-left: 2px; color: var(--primary); }
.cmd-table tbody td { padding: 7px 10px; border-bottom: 1px solid var(--bg-secondary); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cmd-table tbody tr { cursor: pointer; transition: background .12s; }
.cmd-table tbody tr:hover { background: var(--primary-lighter); }
.cmd-table tbody tr.sel { background: var(--primary-light); box-shadow: inset 2px 0 0 var(--primary); }
.cmd-table td.num { text-align: right; font-family: Consolas, monospace; }
/* 列宽（合计 100%） */
.col-name { width: 28%; }
.col-mkt { width: 6%; }
.col-price { width: 12%; font-weight: 700; }
.col-pct { width: 11%; position: relative; }
.col-range { width: 12%; }
.col-spark { width: 11%; }
.col-prem { width: 12%; }

.row-ic { margin-right: 7px; }
.cg-ic { margin-right: 4px; vertical-align: -0.16em; }
.cg-ic.up { color: var(--rise); }
.cg-ic.dn { color: var(--fall); }
.cf-ic { margin-right: 5px; color: var(--text3); vertical-align: -0.15em; }
.cf-s-ic { position: absolute; left: 9px; font-size: 11px; color: var(--text3); pointer-events: none; }
.sb-ic { vertical-align: -0.16em; margin-right: 3px; color: var(--text3); }
.spinning { animation: cmdSpin .8s linear infinite; }
@keyframes cmdSpin { to { transform: rotate(360deg); } }
.cn-name { font-weight: 600; color: var(--text); }
.cn-meta { margin-left: 6px; font-size: 10px; color: var(--text3); font-family: Consolas, monospace; }
.cn-unit { margin-left: 8px; font-size: 10px; color: var(--text3); opacity: .85; }
.mk { font-size: 10px; border-radius: 6px; padding: 1px 6px; }
.mk.cn { color: #b45309; background: #fef3c7; }
.mk.intl { color: #0369a1; background: #e0f2fe; }

/* 涨跌幅：文字 + 随幅度变化的底条 */
.pct-bar { position: absolute; right: 10px; top: 50%; transform: translateY(-50%); height: 16px; border-radius: 4px; opacity: .16; pointer-events: none; }
.pct-bar.up { background: var(--rise); }
.pct-bar.dn { background: var(--fall); }
.pct-txt { position: relative; }

/* 日内区间条 */
.rg-track { position: relative; display: block; height: 5px; border-radius: 3px; background: linear-gradient(90deg, rgba(34,197,94,.28), rgba(148,163,184,.2) 50%, rgba(239,68,68,.28)); }
.rg-track.big { height: 8px; border-radius: 4px; margin-top: 6px; }
.rg-mark { position: absolute; top: 50%; width: 3px; height: 13px; border-radius: 2px; background: var(--text); transform: translate(-50%, -50%); box-shadow: 0 0 0 1.5px #fff; }
.rg-track.big .rg-mark { height: 18px; }
.rg-na { color: var(--text3); font-size: 11px; }

/* sparkline */
.spark { width: 64px; height: 22px; display: block; }
.spark polyline { fill: none; stroke-width: 1.4; vector-effect: non-scaling-stroke; }
/* 两阶段加载骨架：淡灰条 + 微光扫过，表示「正在取」而不是「没有」 */
.spark-skeleton { display: block; width: 64px; height: 14px; margin-top: 4px; border-radius: 3px;
  background: linear-gradient(90deg, var(--bg-secondary) 25%, #eef2ff 50%, var(--bg-secondary) 75%);
  background-size: 200% 100%; animation: sparkShimmer 1.2s ease-in-out infinite; }
@keyframes sparkShimmer { 0% { background-position: 100% 0; } 100% { background-position: -100% 0; } }

.prem { font-family: Consolas, monospace; font-weight: 600; }
.prem.up { color: var(--rise); }
.prem.dn { color: var(--fall); }

.cmd-empty { text-align: center; color: var(--text3); padding: 48px 0 !important; font-size: 13px; }
.cmd-empty i { font-size: 26px; opacity: .3; display: block; margin-bottom: 8px; }
.cmd-err { padding: 30px; text-align: center; color: var(--danger); font-size: 13px; background: #fff; border: 1px solid var(--border); border-radius: 12px; }
.cmd-err a { color: var(--primary); cursor: pointer; margin-left: 8px; }
.cmd-foot { display: flex; align-items: center; gap: 12px; font-size: 11px; color: var(--text3); padding: 0 2px; }
.cf-note { color: var(--text3); }
.cf-keys { margin-left: auto; display: inline-flex; align-items: center; gap: 4px; color: var(--text3); opacity: .9; }

/* ═══════ 详情面板 ═══════ */
.cmd-side { width: 320px; flex: 0 0 320px; overflow-y: auto; background: linear-gradient(180deg, #fff, #fbfcff); border: 1px solid var(--border); border-radius: 12px; box-shadow: 0 1px 3px rgba(15,23,42,.04); padding: 14px; display: flex; flex-direction: column; gap: 12px; }
.side-empty { margin: auto; text-align: center; color: var(--text3); font-size: 13px; display: flex; flex-direction: column; gap: 6px; }
.side-empty i { font-size: 26px; opacity: .3; }
.side-empty-sub { font-size: 11px; color: var(--text3); }
.side-hd .sh-row1 { display: flex; align-items: center; gap: 8px; }
.sh-name { font-size: 16px; font-weight: 700; color: var(--text); }
.side-hd .sh-row2 { margin-top: 4px; font-size: 11px; color: var(--text3); font-family: Consolas, monospace; }
.side-price { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; padding: 10px 12px; border-radius: 10px; background: var(--bg-secondary); }
.side-price b { font-size: 26px; font-weight: 700; font-family: Consolas, monospace; line-height: 1.1; }
.side-price .sp-chg, .side-price .sp-pct { font-size: 13px; font-family: Consolas, monospace; font-weight: 600; }
.side-price .sp-base { font-size: 10px; color: var(--text3); margin-left: auto; }
.side-price.up { background: rgba(239,68,68,.06); color: var(--rise); }
.side-price.dn { background: rgba(34,197,94,.06); color: var(--fall); }
.side-price.flat { color: var(--flat); }

.side-kv { display: grid; grid-template-columns: 1fr 1fr; gap: 6px 12px; }
.kv { display: flex; justify-content: space-between; align-items: baseline; font-size: 12px; padding: 3px 0; border-bottom: 1px dashed var(--bg-secondary); }
.kv span { color: var(--text3); font-size: 11px; }
.kv b { font-family: Consolas, monospace; color: var(--text); font-weight: 600; }
.kv b.up { color: var(--rise); }
.kv b.dn { color: var(--fall); }

.side-block { border-top: 1px solid var(--bg-secondary); padding-top: 10px; }
.sb-hd { display: flex; align-items: baseline; justify-content: space-between; font-size: 12px; color: var(--text2); margin-bottom: 6px; }
.sb-hd em { font-style: normal; font-family: Consolas, monospace; font-size: 11px; color: var(--text3); }
.sb-hd em.up { color: var(--rise); }
.sb-hd em.dn { color: var(--fall); }
.sb-hd em.mut { color: var(--text3); }
.sb-note { margin-top: 6px; font-size: 10.5px; color: var(--text3); line-height: 1.5; }
.prem-line { display: flex; justify-content: space-between; font-size: 11px; color: var(--text2); font-family: Consolas, monospace; }

.mini-chart svg { width: 100%; height: 74px; display: block; }
.mini-chart polyline { fill: none; stroke-width: 1.6; }
.mc-base { stroke: var(--text3); stroke-width: .8; stroke-dasharray: 3 3; opacity: .6; }
.mc-axis { display: flex; justify-content: space-between; font-size: 10px; color: var(--text3); margin-top: 2px; font-family: Consolas, monospace; }

.side-acts { display: flex; gap: 6px; margin-top: auto; }
.act { flex: 1; border: 1px solid var(--border); background: #fff; border-radius: 8px; padding: 7px 0; font-size: 12px; color: var(--text2); cursor: pointer; transition: all .15s; }
.act:hover { border-color: var(--primary); color: var(--primary); }
.act.primary { background: var(--primary); border-color: var(--primary); color: #fff; font-weight: 600; }
.act.primary:hover { filter: brightness(1.05); }

/* ═══════ 右键菜单 ═══════ */
.cmd-ctx { position: fixed; z-index: 3000; min-width: 178px; background: #fff; border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 10px 28px rgba(15,23,42,.16); padding: 5px; }
.cmd-ctx-hd { padding: 6px 10px 7px; font-size: 11px; color: var(--text3); border-bottom: 1px solid var(--bg-secondary); margin-bottom: 3px; }
.cmd-ctx-hd span { margin-left: 5px; font-family: Consolas, monospace; }
.cmd-ctx-item { display: flex; align-items: center; gap: 8px; padding: 7px 10px; font-size: 12px; color: var(--text2); border-radius: 6px; cursor: pointer; }
.cmd-ctx-item:hover { background: var(--primary-light); color: var(--primary); }
.cmd-ctx-item i { width: 13px; text-align: center; font-size: 11px; }
.cmd-ctx-sep { height: 1px; background: var(--bg-secondary); margin: 4px 6px; }

/* ═══════ 响应式 ═══════ */
@media (max-width: 1200px) {
  .cmd-side { width: 280px; flex-basis: 280px; }
  .col-range, .col-spark { display: none; }
}
@media (max-width: 900px) {
  .cmd-body { flex-direction: column; }
  .cmd-side { width: auto; flex: 0 0 auto; max-height: 340px; }
  .cf-search { margin-left: 0; }
  .cf-search input { width: 150px; }
  .col-prem { display: none; }
}
</style>

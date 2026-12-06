<template>
  <div class="mib-list">
    <div class="mib-item" v-for="idx in indices" :key="idx.code" :class="idx.pct >= 0 ? 'up' : 'dn'"
         data-ctx-touch
         @contextmenu.prevent="showCtx($event, idx)" @pointerdown.right="showCtx($event, idx)" title="右键：跳转K线/AI分析">
      <div class="mib-row1">
        <span class="mib-name">{{ idx.name }}</span>
        <span class="mib-r1r">
          <span class="mib-badge" :class="idx.pct >= 0 ? 'up' : 'dn'">{{ fmtPct(idx.pct) }}</span>
        </span>
      </div>
      <div class="mib-row2">
        <span class="mib-price">{{ fmtPrice(idx.price) }}</span>
        <span class="mib-side">
          <span class="mib-chg" :class="idx.pct >= 0 ? 'up' : 'dn'">{{ fmtChg(idx.change) }}</span>
          <span class="mib-amp">{{ amp(idx) }}</span>
        </span>
      </div>
      <div class="mib-range" :title="'日内区间 ' + fmtPrice(idx.low) + ' ~ ' + fmtPrice(idx.high)">
        <span class="mib-range-v low">{{ fmtPrice(idx.low) }}</span>
        <div class="mib-range-track" :class="idx.pct >= 0 ? 'up' : 'dn'">
          <div class="mib-range-dot" :style="{ left: rangePos(idx) + '%' }"></div>
        </div>
        <span class="mib-range-v high">{{ fmtPrice(idx.high) }}</span>
      </div>
      <div class="mib-meta">
        <span>成交 <b>{{ fmtAmount(idx.amount) }}</b></span>
        <span>昨收 <b>{{ fmtPrice(idx.yesterday || idx.prev_close) }}</b></span>
        <span>振幅 <b>{{ amp(idx) }}</b></span>
      </div>
    </div>
    <div class="mib-empty" v-if="!indices.length">指数数据源暂不可用</div>

    <!-- 右键菜单：K线图表 / AI 分析 -->
    <div v-if="ctxMenu.show" class="mib-ctx" :style="{ left: ctxMenu.x + 'px', top: ctxMenu.y + 'px' }">
      <div class="mib-ctx-item" @click="ctxKline"><i class="fas fa-chart-line"></i> K线图表</div>
      <div class="mib-ctx-item" @click="ctxAnalysis"><i class="fas fa-robot"></i> AI 分析</div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, onUnmounted } from 'vue'
// T174：本地 fmtPrice（本地 toLocaleString 分叉）+ fmtPct 收敛到 utils/format 单一真相源
import { fmtVol, fmtPct, fmtQuotePrice as fmtPrice } from '../utils/format'
import { fitMenuSoon } from '../utils/ctxAnchor'

const props = defineProps({
  indices: { type: Array, default: () => [] },
  prevAmounts: { type: Object, default: () => ({}) },
})
const emit = defineEmits(['jump', 'analysis'])

// ── 右键菜单（点击不再跳转，统一右键操作） ──
const ctxMenu = ref({ show: false, x: 0, y: 0, idx: null })
function showCtx(e, idx) {
  const MENU_W = 150, MENU_H = 84
  const pad = 6
  let x = e.clientX, y = e.clientY
  if (x + MENU_W > window.innerWidth - pad) x = window.innerWidth - MENU_W - pad
  if (y + MENU_H > window.innerHeight - pad) y = window.innerHeight - MENU_H - pad
  ctxMenu.value = { show: true, x: Math.max(pad, x), y: Math.max(pad, y), idx }
  fitMenuSoon(() => document.querySelector('.mib-ctx'))
}
function hideCtx() { ctxMenu.value.show = false }
function ctxKline() {
  const i = ctxMenu.value.idx
  hideCtx()
  if (i && i.code) emit('jump', i.code)
}
function ctxAnalysis() {
  const i = ctxMenu.value.idx
  hideCtx()
  if (i && i.code) emit('analysis', i.code, i.name)
}
function onDocClick(e) {
  if (ctxMenu.value.show && !e.target.closest('.mib-ctx')) hideCtx()
}
function onDocCtxMenu() { ctxMenu.value.show = false }   // 捕获阶段：任何右键先关闭本菜单，元素 handler 再打开新菜单（防双菜单叠放）
function onKeydown(e) { if (e.key === 'Escape') hideCtx() }
onMounted(() => { document.addEventListener('click', onDocClick); document.addEventListener('contextmenu', onDocCtxMenu, true); document.addEventListener('keydown', onKeydown) })
onUnmounted(() => { document.removeEventListener('click', onDocClick); document.removeEventListener('contextmenu', onDocCtxMenu, true); document.removeEventListener('keydown', onKeydown) })

function rangePos(idx) {
  const r = (idx.high || 0) - (idx.low || 0)
  if (r <= 0) return 50
  const p = ((idx.price || 0) - (idx.low || 0)) / r * 100
  return Math.max(2, Math.min(98, p))
}
function amp(idx) {
  const base = idx.yesterday || idx.prev_close
  if (!base || !idx.high || !idx.low) return '--'
  return ((idx.high - idx.low) / base * 100).toFixed(2) + '%'
}
// T174：fmtPrice → SSOT `fmtQuotePrice`（价格/点位不加千分位、2 位小数、≤0/非法 → '--'）；
//        fmtPct → SSOT（判据已收紧为 Number.isFinite，空值不再拼 '+0.00%'）。原两处本地实现已删。
function fmtChg(v) { const n = Number(v); return Number.isFinite(n) ? (n >= 0 ? '+' : '') + n.toFixed(2) : '--' }
// T158：收敛到 utils/format.js 单一真相源
function fmtAmount(a) { return (!a || a <= 0) ? '--' : fmtVol(a) }
</script>

<style scoped>
/* 指数卡 v6：紧凑两行 + 区间条，6 个指数一屏装下，层级分明 */
.mib-list { display: flex; flex-direction: column; gap: 6px; flex: 1; min-height: 0; overflow-y: auto; scrollbar-width: thin; scrollbar-color: rgba(79,110,247,.35) transparent; }
.mib-list::-webkit-scrollbar { width: 6px; }
.mib-list::-webkit-scrollbar-thumb { background: rgba(79,110,247,.35); border-radius: 3px; }

.mib-item { position: relative; overflow: hidden; flex-shrink: 0; background: rgba(255,255,255,.55); border: 1px solid rgba(255,255,255,.7); border-radius: 12px; padding: 7px 12px 6px 14px; cursor: default; transition: all .15s; }
/* flex-shrink:0：6 卡空间不足时被压缩到 57px 内容裁到 13px（审计复现）——不压缩，超出 .mib-list 滚动 */
.mib-item:hover { transform: translateX(2px); box-shadow: 0 6px 18px rgba(31,38,135,.1); border-color: rgba(79,110,247,.35); }
.mib-item::before { content: ''; position: absolute; left: 0; top: 0; bottom: 0; width: 3px; }
.mib-item.up::before { background: linear-gradient(180deg, #ef4444, #f87171); }
.mib-item.dn::before { background: linear-gradient(180deg, #22c55e, #4ade80); }

/* row1: 名称 + 涨跌 chip */
.mib-row1 { display: flex; align-items: center; justify-content: space-between; }
/* M85：名称右侧容器（涨跌 chip + 触屏「更多操作」按钮）——fine 指针下按钮 display:none，等效原布局。
   flex-shrink:0 + 名称可截断：窄卡（390/320）下徽标与按钮不被挤出卡外（卡 overflow:hidden 会裁掉）。 */
.mib-r1r { display: flex; align-items: center; gap: 2px; flex-shrink: 0; }
.mib-name { font-size: 12px; color: #3a3a4e; font-weight: 700; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.mib-badge { font-size: 11px; font-weight: 700; padding: 1px 7px; border-radius: 9px; font-variant-numeric: tabular-nums; }
.mib-badge.up { background: rgba(239,68,68,.12); color: var(--rise); }
.mib-badge.dn { background: rgba(34,197,94,.12); color: var(--fall); }

/* row2: 点位大字 + 涨跌额/振幅 */
.mib-row2 { display: flex; align-items: baseline; justify-content: space-between; margin: 1px 0 3px; }
.mib-price { font-size: 21px; font-weight: 800; font-variant-numeric: tabular-nums; line-height: 1.1; letter-spacing: -.5px; }
.mib-item.up .mib-price { color: var(--rise); }
.mib-item.dn .mib-price { color: var(--fall); }
.mib-side { display: flex; align-items: baseline; gap: 8px; }
.mib-chg { font-size: 12px; font-weight: 700; font-variant-numeric: tabular-nums; }
.mib-amp { font-size: 10px; color: #a0a0ad; font-variant-numeric: tabular-nums; }
.mib-amp::before { content: '振幅 '; color: #b5b5c0; }

/* 区间条（低 ● 高 一行） */
.mib-range { display: flex; align-items: center; gap: 6px; }
.mib-range-v { font-size: 9.5px; color: #a8a8b5; font-variant-numeric: tabular-nums; flex-shrink: 0; }
.mib-range-track { position: relative; flex: 1; height: 3px; border-radius: 2px; }
.mib-range-track.up { background: linear-gradient(90deg, rgba(225,29,72,.15), rgba(225,29,72,.5)); }
.mib-range-track.dn { background: linear-gradient(90deg, rgba(16,142,68,.15), rgba(16,142,68,.5)); }
.mib-range-dot { position: absolute; top: 50%; transform: translate(-50%, -50%); width: 7px; height: 7px; border-radius: 50%; border: 1.5px solid #fff; }
.mib-item.up .mib-range-dot { background: var(--rise); box-shadow: 0 0 4px rgba(225,29,72,.55); }
.mib-item.dn .mib-range-dot { background: var(--fall); box-shadow: 0 0 4px rgba(16,142,68,.55); }

/* meta: 成交 + 昨收 */
.mib-meta { display: flex; justify-content: space-between; font-size: 10px; color: #8c8c9a; margin-top: 4px; border-top: 1px dashed #eef0f4; padding-top: 3px; }
.mib-meta b { color: #5a5a6e; font-weight: 600; font-variant-numeric: tabular-nums; }

.mib-empty { text-align: center; padding: 30px; color: #bfbfc7; font-size: 12px; }

/* 右键菜单 */
.mib-ctx { position: fixed; z-index: 9999; min-width: 148px; background: rgba(255,255,255,.94); backdrop-filter: blur(14px) saturate(160%); border: 1px solid rgba(255,255,255,.8); border-radius: 10px; box-shadow: 0 8px 32px rgba(31,38,135,.16); padding: 4px; animation: ctxIn .12s ease; }
@keyframes ctxIn { from { opacity: 0; transform: scale(.96) } to { opacity: 1; transform: scale(1) } }
.mib-ctx-item { display: flex; align-items: center; gap: 8px; padding: 8px 12px; font-size: 12.5px; color: #3a3a4e; border-radius: 7px; cursor: pointer; transition: all .12s; }
.mib-ctx-item i { width: 14px; text-align: center; color: #4f6ef7; font-size: 11px; }
.mib-ctx-item:hover { background: rgba(79,110,247,.12); color: #4f6ef7; }
.mib-ctx-item:active { background: rgba(79,110,247,.2); }
</style>

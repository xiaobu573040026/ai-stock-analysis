<template>
  <div class="hm-wrap">
    <div class="hm-hd">
      <span class="hm-title"><i class="fas fa-th-large"></i> 大盘热力图 <span class="hm-count">{{ sectors.length }}个行业</span></span>
      <span class="hm-legend">
        <i class="hm-lv lv1"></i><i class="hm-lv lv2"></i><i class="hm-lv lv3"></i><i class="hm-lv lv4"></i><i class="hm-lv lv5"></i><i class="hm-lv lv6"></i><i class="hm-lv lv7"></i><i class="hm-lv lv8"></i><i class="hm-lv lv9"></i>
        <span class="hm-legend-txt">跌幅 → 涨幅</span>
      </span>
    </div>

    <div class="hm-body" v-if="tiles.length">
      <svg class="hm-svg" :viewBox="'0 0 ' + W + ' ' + H" preserveAspectRatio="xMidYMid meet" @mousemove="onMove" @mouseleave="hover = null">
        <g v-for="t in tiles" :key="t._i">
          <rect
            :x="t.x" :y="t.y" :width="Math.max(t.w - 1, 0.5)" :height="Math.max(t.h - 1, 0.5)"
            :class="['hm-tile', pctLevel(t.data.pct), { 'hm-active': active && active.name === t.data.name }]"
            @mouseenter="hover = t" @mouseleave="hover = null" @click="drill(t.data)"
          />
          <text v-if="t.w > 42 && t.h > 26" :x="t.x + t.w / 2" :y="t.y + t.h / 2 - (t.h > 48 ? 4 : 0)" class="hm-txt hm-txt-name" :class="txtColor(t.data.pct)">{{ t.data.name }}</text>
          <text v-if="t.w > 42 && t.h > 48" :x="t.x + t.w / 2" :y="t.y + t.h / 2 + 12" class="hm-txt hm-txt-pct" :class="txtColor(t.data.pct)">{{ pctTxt(t.data.pct) }}</text>
        </g>
      </svg>

      <!-- hover tooltip -->
      <div v-if="hover" class="hm-tip" :style="tipStyle">
        <div class="hm-tip-name">{{ hover.data.name }}</div>
        <div class="hm-tip-row"><span>涨跌幅</span><b :class="hover.data.pct >= 0 ? 'up' : 'dn'">{{ pctTxt(hover.data.pct) }}</b></div>
        <div class="hm-tip-row"><span>成交额</span><b>{{ fmtAmount(hover.data.amount) }}</b></div>
        <div class="hm-tip-row"><span>领涨股</span><b class="hm-tip-leader">{{ hover.data.leader || '--' }}</b></div>
      </div>
    </div>
    <div class="hm-empty" v-else><i class="fas fa-chart-pie"></i> 板块数据源暂不可用</div>

    <!-- 下钻面板 -->
    <div class="hm-drill" v-if="active">
      <div class="hm-drill-hd">
        <span><i class="fas fa-layer-group"></i> {{ active.name }}</span>
        <button class="hm-drill-close" @click="active = null"><i class="fas fa-times"></i></button>
      </div>
      <div class="hm-drill-grid">
        <div class="hm-drill-item"><span>涨跌幅</span><b :class="active.pct >= 0 ? 'up' : 'dn'">{{ pctTxt(active.pct) }}</b></div>
        <div class="hm-drill-item"><span>成交额</span><b>{{ fmtAmount(active.amount) }}</b></div>
        <div class="hm-drill-item"><span>领涨股</span><b>{{ active.leader || '--' }}</b></div>
        <div class="hm-drill-item"><span>领涨涨幅</span><b :class="active.leader_pct >= 0 ? 'up' : 'dn'">{{ pctTxt(active.leader_pct) }}</b></div>
      </div>
      <div class="hm-drill-note"><i class="fas fa-info-circle"></i> 点击其他板块切换 · 成分股列表（P1 版本接入板块成分接口）</div>
    </div>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue'
import { squarify, pctLevel } from '../utils/marketCalc'
import { fmtVol } from '../utils/format'

const props = defineProps({
  sectors: { type: Array, default: () => [] },
})
const W = 640
const H = 420
const hover = ref(null)
const active = ref(null)
const tipStyle = ref({})

// 深色块用白字，浅色块用深字
function txtColor(pct) {
  const lv = pctLevel(pct)
  return (lv === 'lv1' || lv === 'lv2' || lv === 'lv8' || lv === 'lv9') ? 'hm-txt-light' : 'hm-txt-dark'
}

// DM-115 遗留：toFixed 空值保护——板块/领涨股 pct 缺失时返回 '--'，不抛 TypeError 崩页面
function pctTxt(v) { const n = Number(v); return Number.isFinite(n) ? (n >= 0 ? '+' : '') + n.toFixed(2) + '%' : '--' }

const tiles = computed(() => {
  const items = props.sectors.map(s => ({
    value: s.amount > 0 ? s.amount : 1,  // 成交额为 0 的板块兜底最小权重，避免 0 面积不可见
    data: s,
  }))
  return squarify(items, 0, 0, W, H)
})

function drill(s) { active.value = s }
function onMove(e) {
  if (!hover.value) return
  const rect = e.currentTarget.getBoundingClientRect()
  const x = e.clientX - rect.left
  const y = e.clientY - rect.top
  const tipW = 200, tipH = 110
  tipStyle.value = {
    left: Math.min(Math.max(x + 14, 0), rect.width - tipW - 6) + 'px',
    top: (y - tipH > 0 ? y - tipH - 10 : y + 16) + 'px',
  }
}
// T158：收敛到 utils/format.js 单一真相源
function fmtAmount(a) { return (!a || a <= 0) ? '--' : fmtVol(a) }
</script>

<style scoped>
/* 毛玻璃卡片 + 限宽居中（防桌面 1032px 过宽拉伸，现代看板中央主视觉惯例） */
.hm-wrap{width:100%;max-width:760px;background:rgba(255,255,255,.42);-webkit-backdrop-filter:blur(18px) saturate(170%);backdrop-filter:blur(18px) saturate(170%);border:1px solid rgba(255,255,255,.65);border-radius:16px;box-shadow:0 8px 32px rgba(31,38,135,.07),inset 0 1px 0 rgba(255,255,255,.55);padding:12px 14px;transition:box-shadow .25s}
.hm-wrap:hover{box-shadow:0 12px 40px rgba(31,38,135,.12),inset 0 1px 0 rgba(255,255,255,.6)}
.hm-hd { display: flex; align-items: center; justify-content: space-between; margin-bottom: 8px; }
.hm-title { font-size: 13px; font-weight: 700; color: #3a3a4e; }
.hm-title i { color: #4f6ef7; margin-right: 6px; }
.hm-count { font-size: 11px; color: #8c8c9a; font-weight: 400; margin-left: 6px; }
.hm-legend { display: flex; align-items: center; gap: 2px; }
.hm-lv { width: 14px; height: 14px; border-radius: 3px; }
.hm-legend-txt { font-size: 10px; color: #8c8c9a; margin-left: 6px; }
.hm-body { position: relative; }
.hm-svg { width: 100%; height: auto; display: block; border-radius: 10px; background: rgba(250,251,254,.6); }
.hm-tile { stroke: #fff; stroke-width: 1; cursor: pointer; transition: filter .12s; }
.hm-tile:hover { filter: brightness(1.08); }
.hm-tile.hm-active { stroke: #4f6ef7; stroke-width: 2; }
.hm-txt { text-anchor: middle; font-size: 11px; pointer-events: none; user-select: none; }
.hm-txt-name { font-weight: 600; }
.hm-txt-pct { font-size: 10px; opacity: .85; }
.hm-txt-light { fill: #fff; }
.hm-txt-dark { fill: #2c3e50; }
.hm-empty { text-align: center; padding: 40px 0; color: #bfbfc7; font-size: 12px; }
/* 9 级色阶 */
.lv1 { fill: #0b6b3c; } .lv2 { fill: #1f8a52; } .lv3 { fill: #57b883; } .lv4 { fill: #9fd9b5; } .lv5 { fill: #e8e8ee; }
.lv6 { fill: #f3c0c0; } .lv7 { fill: #e88282; } .lv8 { fill: #d14949; } .lv9 { fill: #b92d2d; }
/* tooltip */
.hm-tip { position: absolute; z-index: 20; width: 200px; background: rgba(30,30,42,.92); -webkit-backdrop-filter: blur(10px); backdrop-filter: blur(10px); color: #f0f0f2; border-radius: 10px; padding: 10px 12px; font-size: 12px; box-shadow: 0 8px 24px rgba(0,0,0,.3); pointer-events: none; animation: hmTipIn .18s ease; }
@keyframes hmTipIn { from { opacity: 0; transform: translateY(4px); } to { opacity: 1; transform: translateY(0); } }
.hm-tip-name { font-weight: 700; margin-bottom: 6px; font-size: 13px; }
.hm-tip-row { display: flex; justify-content: space-between; padding: 2px 0; }
.hm-tip-row span { color: #a8a8b5; }
.hm-tip-leader { max-width: 110px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
/* 下钻面板 */
.hm-drill { margin-top: 10px; border: 1px solid rgba(223,230,248,.9); border-radius: 10px; background: linear-gradient(135deg,rgba(246,248,255,.85),rgba(238,241,255,.8)); padding: 10px 12px; animation: hmTipIn .2s ease; }
.hm-drill-hd { display: flex; align-items: center; justify-content: space-between; font-size: 13px; font-weight: 700; color: #3a3a4e; margin-bottom: 8px; }
.hm-drill-hd i { color: #4f6ef7; margin-right: 5px; }
.hm-drill-close { border: none; background: rgba(255,255,255,.7); border-radius: 6px; width: 22px; height: 22px; cursor: pointer; color: #8c8c9a; }
.hm-drill-close:hover { background: rgba(255,120,100,.18); color: #d4503c; }
.hm-drill-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 8px; }
.hm-drill-item { background: rgba(255,255,255,.75); border-radius: 8px; padding: 8px; text-align: center; }
.hm-drill-item span { display: block; font-size: 10px; color: #8c8c9a; margin-bottom: 3px; }
.hm-drill-item b { font-size: 14px; font-weight: 700; color: #2c3e50; }
.hm-drill-note { margin-top: 8px; font-size: 11px; color: #8c8c9a; }
.up { color: var(--rise); } .dn { color: var(--fall); }

/* T202：最小机型（≤360，如 320）下面板内宽实测仅 216px，4 列时单元被压到 30~69px
   且网格溢出 37px（值「+12.34%」/「1.23万亿」被 ellipsis 截断）⇒ 强制 2 列（4 项 → 2 行）。
   必须排在基线规则之后（同特异度，后写者胜）。桌面/平板口径不变。可逆。 */
@media (max-width: 360px) {
  .hm-drill-grid { grid-template-columns: repeat(2, 1fr); }
}
</style>

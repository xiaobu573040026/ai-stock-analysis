<template>
  <!-- 注意：切勿加 :title 属性——浏览器原生 title 提示（系统默认白底样式，hover 延迟约 1-2s 出现）
       会与下方自定义黑色 .tip-pop 提示叠加成两个提示层（先黑后白）。
       提示功能完全由 .tip-pop 承担（内容一致、样式更优、自适应定位），原生 title 属冗余。 -->
  <span ref="tipRef" class="tip" @mouseenter="show" @mouseleave="hide" @click.stop="toggle">
    ?
    <Teleport to="body">
      <div v-if="visible" ref="popRef" class="tip-pop" :style="posStyle">{{ text }}</div>
    </Teleport>
  </span>
</template>

<script setup>
import { ref, nextTick, onBeforeUnmount } from 'vue'

/**
 * 自适应悬浮提示（Tooltip）
 * - Teleport 到 body + fixed 定位：不受任何父容器 overflow/裁剪影响
 * - 方向自适应：优先显示在图标下方；下方空间不足（接近视口底部）自动改上方；
 *   左右越界自动回正，保证提示始终完整可见
 * - hover 与 click 均可触发/切换
 */
const props = defineProps({ text: { type: String, default: '' } })

const tipRef = ref(null)
const popRef = ref(null)
const visible = ref(false)
const posStyle = ref({})
let hideTimer = null

function show() {
  clearTimeout(hideTimer)
  visible.value = true
  nextTick(position)
}
function hide() {
  hideTimer = setTimeout(() => { visible.value = false }, 120)
}
function toggle() {
  if (visible.value) hide()
  else show()
}

const GAP = 8           // 提示与图标间距
const MARGIN = 10       // 视口安全边距
function position() {
  const tipEl = tipRef.value
  const popEl = popRef.value
  if (!tipEl || !popEl) return
  const r = tipEl.getBoundingClientRect()
  const pw = popEl.offsetWidth || 280
  const ph = popEl.offsetHeight || 80
  const vw = window.innerWidth
  const vh = window.innerHeight

  // 水平：优先居中于图标，越界则回正到视口内
  let left = r.left + r.width / 2 - pw / 2
  left = Math.max(MARGIN, Math.min(left, vw - pw - MARGIN))

  // 垂直：优先下方；下方放不下则上方
  let top
  if (r.bottom + GAP + ph <= vh - MARGIN) {
    top = r.bottom + GAP
  } else if (r.top - GAP - ph >= MARGIN) {
    top = r.top - GAP - ph
  } else {
    // 上下都不够（罕见）：贴在视口内可用空间最大的方向
    top = (r.top - MARGIN > vh - r.bottom - MARGIN) ? MARGIN : vh - ph - MARGIN
  }
  posStyle.value = { position: 'fixed', left: left + 'px', top: top + 'px', zIndex: 99999 }
}

function onResize() { if (visible.value) position() }
window.addEventListener('resize', onResize)
onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  clearTimeout(hideTimer)
})
</script>

<style scoped>
.tip {
  display: inline-flex; align-items: center; justify-content: center;
  width: 14px; height: 14px; border-radius: 50%;
  background: var(--primary, #4f6ef7); color: #fff;
  font-size: 10px; font-weight: 700; cursor: help;
  margin-left: 4px; flex-shrink: 0; vertical-align: middle; user-select: none;
}
.tip:hover { background: #3a54d6; }
</style>

<style>
/* 非 scoped：Teleport 到 body 的元素样式（scoped 属性不作用于传送内容） */
.tip-pop {
  position: fixed; max-width: 320px;
  background: #2b2b35; color: #f0f0f2;
  padding: 10px 12px; border-radius: 8px;
  font-size: 11px; line-height: 1.7; white-space: normal;
  box-shadow: 0 6px 20px rgba(0,0,0,.28);
  pointer-events: none; /* 悬浮在提示上不消失 */
}
</style>

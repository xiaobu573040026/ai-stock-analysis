<template>
  <Teleport to="body">
    <div class="toast-container">
      <TransitionGroup name="toast">
        <div v-for="toast in toasts" :key="toast.id" class="toast-card" :class="'toast-' + toast.type">
          <span class="toast-icon-wrap">
            <i :class="iconClass(toast.type)"></i>
          </span>
          <span class="toast-msg">{{ toast.message }}</span>
          <button class="toast-close" @click="removeToast(toast.id)" aria-label="关闭">
            <i class="fas fa-times"></i>
          </button>
          <span class="toast-progress" :style="{ animationDuration: toast.ms + 'ms' }"></span>
        </div>
      </TransitionGroup>
    </div>
  </Teleport>
</template>

<script setup>
import { ref } from 'vue'

const toasts = ref([])
let nextId = 0

function addToast(message, type = 'info', ms = 3000) {
  // 同内容去重（QA S1：listener 累积导致同一条提示重复堆叠 6 条）——已存在则重置计时器
  const dup = toasts.value.find(t => t.message === message && t.type === type)
  if (dup) {
    if (dup._timer) clearTimeout(dup._timer)
    dup._timer = setTimeout(() => removeToast(dup.id), ms)
    return dup.id
  }
  const id = nextId++
  toasts.value.push({ id, message, type, ms })
  const timer = setTimeout(() => removeToast(id), ms)
  // 挂到 toast 上，便于提前关闭时清理
  const item = toasts.value.find(t => t.id === id)
  if (item) item._timer = timer
  return id
}

function removeToast(id) {
  const item = toasts.value.find(t => t.id === id)
  if (item && item._timer) clearTimeout(item._timer)
  toasts.value = toasts.value.filter(t => t.id !== id)
}

function iconClass(type) {
  const map = {
    success: 'fas fa-check-circle',
    error: 'fas fa-exclamation-circle',
    warning: 'fas fa-exclamation-triangle',
    info: 'fas fa-info-circle'
  }
  return map[type] || map.info
}

defineExpose({ addToast })
</script>

<style scoped>
.toast-container {
  /* T226：让开顶栏。原 `top: 20px`（z-index 99999）与 `.app-header` 交互区（老年模式 / 路由 tab
     / 大盘信息）在 375/320/1440 下矩形相交 1992/1992/3337 px²，且自带 `.toast-close`
     （`pointer-events:auto`）落在顶栏内 ⇒ 触发它的正是「点顶栏按钮」（`App.vue:109`
     `toggleElder() → addToast(...)`）⇒ 用户点的是「盖住按钮的浮层」。
     `top` 口径与 T213 的 `.mr-toast` 一致（顶栏 max min-height 52px + 余量 ⇒ 64px）。 */
  position: fixed;
  top: 64px;
  right: 20px;
  z-index: 99999;
  display: flex;
  flex-direction: column;
  gap: 10px;
  pointer-events: none;
  max-width: 360px;
}

.toast-card {
  /* M85 附带修复②：卡体**不抢触点**，只有右上「关闭」按钮可点。
     原为 `pointer-events: auto` ⇒ 卡片覆盖区域内的底层控件在 toast 存续期（默认 3s）
     内一律「点了没反应」——实测 `/monitor` 顶部自选行的触屏「⋯」按钮命中区被压在
     卡片下的部分直接失效（32×24 → 有效 32×9），M85 运行时护栏 C1b 因此**间歇 FAIL**。
     改后点击穿透到下层元素（仍可点右上 ✕ 关掉），触屏/鼠标均更符合直觉。 */
  pointer-events: none;
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 12px 38px 12px 14px;
  border-radius: 12px;
  background: rgba(255, 255, 255, 0.92);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  box-shadow: 0 8px 30px rgba(0, 0, 0, 0.14), 0 2px 8px rgba(0, 0, 0, 0.06);
  border: 1px solid rgba(255, 255, 255, 0.6);
  overflow: hidden;
  font-size: 13px;
  color: #1f2937;
  animation: toast-in 0.28s cubic-bezier(0.22, 1, 0.36, 1) both;
}

/* 类型左侧色条 */
.toast-card::before {
  content: '';
  position: absolute;
  left: 0;
  top: 0;
  bottom: 0;
  width: 4px;
}
.toast-success::before { background: linear-gradient(#22c55e, #16a34a); }
.toast-error::before   { background: linear-gradient(#ef4444, #dc2626); }
.toast-warning::before { background: linear-gradient(#f59e0b, #d97706); }
.toast-info::before    { background: linear-gradient(#3b82f6, #2563eb); }

.toast-icon-wrap {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border-radius: 8px;
  flex-shrink: 0;
  font-size: 14px;
}
.toast-success .toast-icon-wrap { color: #16a34a; background: rgba(34, 197, 94, 0.12); }
.toast-error   .toast-icon-wrap { color: #dc2626; background: rgba(239, 68, 68, 0.12); }
.toast-warning .toast-icon-wrap { color: #d97706; background: rgba(245, 158, 11, 0.14); }
.toast-info    .toast-icon-wrap { color: #2563eb; background: rgba(59, 130, 246, 0.12); }

.toast-msg {
  flex: 1;
  line-height: 1.45;
  word-break: break-word;
}

.toast-close {
  pointer-events: auto;   /* M85：卡体置 none 后，仅「关闭」按钮重新接管点击 */
  position: absolute;
  top: 8px;
  right: 8px;
  width: 22px;
  height: 22px;
  display: flex;
  align-items: center;
  justify-content: center;
  border: none;
  background: transparent;
  color: #9ca3af;
  font-size: 12px;
  cursor: pointer;
  border-radius: 6px;
  transition: all 0.15s;
}
.toast-close:hover { color: #374151; background: rgba(0, 0, 0, 0.06); }

/* 自动消失进度条 */
.toast-progress {
  position: absolute;
  left: 4px;
  right: 0;
  bottom: 0;
  height: 3px;
  border-radius: 4px;
  background: linear-gradient(90deg, #22c55e, #3b82f6);
  transform-origin: left;
  animation: toast-progress linear both;
}
.toast-success .toast-progress { background: linear-gradient(90deg, #22c55e, #4ade80); }
.toast-error   .toast-progress { background: linear-gradient(90deg, #ef4444, #f87171); }
.toast-warning .toast-progress { background: linear-gradient(90deg, #f59e0b, #fbbf24); }
.toast-info    .toast-progress { background: linear-gradient(90deg, #3b82f6, #60a5fa); }

@keyframes toast-in {
  from { opacity: 0; transform: translateX(24px) scale(0.96); }
  to   { opacity: 1; transform: translateX(0) scale(1); }
}
@keyframes toast-progress {
  from { transform: scaleX(1); }
  to   { transform: scaleX(0); }
}

/* 退场动画 */
.toast-leave-active { transition: all 0.25s cubic-bezier(0.4, 0, 1, 1); }
.toast-leave-to { opacity: 0; transform: translateX(24px) scale(0.96); }
.toast-enter-active { transition: none; }
</style>
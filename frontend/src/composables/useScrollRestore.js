// ═══════════════════════════════════════════════════════════════
// useScrollRestore.js — keep-alive 切页滚动位置保持
// keep-alive 缓存组件状态但移除 DOM → 切回重建时 scrollTop 归 0。
// 关键：onDeactivated 触发时 DOM 已移出文档，scrollTop 读出来是 0——
// 必须用 onBeforeRouteLeave（路由离开前、DOM 还在）保存。
// 用法：const wrap = ref(null); useScrollRestore(wrap); <div ref="wrap" class="...">
// ═══════════════════════════════════════════════════════════════
import { onActivated, nextTick } from 'vue'
import { onBeforeRouteLeave } from 'vue-router'

export function useScrollRestore(elRef) {
  let saved = 0
  onBeforeRouteLeave(() => {
    if (elRef.value) saved = elRef.value.scrollTop
  })
  onActivated(() => {
    if (elRef.value && saved > 0) {
      nextTick(() => {
        if (elRef.value) elRef.value.scrollTop = saved
      })
    }
  })
}

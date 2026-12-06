// 通用状态持久化：勾选/选择/状态记录最后一次，刷新/切页自动恢复
import { watch } from 'vue'

export function restoreLocal(key, def) {
  try {
    const v = localStorage.getItem(key)
    return v === null ? def : JSON.parse(v)
  } catch (e) {
    return def
  }
}

// 给 ref 绑定持久化：恢复上次值 + 变化时自动写入
export function usePersist(ref, key, def) {
  // 恢复
  try {
    const v = localStorage.getItem(key)
    if (v !== null) ref.value = JSON.parse(v)
  } catch (e) { /* 忽略损坏数据 */ }
  // 保存（deep 监听数组/对象）
  watch(ref, (v) => {
    try { localStorage.setItem(key, JSON.stringify(v)) } catch (e) {}
  }, { deep: true })
}


/**
 * 输入事件兼容桥（2026-11-21，T701）
 *
 * 【病灶——本轮实测定位】
 * Tampermonkey 用户脚本《百度谷歌搜索引擎三列卡片展示自动续页版》的 `AC_FREE_SELECTION()`
 * 对**非百度/谷歌站点**（脚本头 `@match` 为「全部 URL」通配、且 `@include` 里含 localhost，
 * 所以本项目的 http://localhost:8080 也在注入范围内）
 * 在 **document 捕获阶段** 对下列事件统一 `stopPropagation()`：
 *
 *     ['selectstart', 'copy', 'cut', 'contextmenu', 'dragstart', 'mousedown', 'mouseup', 'keydown', 'keypress']
 *
 * 后果（全部与用户报障一一对应，且只在装了该脚本的 Chrome 里出现、Edge 正常）：
 *   · `contextmenu` 到不了行元素 ⇒ **右键菜单不弹**
 *   · `mousedown`/`mouseup` 到不了 canvas ⇒ **K 线鼠标拖拽平移失效**（lightweight-charts 内部全用 mouse 事件）
 *   · 旧版异动悬浮球用 `@mousedown` ⇒ **点了没反应**（现改为 pointer 事件后已好）
 *
 * 【修法：改用 Pointer Events】
 * 该脚本**没有**拦 `pointerdown`/`pointermove`/`pointerup`/`wheel`/`touch*`/`keydown(方向键)`。
 * 所以：
 *   1. 右键菜单 → 各行补 `@pointerdown.right`（PointerEvent.button === 2），与既有 `@contextmenu` 并存，
 *      重复触发同一个 show 函数是幂等的（Edge 下两条路都走，状态一致）。
 *   2. K 线拖拽 → 用 pointer 事件自己驱动 `timeScale().setVisibleLogicalRange()`。
 *      **必须条件启用**：未装脚本（Edge）时库原生的 mousedown 拖拽仍在工作，两条一起跑会双倍位移。
 *      故先用 `probeMouseCapture()` 自检「合成 mousedown 能否到达元素」再决定是否接管。
 *   3. 本模块只做探测，不改任何全局事件语义，也不触碰脚本的任何功能（选择/复制/翻译/翻页照旧）。
 */

/** 在元素上合成一次 mousedown，看它能否到达该元素（= document 捕获层没有被 stopPropagation 掐断）。 */
export function probeEventCapture(type) {
  try {
    if (typeof document === 'undefined' || !document.body) return true
    const el = document.createElement('div')
    el.style.cssText = 'position:absolute;left:-9999px;top:-9999px;width:1px;height:1px;'
    let hit = false
    const h = () => { hit = true }
    el.addEventListener(type, h)
    document.body.appendChild(el)
    try {
      const ev = type === 'contextmenu'
        ? new MouseEvent('contextmenu', { bubbles: true, cancelable: true, view: window })
        : new MouseEvent('mousedown', { bubbles: true, cancelable: true, view: window })
      el.dispatchEvent(ev)
    } finally {
      el.removeEventListener(type, h)
      el.remove()
    }
    return hit
  } catch (e) {
    return true   // 探测失败时按「未被拦」处理，绝不主动改变行为
  }
}

/** 鼠标事件是否被外部脚本在 document 捕获阶段掐断（true = 被拦，需要 pointer 兜底）。 */
export function mouseEventsBlocked() {
  return !probeEventCapture('mousedown')
}

/** contextmenu 是否被掐断（true = 右键菜单需要 pointerdown.right 兜底）。 */
export function contextMenuBlocked() {
  return !probeEventCapture('contextmenu')
}

/** 一次性探测结果缓存（探测本身会插入/移除一个 1px 元素，别每帧跑）。 */
let _cache = null
export function inputBlockState() {
  if (_cache) return _cache
  _cache = { mouse: mouseEventsBlocked(), ctx: contextMenuBlocked() }
  return _cache
}

/** 当前是否有非空文本选区（= 用户正在选内容准备复制）。 */
export function hasTextSelection() {
  try {
    const s = typeof window !== 'undefined' && window.getSelection ? window.getSelection() : null
    return !!(s && String(s.toString() || '').trim().length > 0)
  } catch (e) { return false }
}

/**
 * 安装兼容层（幂等）。三件事，都不触碰外部脚本的任何功能：
 *   1. 若 contextmenu 被掐断 ⇒ 在 **window 捕获阶段**（比 document 捕获更早，先于掐断者执行）
 *      对 `[data-ctx-touch]` 行内的右键 `preventDefault()`（避免「我们的菜单 + 浏览器原生菜单」叠两层）。
 *   2. **有选区时右键** ⇒ 掐断应用的行级 `@pointerdown.right`：
 *      此时用户的意图是「复制选中内容」，应让浏览器原生复制菜单出现，而不是弹我们的自定义菜单。
 *      （油猴脚本 V43 的新语义也是「有选区才放行原生菜单」，两边口径一致。）
 *   3. 把探测结果打到 console（便于确认「是不是外部脚本在拦」）。
 */
export function installInputCompat() {
  if (typeof window === 'undefined') return null
  if (window.__DSH_INPUT_COMPAT__) return window.__DSH_INPUT_COMPAT__
  const st = inputBlockState()
  window.__DSH_INPUT_COMPAT__ = st
  try {
    window.addEventListener('contextmenu', (e) => {
      const t = e.target
      const inRow = !!(t && t.closest && t.closest('[data-ctx-touch]'))
      if (!inRow) return
      if (hasTextSelection()) {
        // 有选区：用户要的是「复制选中内容」→ 掐断行的 @contextmenu.prevent（否则它会把原生菜单挡掉），
        // 自己也不 preventDefault ⇒ 浏览器原生「复制」菜单正常出现。
        e.stopPropagation()
        return
      }
      if (st.ctx) {
        // 无选区 + 外部脚本掐断了 contextmenu：行 handler 收不到，原生菜单会自己冒出来叠在我们的菜单上 ⇒ 挡掉。
        e.preventDefault()
      }
    }, true)
    // 有选区 + 右键：用户的意图是复制 → 别让行级 pointerdown.right 抢先弹自定义菜单。
    // 无论是否检测到外部拦截都装上（用户改好脚本后 contextmenu 不再被拦，但 pointerdown 仍会先触发）。
    window.addEventListener('pointerdown', (e) => {
      if (e.button !== 2) return
      if (!hasTextSelection()) return
      const t = e.target
      if (t && t.closest && t.closest('[data-ctx-touch]')) e.stopPropagation()
    }, true)
    const msg = '[input-compat] 探测结果 mousedown/contextmenu: ' +
      'mouse=' + (st.mouse ? 'BLOCKED' : 'ok') + ' contextmenu=' + (st.ctx ? 'BLOCKED' : 'ok') +
      (st.mouse || st.ctx ? ' → 已启用 pointer 兜底（右键菜单/图表拖拽改走 Pointer Events）' : '')
    console.log(msg)
  } catch (err) { /* 忽略 */ }
  return st
}

/* M85：触屏可达性全局桥 —— 把「原本仅右键可达」的上下文菜单，在触屏上开出两条入口。
 *
 * 病灶（M80 实测取证 + M85 横向盘点）：全站 8 处 `@contextmenu.prevent` 是行/卡的**唯一入口**，
 * 触屏（coarse 指针）既无右键、浏览器也**不会**把长按翻成 contextmenu（iOS Safari 从不触发，
 * 实测 CDP 长按 750ms 时 contextmenu 触发数 = 0）⇒ 手机用户「点了没反应」。
 *
 * 本模块**不重复实现菜单**，只做两件事：
 *   ① `openCtxAt(el, x, y)` —— 在行/卡元素上**合成**一个 `contextmenu` 事件（bubbles），
 *      从而复用各页既有的 `@contextmenu.prevent="showCtx(...)"` 处理器（零改动既有菜单逻辑）；
 *   ② `installCtxTouch()` —— 全局长按识别：`[data-ctx-touch]` 元素上按住 ≥500ms（未滑动）
 *      即合成 contextmenu，并**武装布尔标记**——随后那**一次** click 被消费（不误触行的选中/跳转）。
 *      标记与「按住时长」无关（旧实现的 700ms 时间窗在按住 >1.2s 时失效，见下方 ARM/CONSUME 注释）。
 *
 * 可见入口由全局组件 `<CtxMore />`（`components/CtxMore.vue`）提供，样式在
 * `assets/style.css` 的 `.ctx-more`（fine 指针 `display:none` —— 桌面零视觉变化，右键路径不变；
 * coarse 指针恒显，`::before` 外扩保证命中区 ≥32px）。
 */

export const CTX_TOUCH_ATTR = 'data-ctx-touch'
export const CTX_TOUCH_SEL = '[data-ctx-touch]'
export const CTX_LP_MS = 500          // 长按阈值
export const CTX_MOVE_TOL = 10        // 滑动容差（px）——超过即取消长按（让位给滚动）
export const CTX_SUPPRESS_TTL_MS = 10000  // 兜底解除：armed 后该 click 迟迟不来（如 touchcancel）→ 超此值自动失效

let _installed = false
// M85 审查轮修复：抑制语义＝**布尔标记**（与按住时长无关）。
//   旧实现是「从长按定时器触发点起算的时间窗」（`_suppressUntil = Date.now() + 700`）——
//   窗口起点钉在 T+500ms、只覆盖到 T+1200ms；而合成 click 在 **touchend** 才补发
//   ⇒ 用户按住 >「阈值 + 窗口」(≈1.2s) 时 click 落到窗口外：菜单开着的同时行被误选中/跳转。
//   即「按得越久越必现」的隐性缺陷。
//   改为：长按一触发即**武装**，随后**下一次** click 被消费（一次性·与按住时长无关）；
//   `CTX_SUPPRESS_TTL_MS` 仅作兜底解除（保证 arm 后长期无 click 时不残留标记）。
let _suppressClick = false
let _suppressAt = 0

/** 长按触发时武装「吞掉下一次 click」标记（布尔标记 · 与按住时长无关）。 */
export function armCtxClickSuppress() { _suppressClick = true; _suppressAt = Date.now() }

/** 取用标记：true = 这次 click 是长按后的合成 click（应吞）；用后即清（一次性）。 */
export function consumeCtxClickSuppress() {
  const armed = _suppressClick && (Date.now() - _suppressAt) <= CTX_SUPPRESS_TTL_MS
  _suppressClick = false
  return armed
}

/** 在 el 上合成 contextmenu（复用该元素的 @contextmenu.prevent 处理器）。 */
export function openCtxAt(el, x, y) {
  if (!el || typeof MouseEvent === 'undefined') return false
  el.dispatchEvent(new MouseEvent('contextmenu', {
    bubbles: true, cancelable: true, view: window,
    clientX: Math.round(x), clientY: Math.round(y),
  }))
  return true
}

/** 「⋯」按钮 → 找到所属行/卡，在其按钮下方合成 contextmenu。 */
export function openCtxFromButton(btn) {
  if (!btn || !btn.closest) return false
  const row = btn.closest(CTX_TOUCH_SEL)
  if (!row) return false
  const r = btn.getBoundingClientRect()
  return openCtxAt(row, r.left + r.width / 2, r.bottom + 2)
}

/** 安装全局长按桥（幂等；App 挂载时调用一次）。 */
export function installCtxTouch(doc) {
  if (_installed) return
  const d = doc || (typeof document !== 'undefined' ? document : null)
  if (!d) return
  _installed = true

  let timer = null, sx = 0, sy = 0, el = null
  const cancel = () => { if (timer) { clearTimeout(timer); timer = null } }

  const onStart = (e) => {
    cancel()
    if (!e.touches || e.touches.length !== 1) return      // 多指 = 缩放/手势，不参与
    const tg = e.target
    if (!tg || !tg.closest || tg.closest('.ctx-more')) return  // 「⋯」按钮自身交给 click
    const row = tg.closest(CTX_TOUCH_SEL)
    if (!row) return
    const t = e.touches[0]
    sx = t.clientX; sy = t.clientY; el = row
    timer = setTimeout(() => {
      timer = null
      armCtxClickSuppress()
      openCtxAt(el, sx, sy)
      try { if (navigator.vibrate) navigator.vibrate(15) } catch (err) { /* 忽略 */ }
    }, CTX_LP_MS)
  }
  const onMove = (e) => {
    if (!timer || !e.touches || !e.touches.length) return
    const t = e.touches[0]
    if (Math.abs(t.clientX - sx) > CTX_MOVE_TOL || Math.abs(t.clientY - sy) > CTX_MOVE_TOL) cancel()
  }
  const onEnd = () => cancel()
  // 长按已开菜单 → 吞掉这次触摸产生的合成 click（否则行会被选中/跳转，菜单刚开就被自己的点击关掉）
  const onClickCapture = (e) => {
    if (consumeCtxClickSuppress()) { e.stopPropagation(); e.preventDefault() }
  }

  d.addEventListener('touchstart', onStart, { capture: true, passive: true })
  d.addEventListener('touchmove', onMove, { capture: true, passive: true })
  d.addEventListener('touchend', onEnd, { capture: true, passive: true })
  d.addEventListener('touchcancel', onEnd, { capture: true, passive: true })
  d.addEventListener('click', onClickCapture, true)
}

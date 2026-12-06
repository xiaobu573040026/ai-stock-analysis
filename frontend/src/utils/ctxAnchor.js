/**
 * 右键菜单视口自适应（2026-11-21，T697）
 *
 * 病灶（实测，1750×784 视口、31 只自选、菜单实测高 309px）：
 *   · FavoritesView 用 `y = Math.min(clientY, innerHeight - 220)` 夹取 —— 但真实菜单高 **309px**，
 *     常量 220 是错的 ⇒ 从第 6 行往下，菜单底部溢出视口 42~89px（T 项「分组/刷新详情/删除」被切掉）。
 *   · 其余 8 处（AStock / Trading / Selection / Similar / PreMarket / Monitor / MarketRanks / MarketIndexBar）
 *     只做了 `Math.max(pad, x/y)` **下界**，完全没有上界 ⇒ 在右下角右键时菜单大半跑到屏幕外。
 *
 * 修法：菜单渲染后（nextTick）**实测**它的包围盒，把溢出的部分整体推回视口内（位移，不改尺寸）。
 *   直接写 DOM 的 left/top（menu 每次打开都是新渲染，Vue 的 :style 会重置，因此每次都会重新修正）。
 *   这样不依赖任何硬编码高度，菜单项增减（分组数变化）也不用再改常量。
 */
import { nextTick } from 'vue'

export const MENU_PAD = 8

/** 把已渲染的 fixed 定位菜单整体推回视口内；返回是否发生了位移。 */
export function fitMenuIntoViewport(el, pad = MENU_PAD) {
  if (!el) return false
  const r = el.getBoundingClientRect()
  if (!r.width || !r.height) return false
  const vw = window.innerWidth, vh = window.innerHeight
  let dx = 0, dy = 0
  if (r.right > vw - pad) dx = (vw - pad) - r.right
  if (r.left + dx < pad) dx = pad - r.left
  if (r.bottom > vh - pad) dy = (vh - pad) - r.bottom
  if (r.top + dy < pad) dy = pad - r.top
  if (!dx && !dy) return false
  const curLeft = parseFloat(el.style.left || '0') || 0
  const curTop = parseFloat(el.style.top || '0') || 0
  el.style.left = Math.round(curLeft + dx) + 'px'
  el.style.top = Math.round(curTop + dy) + 'px'
  return true
}

/** 下一帧后修正（菜单刚被 v-if 渲染出来时调用）。 */
export function fitMenuSoon(resolveEl, pad = MENU_PAD) {
  nextTick(() => {
    let el = null
    try {
      el = typeof resolveEl === 'function' ? resolveEl() : resolveEl
      if (typeof el === 'string') el = document.querySelector(el)
    } catch (e) { el = null }
    fitMenuIntoViewport(el, pad)
  })
}

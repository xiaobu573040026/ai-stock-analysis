import { createApp } from 'vue'
import { createPinia } from 'pinia'
import App from './App.vue'
import router from './router'
import './styles/variables.css'
import './assets/style.css'
// KaTeX 公式样式（渲染器里不能引，Node 测试会崩，放入口由 Vite 打包字体）
import 'katex/dist/katex.min.css'
// FontAwesome 图标字体：必须在入口 import 让 Vite 打包 woff2 到 dist
// （历史教训：写在 index.html <link href="/src/..."> 静态引入，构建时不打包，
//   生产环境图标字体 404 → 所有 fa- 图标显示为方框，即用户看到的"字体乱码"）
import './assets/fontawesome/css/all.min.css'

// ═══ 旧版浏览器兼容 polyfill ═══
// Array.prototype.at（Chrome 92+/Edge 92+ 才支持）：构建产物里 markdown-it v15 用了 .at(-1)，
// 老 Chrome/Edge 调用时 TypeError → AI 分析页 markdown 渲染失败。一行兜底全站兼容。
if (!Array.prototype.at) {
  Array.prototype.at = function (index) {
    const n = Number(index)
    const len = this.length
    const i = n < 0 ? Math.max(len + n, 0) : Math.min(n, len - 1)
    return i < 0 || i >= len ? undefined : this[i]
  }
}

// ── M85：触屏可达性全局桥 ──
// ① 全局注册「更多操作」按钮（各页行/卡内 <CtxMore /> 即可，样式见 assets/style.css .ctx-more）；
// ② 全局长按识别：`[data-ctx-touch]` 行/卡上按住 ≥500ms → 合成 contextmenu，复用既有菜单。
import CtxMore from './components/CtxMore.vue'
import { installCtxTouch } from './utils/ctxTouch'

const app = createApp(App)
app.use(createPinia())
app.use(router)
app.component('CtxMore', CtxMore)
installCtxTouch()

// ── T701：外部用户脚本兼容层 ──
// Tampermonkey《百度谷歌三列卡片展示自动续页版》对非搜索引擎站点在 document 捕获阶段
// stopPropagation(['contextmenu','mousedown','mouseup',...])，会让右键菜单与图表拖拽失效。
// 这里探测并只在「确实被拦」时补一层 pointer 兜底，未装脚本的环境行为完全不变。
import { installInputCompat } from './utils/interactionBridge'
if (document.readyState !== 'loading') installInputCompat()
else document.addEventListener('DOMContentLoaded', installInputCompat, { once: true })

// ── 全局错误兜底：任何运行时错误不白屏，显示可读错误提示（兼容性排查用） ──
app.config.errorHandler = (err, instance, info) => {
  const msg = (err && err.message) ? err.message : String(err)
  console.error('[AppError]', info || '', msg)
  let el = document.querySelector('#app-error')
  if (!el) {
    el = document.createElement('div')
    el.id = 'app-error'
    el.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:99999;background:#fff1f0;color:#cf1322;border-bottom:2px solid #ffa39e;padding:10px 16px;font:13px/1.6 system-ui,sans-serif;'
    document.body.appendChild(el)
  }
  el.textContent = '页面运行出错：' + msg.slice(0, 300) + '（请截图此提示反馈）'
  el.style.display = 'block'
}
window.addEventListener('error', (e) => {
  const msg = (e && e.message) ? e.message : String(e.error || '')
  if (!msg) return
  let el = document.querySelector('#app-error')
  if (!el) {
    el = document.createElement('div')
    el.id = 'app-error'
    el.style.cssText = 'position:fixed;top:0;left:0;right:0;z-index:99999;background:#fff1f0;color:#cf1322;border-bottom:2px solid #ffa39e;padding:10px 16px;font:13px/1.6 system-ui,sans-serif;'
    document.body.appendChild(el)
  }
  el.textContent = '脚本错误：' + msg.slice(0, 300) + '（请截图此提示反馈）'
  el.style.display = 'block'
})
window.addEventListener('unhandledrejection', (e) => {
  const msg = (e && e.reason && e.reason.message) ? e.reason.message : String((e && e.reason) || 'Promise 异常')
  console.error('[UnhandledRejection]', msg)
})

app.mount('#app')

// ═══ 疑似空白自愈（Chrome 兼容终极兜底）═══
// 场景：K线页已查询（sessionStorage 标记）但 8 秒后主图仍无 canvas——可能渲染管线被旧代码/
// 坏缓存/异常状态卡死 → 自动刷新一次强制重来。sessionStorage 防循环（每次会话最多自愈 1 次）。
// DM-078：8s→15s——冷加载时后端拉全历史 K 线动辄数秒，8s 阈值易误触发整页刷新打断用户
setTimeout(() => {
  try {
    // 分时模式下主图容器 v-show 隐藏，本来就没有 canvas——不算"空白"，跳过自愈
    const mode = localStorage.getItem('kline_chart_mode') || 'kline'
    if (mode === 'intraday') return
    if (location.pathname === '/kline' &&
        sessionStorage.getItem('kline_queried') === '1' &&
        !sessionStorage.getItem('kline_selfhealed')) {
      const wrap = document.querySelector('.chart-wrap')
      const canvases = wrap ? wrap.querySelectorAll('canvas').length : 0
      if (canvases === 0) {
        console.warn('[SelfHeal] K线主图未渲染，自动刷新一次')
        sessionStorage.setItem('kline_selfhealed', '1')
        location.reload()
      }
    }
  } catch (e) {}
}, 15000)

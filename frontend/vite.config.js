import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// DM-127：动态端口支持——由统一启动器 dev.py 注入环境变量：
//   VITE_PORT          前端 dev server 端口（默认 5173；端口冲突时启动器探测空闲端口注入）
//   VITE_BACKEND_PORT  后端 Flask 实际端口（默认 8080；冲突换端口时 proxy 需同步指向新后端端口）
const devPort = parseInt(process.env.VITE_PORT || '5173', 10)
const backendPort = parseInt(process.env.VITE_BACKEND_PORT || '8080', 10)

// ── M90：剔除「死字体回退」──────────────────────────────────────────────
// @font-face 的 src 是「按序取第一个浏览器支持的格式」——本项目所有字体
// （FontAwesome 6/5/v4 + KaTeX 20 款）都把 woff2 排在首位 ⇒ Edge/Chrome
// **从不请求** ttf/woff（2026-10-13 实测：/market 首屏 0 次 ttf 请求）。
// 但 Vite 仍按 CSS 里的回退声明把它们打进 dist（本仓 44 个 / 1.40MB 死负载）。
// 本插件在产物层：① 含 woff2 的 @font-face 里删掉 ttf/woff 回退项；
// ② 删除因此不再被任何 CSS 引用的 ttf/woff 资产（仍被引用者保留 ⇒ 不误删字体）。
function stripDeadFontFallbacks() {
  const FALLBACK = /,url\([^)]+\.(?:ttf|woff)\)\s*format\("(?:truetype|woff)"\)/g
  return {
    name: 'm90-strip-dead-font-fallbacks',
    enforce: 'post',
    generateBundle(_opts, bundle) {
      const text = a => (typeof a.source === 'string' ? a.source : Buffer.from(a.source).toString('utf8'))
      for (const file of Object.keys(bundle)) {
        const a = bundle[file]
        if (!file.endsWith('.css') || a.type !== 'asset') continue
        const css = text(a)
        if (!css.includes('format("woff2")')) continue
        const out = css.replace(/@font-face\{[^}]*\}/g, face =>
          face.includes('format("woff2")') ? face.replace(FALLBACK, '') : face)
        if (out !== css) a.source = out
      }
      const cssAll = Object.keys(bundle)
        .filter(f => f.endsWith('.css') && bundle[f].type === 'asset')
        .map(f => text(bundle[f])).join('\n')
      const removed = []
      for (const file of Object.keys(bundle)) {
        const a = bundle[file]
        if (a.type !== 'asset' || !/\.(ttf|woff)$/i.test(file)) continue
        if (cssAll.includes(file.split('/').pop())) continue // 仍被引用（无 woff2 的字体）→ 保留
        delete bundle[file]
        removed.push(file)
      }
      if (removed.length) this.info(`[m90] 移除死字体回退 ${removed.length} 个（未被任何 CSS 引用）`)
    },
  }
}

export default defineConfig({
  plugins: [vue(), stripDeadFontFallbacks()],
  server: {
    port: devPort,
    strictPort: true, // 端口冲突不自动 +1——由启动器统一探测分配，避免 vite 静默换端口导致访问地址不可控
    proxy: {
      '/api': {
        target: `http://127.0.0.1:${backendPort}`,
        changeOrigin: true,
      }
    }
  }
})

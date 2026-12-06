/**
 * tools/check_icons.cjs —— FontAwesome 图标可用性检测（本项目裁剪字体专用）
 *
 * 背景：本地 `src/assets/fontawesome/` 是**裁剪版**——CSS 保留了图标 class 定义，
 * 但 woff2 字体缺部分字形，缺失的图标渲染为**空白**（肉眼/静态检查发现不了）。
 * 已实测缺失：fa-copy / fa-clipboard / fa-clipboard-list / fa-file-copy / fa-clone /
 *            fa-code / fa-pen / fa-share / fa-scissors / fa-flask / fa-clipboard-check / fa-check
 *
 * 用法：
 *   node tools/check_icons.cjs fa-copy fa-clipboard fa-dna
 *   node tools/check_icons.cjs --all      # 检测项目里实际用到的全部图标
 *
 * 输出：有字形的 ✓ / 缺字形的 ✗
 * 实现：注入隐藏容器 → 用 canvas 量「该 codepoint 在 FA 字体下的宽度」与「notdef 占位宽度」对比
 */
const puppeteer = require('puppeteer-core')
const fs = require('fs')
const path = require('path')

const ROOT = path.resolve(__dirname, '..')
const FA_CSS = path.join(ROOT, 'frontend/src/assets/fontawesome/css/all.min.css')
const CAND = [
  'C:/Users/SGY666/AppData/Local/Programs/WorkBuddy/resources/vendor/msedge/msedge.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
]

function collectFromProject() {
  const dirs = [path.join(ROOT, 'frontend/src')]
  const names = new Set()
  const walk = (d) => {
    for (const f of fs.readdirSync(d, { withFileTypes: true })) {
      const full = path.join(d, f.name)
      if (f.isDirectory()) { walk(full); continue }
      if (!/\.(vue|js)$/.test(f.name)) continue
      const txt = fs.readFileSync(full, 'utf8')
      for (const m of txt.matchAll(/fa-[a-z0-9-]+/g)) names.add(m[0])
    }
  }
  dirs.forEach(walk)
  return [...names].sort()
}

// 从 CSS 取 codepoint（精确匹配 .fa-xxx:before）
function codepoints(css, icons) {
  const out = {}
  for (const n of icons) {
    const re = new RegExp('\\.' + n + ':before\\{content:"\\\\([0-9a-fA-F]+)"')
    const m = css.match(re)
    if (m) out[n] = parseInt(m[1], 16)
  }
  return out
}

;(async () => {
  let icons = process.argv.slice(2)
  if (!icons.length) {
    console.log('用法: node tools/check_icons.cjs <图标名...> | --all')
    process.exit(1)
  }
  const all = icons[0] === '--all'
  if (all) icons = collectFromProject()

  const css = fs.readFileSync(FA_CSS, 'utf8')
  const cps = codepoints(css, icons)
  const exe = CAND.find((p) => fs.existsSync(p))
  if (!exe) { console.error('未找到浏览器'); process.exit(1) }

  const b = await puppeteer.launch({ executablePath: exe, headless: 'new', args: ['--no-sandbox'] })
  const p = await b.newPage()
  await p.goto('http://localhost:8080/evolve', { waitUntil: 'networkidle2', timeout: 45000 })
  await new Promise((r) => setTimeout(r, 5000))
  await p.evaluate(async () => { if (document.fonts?.ready) await document.fonts.ready })

  const result = await p.evaluate((map) => {
    const cv = document.createElement('canvas')
    const ctx = cv.getContext('2d')
    // notdef / 不可见字符的基准宽度
    ctx.font = '900 24px "Font Awesome 6 Free"'
    const notdef = ctx.measureText('\uFFFF').width
    const out = {}
    for (const [name, cp] of Object.entries(map)) {
      ctx.font = '900 24px "Font Awesome 6 Free"'
      const w = ctx.measureText(String.fromCodePoint(cp)).width
      out[name] = { w: Math.round(w), notdef: Math.round(notdef), ok: w > 0.5 && Math.abs(w - notdef) > 0.5 }
    }
    return out
  }, cps)

  const missing = []
  console.log('\n=== 图标可用性 ===')
  for (const n of icons) {
    const r = result[n]
    if (!r) { console.log('  ? ' + n + '（CSS 无定义）'); continue }
    if (r.ok) console.log('  ✓ ' + n + ' (w=' + r.w + ')')
    else { console.log('  ✗ ' + n + ' (缺字形)'); missing.push(n) }
  }
  console.log('\n结论：' + (icons.length - missing.length) + '/' + icons.length + ' 可用')
  if (missing.length) console.log('缺字形：' + missing.join(', '))
  await b.close()
  process.exit(missing.length ? 2 : 0)
})().catch((e) => { console.error('ERR', e.message); process.exit(1) })

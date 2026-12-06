/**
 * AI 报告渲染器 v3 —— GitHub 顶级 AI 对话产品同款渲染栈
 * 引擎：markdown-it（VitePress 同款）+ Shiki（VS Code 同款代码高亮，ChatGPT/DeepSeek 在用）
 *       + KaTeX 公式（LobeChat 同款）+ 锚点 + 任务列表
 * 职责分层：
 *   1. normalizeMarkdown —— LLM 脏格式清洗（标题/表格/分隔线粘连修复，各家产品标配预处理）
 *   2. markdown-it 完整解析（GFM 表格/链接/引用/列表）
 *   3. Shiki 代码高亮（VSCode 深色主题，内联样式零依赖）
 *   4. KaTeX 数学公式（$...$ 行内 / $$...$$ 块级）
 *   5. 后处理：风险警示条
 */
import MarkdownIt from 'markdown-it'
import markdownItAnchor from 'markdown-it-anchor'
import markdownItTaskLists from 'markdown-it-task-lists'
import texmath from 'markdown-it-texmath'
import katex from 'katex'

// ══════════════════════════════════════════════════════════════
// Shiki 代码高亮（M91 · 改为**按需加载**）
//   原实现把 `shiki/core` 等**静态 import 在顶层**且在模块求值时就 `createHighlighterCore(...)`
//   ⇒ AnalysisView 模块一被求值（进 /analysis，甚至 App.vue 意图/空闲预取它）就立刻拉
//   `onig-*.wasm`（466,610 B），用户从不看代码块也全额付这笔带宽。
//   现在：不顶层 import shiki；只有 fence 渲染器真的遇到 ``` 代码块时 `ensureHighlighter()`
//   才 `import('./shikiHighlighter.js')`（独立异步 chunk）拉起高亮器。
//   加载完成前代码块降级纯文本；就绪后由 `onHighlighterReady` 回调触发视图重渲染切到高亮。
// ══════════════════════════════════════════════════════════════
const SHIKI_THEME_NAME = 'github-dark'
let highlighter = null
let hlLoading = null
const hlReadyCbs = new Set()

/** 注册「高亮器就绪」回调；若已就绪则立即调用。返回解绑函数。 */
export function onHighlighterReady(cb) {
  if (typeof cb !== 'function') return () => {}
  if (highlighter) { try { cb() } catch (e) { console.warn(e) } return () => {} }
  hlReadyCbs.add(cb)
  return () => hlReadyCbs.delete(cb)
}

/** 高亮器是否已就绪（供视图/测试判断，不触发加载）。 */
export function isHighlighterReady() { return !!highlighter }

/** 惰性创建高亮器（幂等）。**只由 fence 渲染器触发**——无代码块则永不加载 shiki/onig。 */
export function ensureHighlighter() {
  if (highlighter) return Promise.resolve(highlighter)
  if (hlLoading) return hlLoading
  hlLoading = import('./shikiHighlighter.js')
    .then(m => m.createHighlighter())
    .then(h => {
      highlighter = h
      for (const cb of [...hlReadyCbs]) {
        try { cb() } catch (e) { console.warn('[Render] onHighlighterReady 回调异常:', e) }
      }
      hlReadyCbs.clear()
      return h
    })
    .catch(e => {
      console.warn('[Render] Shiki 初始化失败，代码块降级为纯文本:', e)
      hlLoading = null   // 允许后续代码块重试
    })
  return hlLoading
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]))
}

// ══════════════════════════════════════════════════════════════
// HTML 净化（XSS 防护）—— 安全白名单方案
// markdown-it 开启 html:true 允许 LLM 输出内联 HTML，若原样渲染：
//   <script>/<img onerror=...>/<iframe>/<a href="javascript:...">/style="position:fixed"
// 都会在聊天容器内执行/破坏页面。因此渲染后必须过本净化器：
//   1. 标签白名单：仅允许排版所需安全标签，script/style/iframe/object/embed/form 等一律剔除
//   2. 属性白名单：事件属性(on*)全删；href/src 仅允许 http/https/mailto/tel/data:image 协议
//   3. style 属性白名单：仅放行安全 CSS 属性（color/background/font-size 等，Shiki 高亮需要），
//      剔除 position/fixed/absolute/z-index/url()/expression/@import 等注入
//   4. KaTeX 特例：class 含 katex 的元素（可信库输出）放行其 style，保证公式布局正确
//   5. 文本内容安全：用 textContent 重建，天然转义
// ══════════════════════════════════════════════════════════════
const ALLOWED_TAGS = new Set([
  'p', 'br', 'hr', 'strong', 'b', 'em', 'i', 'u', 's', 'del', 'mark', 'sub', 'sup',
  'code', 'pre', 'ul', 'ol', 'li',
  'table', 'thead', 'tbody', 'tfoot', 'tr', 'th', 'td',
  'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
  'blockquote', 'a', 'img', 'span', 'div', 'input', 'details', 'summary',
])
const GLOBAL_ATTRS = ['class', 'title', 'id', 'style']  // style 必须在白名单内，才能进入下方 style 安全过滤特判（否则提前被删）
const TAG_ATTRS = {
  'a': ['href', 'target', 'rel'],
  'img': ['src', 'alt', 'width', 'height'],
  'input': ['type', 'checked', 'disabled'],
  'td': ['colspan', 'rowspan'],
  'th': ['colspan', 'rowspan'],
  'code': ['class'],
}
const SAFE_URL_RE = /^(https?:|mailto:|tel:|data:image\/)/i
// 允许保留的 CSS 属性（Shiki token 高亮 color/background、KaTeX 尺寸等）
const SAFE_CSS_RE = /^(color|background(-color)?|font(-size|-style|-weight)?|height|width|min-width|max-width|vertical-align|padding(-top|-right|-bottom|-left)?|margin(-top|-right|-bottom|-left)?|border(-top|-right|-bottom|-left)?(-style|-width|-color)?|border-radius|text-align|white-space|box-sizing|display)$/
const UNSAFE_CSS_VALUE_RE = /(position|fixed|absolute|z-index|javascript|expression|@import|url\()/i

function sanitizeStyleAttr(styleStr, isKatex) {
  if (!styleStr) return ''
  // KaTeX 可信输出：整体放行（库自身生成，无用户注入面）
  if (isKatex) return styleStr.replace(/[\r\n]+/g, ' ').slice(0, 2000)
  const parts = styleStr.split(';')
  const safe = []
  for (const p of parts) {
    const kv = p.split(':')
    const prop = (kv[0] || '').trim().toLowerCase()
    const val = (kv.slice(1).join(':') || '').trim()
    if (!prop || !val) continue
    if (!SAFE_CSS_RE.test(prop)) continue
    if (UNSAFE_CSS_VALUE_RE.test(val)) continue
    safe.push(`${prop}:${val}`)
  }
  return safe.join(';')
}

function sanitizeHtml(html) {
  if (!html) return html
  try {
    const doc = new DOMParser().parseFromString(html, 'text/html')
    const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_ELEMENT)
    const nodes = []
    while (walker.nextNode()) nodes.push(walker.currentNode)
    // 倒序遍历（先处理深层），便于无痛移除
    for (let i = nodes.length - 1; i >= 0; i--) {
      const el = nodes[i]
      const tag = el.tagName.toLowerCase()
      if (!ALLOWED_TAGS.has(tag)) {
        // 危险标签（script/style/iframe/...）：丢弃元素，保留其文本内容
        if (['script', 'style', 'iframe', 'object', 'embed', 'form', 'frame', 'svg', 'math', 'link', 'meta', 'base'].includes(tag)) {
          el.remove()
        } else {
          // 未知标签：替换为其文本内容（不保留标签，防未知注入面）
          const frag = doc.createDocumentFragment()
          while (el.firstChild) frag.appendChild(el.firstChild)
          el.replaceWith(frag)
        }
        continue
      }
      // 属性白名单
      const allowed = new Set([...GLOBAL_ATTRS, ...(TAG_ATTRS[tag] || [])])
      for (const attr of [...el.attributes]) {
        const name = attr.name.toLowerCase()
        if (name.startsWith('on')) { el.removeAttribute(attr.name); continue }  // 事件属性全删
        if (!allowed.has(name)) { el.removeAttribute(attr.name); continue }
        if (name === 'href' || name === 'src') {
          const v = (attr.value || '').trim()
          if (!SAFE_URL_RE.test(v)) { el.removeAttribute(attr.name); continue }  // javascript: 等剔除
        }
        if (name === 'style') {
          const safe = sanitizeStyleAttr(attr.value, (el.className || '').includes('katex'))
          if (safe) el.setAttribute('style', safe)
          else el.removeAttribute('style')
        }
      }
      // 元素级防护：a 必须有 href 才保留（无 href 的 a 降级为 span）
      if (tag === 'a' && !el.getAttribute('href')) {
        el.removeAttribute('target')
        el.removeAttribute('rel')
      }
    }
    return doc.body.innerHTML
  } catch (e) {
    console.warn('[Render] sanitize 失败，退回纯文本:', e)
    return escapeHtml(String(html))
  }
}

// ══════════════════════════════════════════════════════════════
// markdown-it 引擎（含全部插件）
// ══════════════════════════════════════════════════════════════
const md = new MarkdownIt({
  html: true,        // 允许 LLM 输出的内联 HTML（<br> 等）
  linkify: true,     // 裸 URL 自动转链接
  breaks: true,      // 单换行也保留（LLM 报告习惯单换行分句）
  highlight: (str, lang) => {
    // 兜底 highlight（markdown-it 同步接口）——实际高亮走下方 fence 渲染器
    return `<pre class="hl-fallback"><code>${escapeHtml(str)}</code></pre>`
  },
})
// 标题锚点（DeepSeek 官网风格，悬停显示锚链）
md.use(markdownItAnchor, {
  slugify: s => encodeURIComponent(String(s).trim().replace(/\s+/g, '-').toLowerCase()),
  permalink: false,
})
// 任务列表 checkbox（豆包/Notion 风格）
md.use(markdownItTaskLists, { enabled: true, label: true, labelAfter: false })
// 数学公式 KaTeX（LobeChat 同款引擎）
md.use(texmath, {
  engine: katex,
  delimiters: 'dollars',   // $...$ 行内、$$...$$ 块级
  katexOptions: { throwOnError: false, output: 'html' },
})

// ── 代码块渲染：语言标签 + 复制按钮 + Shiki VSCode 主题高亮 ──
const defaultFence = md.renderer.rules.fence || ((tokens, idx, options, env, self) => self.renderToken(tokens, idx, options))
md.renderer.rules.fence = (tokens, idx, options, env, self) => {
  const token = tokens[idx]
  const info = (token.info || '').trim()
  const lang = info.split(/\s+/)[0] || ''
  const code = token.content || ''
  let body
  if (highlighter) {
    const loaded = highlighter.getLoadedLanguages()
    const useLang = lang && loaded.includes(lang) ? lang : 'text'
    try {
      body = highlighter.codeToHtml(code, { lang: useLang, theme: SHIKI_THEME_NAME })
    } catch (e) {
      body = `<pre class="hl-fallback"><code>${escapeHtml(code)}</code></pre>`
    }
  } else {
    // M91：首次遇到代码块 → 拉起惰性 shiki/onig chunk（不阻塞本次渲染，先给纯文本即可）
    ensureHighlighter()
    body = `<pre class="hl-fallback"><code>${escapeHtml(code)}</code></pre>`
  }
  const langLabel = lang || 'text'
  return `<div class="code-block"><div class="code-hd"><span class="code-dot"></span><span class="code-lang">${escapeHtml(langLabel)}</span><button class="code-copy" title="复制代码">复制</button></div>${body}</div>`
}

// ── 链接新窗口打开 ──
const defaultLinkOpen = md.renderer.rules.link_open || ((tokens, idx, options, env, self) => self.renderToken(tokens, idx, options))
md.renderer.rules.link_open = (tokens, idx, options, env, self) => {
  tokens[idx].attrSet('target', '_blank')
  tokens[idx].attrSet('rel', 'noopener noreferrer')
  return defaultLinkOpen(tokens, idx, options, env, self)
}

// ══════════════════════════════════════════════════════════════
// LLM 脏格式清洗（多轮规范化直到稳定）
// ══════════════════════════════════════════════════════════════
function normalizeLine(ln) {
  for (let i = 0; i < 6; i++) {
    const next = applyRules(ln)
    if (next === ln) break
    ln = next
    // 切分已产生新行（含 \n）：停止内循环，交给外层 join('\n') 拆行后逐行再处理，
    // 避免把含 \n 的多行串反复喂给 2.5/2.6 导致空行爆炸
    if (ln.includes('\n')) break
  }
  return ln
}

function applyRules(ln) {
  const trimmed = ln.trim()
  const isHeading = /^#{1,4}\s*\S/.test(trimmed)
  // 0) 行中标题切分：LLM 常把 `##N.标题` 埋在行中间（`**粗体**##1.核心结论`、`正文。##2.趋势研判`、`##A###B`）
  // 循环找所有 `##`（2-4 个 #），取第一个"行中且前一个字符非 #"的位置切分
  {
    const re = /#{2,4}\s*\S/g
    let m0
    while ((m0 = re.exec(ln))) {
      if (m0.index > 0 && !ln.slice(0, m0.index).endsWith('#')) {
        ln = ln.slice(0, m0.index) + '\n\n' + ln.slice(m0.index).trimStart()
        return ln
      }
    }
  }
  // 1) 标题：# 后紧贴非空白（`##标题`）→ 补空格
  if (isHeading && /^#{1,4}[^#\s]/.test(trimmed)) {
    ln = ln.replace(/^(#{1,4})(?=[^#\s])/, '$1 ')
  }
  // 1.5) 标题 + 正文粘连：`##标题**数据**：...` → 首个 ** 前切分
  // 注意：若标题后紧跟表格（含 |-- 分隔线），让位给 1.6 处理，避免把表格劈成两半
  const hasTableAfter = isHeading && (() => {
    const p = ln.indexOf('|')
    return p > 0 && /\|[-:|\s]+\|/.test(ln.slice(p))
  })()
  if (!hasTableAfter) {
    const headingMatch = ln.match(/^(#{1,4}\s+\S.*?)\s*(\*\*[^*]+\*\*)/)
    if (headingMatch && headingMatch[1].length < 80) {
      ln = headingMatch[1] + '\n\n' + ln.slice(headingMatch[1].length).trimStart()
      return ln
    }
  }
  // 1.6) 标题后紧跟表格：`###标题|表头|` → 首个 | 前切分
  if (isHeading) {
    const pipeIdx = ln.indexOf('|')
    if (pipeIdx > 0) {
      const after = ln.slice(pipeIdx)
      if (after.startsWith('|') && /\|[-:|\s]+\|/.test(after)) {
        ln = ln.slice(0, pipeIdx).trimEnd() + '\n\n' + after.trimStart()
        return ln
      }
    }
  }
  // 2) 无序列表：`-中文` → `- 中文`（避开负数/小数/`---` 分隔线）
  if (/^-[^\s\d-]/.test(trimmed)) {
    ln = ln.replace(/^-(?=[^\s\d-])/, '- ')
  }
  // 2.5) 行内表格拆分行：`|表头||---|数据|` 或 `| 表头 | 数值 | 评价|| :--- |:--- |数据|数据|`
  // 不依赖 `|--` 连续（用户报告常见 `| :--- |:--- |` 空格+冒号变体，2.5 原触发条件漏掉）：
  // 直接 parts 解析找分隔段（纯 -/: 组合），分隔段前有表头、后有数据才拆（纯分隔线行不动）
  if (ln.startsWith('|')) {
    const parts = ln.split('|')
    // isSep：分隔段（纯 -/: 组合，允许前导/尾随空格，如 `| :--- |`、`|---|`）
    const isSep = p => p && /^\s*[-:][-:\s]*\s*$/.test(p)
    const sepStart = parts.findIndex(isSep)
    if (sepStart > 1) {
      const hasDataAfter = parts.slice(sepStart + 1).some(p => p && p.trim() && !isSep(p))
      if (hasDataAfter) {
        let sepEnd = sepStart
        while (sepEnd < parts.length && isSep(parts[sepEnd])) sepEnd++
        // 表头过滤空段（含误吞的空分隔），保证列数与分隔行一致
        const header = parts.slice(1, sepStart).filter(p => p.trim() !== '')
        const sepCols = parts.slice(sepStart, sepEnd).map(c => c.trim())
        // 分隔行列数不足表头时补齐（GFM 要求列数一致，否则整表不渲染）
        while (sepCols.length < header.length) sepCols.push('---')
        const sepLine = '|' + sepCols.join('|') + '|'
        const data = '|' + parts.slice(sepEnd).map(c => c.trim()).join('|')
        ln = '|' + header.map(c => c.trim()).join('|') + '\n' + sepLine + '\n' + data
        return ln
      }
    }
  }
  // 2.6) 表格空单元格相邻 `||` → `|\n|`（行边界）
  // 注意：必须在 2.5 之后，否则会误拆"表头尾+分隔线头"的相邻管道符
  if (ln.startsWith('|') && ln.includes('||')) {
    ln = ln.replace(/\|\|/g, '|\n|')
    return ln
  }
  // 2.7) 表格行尾粘连引用：`...|>引用内容` → 去掉 | 让引用独立成行
  const bqIdx = ln.search(/\|>\s*\S/)
  if (bqIdx >= 0) {
    ln = ln.slice(0, bqIdx) + '\n\n' + ln.slice(bqIdx + 1).trimStart()
    return ln
  }
  // 3) 有序列表：`1.中文` → `1. 中文`
  if (/^\d+\.\D/.test(trimmed) && !/^\d+\.\d/.test(trimmed)) {
    ln = ln.replace(/^(\d+\.)(?=[^\s\d])/, '$1 ')
  }
  // 6.5) 分隔线 + 标题粘连 `---###xxx`（行中）→ 切分
  const sepIdx = ln.search(/-{3,}(?=#{1,4})/)
  if (sepIdx >= 0) {
    ln = ln.slice(0, sepIdx + 3) + '\n\n' + ln.slice(sepIdx + 3).trimStart()
    return ln
  }
  // 6.6) 行尾 `---` → 独立成行（渲染 hr）
  if (/---\s*$/.test(ln) && ln.replace(/---\s*$/, '').trim()) {
    ln = ln.replace(/(---\s*)$/, '\n$1')
    return ln
  }
  return ln
}

function normalizeMarkdown(md) {
  let s = String(md)
  // 预处理1：`---###标题` 分隔线+标题粘连 → 换行拆开（全局先拆，
  // 否则 2.5 表格规则会把 `---###` 误当上一个表格的单元格吞掉）
  s = s.replace(/---(?=#{1,4}\S)/g, '\n\n---\n\n')
  // 预处理2：行尾 `---`（段落结尾分隔线）→ 独立成行
  s = s.replace(/(\S)---\s*$/gm, '$1\n\n---')
  // 预处理3：无分隔线表格自动补全 —— AI 常输出"表头行 + 数据行"却漏分隔线（GFM 不认 → 渲染成纯文本）：
  // 连续 ≥3 行、每行 `|` 开头且结尾、管道数一致、且块内不含分隔线行 → 自动在第 1 行后插入分隔线补成表格
  {
    const lines = s.split('\n')
    const out = []
    let i = 0
    while (i < lines.length) {
      const ln = lines[i]
      // 收集连续表格候选行
      const block = []
      let j = i
      while (j < lines.length && /^\s*\|.*\|\s*$/.test(lines[j].trim()) && lines[j].trim() !== '|') {
        block.push(lines[j])
        j++
      }
      if (block.length >= 3) {
        // 块内管道数一致才可能是表格（分隔线行管道数通常也一致，先排除已有分隔线）
        const hasSep = block.some(l => /^\s*\|[-:|\s]+\|\s*$/.test(l.trim()))
        if (!hasSep) {
          const pipeCounts = block.map(l => (l.match(/\|/g) || []).length)
          const cols = pipeCounts[0]
          if (pipeCounts.every(c => c === cols)) {
            // 首行为表头，插入对齐分隔线（列数 = 管道数-1）
            const sep = '|' + Array.from({ length: cols - 1 }, () => '---').join('|') + '|'
            out.push(block[0])
            out.push(sep)
            out.push(...block.slice(1))
            i = j
            continue
          }
        }
      }
      out.push(ln)
      i++
    }
    s = out.join('\n')
  }
  // 多轮规范化：LLM 粘连常有多层嵌套（标题|表头||---|数据||数据），
  // 每轮只能解开一层，轮数必须足够；提前收敛退出
  for (let round = 0; round < 20; round++) {
    const lines = s.split('\n')
    const out = []
    for (let i = 0; i < lines.length; i++) {
      const ln = normalizeLine(lines[i])
      const trimmed = ln.trim()
      // 孤立 `|` 行（2.6 拆 `||` 的空单元格残留）：直接删除不占行，
      // 否则会打断表格连续性（markdown-it 要求表头/分隔/数据行连续无空行）
      if (trimmed === '|') continue
      const isHeading = /^#{1,4}\s*\S/.test(trimmed)
      // 代码块 fence 前补空行
      if (/^```/.test(trimmed) && out.length) {
        const prev = out[out.length - 1].trim()
        if (/^[-*]\s/.test(prev) || /^\d+\.\s/.test(prev)) out.push('')
      }
      // 表格行前补空行
      const isTableRow = /^\s*\|.+\|/.test(trimmed)
      if (isTableRow && out.length) {
        const prev = out[out.length - 1].trim()
        const isPrevTable = /^\s*\|.+\|/.test(prev) || /^\s*\|[-:|\s]+\|/.test(prev) || prev === ''
        if (!isPrevTable) out.push('')
      }
      // 分隔线独立行前补空行
      if (/^-{3,}\s*$/.test(trimmed) && out.length) {
        const prev = out[out.length - 1].trim()
        if (prev !== '') out.push('')
      }
      out.push(ln)
      // 标题后补空行
      if (isHeading && i < lines.length - 1 && lines[i + 1].trim() && !/^#{1,4}\s*\S/.test(lines[i + 1].trim())) {
        out.push('')
      }
    }
    const next = out.join('\n')
    if (next === s) break
    s = next
  }
  return s
}

// 暴露 normalize 用于调试

// ══════════════════════════════════════════════════════════════
// 入口渲染
// ══════════════════════════════════════════════════════════════
const RISK_LINE_RE = /^\s*(?:>)?\s*([⚠️❗]|【?风险|注意|警示|警告|重要)/

function renderAIReport(mdText) {
  if (!mdText || !mdText.trim()) return ''
  const normalized = normalizeMarkdown(mdText)
  let html
  try {
    html = md.render(normalized)
  } catch (e) {
    // 分块降级（本容器定位：对上游 AI 返回内容做重新排版/编排的载体，任何内容不得整篇降级成原文）：
    // 整篇渲染失败时按空行分段，逐段尝试渲染；仅坏块单独转义，其余照常格式化
    console.warn('[Render] 整篇渲染失败，分块降级:', e)
    const parts = normalized.split(/\n{2,}/)
    html = parts.map(part => {
      try { return md.render(part) }
      catch (e2) { return `<pre class="hl-fallback">${escapeHtml(part)}</pre>` }
    }).join('\n')
  }
  // 安全净化（XSS 防护）：剔除脚本/事件属性/危险协议/危险 CSS，保留 Shiki 高亮与 KaTeX 公式
  html = sanitizeHtml(html)
  // 风险警示条：
  // 1) 段落开头 ⚠️/风险 → 红条
  html = html.replace(/<p>(\s*)([⚠️❗]|【?风险|注意|警示|警告|重要)/g, (m, ws, head) => {
    return `<p class="rp-risk">${ws}${head}`
  })
  // 2) 引用块内出现 ⚠️/❗ → 整块标红（markdown-it 与 marked 一样会合并连续引用行）
  html = html.replace(/<blockquote>((?:(?!<\/blockquote>).)*?[⚠️❗])((?:(?!<\/blockquote>).)*?)<\/blockquote>/gs, (m, a, b) => {
    return `<blockquote class="rp-risk-bq">${a}${b}</blockquote>`
  })
  // 3) 决策仪表盘信号灯（热门 AI 投资 skill 风格，2026-08-15）：
  //    AI 输出 `> 🔴 卖出 / 🟡 观望 / 🟢 买入 ｜ 综合评分 58/100 ｜ 置信度 65%` 这类引用行
  //    → 转成高亮信号灯卡片（.signal-dash），结论一眼可见
  //    注意：markdown-it 渲染的 blockquote 是多行结构（<blockquote>\n<p>…\n</blockquote>），
  //    正则必须带 s 标志让 . 匹配换行（历史坑：缺 s 导致匹配失败）
  html = html.replace(/<blockquote>((?:(?!<\/blockquote>).)*?[🔴🟡🟢])((?:(?!<\/blockquote>).)*?)<\/blockquote>/gs, (m, a, b) => {
    return `<div class="signal-dash">${a}${b}</div>`
  })
  // 兜底：清除 marked 未解析的残留 `**`/`##` 标记（已渲染的 strong 是 <strong> 标签，
  // 不含这些字符；仅清原文残留，避免星号刺眼）
  // DM-117：清理前先保护 <code> 块内容——原全局 replace 把代码块里的字面 `**`（如 a ** b）也删了，
  // 破坏代码展示；占位符还原后代码块原样保留，只有普通文本的残留 ** 被清
  const _codeChunks = []
  html = html.replace(/<code[^>]*>[\s\S]*?<\/code>/g, m => { _codeChunks.push(m); return '\u0000C' + (_codeChunks.length - 1) + '\u0000' })
  html = html.replace(/\*\*/g, '')
  html = html.replace(/\u0000C(\d+)\u0000/g, (m, i) => _codeChunks[Number(i)])
  return html
}

export default renderAIReport

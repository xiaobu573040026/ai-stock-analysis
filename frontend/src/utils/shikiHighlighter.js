/**
 * Shiki 高亮器「按需」初始化模块（M91 · 2026-10-13）
 *
 * 本模块**只被** `reportRender.js` 通过 **动态 import()** 拉起 —— 即只有当 AI 回复里真的出现
 * ``` 代码块（markdown fence）时，`ensureHighlighter()` 才会加载本 chunk 并创建高亮器。
 *
 * 为什么单独拆一个文件（而不是把 import 留在 reportRender.js 里）：
 *   原实现把 `import { createHighlighterCore } from 'shiki/core'` 等**写在 reportRender.js 顶层**，
 *   且**在模块求值时就调用 createHighlighterCore(...)** ⇒ AnalysisView 模块一被求值
 *   （进入 /analysis 路由，甚至 App.vue 的空闲/意图预取它）就立刻初始化 engine、拉取
 *   `onig-*.wasm`（466,610 B）。用户即便从不展开任何代码块也全额付这笔带宽。
 *   拆成独立文件后，Vite 会把它编成**独立异步 chunk**，且 wasm 只在该 chunk 执行时请求。
 *
 * 依赖关系（务必保持）：
 *   - `createOnigurumaEngine` 需要 **loader 函数**（返回 Promise<Uint8Array>）—— DM-111 教训：
 *     原实现直接传 Promise 致 onig wasm 读取 `undefined.buffer` 报错、代码块降级纯文本。
 *   - 语言按需引入（python/js/ts/bash/sql/json/markdown）：AI 报告代码块最常见几种，
 *     不在表内的语言回落 `text`（不高亮但不报错）。
 */
import { createHighlighterCore } from 'shiki/core'
import { createOnigurumaEngine } from 'shiki/engine/oniguruma'
import githubDark from '@shikijs/themes/github-dark'
// 按需引入核心语言（AI 报告代码块最常见；减少语言 → 减小惰性 chunk 体积）
import python from '@shikijs/langs/python'
import javascript from '@shikijs/langs/javascript'
import typescript from '@shikijs/langs/typescript'
import bash from '@shikijs/langs/bash'
import sql from '@shikijs/langs/sql'
import json from '@shikijs/langs/json'
import markdown from '@shikijs/langs/markdown'

export const SHIKI_THEME = githubDark
export const SHIKI_THEME_NAME = 'github-dark'
export const SHIKI_LANGS = [python, javascript, typescript, bash, sql, json, markdown]

/** 创建（尚未就绪的）高亮器实例；`createHighlighterCore` 返回 Promise<HighlighterCore>。 */
export function createHighlighter() {
  return createHighlighterCore({
    themes: [githubDark],
    langs: SHIKI_LANGS,
    // DM-111：loader 必须是函数（返回 Promise<Uint8Array>），不能直接传 Promise
    engine: createOnigurumaEngine(() => import('shiki/onig.wasm?url').then(m => fetch(m.default).then(r => r.arrayBuffer()))),
  })
}

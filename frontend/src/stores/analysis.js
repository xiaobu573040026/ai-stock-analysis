import { defineStore } from 'pinia'
import api from '../api'

export const useAnalysisStore = defineStore('analysis', {
  state: () => ({
    aiResult: '',
    loading: false,
    // ── 全局后台 AI 任务（跨板块运行，切视图不中断） ──
    // chatTasks: { sessionId: {status: running|done|error|cancelled, controller, progressText, startedAt, code, name} }
    chatTasks: {},
    // buffers: { sessionId: reactive 消息数组 } —— 与发起会话的消息数组引用共享，
    // 切走板块后 chunk 继续写入，切回时直接引用即可看到全部积累输出
    buffers: {},
  }),
  getters: {
    /** 进行中任务数（全局指示器用） */
    runningTasks: (state) => Object.values(state.chatTasks).filter(t => t && t.status === 'running').length,
  },
  actions: {
    /** 注册后台聊天任务（sessionId 为任务唯一键，多板块/多会话互不干扰） */
    registerChatTask(sessionId, { controller, code = '', name = '' } = {}) {
      this.chatTasks[sessionId] = {
        status: 'running', controller, code, name,
        progressText: 'AI 分析中...', startedAt: Date.now(),
      }
    },
    /** 注册消息缓冲（与发起会话的消息数组共享引用） */
    registerBuffer(sessionId, messagesArray) {
      if (sessionId && messagesArray) this.buffers[sessionId] = messagesArray
    },
    /** 更新任务状态（完成/失败/取消后调） */
    finishChatTask(sessionId, status) {
      const t = this.chatTasks[sessionId]
      if (t) {
        t.status = status
        t.controller = null
        t.progressText = status === 'done' ? '已完成'
          : status === 'error' ? '失败'
          : status === 'cancelled' ? '已取消' : t.progressText
      }
      // DM-101：容量控制——完成的会话任务保留最近 30 个（原只改 status 不清理，长期累积内存泄漏）
      const keys = Object.keys(this.chatTasks)
      if (keys.length > 30) {
        const done = keys.filter(k => this.chatTasks[k] && this.chatTasks[k].status !== 'running')
          .sort((a, b) => (this.chatTasks[a].startedAt || 0) - (this.chatTasks[b].startedAt || 0))
        for (const k of done.slice(0, done.length - 30)) {
          delete this.chatTasks[k]
          delete this.buffers[k]
        }
      }
    },
    /** 取消指定任务 */
    async runAI(code, name, instruction, signal, model) {
      this.loading = true
      try {
        const data = await api('/api/analysis/ai', {
          method: 'POST',
          timeout: 120000,
          body: JSON.stringify({ code, name, instruction, model: model || undefined }),
          signal
        })
        if (data.error) {
          // T198：`api()` 已在非 2xx 时附加 `status`/`retryable`（M68 状态码语义）——原实现只取
          // `error` 把这层丢掉 ⇒ 「上游不可用（可重试）」与「参数被拒（改输入才有用）」同形。
          // 透传（`error` 取值不变 ⇒ 既有消费者零破坏）。
          return { error: data.error, status: data.status, retryable: data.retryable }
        }
        this.aiResult = data.content || data.result || ''
        return { success: true }
      } catch (e) {
        if (e.name === 'AbortError') {
          return { cancelled: true }
        }
        return { error: e.message }
      } finally {
        this.loading = false
      }
    },
    async queryAIAuto(code, name, signal, model, strategy, onEvent) {
      // 智能分析：单请求消费后端 4 步流式（onEvent(kind, payload)，kind: step/text/stepEnd/done）
      this.loading = true
      const ctrl = new AbortController()
      const onUserAbort = () => ctrl.abort()
      if (signal) {
        if (signal.aborted) ctrl.abort()
        else signal.addEventListener('abort', onUserAbort)
      }
      let gotFirst = false
      const firstTimer = setTimeout(() => { if (!gotFirst) ctrl.abort() }, 120000)
      const cleanup = () => {
        clearTimeout(firstTimer)
        if (signal) signal.removeEventListener('abort', onUserAbort)
      }
      try {
        const res = await fetch('/api/analysis/ai/auto', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ code, name, model: model || undefined, strategy: strategy || undefined }),
          signal: ctrl.signal
        })
        if (!res.ok || !res.body) {
          const d = await res.json().catch(() => ({}))
          return { error: d.error || `HTTP ${res.status}` }
        }
        const reader = res.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''
        let doneSeen = false  // DM-081：收到 [DONE] 标记，用于流完整性校验
        while (true) {
          const { done, value } = await reader.read()
          if (done) break
          if (value && value.length && !gotFirst) { gotFirst = true; clearTimeout(firstTimer) }
          buffer += decoder.decode(value, { stream: true })
          // 事件块解析（兼容 chunk 含换行）
          let bi
          while ((bi = buffer.indexOf('\n\n')) >= 0) {
            const block = buffer.slice(0, bi)
            buffer = buffer.slice(bi + 2)
            const parts = block.split('\n').map(x => x.trim()).filter(x => x)
            if (!parts.length) continue
            // 后端 SSE 内容编码：\n → 字面量 \n（避免与事件分隔符 \n\n 冲突，保住 markdown 段落/表格结构）
            // DM-081：单次交替正则解码——`\\n`（两反斜杠，原文字面 \n）→ `\n`；`\n`（一反斜杠，真实换行）→ 换行。
            // 不能用两步顺序 replace（会把第一步结果二次还原成换行）。
            // DM-117：SSE 反斜杠解码三态交替——后端 encode 把所有 `\`→`\\`、真实换行→`\n`，
            // 原双态(/\\n|\\n/)漏孤立反斜杠（LaTeX \frac、正则、代码）→ 传输后双反斜杠无法还原。
            // 顺序：`\\n`(2反斜杠+n 字面)→`\n`；`\\`(2反斜杠 孤立)→`\`；`\n`(1反斜杠+n)→换行
            const _decodeSSE = s => s.replace(/\\\\n|\\\\|\\n/g, m => m === '\\\\n' ? '\\n' : m === '\\\\' ? '\\' : '\n')
            const piece = _decodeSSE(parts.map(p => p.startsWith('data:') ? p.slice(5).trim() : p).join('\n'))
            if (piece === '[DONE]') { doneSeen = true; continue }
            if (piece.startsWith('__STEP__:')) { if (onEvent) onEvent('step', piece.slice(9)); continue }
            if (piece.startsWith('__STEP_END__:')) { if (onEvent) onEvent('stepEnd', piece.slice(13)); continue }
            if (piece.startsWith('__THINKING__:')) { if (onEvent) onEvent('thinking', piece.slice(13)); continue }
            if (piece.startsWith('__ERROR__:')) { try { await reader.cancel() } catch (e) {}; return { error: piece.slice(10) } }  // DM-111: 读完错误事件后主动 cancel 流，防连接残留
            if (onEvent) onEvent('text', piece)
          }
        }
        // DM-081：流结束必须收到 [DONE] 才算完整——连接中断/进程崩溃被当成功会展示半截报告
        if (!doneSeen) return { error: '连接中断，内容可能不完整，请重试' }
        if (onEvent) onEvent('done')
        return { result: true }
      } catch (e) {
        if (e.name === 'AbortError') {
          if (signal && signal.aborted) return { cancelled: true }
          return { error: 'AI 响应超时（120 秒未开始输出），请重试' }
        }
        const msg = String(e && e.message || e)
        if (/failed to fetch|networkerror|network error|load failed/i.test(msg)) {
          return { error: '网络连接失败，请确认后端服务已启动' }
        }
        return { error: msg }
      } finally {
        cleanup()
        this.loading = false
      }
    },
    async queryAIAgent(code, name, signal, model, strategy, onEvent) {
      // AI 智能体：自主规划 → 执行工具 → 流式撰写 → 动态补查（onEvent(kind, payload)）
      // kind: phase('planning'|'executing:工具'|'writing') / query(工具名) / thinking(思考链) / text / done
      this.loading = true
      const ctrl = new AbortController()
      const onUserAbort = () => ctrl.abort()
      if (signal) {
        if (signal.aborted) ctrl.abort()
        else signal.addEventListener('abort', onUserAbort)
      }
      let gotFirst = false
      const firstTimer = setTimeout(() => { if (!gotFirst) ctrl.abort() }, 120000)
      const cleanup = () => {
        clearTimeout(firstTimer)
        if (signal) signal.removeEventListener('abort', onUserAbort)
      }
      try {
        const res = await fetch('/api/analysis/ai/agent', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ code, name, model: model || undefined, strategy: strategy || undefined }),
          signal: ctrl.signal
        })
        if (!res.ok || !res.body) {
          const d = await res.json().catch(() => ({}))
          return { error: d.error || `HTTP ${res.status}` }
        }
        const reader = res.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''
        let doneSeen = false  // DM-081：收到 [DONE] 标记，用于流完整性校验
        while (true) {
          const { done, value } = await reader.read()
          if (done) break
          if (value && value.length && !gotFirst) { gotFirst = true; clearTimeout(firstTimer) }
          buffer += decoder.decode(value, { stream: true })
          // 按 SSE 事件块（\n\n 分隔）解析：块内多行拼接（兼容 chunk 含换行导致的 data 续行）
          let bi
          while ((bi = buffer.indexOf('\n\n')) >= 0) {
            const block = buffer.slice(0, bi)
            buffer = buffer.slice(bi + 2)
            const parts = block.split('\n').map(x => x.trim()).filter(x => x)
            if (!parts.length) continue
            // 后端 SSE 内容编码：\n → 字面量 \n（避免与事件分隔符 \n\n 冲突，保住 markdown 段落/表格结构）
            // DM-081：单次交替正则解码——`\\n`（两反斜杠，原文字面 \n）→ `\n`；`\n`（一反斜杠，真实换行）→ 换行。
            // 不能用两步顺序 replace（会把第一步结果二次还原成换行）。
            // DM-117：SSE 反斜杠解码三态交替——后端 encode 把所有 `\`→`\\`、真实换行→`\n`，
            // 原双态(/\\n|\\n/)漏孤立反斜杠（LaTeX \frac、正则、代码）→ 传输后双反斜杠无法还原。
            // 顺序：`\\n`(2反斜杠+n 字面)→`\n`；`\\`(2反斜杠 孤立)→`\`；`\n`(1反斜杠+n)→换行
            const _decodeSSE = s => s.replace(/\\\\n|\\\\|\\n/g, m => m === '\\\\n' ? '\\n' : m === '\\\\' ? '\\' : '\n')
            const piece = _decodeSSE(parts.map(p => p.startsWith('data:') ? p.slice(5).trim() : p).join('\n'))
            if (piece === '[DONE]') { doneSeen = true; continue }
            if (piece.startsWith('__AGENT_PHASE__:')) { if (onEvent) onEvent('phase', piece.slice(16)); continue }
            if (piece.startsWith('__AGENT_QUERY__:')) { if (onEvent) onEvent('query', piece.slice(16)); continue }
            if (piece.startsWith('__AGENT_THINKING__:')) { if (onEvent) onEvent('thinking', piece.slice(19)); continue }
            // T168：历史上下文可见性（agent 链路）——后端流首 `__NOTICE__`（中性），复用同一通知通道
            // （与 __NOTICE__: 同前缀、同 slice(11)）；透出为 onEvent('notice', text)，视图渲 .ai-notice 胶囊。
            if (piece.startsWith('__NOTICE__:')) { if (onEvent) onEvent('notice', piece.slice(11)); continue }
            if (piece.startsWith('__ERROR__:')) { try { await reader.cancel() } catch (e) {}; return { error: piece.slice(10) } }  // DM-111: 读完错误事件后主动 cancel 流，防连接残留
            if (onEvent) onEvent('text', piece)
          }
        }
        // DM-081：流结束必须收到 [DONE]（agent 同理，防半截报告当成功）
        if (!doneSeen) return { error: '连接中断，内容可能不完整，请重试' }
        if (onEvent) onEvent('done')
        return { result: true }
      } catch (e) {
        if (e.name === 'AbortError') {
          if (signal && signal.aborted) return { cancelled: true }
          return { error: 'AI 响应超时（120 秒未开始输出），请重试' }
        }
        const msg = String(e && e.message || e)
        if (/failed to fetch|networkerror|network error|load failed/i.test(msg)) {
          return { error: '网络连接失败，请确认后端服务已启动' }
        }
        return { error: msg }
      } finally {
        cleanup()
        this.loading = false
      }
    },

    async queryAI(code, name, query, useData, signal, model) {
      this.loading = true
      try {
        const data = await api('/api/analysis/ai/query', {
          method: 'POST',
          timeout: 120000,
          body: JSON.stringify({ code, name, query, useData, model: model || undefined }),
          signal
        })
        if (data.error) {
          // T198：同 runAI —— 透传 M68 的 `status`/`retryable`（AI 提问入口）。
          return { error: data.error, status: data.status, retryable: data.retryable }
        }
        return { result: data.content || data.result || '' }
      } catch (e) {
        if (e.name === 'AbortError') {
          return { cancelled: true }
        }
        return { error: e.message }
      } finally {
        this.loading = false
      }
    },
    async queryAIStream(code, name, query, useData, signal, model, strategy, history, onChunk, onThinking, onNotice, extra = {}) {
      this.loading = true
      // 首块超时保护：120s 内无任何输出则判超时（待办 T-13：原 60s 偏短，实测 ai_query 全流程 147s、首字常 >60s）；一旦开始输出则不再中断（长回答慢但正常）
      // 注意：思考链片段（__THINKING__）也算"已开始输出"，不会误判超时
      const ctrl = new AbortController()
      const onUserAbort = () => ctrl.abort()
      if (signal) {
        if (signal.aborted) ctrl.abort()
        else signal.addEventListener('abort', onUserAbort)
      }
      let gotFirst = false
      const firstTimer = setTimeout(() => { if (!gotFirst) ctrl.abort() }, 120000)
      const cleanup = () => {
        clearTimeout(firstTimer)
        if (signal) signal.removeEventListener('abort', onUserAbort)
      }
      try {
        const res = await fetch('/api/analysis/ai/stream', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ code, name, query, useData, model: model || undefined, strategy: strategy || undefined, history: history || undefined, ...extra }),
          signal: ctrl.signal
        })
        if (!res.ok || !res.body) {
          const d = await res.json().catch(() => ({}))
          return { error: d.error || `HTTP ${res.status}` }
        }
        const reader = res.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''
        let full = ''
        let doneSeen = false  // DM-081：收到 [DONE] 标记，用于流完整性校验
        while (true) {
          const { done, value } = await reader.read()
          if (done) break
          if (value && value.length && !gotFirst) {
            gotFirst = true
            clearTimeout(firstTimer)  // 已开始输出，解除超时
          }
          buffer += decoder.decode(value, { stream: true })
          // 事件块解析（兼容 chunk 含换行）
          let bi
          while ((bi = buffer.indexOf('\n\n')) >= 0) {
            const block = buffer.slice(0, bi)
            buffer = buffer.slice(bi + 2)
            const parts = block.split('\n').map(x => x.trim()).filter(x => x)
            if (!parts.length) continue
            // 后端 SSE 内容编码：\n → 字面量 \n（避免与事件分隔符 \n\n 冲突，保住 markdown 段落/表格结构）
            // DM-081：单次交替正则解码——`\\n`（两反斜杠，原文字面 \n）→ `\n`；`\n`（一反斜杠，真实换行）→ 换行。
            // 不能用两步顺序 replace（会把第一步结果二次还原成换行）。
            // DM-117：SSE 反斜杠解码三态交替——后端 encode 把所有 `\`→`\\`、真实换行→`\n`，
            // 原双态(/\\n|\\n/)漏孤立反斜杠（LaTeX \frac、正则、代码）→ 传输后双反斜杠无法还原。
            // 顺序：`\\n`(2反斜杠+n 字面)→`\n`；`\\`(2反斜杠 孤立)→`\`；`\n`(1反斜杠+n)→换行
            const _decodeSSE = s => s.replace(/\\\\n|\\\\|\\n/g, m => m === '\\\\n' ? '\\n' : m === '\\\\' ? '\\' : '\n')
            const piece = _decodeSSE(parts.map(p => p.startsWith('data:') ? p.slice(5).trim() : p).join('\n'))
            if (piece === '[DONE]') { doneSeen = true; continue }
            if (piece.startsWith('__THINKING__:')) { if (onThinking) onThinking(piece.slice(13)); continue }
            // M63：后端数据被截断时的用户可见提示（如「真实数据仅随附前 N 字」）——非错误、不影响流。
            if (piece.startsWith('__NOTICE__:')) { if (onNotice) onNotice(piece.slice(11)); continue }
            if (piece.startsWith('__ERROR__:')) {
              try { await reader.cancel() } catch (e) {}  // DM-117: 与 auto/agent 链路一致——错误事件后主动 cancel 流，防连接残留
              return { error: piece.slice(10) }
            }
            full += piece
            if (onChunk) onChunk(piece)
          }
        }
        // DM-081：流结束必须收到 [DONE]（auto 同理，防半截报告当成功）
        if (!doneSeen) return { error: '连接中断，内容可能不完整，请重试' }
        if (onChunk) onChunk(null, full)
        return { result: full }
      } catch (e) {
        if (e.name === 'AbortError') {
          // 区分用户取消 vs 首块超时
          if (signal && signal.aborted) return { cancelled: true }
          return { error: 'AI 响应超时（120 秒未开始输出），请重试' }
        }
        // 浏览器网络错误（Failed to fetch 等）
        const msg = String(e && e.message || e)
        if (/failed to fetch|networkerror|network error|load failed/i.test(msg)) {
          return { error: '网络连接失败，请确认后端服务已启动' }
        }
        return { error: msg }
      } finally {
        cleanup()
        this.loading = false
      }
    }
  }
})

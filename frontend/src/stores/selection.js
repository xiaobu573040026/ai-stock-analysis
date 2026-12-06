import { defineStore } from 'pinia'
import api from '../api'
import { friendlyErr } from '../utils/errmsg'  // M30：裸 fetch 的 Abort/网络错误 e.message 为浏览器英文原文 → 本地化

function getBaseUrl() {
  if (import.meta.env.DEV) return ''
  return window.location.origin
}

export const useSelectionStore = defineStore('selection', {
  state: () => ({
    stockCount: 0,
    progressText: '就绪',
    progress: 0,
    results: [],
    loading: false,
    currentStock: '',
    analyzed: 0,
    found: 0,
    history: [],
    _runSeq: 0,  // DM-117：选股任务序号——停止后旧流（已 abort 但 catch 未执行完）的 loading=false 不误清新任务
  }),
  actions: {
    async loadStocks() {
      const data = await api('/api/selection/stocks')
      if (!data.error) {
        this.stockCount = data.count || (data.stocks ? data.stocks.length : 0)
      }
      return data
    },
    async runSelection(signal, strategies, excludeSt = true, ktype = 'day') {
      const mySeq = ++this._runSeq  // DM-117：旧流写入状态前一律校验序号，过期流不碰任何状态
      this.loading = true
      this.progressText = '分析中...'
      this.progress = 5
      this.analyzed = 0
      this.found = 0

      // 批量更新缓冲区
      let pendingResults = []
      let updateTimer = null
      const BATCH_UPDATE_INTERVAL = 500 // 每500ms更新一次UI

      const flushResults = () => {
        if (pendingResults.length > 0) {
          this.results = [...this.results, ...pendingResults].sort((a, b) => b.score - a.score)
          pendingResults = []
        }
      }

      const scheduleUpdate = () => {
        if (!updateTimer) {
          updateTimer = setTimeout(() => {
            flushResults()
            updateTimer = null
          }, BATCH_UPDATE_INTERVAL)
        }
      }

      try {
        const baseUrl = getBaseUrl()
        const fullUrl = new URL('/api/selection/run', baseUrl || window.location.href)

        const res = await fetch(fullUrl.toString(), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Accept': 'text/event-stream' },
          body: JSON.stringify({ strategies: strategies || [], exclude_st: excludeSt, ktype }),
          signal
        })

        if (!res.ok) {
          const errData = await res.json().catch(() => ({}))
          throw new Error(errData.error || `HTTP ${res.status}`)
        }

        const contentType = res.headers.get('content-type') || ''
        if (!contentType.includes('text/event-stream')) {
          const errData = await res.json().catch(() => ({}))
          throw new Error(errData.error || '服务器返回非流式响应')
        }

        const reader = res.body.getReader()
        const decoder = new TextDecoder()
        let buffer = ''
        let doneSeen = false   // M69：收到 `[DONE]` 完整性标记才算「正常结束」（参照 stores/analysis.js DM-081）
        let errEvent = null    // M69：后端 error 事件的文案（流断裂时优先展示它，而非通用提示）

        while (true) {
          const { done, value } = await reader.read()
          if (done) break

          buffer += decoder.decode(value, { stream: true })
          const lines = buffer.split('\n')
          buffer = lines.pop() || ''

          for (const line of lines) {
            if (line.startsWith('data: ')) {
              const _payload = line.slice(6)
              // M69：流完整性标记——**必须在 JSON.parse 之前**拦截（`[DONE]` 不是合法 JSON，
              //   原实现直接 JSON.parse 抛异常被 catch 吞掉 ⇒ doneSeen 永不为真）。
              if (_payload === '[DONE]') { doneSeen = true; continue }
              try {
                const event = JSON.parse(_payload)
                if (event.type === 'start') {
                  if (mySeq !== this._runSeq) return  // DM-117：过期流事件丢弃
                  this.progress = 5
                  const cached = event.cached || event.total
                  const updating = event.updating || 0
                  if (updating > 0) {
                    this.progressText = `共 ${event.total} 只股票，缓存${cached}只，待更新${updating}只`
                  } else {
                    this.progressText = `共 ${event.total} 只股票待分析`
                  }
                  this.analyzed = 0
                  this.found = 0
                  this.results = []
                  pendingResults = []
                } else if (event.type === 'found') {
                  if (mySeq !== this._runSeq) return
                  this.analyzed = event.current
                  this.found = event.found_count
                  pendingResults.push(event.stock)
                  this.progress = event.total ? 5 + (event.current / event.total) * 85 : 5  // DM-117：total=0 防 NaN
                  this.progressText = `[${event.current}/${event.total}] 命中${this.found}只 - ${event.stock.code} ${event.stock.name}(${event.stock.score}分)`
                  scheduleUpdate()
                } else if (event.type === 'progress') {
                  if (mySeq !== this._runSeq) return
                  this.analyzed = event.current
                  this.progress = event.total ? 5 + (event.current / event.total) * 85 : 5  // DM-117：total=0 防 NaN
                  this.progressText = `[${event.current}/${event.total}] 命中${this.found}只`
                } else if (event.type === 'error') {
                  if (mySeq !== this._runSeq) return
                  errEvent = event.error || '选股失败'
                  this.progressText = `错误: ${errEvent}`
                } else if (event.type === 'done') {
                  if (mySeq !== this._runSeq) return
                  if (updateTimer) {
                    clearTimeout(updateTimer)
                    updateTimer = null
                  }
                  flushResults()
                  this.progress = 100
                  this.results = event.results || []
                  this.progressText = `完成，共 ${this.results.length} 只入选`
                  this.currentStock = ''
                  if (this.results.length > 0) {
                    const now = new Date()
                    const timeStr = `${now.getMonth()+1}/${now.getDate()} ${now.getHours()}:${String(now.getMinutes()).padStart(2,'0')}`
                    this.history.unshift({
                      time: timeStr,
                      count: this.results.length,
                      topStock: this.results[0]?.name || '',
                      topScore: this.results[0]?.score || 0,
                      results: [...this.results]
                    })
                    if (this.history.length > 10) this.history.pop()
                  }
                } else if (event.type === 'stopped') {
                  if (mySeq !== this._runSeq) return { cancelled: true }  // DM-117：过期流不碰状态
                  if (updateTimer) {
                    clearTimeout(updateTimer)
                    updateTimer = null
                  }
                  flushResults()
                  this.progress = 100
                  this.results = event.results || []
                  this.progressText = `已停止，已扫描${event.scanned}只，${this.results.length}只入选`
                  this.loading = false
                  return { cancelled: true }
                } else if (event.type === 'fatal') {
                  if (mySeq !== this._runSeq) return { error: event.error }  // DM-117：过期流不碰状态
                  if (updateTimer) {
                    clearTimeout(updateTimer)
                    updateTimer = null
                  }
                  this.progress = 100
                  this.progressText = '选股失败: ' + event.error
                  this.loading = false
                  return { error: event.error }
                }
              } catch (parseErr) {
                console.error('SSE parse error:', parseErr)
              }
            }
          }
        }

        // 流结束，确保刷新
        if (updateTimer) {
          clearTimeout(updateTimer)
          updateTimer = null
        }
        flushResults()
        if (mySeq !== this._runSeq) return { cancelled: true }  // DM-117：过期流不碰状态

        // M69：完整性校验——流**自然结束**但未收到 `[DONE]` ⇒ 上游断流 / 进程崩溃
        //   （原实现无条件 `return { success: true }` ⇒ 用户看到「选股完成，N 只入选」
        //   却是**半截名单**）。对照 stores/analysis.js 的 doneSeen 先例（DM-081）。
        if (!doneSeen) {
          this.loading = false
          const msg = errEvent || '数据流中断，结果可能不完整，请重试'
          this.progressText = '选股失败: ' + msg
          return { error: msg }
        }

        this.loading = false
        return { success: true }
      } catch (e) {
        if (updateTimer) {
          clearTimeout(updateTimer)
          updateTimer = null
        }
        if (mySeq !== this._runSeq) return { cancelled: e.name === 'AbortError' }  // DM-117：过期流的 catch 不误清新任务 loading
        if (e.name === 'AbortError') {
          this.loading = false
          this.progressText = '已取消'
          return { cancelled: true }
        }
        console.error('Selection SSE error:', e)
        this.loading = false
        // M30：把 AbortError / TypeError('Failed to fetch') 等浏览器英文原文转成中文（复用 M28 的 friendlyErr）
        this.progressText = '选股失败: ' + friendlyErr(e)
        return { error: friendlyErr(e) }
      }
    },
    // DM-093：清空选股结果（一键场景选股前调用）
    clearResults() {
      this.results = []
      this.progress = 0
      this.analyzed = 0
      this.found = 0
      this.progressText = '就绪'
      this.currentStock = ''
    }
  }
})

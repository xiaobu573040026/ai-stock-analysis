// T107（T98-F2）：多轮历史「首轮锚点」保留。
//
// 病灶：原实现纯取最近 10 条（前端 `history.length < 10`、后端 `history[-10:]`）⇒
// 26 条会话整体丢最早 16 条且无摘要兜底，长会话早期确认的「用户偏好 / 已排除项 / 持仓」
// 在多轮追问时对 AI 消失（T98 P2）。
//
// 修法：超 10 条时，窗口 = 「首条 user 提问」+「最近 9 条」。
// ⚠️ 与 backend/services/ai_service.py::_select_history_window 同值双写（10 / 9），改一处即漂移。
export const HISTORY_TURN_LIMIT = 10
export const HISTORY_RECENT_KEEP = 9

/**
 * 选择送模型的多轮历史窗口。
 * @param {Array<{role:string, content:string}>} history 按时间正序的候选历史（不含当前提问）
 * @returns {Array} ≤10 条：≤上限原样；超上限「首条 user 提问 + 最近 9 条」
 */
export function selectHistoryWindow(history) {
  const list = Array.isArray(history) ? history : []
  const n = list.length
  if (n <= HISTORY_TURN_LIMIT) return list.slice()
  const recent = list.slice(-HISTORY_RECENT_KEEP)
  for (let idx = 0; idx < n; idx++) {
    const h = list[idx]
    if (h && h.role === 'user') {
      // 锚点若已落在最近窗口内则无需补齐（避免重复）
      if (idx < n - HISTORY_RECENT_KEEP) return [h, ...recent]
      break
    }
  }
  return recent
}

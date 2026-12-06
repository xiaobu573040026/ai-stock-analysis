<template>
  <div class="ai-layout">
    <!-- 左侧：会话栏 -->
    <aside class="session-sidebar">
      <div class="sidebar-header">
        <div class="sidebar-logo"><i class="fas fa-robot"></i> AI 分析</div>
        <button class="new-session-btn" @click="newSession" title="新建对话"><i class="fas fa-plus"></i> 新对话</button>
        <!-- M34：手动刷新会话列表（也是加载失败时的重试入口） -->
        <button class="session-refresh" @click="loadSessions" title="从后端刷新会话列表"><i class="fas fa-sync-alt"></i> 刷新列表</button>
        <!-- M34：会话刷新失败（保留旧列表）时的错误提示 + 重试 -->
        <span v-if="sessionsErr && sessions.length" class="session-load-err" @click="loadSessions" title="点击重试加载会话列表">
          <i class="fas fa-triangle-exclamation"></i> 会话刷新失败：{{ sessionsErr }}
        </span>
      </div>
      <div class="session-list">
        <div v-for="s in renderedSessions" :key="s.id" class="session-item" :class="{active: s.id===activeSessionId}" @click="switchSession(s.id)">
          <div class="session-info" @dblclick.stop="startRename(s)" :title="'双击重命名'">
            <input v-if="renamingId===s.id" v-model="renameVal" class="rename-input" @keydown.enter="finishRename" @blur="finishRename" @click.stop @focus="$event.target.select()">
            <template v-else>
              <span class="session-title">{{ s.title }}</span>
              <span class="session-sub">
                <span v-if="s.code" class="session-stock-tag" :title="'绑定股票 ' + s.code"><i class="fas fa-chart-line"></i> {{ s.stockName || s.code }}</span>
                {{ fmtSideTime(s.time) }}
              </span>
            </template>
          </div>
          <div class="session-actions">
            <button class="session-del" @click.stop="deleteSession(s.id)" title="删除"><i class="fas fa-trash"></i></button>
          </div>
        </div>
        <!-- T72：会话列表**渲染上限**（防「列表无界 → 移动端横条 24 万 px / 桌面 1489 个 DOM 节点」）。
             只渲染前 N 条，其余用「显示更多」逐步展开（不改持久数组、不改接口；可逆）。 -->
        <button v-if="hiddenSessionCount > 0" class="session-more" @click="showMoreSessions" type="button"
                :title="'再显示 ' + SESSION_RENDER_STEP + ' 条会话'">
          <i class="fas fa-ellipsis-h"></i> 显示更多（还有 {{ hiddenSessionCount }} 条）
        </button>
        <!-- M34：加载失败且无旧数据时，错误空态（区别于"真·无会话"），点击重试 -->
        <div v-if="!sessions.length && sessionsErr" class="session-empty session-empty-err" @click="loadSessions" title="点击重试加载会话列表">
          <i class="fas fa-triangle-exclamation"></i>
          <span>会话加载失败：{{ sessionsErr }}</span>
          <span class="session-retry">点击重试</span>
        </div>
        <div v-else-if="!sessions.length" class="session-empty">
          <i class="fas fa-comments"></i>
          <span>暂无历史会话</span>
        </div>
      </div>
      <div class="sidebar-footer">
        <div class="model-selector">
          <label><i class="fas fa-microchip"></i> 模型</label>
          <select v-model="currentModel" @change="onModelChange">
            <option value="">默认</option>
            <option v-for="m in enabledModels" :key="m.key" :value="m.key">{{ m.provider_name }}/{{ m.id }}</option>
          </select>
          <!-- M92：模型列表加载失败可见 + 重试（原 loadModels 静默置空 ⇒ 下拉只剩「默认」却不说原因） -->
          <div class="model-err" v-if="modelsErr" @click="loadModels()" title="点击重试加载模型列表">
            <i class="fas fa-triangle-exclamation"></i> 模型列表加载失败：{{ modelsErr }} <i class="fas fa-rotate-right"></i>
          </div>
        </div>
      </div>
    </aside>

    <!-- 右侧：主对话区 -->
    <div class="chat-main">
      <!-- 顶部：股票上下文条 -->
      <div class="chat-header">
        <div class="stock-context">
          <div class="stock-switch">
            <input type="text" v-model="searchCode" placeholder="输入代码切换" @keydown.enter="searchStock" :disabled="searching" style="width:110px">
            <button class="btn btn-sm btn-outline" @click="searchStock" :disabled="searching"><AppIcon :name="searching?'zap':'search'" :size="13" :class="searching?'app-spin':''" /></button>
          </div>
          <div class="stock-info" v-if="cur">
            <span class="stock-name"><i class="fas fa-chart-line"></i> {{ cur.name }}</span>
            <span class="stock-code">{{ cur.code }}</span>
            <span class="stock-price" :class="chgClass">{{ fmtPrice(cur.price) }}</span>
            <span class="stock-chg" :class="chgClass">{{ cur.changePercent>=0?'+':'' }}{{ cur.changePercent }}%</span>
            <!-- 会话归属状态徽章：新建 / 历史 -->
            <span v-if="entryState === 'new'" class="session-badge badge-new" title="本次跳转新建的会话，已绑定当前股票"><i class="fas fa-plus"></i> 新会话</span>
            <span v-else-if="entryState === 'history'" class="session-badge badge-history" title="已加载该股票的历史会话，延续上下文"><i class="fas fa-history"></i> 历史会话</span>
          </div>
          <div class="stock-info empty" v-else>
            <span class="stock-name">请选择股票开始分析</span>
          </div>
        </div>
        <div class="header-actions">
          <label class="checkbox-label" title="让AI参考K线技术指标"><input type="checkbox" v-model="useData"> 参考指标</label>
          <!-- 常驻策略入口：对话任意阶段可发起/切换策略分析（始终可点，未选股票时点击给提示） -->
          <div class="strategy-panel-wrap">
            <button class="btn btn-strategy btn-sm" @click="toggleStrategyPanel" title="点击策略卡片即自动发起策略分析（对话任意阶段可用）">
              <AppIcon name="zap" :size="13" /> 策略分析 <i class="fas fa-chevron-down" style="font-size:9px"></i>
            </button>
            <div class="strategy-panel" v-if="showStrategyPanel" @click.self="showStrategyPanel=false">
              <div class="strategy-panel-title"><i class="fas fa-bullseye"></i> 点击策略卡片 → 自动切换并发起策略分析</div>
              <!-- M89：策略口令加载失败可见 + 重试（原 loadStrategies 静默置空 ⇒ 面板开了是空的却不说原因） -->
              <div class="strategy-err" v-if="strategiesErr" @click="loadStrategies()" title="点击重试加载策略列表">
                <i class="fas fa-triangle-exclamation"></i> 策略列表加载失败：{{ strategiesErr }} <i class="fas fa-rotate-right"></i> 重试
              </div>
              <div class="strategy-grid">
                <div class="strategy-card" v-for="s in strategyList" :key="s.key"
                     @click="runStrategy(s.key)" :title="'执行' + s.name">
                  <span class="strategy-name"><AppIcon name="zap" :size="11" /> {{ s.name }}</span>
                  <span class="strategy-desc">{{ s.desc }}</span>
                </div>
              </div>
              <div class="strategy-panel-note"><i class="fas fa-info-circle"></i> 策略分析会带策略框架自动提问；自定义提问不受影响</div>
            </div>
          </div>
          <button class="btn btn-primary btn-sm" @click="runAutoAnalysis" :disabled="!cur||aiLoading" title="自动执行综合分析→基本面→风险→策略"><AppIcon name="zap" :size="13" /> 智能分析</button>
          <button class="btn btn-outline btn-sm" @click="jumpToKline" :disabled="!cur" title="跳转到该股票的K线图表查看技术形态"><i class="fas fa-chart-area"></i> K线图</button>
          <button class="btn btn-outline btn-sm" @click="showUsage" title="查看AI调用次数与Token消耗统计"><AppIcon name="chart-bar" :size="13" /> 用量</button>
          <button class="btn btn-outline btn-sm" @click="showAIConfig" title="配置AI模型（DeepSeek/千问/本地Ollama等）"><AppIcon name="sliders" :size="13" /> AI配置</button>
          <button class="btn btn-outline btn-sm" @click="exportSession" :disabled="!messages.length"><AppIcon name="download" :size="13" /> 导出</button>
        </div>
      </div>

      <!-- 中部：消息流 -->
      <div class="chat-body" ref="chatBodyRef">
        <div v-if="!messages.length" class="chat-empty">
          <div class="empty-icon"><AppIcon name="ai" :size="36" /></div>
          <div class="empty-title">AI 智能分析助手</div>
          <div class="empty-desc">选择股票 → 点击策略卡片立即发起策略分析，或直接输入自定义问题</div>
          <!-- 专业策略口令卡片（点击即发起策略分析） -->
          <!-- M89：加载失败可见 + 重试（原实现 catch 空吞 + 不查 error ⇒ 策略区整块静默变空） -->
          <div class="strategy-err" v-if="strategiesErr" @click="loadStrategies()" title="点击重试加载策略列表">
            <i class="fas fa-triangle-exclamation"></i> 策略列表加载失败：{{ strategiesErr }} <i class="fas fa-rotate-right"></i> 重试
          </div>
          <div class="strategy-grid">
            <div class="strategy-card" v-for="s in strategyList" :key="s.key"
                 @click="runStrategy(s.key)" :title="'执行' + s.name">
              <span class="strategy-name"><AppIcon name="zap" :size="11" /> {{ s.name }}</span>
              <span class="strategy-desc">{{ s.desc }}</span>
            </div>
          </div>
        </div>

        <template v-for="(m, i) in messages" :key="i">
          <div class="msg-row user" v-if="m.role==='user'">
            <div class="msg-bubble user-bubble">{{ m.content }}</div>
          </div>
          <div class="msg-row ai" v-else>
            <div class="ai-avatar"><i class="fas fa-robot"></i></div>
            <div class="ai-content">
              <div class="ai-card" :class="{collapsed: m.collapsed}">
                <!-- 报告卡头部 -->
                <div class="ai-card-hd">
                  <span class="ai-card-tag"><i class="fas fa-file-lines"></i> AI 分析报告</span>
                  <!-- T154：本次分析所用「策略框架」中性标注（随提交走；仅策略模式下发，自定义提问/智能分析无此徽章） -->
                  <span class="ai-card-strategy" v-if="m.strategyName" :title="`本次分析使用的策略框架：${m.strategyName}`"><i class="fas fa-bullseye"></i> {{ m.strategyName }}</span>
                  <span class="ai-card-status" v-if="m.streaming"><i class="fas fa-spinner fa-spin"></i> 生成中</span>
                  <button class="ai-card-fold" @click="toggleMsg(m)" :title="m.collapsed?'展开':'收起'">
                    <i class="fas" :class="m.collapsed?'fa-chevron-down':'fa-chevron-up'"></i>
                  </button>
                </div>
                <!-- M63：数据截断可见性胶囊（后端长提问超预算时下发 __NOTICE__ → 此处渲染） -->
                <div class="ai-notice" v-if="m.notice && !m.collapsed"><i class="fas fa-circle-info"></i> {{ m.notice }}</div>
                <!-- 数据卡 -->
                <div class="data-card" v-if="m.showCard && stockCard && !m.collapsed">
                  <div class="card-row">
                    <span class="card-name">{{ stockCard.name }}</span>
                    <span class="card-code">{{ stockCard.code }}</span>
                    <span class="card-price" :class="cardChgClass">{{ fmtPrice(stockCard.price) }}</span>
                    <span class="card-chg" :class="cardChgClass">{{ stockCard.changePercent>=0?'+':'' }}{{ stockCard.changePercent }}%</span>
                  </div>
                  <div class="card-stats">
                    <div class="card-stat"><span class="cs-label">今开</span><span class="cs-val">{{ fmtPrice(stockCard.open) }}</span></div>
                    <div class="card-stat"><span class="cs-label">最高</span><span class="cs-val">{{ fmtPrice(stockCard.high) }}</span></div>
                    <div class="card-stat"><span class="cs-label">最低</span><span class="cs-val">{{ fmtPrice(stockCard.low) }}</span></div>
                    <div class="card-stat"><span class="cs-label">昨收</span><span class="cs-val">{{ fmtPrice(stockCard.prev_close) }}</span></div>
                    <div class="card-stat"><span class="cs-label">成交额</span><span class="cs-val">{{ fmtAmount(stockCard.amount) }}</span></div>
                    <!-- 问题5：数据卡标注数据生成时间 -->
                    <div class="card-stat card-time-stat"><span class="cs-label"><i class="fas fa-clock"></i> 数据时间</span><span class="cs-val">{{ fmtTimeOnly(stockCard.time) }}</span></div>
                  </div>
                </div>
                <!-- AI 思考过程（可展开/收起） -->
                <div class="ai-think-block" v-if="m.thinkingContent && !m.collapsed">
                  <div class="ai-think-hd" @click="toggleThinking(m)" :title="m.showThinking?'收起思考过程':'展开思考过程'">
                    <span class="ai-think-title"><i class="fas fa-brain"></i> AI 思考过程</span>
                    <span class="ai-think-state">{{ m.showThinking ? '收起' : '展开' }}</span>
                    <i class="fas" :class="m.showThinking ? 'fa-chevron-up' : 'fa-chevron-down'" style="font-size:10px"></i>
                  </div>
                  <div class="ai-think-bd" v-show="m.showThinking">
                    <div class="md-content" v-html="renderThinking(m.thinkingContent)"></div>
                  </div>
                </div>
                <!-- 内容区 -->
                <div class="ai-card-bd" v-show="!m.collapsed">
                  <div class="msg-bubble ai-bubble md-content" v-html="m.html"></div>
                </div>
                <!-- 收起摘要 -->
                <div class="ai-card-summary" v-if="m.collapsed" @click="toggleMsg(m)" title="点击展开">
                  <i class="fas fa-file-lines"></i> {{ m.summary || '点击展开完整报告' }}
                </div>
                <!-- 操作按钮 -->
                <div class="msg-actions" v-if="!m.thinking">
                  <button class="mini-btn" @click="copyMsg(m)" title="复制"><AppIcon name="copy" :size="12" /></button>
                  <button class="mini-btn" @click="regenMsg(m)" title="重新生成"><AppIcon name="rotate" :size="12" /></button>
                  <button class="mini-btn" @click="zoomReport(m.html || renderAIReport(m.raw))" title="放大"><AppIcon name="expand" :size="12" /></button>
                  <button class="mini-btn" @click="downloadMsg(m)" title="下载"><AppIcon name="download" :size="12" /></button>
                  <span class="feedback-group" v-if="!m.streaming && m.role==='assistant' && m.raw">
                    <button class="mini-btn feedback-btn" :class="m.fbUp?'fb-active':''" @click="feedback(m, true)" title="这个分析有用"><AppIcon name="thumbs-up" :size="12" /></button>
                    <button class="mini-btn feedback-btn" :class="m.fbDown?'fb-active':''" @click="feedback(m, false)" title="这个分析没用"><AppIcon name="thumbs-down" :size="12" /></button>
                  </span>
                </div>
                <!-- 追问建议 -->
                <div class="follow-ups" v-if="!m.thinking && !m.streaming && m.role==='assistant' && m.raw && messages[i-1] && messages[i-1].role==='user'">
                  <button class="follow-btn" v-for="(f, fi) in followUps" :key="fi" @click="sendFollowUp(f)" :disabled="aiLoading">{{ f }}</button>
                </div>
              </div>
            </div>
          </div>
        </template>
      </div>

      <!-- 底部：指令 + 输入 -->
      <div class="chat-footer">
        <!-- 提问队列状态条：策略切换在回答进行中时排队，完成后自动发起 -->
        <div class="queue-bar" v-if="queueStatus === 'waiting'" @click="clearPendingStrategy" title="点击取消排队">
          <i class="fas fa-hourglass-half"></i>
          <span>策略待执行：<b>{{ pendingStrategyName }}</b>（当前回答完成后将自动发起）</span>
          <button class="queue-cancel" @click.stop="clearPendingStrategy"><i class="fas fa-times"></i> 取消</button>
        </div>
        <!-- 快捷指令预设已按需求移除（2026-08-15），为策略分析/智能分析等入口释放空间 -->
        <div class="input-bar">
          <!-- 策略入口统一走 header「策略分析」按钮（runStrategy 独立触发，不经输入框）；
               输入框只承担自定义提问，彻底消除双策略入口的混淆 -->
          <label class="auto-scroll-label" title="AI输出时是否自动滚到底部"><input type="checkbox" v-model="autoScroll"> 自动滚动</label>
          <input type="text" v-model="aiQuery" placeholder="自定义提问（不套用策略）：如 这只股票的支撑位在哪？（按策略分析请点上方的「策略分析」按钮）" @keydown.enter="sendQuery" :disabled="!cur||aiLoading">
          <button class="send-btn" @click="sendQuery" :disabled="!cur||!aiQuery||aiLoading">
            <i class="fas" :class="aiLoading?'fa-spinner fa-spin':'fa-paper-plane'"></i>
          </button>
          <button class="stop-btn" v-if="aiLoading" @click="cancelAI" title="停止当前生成"><i class="fas fa-stop"></i> 停止</button>
        </div>
      </div>
    </div>
  </div>
  <!-- 用量统计弹窗 -->
  <div class="usage-overlay" v-if="showUsageModal" @click.self="showUsageModal = false">
    <div class="usage-modal">
      <div class="usage-hd">
        <span><AppIcon name="chart-bar" :size="14" /> AI 用量统计</span>
        <button class="usage-close" @click="showUsageModal = false"><i class="fas fa-times"></i></button>
      </div>
      <div class="usage-bd">
        <div v-if="usageError" class="usage-loading usage-err"><i class="fas fa-circle-exclamation"></i> 加载失败 <a class="link-retry" @click="showUsage">点此重试</a></div>
        <div v-else-if="!usage" class="usage-loading"><i class="fas fa-spinner fa-spin"></i> 加载中...</div>
        <template v-else>
          <div class="usage-kpis">
            <div class="usage-kpi"><span class="uk-label">总调用</span><span class="uk-val">{{ usage.total_calls }}</span></div>
            <div class="usage-kpi"><span class="uk-label">总 Token</span><span class="uk-val">{{ fmtTok(usage.total_tokens) }}</span></div>
            <!-- T668：主指标改为**近 7 天**成功率/失败数 —— 全表累计会把历史故障期（10-18~10-20 全失败）永久算进来，
                 实测全表 52% 而近两天 100%，直接用累计会让人误判当前健康度。累计值降为副标题悬浮提示。 -->
            <div class="usage-kpi" :title="`累计 ${usage.success_rate}%（${usage.ok}/${usage.total_calls}）· 含 10 月早期故障期 · 已剔除 ${usage.excluded_rows || 0} 条无效记录（0ms/0token）`">
              <span class="uk-label">近7天成功率</span>
              <span class="uk-val">{{ (usage.near7d && usage.near7d.calls) ? usage.near7d.success_rate + '%' : '—' }}</span>
            </div>
            <div class="usage-kpi"><span class="uk-label">近7天平均耗时</span><span class="uk-val">{{ (usage.near7d && usage.near7d.calls) ? usage.near7d.avg_ms + 'ms' : '—' }}</span></div>
            <div class="usage-kpi" :title="`累计失败 ${usage.fail} 次`">
              <span class="uk-label">近7天失败</span>
              <span class="uk-val" :class="{err: usage.near7d && usage.near7d.fail>0}">{{ (usage.near7d && usage.near7d.calls) ? usage.near7d.fail : '—' }}</span>
            </div>
          </div>

          <div class="usage-sec"><i class="fas fa-microchip"></i> 按模型</div>
          <table class="usage-table">
            <thead><tr><th>模型</th><th>调用</th><th>Token</th><th>成功率</th><th>平均耗时</th></tr></thead>
            <tbody>
              <tr v-for="(d, m) in usage.by_model" :key="m">
                <td>{{ m }}</td><td>{{ d.calls }}</td><td>{{ fmtTok(d.tokens) }}</td>
                <td>{{ d.success_rate }}%</td><td>{{ d.avg_ms }}ms</td>
              </tr>
              <tr v-if="!Object.keys(usage.by_model||{}).length"><td colspan="5" class="usage-empty">暂无数据</td></tr>
            </tbody>
          </table>

          <div class="usage-sec"><i class="fas fa-calendar-days"></i> 近 7 天 Token</div>
          <div class="usage-days">
            <div v-for="(d, day) in usage.by_day" :key="day" class="usage-day"
                 :title="`${day}：${d.calls} 次调用，成功 ${d.ok} / 失败 ${d.fail}（${d.success_rate}%）`">
              <div class="usage-day-bar"><div class="usage-day-fill" :style="{height: dayBarH(d.tokens, usage.by_day)}"></div></div>
              <span class="usage-day-label">{{ day.slice(5) }}</span>
              <span class="usage-day-val">{{ fmtTok(d.tokens) }}</span>
              <!-- T670：每日成功率（0 调用显示 —；非 100% 高亮，便于发现哪一天开始出问题） -->
              <span class="usage-day-rate" :class="{bad: d.calls && d.success_rate < 100}">{{ d.calls ? d.success_rate + '%' : '—' }}</span>
            </div>
          </div>

          <div class="usage-sec"><i class="fas fa-clock-rotate-left"></i> 最近记录</div>
          <table class="usage-table">
            <thead><tr><th>时间</th><th>模型</th><th>Token</th><th>耗时</th><th>类型</th><th>状态</th></tr></thead>
            <tbody>
              <tr v-for="(r, i) in usage.recent" :key="i">
                <td>{{ r.time }}</td><td>{{ r.model }}</td><td>{{ r.tokens }}</td>
                <td>{{ r.ms }}ms</td><td>{{ r.type }}</td>
                <td><span class="usage-ok" v-if="r.ok">✓</span><span class="usage-fail" v-else>✗</span></td>
              </tr>
              <tr v-if="!usage.recent.length"><td colspan="6" class="usage-empty">暂无记录</td></tr>
            </tbody>
          </table>
        </template>
      </div>
    </div>
  </div>

  <AIConfigModal ref="aiConfigRef" @saved="loadModels" />
</template>

<script setup>
import { ref, reactive, computed, onMounted, onUnmounted, nextTick, watch } from 'vue'
import { usePersist } from '../utils/persist'
import { useRoute, useRouter } from 'vue-router'
// DM-081：marked 为死依赖（从未实际渲染，全部走 renderAIReport=markdown-it）→ 移除，瘦身大 chunk
import renderAIReport, { onHighlighterReady } from '../utils/reportRender'
import { useAnalysisStore } from '../stores/analysis'
import { useScrollRestore } from '../composables/useScrollRestore'
import { useTradingStore } from '../stores/trading'
import api, { showToast } from '../api'
import { apiErrHint } from '../utils/errmsg'
import { selectHistoryWindow } from '../utils/chatHistory'
import { fmtTimeOnly, fmtVol } from '../utils/format'
import AIConfigModal from '../components/AIConfigModal.vue'
import AppIcon from '../components/AppIcon.vue'

const route = useRoute()
const router = useRouter()
const analysisStore = useAnalysisStore()
const tradingStore = useTradingStore()
const aiConfigRef = ref(null)
const chatBodyRef = ref(null)
useScrollRestore(chatBodyRef)  // DM-111: keep-alive 切页滚动保持（chatBodyRef 原有定义复用）
const searchCode = ref('')
const searching = ref(false)
const aiLoading = ref(false)
const aiQuery = ref('')
const useData = ref(true)   // T667：原名 useHistory，实为「是否随附行情/指标数据」
// 持久化：参考指标勾选（刷新后恢复）
usePersist(useData, 'analysis_use_history', true)   // key 保持旧名，避免重置用户偏好
const messages = ref([])
const stockCard = ref(null)
const enabledModels = ref([])
const currentModel = ref('')
// 持久化：当前模型选择（刷新后恢复上次模型）
usePersist(currentModel, 'analysis_current_model', '')
const autoScroll = ref(true)
// 持久化：自动滚动开关
usePersist(autoScroll, 'analysis_auto_scroll', true)
const followUps = ['再看下资金流向', '支撑阻力位在哪？', '风险提示有哪些？', '适合什么仓位？']
// ── 专业策略口令 ──
const strategyList = ref([])
// M89：策略口令「加载失败」错误态（区分失败 vs 真·无策略）——失败时保留旧列表并展示重试
const strategiesErr = ref('')
// M92：模型列表加载失败可见（api() 失败恒 resolve `{error}` + 旧 catch 恒不可达
//   ⇒ 旧实现把后端故障静默渲染成「下拉里只有『默认』」，与「真·无模型配置」逐字同形）
const modelsErr = ref('')
const showStrategyPanel = ref(false)  // 常驻"策略分析"面板（header 入口，对话任意阶段可用）

// 策略面板开关：未选股票时给提示（按钮不再禁用，保证入口始终可见可点）
function toggleStrategyPanel() {
  // 面板始终可开（DM-016 入口可见性原则）：未选股票也能浏览策略列表，
  // 点策略卡片时才校验股票并提示（runStrategy 内已处理）。避免"入口消失"体验。
  showStrategyPanel.value = !showStrategyPanel.value
}

// ── 策略切换独立触发 + 提问队列管理 ──
// 设计：策略切换"切换即自动提问"，但【不经自定义提问发送路径】（不填输入框、不走 sendQuery），
// 避免与自定义输入共用路径产生冲突；切换时若 AI 正在回答，先入队等待，当前回答完成后自动发起。
const pendingStrategy = ref(null)   // 待执行策略 {key, promptText}（单槽位，同时最多一个）
const queueStatus = ref('')         // 队列状态：''(无) | 'waiting'(等待中) | 'ready'(准备发起)
const pendingStrategyName = computed(() => {
  const p = pendingStrategy.value
  if (!p) return ''
  const s = strategyList.value.find(x => x.key === p.key)
  return s ? s.name : p.key
})
const renamingId = ref(null)
const renameVal = ref('')
let abortController = null
let streamSessionId = null   // 正在流式的发起会话 id（删除/取消时精确判定，不误伤其他会话）
let streamingInProgress = false
let switchSeq = 0
let taskCancelled = false

// ── 会话管理（后端持久化 data/ai_sessions.json） ──
const sessions = ref([])
// M34：会话列表「加载失败」错误态（区分失败 vs 真·无会话）——失败时保留旧列表并展示重试
const sessionsErr = ref('')
// 会话归属状态：''（无）/ 'new'（本次跳转新建）/ 'history'（加载历史会话）
const entryState = ref('')
const activeSessionId = ref(null)
let saveTimer = null

// T72：会话列表渲染上限（移动端会话侧栏是**横向**滚动条，无界列表实测 scrollWidth=246,826px／1489 个 DOM 节点）。
//   只渲染前 `sessionCap` 条，`显示更多` 分批展开——不影响持久数组/接口/切换逻辑。
const SESSION_RENDER_STEP = 40
const sessionCap = ref(SESSION_RENDER_STEP)
const renderedSessions = computed(() => sessions.value.slice(0, sessionCap.value))
const hiddenSessionCount = computed(() => Math.max(0, sessions.value.length - sessionCap.value))
function showMoreSessions() { sessionCap.value += SESSION_RENDER_STEP }

function genId() { return Date.now().toString(36) + Math.random().toString(36).slice(2, 7) }
// DM-120：完整时间戳（YYYY-MM-DD HH:MM）——原仅 "HH:MM" 存库后后端 created_at 读取切片 [11:16] 得空串，
// 刷新后侧边栏时间全空 + ORDER BY 退化同日字典序；完整格式可排序且后端切片兼容
function fmtTime() {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')} ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}`
}
// 侧边栏显示精简（MM-DD HH:MM）；旧数据（无 '-' 的 HH:MM）原样显示兼容
function fmtSideTime(t) { return t && t.includes('-') ? t.slice(5) : (t || '') }

async function loadSessions() {
  // M34：区分「加载失败」与「真·无历史会话」——api() 失败恒 resolve `{error}`（不 reject），
  //   旧实现 `sessions.value = r.sessions || []` 把后端故障静默渲染成"暂无历史会话"
  //   （与"确实没有会话"逐字相同 = 假空态）；且原 `catch(e)` 因 api() 不 reject 恒不可达（死 catch）。
  //   现在：失败时**不覆盖**已有 sessions（保留旧数据），置 sessionsErr 供 UI 展示 + 重试。
  const r = await api('/api/analysis/sessions')
  if (!r || r.error) {
    sessionsErr.value = (r && r.error) || '会话列表接口未返回数据（服务故障或不可达）'
    return
  }
  sessionsErr.value = ''
  sessions.value = r.sessions || []
  sessionCap.value = SESSION_RENDER_STEP   // T72：刷新后收敛列表渲染上限（避免一次展开后长期全量渲染）
  if (sessions.value.length) {
    switchSession(sessions.value[0].id)
  }
}

// 防抖保存：1.5 秒后统一推送后端
function saveSessions() {
  if (saveTimer) clearTimeout(saveTimer)
  saveTimer = setTimeout(() => {
    api('/api/analysis/sessions', {
      method: 'POST',
      body: JSON.stringify({ sessions: sessions.value })
    }).catch(e => console.error('保存会话失败', e))
  }, 1500)
}

async function newSession() {
  // 会话独立 AI 连接：新建会话【不中断】当前 AI 流（原会话后台继续跑完）
  const s = { id: genId(), title: '新对话', stockName: '', code: '', time: fmtTime(), messages: [] }
  sessions.value.unshift(s)
  activeSessionId.value = s.id
  entryState.value = ''
  saveSessions()
  messages.value = []
  clearPendingStrategy()  // DM-120：切会话清排队策略——原队列在新会话 flush 误发起（无股票直接 return，策略静默消失 + 空会话残留用户消息）
  tradingStore.setCurrentStock(null)
  stockCard.value = null
  searchCode.value = ''
  showToast('已开启新对话', 'info')
}

// ── DM-130：统一清理残留流式消息（E 项修复）────────────────────────────
// 流式 reactive 对象同时挂入 视图 messages.value / 发起会话持久数组 s.messages /
// store buffer（三处同引用）。取消路径若只 filter 视图，半截 streaming 会残留于
// 会话持久数组 → 切回时 restoreMsg 对 streaming 消息原样返回（恒 true）→ 永久"生成中"。
// 本函数按目标会话清理全部三处，幂等（filter 多跑无害），供各取消路径统一调用。
function clearStreamingResidue(sid) {
  // sid 为空（异常态：占位已建但流未起）时，降级清当前活动会话，保证视图不留半截
  const targetId = sid || activeSessionId.value
  // 1) 视图：仅当目标会话就是当前展示会话时清（否则视图是别的会话，不动）
  if (targetId && activeSessionId.value === targetId) {
    messages.value = messages.value.filter(x => !x.streaming)
  }
  // 2) 发起会话持久数组（半截 streaming 的根源藏身处）——无条件清理
  const s = sessions.value.find(x => x.id === targetId)
  if (s && s.messages) s.messages = s.messages.filter(x => !x.streaming)
  // 3) store buffer：streaming 残留清掉，避免 restoreBackgroundTask 恢复出"生成中"占位
  if (targetId && analysisStore.buffers[targetId]) {
    analysisStore.buffers[targetId] = analysisStore.buffers[targetId].filter(x => !x.streaming)
  }
}

function cancelStreaming() {
  if (streamSessionId) analysisStore.finishChatTask(streamSessionId, 'cancelled')
  if (abortController) { abortController.abort(); abortController = null }
  aiLoading.value = false
  streamingInProgress = false
  removeThinking()
  clearStreamingResidue(streamSessionId)
}

function switchSession(id) {
  // 会话独立 AI 连接：切换会话【不中断】正在进行的 AI 流——后台继续，结果落入发起会话，
  // 切回时完整可见（streamMsg 与持久数组同对象引用，恢复后实时更新）
  const s = sessions.value.find(x => x.id === id)
  if (!s) return
  activeSessionId.value = id
  clearPendingStrategy()  // DM-120：切换会话清排队策略（队列归属原会话，防误发起）
  messages.value = (s.messages || []).map(restoreMsg)
  // 侧边栏切换的都是既有会话 → 归属状态为历史
  entryState.value = s.code ? 'history' : ''
  const mySeq = ++switchSeq
  if (s.code) {
    searchCode.value = s.code
    // 异步刷新股票上下文（带序号守卫，丢弃过期响应）
    fetchStockCard(s.code).then(d => {
      if (mySeq !== switchSeq) return
      // T346：判据落在下方的 `!d.error` 上 —— 这是**正确的**消费方式。
      //   下方的 `.catch(()=>{})` 实际是死代码（api() 恒 resolve、从不 reject，见 api/index.js），
      //   但它不改变行为（该做的判断已经做了），故保留不动、仅标注，免得后人以为 catch 在兜网络错。
      if (!d.error) { tradingStore.setCurrentStock(d); stockCard.value = d }
    }).catch(() => {})
  } else {
    tradingStore.setCurrentStock(null)
    stockCard.value = null
  }
  // 进入会话定位到最后一条消息（无视 autoScroll 开关，强制滚动到底；异步渲染后二次滚动兜底）
  nextTick(() => {
    const el = chatBodyRef.value
    if (el) el.scrollTop = el.scrollHeight
    setTimeout(() => { if (el) el.scrollTop = el.scrollHeight }, 150)
  })
}

async function deleteSession(id) {
  // DM-111：删除会话不再弹确认（用户要求），直接删除
  // 仅当删除的是正在流式的会话才取消（避免误杀其他会话的后台 AI 流）
  if (id === streamSessionId) cancelStreaming()
  const idx = sessions.value.findIndex(x => x.id === id)
  if (idx < 0) return
  const [removed] = sessions.value.splice(idx, 1)
  // 删除走专用接口，其余场景用全量保存
  try {
    await api(`/api/analysis/sessions/${id}`, { method: 'DELETE' })
  } catch(e) {
    // T2：删除失败 → 回滚本地 splice 并提示，避免"界面删了、刷新又回来"的幽灵会话
    sessions.value.splice(idx, 0, removed)
    showToast('删除失败，请重试', 'error')
    return
  }
  // DM-111：删空后跳过全量保存——后端拒绝空数组（防误删防护），删除已走专用 DELETE 接口
  if (sessions.value.length) saveSessions()
  if (activeSessionId.value === id) {
    if (sessions.value.length) switchSession(sessions.value[0].id)
    else { activeSessionId.value = null; messages.value = [] }
  }
}

function restoreMsg(m) {
  if (m.thinking) return m
  // DM-120：流式中（streaming=true）消息必须返回原 reactive 对象——{...m} 浅拷贝失去响应式绑定，
  // 后续 chunk/收尾只更新原始 streamMsg，切回会话视图停留半截 + "生成中"徽章永久残留（取消也清不掉）
  if (m.streaming) return m
  const base = { ...m, collapsed: !!m.collapsed, showThinking: !!m.showThinking }
  // DM-111：后端 _msg_to_dict 只返回 content，恢复时映射到 raw（渲染用 raw）
  base.raw = m.raw || m.content || ''
  base.summary = m.summary || makeSummary(base.raw)
  // 永远用最新渲染器重渲染（raw 是 markdown 原文），避免历史消息残留旧版 html 缓存导致"还是老样子"
  base.html = base.raw ? renderAIReport(base.raw) : (m.html || '')
  return base
}

// 生成消息摘要（收起的预览文本）
function makeSummary(raw) {
  if (!raw) return ''
  const text = String(raw)
    .replace(/^#{1,4}\s*/gm, '')   // 去标题标记
    .replace(/[*_`>]/g, '')        // 去格式符号
    .replace(/\s+/g, ' ')
    .trim()
  // 优先取第一段有效文字（结论通常在开头）
  const seg = text.split(/[。\n]/)[0] || text
  return seg.length > 56 ? seg.slice(0, 56) + '...' : seg
}

// 收起 / 展开消息
function toggleMsg(m) {
  if (m.streaming || m.thinking) return
  m.collapsed = !m.collapsed
}

// 收起 / 展开 AI 思考过程
// 注意：思考块独立于报告折叠，流式生成过程中也允许切换——用户可边生成边查看已产出的推理步骤
function toggleThinking(m) {
  m.showThinking = !m.showThinking
}

// 渲染思考过程文本（markdown 渲染，弱化样式）
function renderThinking(text) {
  if (!text) return ''
  return renderAIReport(String(text))
}

function persistSession() {
  // 流式输出中跳过保存（防抖会被高频触发，且半截内容无保存价值）
  if (streamingInProgress) return
  const s = sessions.value.find(x => x.id === activeSessionId.value)
  if (!s) return
  // 记录股票与首条消息作为标题
  if (cur.value && !s.code) {
    s.code = cur.value.code
    s.stockName = cur.value.name
  }
  const firstUser = messages.value.find(m => m.role === 'user')
  if (firstUser && s.title === '新对话') {
    s.title = firstUser.content.slice(0, 16)
  }
  s.messages = messages.value.map(m => ({ role: m.role, agent: !!m.agent, content: m.content, raw: m.raw, showCard: m.showCard, thinking: false, collapsed: !!m.collapsed, summary: m.summary, thinkingContent: m.thinkingContent || '', showThinking: !!m.showThinking, notice: m.notice || '', strategyName: m.strategyName || '', strategy: m.strategy || '' }))
  s.time = fmtTime()
  saveSessions()
}

// 消息变化后自动保存会话
watch(messages, () => { if (activeSessionId.value) persistSession() }, { deep: true })

// 离开页面时不中止后台 AI 任务（仅清理视图相关）——跨板块"仅切换视图、分析继续"
// 注意：不能 clearTimeout(saveTimer)——后台任务的延迟保存依赖它执行落库
onUnmounted(() => {
  document.removeEventListener('click', closeStrategyPanelGlobal)
  viewAlive = false
  if (offHighlighterReady) { try { offHighlighterReady() } catch (e) {} }
})

const cur = computed(() => tradingStore.currentStock)
const chgClass = computed(() => cur.value ? (cur.value.changePercent >= 0 ? 'up' : 'dn') : '')
/** T703：股票走 /api/stock/realtime，商品走 /api/commodity/detail 并映射成卡片字段。
 *  卡片模板用的字段是 code/name/price/changePercent/open/high/low/prev/time，
 *  商品那边叫 pct/prev_settle/prev_close，在这里一次性对齐，避免模板里到处判断。 */
const _CMD_RE = /^(hf_|nf_|gds_)/i
function isCmdCode(c) { return _CMD_RE.test(String(c || '')) }
async function fetchStockCard(code) {
  if (!isCmdCode(code)) return api(`/api/stock/realtime?code=${encodeURIComponent(code)}`)
  const d = await api(`/api/commodity/detail?code=${encodeURIComponent(code)}`)
  if (!d || d.error) return { error: (d && d.error) || '商品详情获取失败', code }
  return {
    code: d.code, name: d.name, price: d.price,
    changePercent: d.pct, changeAmount: d.change,
    open: d.open, high: d.high, low: d.low,
    prev: (d.prev_settle != null ? d.prev_settle : d.prev_close),
    time: d.time, date: d.date,
    volume: d.volume, oi: d.oi, unit: d.unit,
    amount: null, value: null, market: 'commodity',
  }
}
const isCmdCurrent = computed(() => isCmdCode(cur.value && cur.value.code))

const cardChgClass = computed(() => stockCard.value ? (stockCard.value.changePercent >= 0 ? 'up' : 'dn') : '')

// 加载专业策略口令（后端预设）
async function loadStrategies() {
  // M89：`api()` 失败**恒 resolve `{error}`（不 reject）** ⇒ 旧实现 `catch(e)` 恒不可达、
  //   `data.strategies || []` 把后端故障静默渲染成"没有策略"（与"真无策略"逐字相同 = 假空态，
  //   header 策略面板与 chat-empty 策略区双双渲染空 `.strategy-grid` 且零提示）。
  //   现在：消费 `data.error`（含 M68 状态码语义），失败**不覆盖**已有策略（保留旧值）+ 置
  //   `strategiesErr` 供两处消费点展示 chip + 重试。
  const data = await api('/api/analysis/strategies')
  if (!data || data.error) {
    strategiesErr.value = apiErrHint(data, '策略列表加载失败')
    return
  }
  strategiesErr.value = ''
  strategyList.value = Array.isArray(data.strategies) ? data.strategies : []
}
function runStrategy(key) {
  // 一键用该策略分析当前股票（独立触发机制）
  // 【与自定义提问完全隔离】：不经输入框、不经 sendQuery——策略提问直接上屏并携带 strategy key 发起，
  // 自定义输入框的发送逻辑只处理自定义内容，两条路径互不干扰。
  // 【队列管理】：若当前有 AI 正在回答，先入队等待，回答完成后自动发起（避免并发冲突/响应错乱）。
  if (!cur.value || !cur.value.code) { showToast('请先选择股票', 'warning'); return }
  const s = strategyList.value.find(x => x.key === key)
  const promptText = s ? `请执行【${s.name}】策略分析：${s.desc}` : `请执行【${key}】策略分析`
  enqueueStrategy(key, promptText)
  showStrategyPanel.value = false
}

// 策略入队：空闲直接发起；回答中则排队等待
function enqueueStrategy(key, promptText) {
  // DM-081：streamingInProgress 是普通变量（非 ref），原 `.value` 恒 undefined 导致守卫失效
  if (aiLoading.value || streamingInProgress) {
    // 有进行中的提问 → 入队，等当前回答完成后自动发起
    pendingStrategy.value = { key, promptText }
    queueStatus.value = 'waiting'
    showToast('当前回答进行中，完成后将自动发起该策略分析', 'info')
    scrollToBottom()
  } else {
    launchStrategy(key, promptText)
  }
}

// 实际发起策略提问（不填输入框，直接上屏用户消息 + 流式回答）
function launchStrategy(key, promptText) {
  // 仅当队列中仍是本次策略时清空（flush 是延迟触发的，期间用户可能又切了新策略，不能误清）
  if (pendingStrategy.value && pendingStrategy.value.key === key) {
    pendingStrategy.value = null
  }
  queueStatus.value = ''
  pushUser(promptText, key)
  startStream(promptText, key)
}

// 当前回答结束后调用：有排队策略则自动发起（延迟一帧确保上一条状态清理完成）
function flushPendingStrategy() {
  if (pendingStrategy.value) {
    const p = pendingStrategy.value
    queueStatus.value = 'ready'
    setTimeout(() => launchStrategy(p.key, p.promptText), 300)
  }
}

// 取消时清空队列（用户主动停止 = 未完成，不再自动发起排队策略，避免打扰）
function clearPendingStrategy() {
  if (pendingStrategy.value) {
    pendingStrategy.value = null
    queueStatus.value = ''
    showToast('已停止，未自动发起排队的策略', 'info')
  }
}

function fmtPrice(v) { if (v === null || v === undefined || v === '' || isNaN(Number(v))) return '—'; return Number(v).toFixed(2) }
function fmtAmount(v) { return fmtVol(v) }

function scrollToBottom() { nextTick(() => { const el = chatBodyRef.value; if (el && autoScroll.value) el.scrollTop = el.scrollHeight }) }

// ── 会话重命名 ──
function startRename(s) { renamingId.value = s.id; renameVal.value = s.title }
function finishRename() {
  if (!renamingId.value) return
  const s = sessions.value.find(x => x.id === renamingId.value)
  if (s) {
    const v = renameVal.value.trim()
    if (v) { s.title = v; saveSessions() }
  }
  renamingId.value = null
}

// ── 追问建议 ──
function sendFollowUp(q) {
  if (!cur.value) { showToast('请先选择股票', 'warning'); return }  // DM-124：无股票时明确提示（原静默 return，用户误以为按钮坏了）
  aiQuery.value = q
  sendQuery()
}

// ── 模型列表加载 ──
async function loadModels() {
  // M92：`api()` 失败**恒 resolve `{error}`（不 reject）** ⇒ 旧实现 `catch(e){/* 忽略 */}` 恒不可达、
  //   且直接 `for (const p of (d.providers || []))` ⇒ 后端故障时 `enabledModels` 被置成**空数组**，
  //   模型下拉里只剩「默认」——与「真·没有可用模型配置」逐字同形（假空态 / 静默失败，M89 同族）。
  //   现在：消费 `d.error`（含 M68 状态码语义），失败**不覆盖**已有列表（保留旧值）+ 置 `modelsErr`。
  try {
    const d = await api('/api/ai/config')
    if (!d || d.error) {
      modelsErr.value = apiErrHint(d, '模型列表加载失败')
      return
    }
    modelsErr.value = ''
    const list = []
    for (const p of (d.providers || [])) {
      for (const m of (p.models || [])) {
        if (m.enabled) {
          // 用 provider_id|model_id 作为唯一身份：不同平台可存在同名 id，避免刷新后匹配错平台
          list.push({ key: `${p.id}|${m.id}`, id: m.id, provider_id: p.id, provider_name: p.name })
        }
      }
    }
    enabledModels.value = list
    // 兼容旧版本存储的纯模型 id：自动升级为 平台|模型 复合键
    if (currentModel.value && !currentModel.value.includes('|')) {
      const legacy = currentModel.value
      const hit = list.find(m => m.id === legacy)
      currentModel.value = hit ? hit.key : ''
    }
  } catch(e) { modelsErr.value = '模型列表加载失败（网络错误）' }   // M92：不再静默忽略（保留旧列表）
}
function onModelChange() {
  // 直接写 localStorage（不依赖 watch，确保选择即记住）
  try { localStorage.setItem('analysis_current_model', JSON.stringify(currentModel.value || '')) } catch (e) {}
  const hit = enabledModels.value.find(m => m.key === currentModel.value)
  showToast(hit ? `已切换: ${hit.provider_name}/${hit.id}` : '已切换: 默认模型', 'success')
}

// ── M91：shiki 按需加载就绪后，重渲染「含代码块」的已渲染消息 ──
// shiki 改为按需加载（reportRender.js）后，代码块「首次」渲染时高亮器通常尚未就绪 ⇒ 先降级
// 纯文本；等惰性 chunk + onig.wasm 就绪后，这里对已渲染的含 ``` 消息重渲染一次切到 VSCode
// 高亮（否则已完成的静态消息会一直停在纯文本——它不再有流式 chunk 触发重渲染）。
// 注意：**原地改 `m.html`**（不 `{...m}` 替换对象）—— DM-120：流式 reactive 对象的浅拷贝会
// 切断流式绑定，导致切回会话时半截消息 + 「生成中」残留。
function rerenderCodeMessages() {
  if (!viewAlive) return
  try {
    for (const m of messages.value) {
      if (!m || m.thinking || !m.raw || String(m.raw).indexOf('```') < 0) continue
      const html = renderAIReport(m.raw)
      if (html !== m.html) m.html = html
    }
  } catch (e) { console.warn('[Analysis] 代码块重渲染失败:', e) }
}
let viewAlive = true
let offHighlighterReady = onHighlighterReady(rerenderCodeMessages)

onMounted(async () => {
  // M76：策略面板外点守卫必须在**挂载同步前缀**注册 —— 原放在 async 链尾
  //   （`await loadSessions()` / `await handleQueryEnter()` 之后），冷启动窗口期守卫尚未上膛
  //   ⇒ 面板展开后「点别处收不起来」（DM-403 家族对偶形态：守卫迟到）。
  //   守卫判定只依赖点击时的 DOM/ref，与后面的加载无关，故前置。
  document.addEventListener('click', closeStrategyPanelGlobal)
  loadModels()
  loadStrategies()
  await loadSessions()
  await handleQueryEnter()
  // 无跳转参数：恢复跨板块后台任务（切回时分析仍在后台运行）
  if (!route.query.code) restoreBackgroundTask()
})

// ── 路由跳转进入会话（核心修复）：keep-alive 缓存下组件复用不触发 onMounted，
//    二次带 code 跳转靠 watch 兜底——跳转立即新建/切换会话，无需刷新 ──
let lastEnterCode = ''  // 已处理的跳转股票代码（防首次 onMounted 与 watch 重复处理）

async function handleQueryEnter() {
  const c = route.query.code
  if (!c || String(c) === lastEnterCode) return
  lastEnterCode = String(c)
  // 会话×股票一一对应：按股票代码匹配历史会话，无则新建并绑定（路由跳转优先）
  await enterByStock(String(c))
}

watch(() => route.query.code, handleQueryEnter)

// ── 跨板块后台任务恢复（仅切换视图、分析继续） ──
function restoreBackgroundTask() {
  // 优先恢复进行中任务；无则恢复最近完成任务的缓冲（切回看到完整结果）
  const entries = Object.entries(analysisStore.chatTasks).filter(([, t]) => t)
  if (!entries.length) return
  const running = entries.find(([, t]) => t.status === 'running')
  const recent = entries.sort((a, b) => (b[1].startedAt || 0) - (a[1].startedAt || 0))[0]
  const [sid, task] = running || recent
  const buf = analysisStore.buffers[sid]
  const isRunning = !!running
  if (isRunning) {
    aiLoading.value = true
    streamingInProgress = true
    abortController = task.controller || null
    streamSessionId = sid
  }
  if (buf && buf.length) {
    messages.value = buf   // 直接引用 store 缓冲：含切换期间全部积累输出
    let s = sessions.value.find(x => x.id === sid)
    if (!s) {
      s = { id: sid, title: task.name ? `${task.name} 分析中` : '后台分析', stockName: task.name || '', code: task.code || '', time: fmtTime(), messages: buf }
      sessions.value.unshift(s)
    } else {
      s.messages = buf
    }
    activeSessionId.value = sid
    if (isRunning) showToast('正在后台分析的 AI 任务已恢复显示', 'info')
  }
}

// ── 按股票进入/切换会话（核心：会话与股票一一对应，以股票代码为匹配依据） ──
async function enterByStock(code) {
  const mySeq = ++switchSeq
  // 1) 匹配该股票的历史会话（有 → 加载延续上下文；无 → 新建并标注）
  const byStock = sessions.value.filter(s => s.code === code)
  if (byStock.length) {
    // 取最近一个（time 为 'MM-DD HH:mm' 字符串，倒序取最新）
    const latest = byStock.slice().sort((a, b) => (b.time || '').localeCompare(a.time || ''))[0]
    switchSession(latest.id)
    entryState.value = 'history'
    if (!cur.value || cur.value.code !== code) {
      searchCode.value = code
      await searchStock()
    }
    showToast(`已加载 ${code} 的历史会话`, 'info')
  } else {
    // 2) 无历史会话 → 新建会话并绑定股票
    const s = { id: genId(), title: code + '·分析', stockName: '', code, time: fmtTime(), messages: [] }
    sessions.value.unshift(s)
    activeSessionId.value = s.id
    messages.value = []
    entryState.value = 'new'
    searchCode.value = code
    await searchStock()
    // 绑定股票名（searchStock 已写入 cur），更新会话标题
    if (cur.value && cur.value.name) {
      s.stockName = cur.value.name
      if (s.title === code + '·分析') s.title = cur.value.name + '·分析'
    }
    saveSessions()
    showToast(`已创建 ${code} 的新会话`, 'info')
  }
  if (mySeq !== switchSeq) return
}

function closeStrategyPanelGlobal(e) {
  if (showStrategyPanel.value) {
    // 点击在面板或按钮内部不收起，其余任意区域收起
    const sel = e.target && e.target.closest ? e.target.closest('.strategy-panel-wrap') : null
    if (!sel) showStrategyPanel.value = false
  }
}

// K线 ⇄ AI 互跳转：AI 分析 → K线图（带当前股票，K线页自动加载）
function jumpToKline() {
  const c = cur.value && cur.value.code
  if (!c) { showToast('请先选择股票', 'warning'); return }
  router.push({ path: '/kline', query: { code: c } })
}

async function searchStock() {
  if (!searchCode.value) return
  if (streamingInProgress || aiLoading.value) cancelStreaming()
  searching.value = true
  const mySeq = ++switchSeq
  try {
    const d = await fetchStockCard(searchCode.value)
    if (mySeq !== switchSeq) return
    if (d.error) { showToast(d.error || '查询失败', 'error'); return }
    tradingStore.setCurrentStock(d)
    stockCard.value = d
    // 会话×股票一一对应：切换股票时若当前会话已绑定其他股票 → 自动转该股票会话/新建，不污染原会话
    const act = sessions.value.find(x => x.id === activeSessionId.value)
    if (act && act.code && act.code !== searchCode.value) {
      // 延迟到本函数结束后再进（避免与当前查询竞态），转目标股票会话
      setTimeout(() => enterByStock(searchCode.value), 0)
    } else if (act) {
      // 绑定：会话记录当前股票（首次绑定或同股票刷新）
      act.code = searchCode.value
      act.stockName = d.name || act.stockName
      if (!act.title || act.title === '新对话') act.title = (d.name || searchCode.value) + '·分析'
      saveSessions()
    }
    showToast(`已切换到 ${d.name}`, 'success')
  } catch(e) { showToast('查询失败', 'error') }
  finally { searching.value = false }
}

// ── M60：AI 超时口径与友好错误映射的单一真相源（提问 startStream 与智能分析 runAutoAnalysis 共用）──
// 原两处各写一份超时文案/友好映射（提问 90s「AI 响应超时…」vs 智能分析无看门狗、走 store 120s），
// 口径不一致 = 「同值双写」漂移源。收敛到这里，改一处即两路径同步。
const AI_TIMEOUT_TEXT = 'AI 响应超时（90 秒无回复），请重试或换模型'
const AI_TIMEOUT_TOAST = 'AI 响应较慢已超时（90秒无回复），可稍后重试或换模型'
const AI_WATCHDOG_MS = 90000
function friendlyErrText(raw) {
  const s = String(raw || '')
  const low = s.toLowerCase()
  if (low.includes('ssl') || low.includes('unexpected_eof') || low.includes('eof')) return 'AI 模型服务网络波动（已自动重试），请稍后重试'
  if (low.includes('failed to fetch') || low.includes('network')) return '网络连接失败，请确认后端服务已启动'
  return s
}
function pushUser(content, strategyKey = null) {
  // 同一对象同时进当前视图与发起会话持久数组（会话独立连接：切走不丢用户消息）
  // T154：策略模式发起的提问在 user 消息上记下策略 key（「随提交走」）——供
  //   「重新生成」复用同一策略框架（原实现 regenMsg 恒传 strategyKey=null ⇒ 重生成掉框架）。
  const m = { role: 'user', content }
  if (strategyKey) m.strategy = strategyKey
  messages.value.push(m)
  const s = sessions.value.find(x => x.id === activeSessionId.value)
  if (s) { (s.messages || (s.messages = [])).push(m) }
}
function pushAI(raw, showCard = false) {
  const html = renderAIReport(raw)
  messages.value.push({ role: 'assistant', raw, html, showCard, collapsed: false, summary: makeSummary(raw) })
  scrollToBottom()
}
// M59：可选 keep —— 流的终态分支必须能保留「占位卡」。
// 根因：首块到达前就失败（HTTP 5xx / 401 / 后端 __ERROR__ 早返回）时，占位卡仍 `thinking:true`，
// 无 keep 的 removeThinking() 先把它从 messages.value 摘掉 → 错误分支 `inView=false` →
// 失败信息只写进会话持久数组（s.messages），**当前视图零提示且无重试入口**（切走再切回才可见）。
function removeThinking(keep = null) {
  messages.value = messages.value.filter(m => !m.thinking || m === keep)
}

// ── 统一流式发送（追加模式 sendQuery / 替换模式 regenMsg / 策略口令 共用） ──
async function startStream(q, strategyKey = null, replaceIdx = null) {
  if (!cur.value || !cur.value.code) return
  if (aiLoading.value) { showToast('正在处理上一条，请稍候', 'warning'); return }
  if (abortController) abortController.abort()
  const myCtrl = new AbortController()  // 本次请求专属 controller，防止完成时误清下一个请求
  abortController = myCtrl
  aiLoading.value = true
  streamingInProgress = true
  removeThinking()
  // 关键：必须用 reactive() 创建，push 后外部引用修改才能触发 Vue 响应式更新
  // （若用普通对象，push 后存的是代理，外部改原始对象不走 Proxy.set，界面不刷新 → "一直思考中"假象）
  // T154：本次分析所用「策略框架」中性标注 —— 从 strategyKey 解析 preset 名
  //   （strategyList 与后端 STRATEGY_PRESETS 同源，name 即 preset['name']）。
  //   仅显式策略触发（策略卡片）时非空；自定义提问 / 智能分析 / 未带策略的重新生成不显示徽章。
  const strategyName = strategyKey
    ? ((strategyList.value.find(x => x.key === strategyKey) || {}).name || '')
    : ''
  const streamMsg = reactive({ role: 'assistant', raw: '', html: '<div class="ai-thinking"><i class="fas fa-spinner fa-spin"></i> AI 正在思考中...</div>', thinking: true, streaming: true, collapsed: false, thinkingContent: '', showThinking: false, strategyName })
  // ── 会话独立 AI 连接：流式对象挂到【发起会话】的持久数组 ──
  // 同一 reactive 对象同时放入 session.messages（持久）与当前视图 messages.value（若仍停留原会话）。
  // 对象引用共享 → chunk 更新 streamMsg 时两处同步；切换会话/页面只切视图不 abort，
  // AI 在后台继续跑，结果最终落入发起会话，返回时完整可见（"切换不得中断"需求）。
  const sid = activeSessionId.value
  streamSessionId = sid
  const s = sessions.value.find(x => x.id === sid)
  if (replaceIdx !== null) messages.value[replaceIdx] = streamMsg
  else messages.value.push(streamMsg)
  if (s) {
    const sMsgs = s.messages || (s.messages = [])
    if (replaceIdx !== null && sMsgs[replaceIdx]) sMsgs[replaceIdx] = streamMsg
    else if (replaceIdx === null) sMsgs.push(streamMsg)
  }
  // ── 跨板块后台运行：任务与消息缓冲注册到全局 store ──
  // 组件卸载（切换板块）不 abort；store 持有 controller 与消息数组引用，
  // 后台继续流式写入，切回时从 store 恢复视图（"仅切换视图、分析继续"）
  analysisStore.registerChatTask(sid, { controller: myCtrl, code: cur.value.code, name: cur.value.name })
  analysisStore.registerBuffer(sid, s ? s.messages : messages.value)
  scrollToBottom()

  // 策略口令：仅显式触发（策略卡片/按钮 runStrategy 传入 key）时套用策略框架；
  // 自定义提问与快捷指令不自动套用下拉策略，保证策略与提问互不干扰
  const useStrategy = strategyKey || null

  // 多轮对话上下文：先收集当前问题之前的**全部**候选对话（按时间正序），
  // 再按 T107 窗口规则裁剪后送模型，连续提问/追问无需重新上传资料。
  // T107（T98-F2）：原实现只取最近 10 条 ⇒ 26 条会话整体丢最早 16 条且无摘要兜底，
  // 长会话早期确认的「用户偏好/已排除项/持仓」在多轮追问时消失。改为超 10 条时保留
  // 「首条 user 提问 + 最近 9 条」（`selectHistoryWindow`）。
  const collected = []
  for (let i = messages.value.length - 1; i >= 0; i--) {
    // DM-111：跳过最后一条（刚 push 的当前问题）——后端 _build_query_prompt 会单独附加
    // query，收进 history 会导致 AI 收到重复提问
    if (i === messages.value.length - 1) continue
    const m = messages.value[i]
    if (m.role !== 'user' && m.role !== 'assistant') continue
    if (m.streaming || m.thinking) continue
    // DM-081：user 消息只有 content 无 raw，原 `m.raw || ''` 会把所有用户问题跳过 →
    // 多轮追问上下文断裂（后端收到连续 assistant 消息，部分 API 还要求 roles 交替）
    const content = (m.raw || m.content || '').trim()
    if (!content) continue
    // T105（T98-F1）：保头+保尾截断——原 slice(0, 2000) 保头丢尾，会把 AI 上一轮报告
    // 尾部的「操作建议/结论」切掉 → 多轮追问时 AI「忘记」自己给过的方案。
    // 超 2000 字时保留「头 1200 + 尾 700」（含省略标记），≤2000 字原样返回。
    // ⚠️ 与 backend/services/ai_service.py:_clip_history_content 同值双写（1200 / 700 + 标记串），改一处即漂移。
    const clipped = content.length <= 2000
      ? content
      : content.slice(0, 1200) + '\n…（中间省略）…\n' + content.slice(-700)
    collected.unshift({ role: m.role, content: clipped })
  }
  const history = selectHistoryWindow(collected)

  let accumulated = ''
  let renderTimer = null
  // ── 无响应看门狗（QA S3）：60s 内无任何流式 chunk（含思考链）→ 中断并明确提示，
  // 避免"AI 正在思考中..."无限转圈无反馈 ──
  let firstChunk = false
  // M59：看门狗触发标记 —— 用于把「本视图 90s 超时」与「用户点停止」区分开。
  // 二者都走 myCtrl.abort()，store 只能看到 signal.aborted 而一律返回 {cancelled:true}，
  // 无此标记时超时会被当成用户取消（删卡 + 谎报「已取消」）。
  let watchdogFired = false
  // DM-111：公益 provider（klapi）首 chunk 偶尔慢到 30-60s，原 60s 看门狗会误杀放慢请求→用户看到"转圈圈/超时"实际是可用但慢
  const watchdog = setTimeout(() => {
    if (!firstChunk) {
      watchdogFired = true
      try { myCtrl.abort() } catch (e) {}
      showToast(AI_TIMEOUT_TOAST, 'warning')
    }
  }, AI_WATCHDOG_MS)
  // 节流渲染：流式高频 chunk 时每 150ms 才渲染一次 HTML，避免主线程卡死
  const scheduleRender = () => {
    if (renderTimer) return
    renderTimer = setTimeout(() => {
      renderTimer = null
      streamMsg.html = renderAIReport(streamMsg.raw)
    }, 150)
  }
  const r = await analysisStore.queryAIStream(
    cur.value.code, cur.value.name, q, useData.value, myCtrl.signal, currentModel.value || undefined, useStrategy,
    history,
    (piece, full) => {
      if (!firstChunk) { firstChunk = true; clearTimeout(watchdog) }
      if (piece === null) {
        accumulated = full || accumulated
      } else {
        accumulated += piece
        streamMsg.raw = accumulated
        streamMsg.thinking = false
        streamMsg.streaming = true
        scheduleRender()
        scrollToBottom()
      }
    },
    // 思考链回调：AI 的推理过程（reasoning_content），展示为可收展的思考过程块
    (thinkingPiece) => {
      if (!firstChunk) { firstChunk = true; clearTimeout(watchdog) }
      streamMsg.thinkingContent = (streamMsg.thinkingContent || '') + thinkingPiece
      // 思考过程中也保持"生成中"状态，并滚动跟随
      streamMsg.thinking = false
      streamMsg.streaming = true
      scrollToBottom()
    },
    // M63：数据截断提示（后端 `__NOTICE__:`）→ 挂到本卡，模板渲 `.ai-notice` 胶囊。
    // 不解除看门狗（提示到达 ≠ LLM 已开始输出，仍需保留慢响应保护）。
    (noticeText) => { if (noticeText) streamMsg.notice = noticeText },
    // T681：商品页跳转过来时带 market=commodity，后端据此取外盘数据
    { market: (route.query.market === 'commodity' || isCmdCurrent.value) ? 'commodity' : undefined }
  )
  if (renderTimer) { clearTimeout(renderTimer); renderTimer = null }
  clearTimeout(watchdog)  // 流结束（成功/取消/错误）清理看门狗
  aiLoading.value = false
  streamingInProgress = false
  if (abortController === myCtrl) abortController = null  // 只清自己的引用，不误伤下一个请求
  // M59：超时（看门狗）不是"思考中残留"——先复位 thinking，占位卡才不会被当成残留清理；
  // 并把本卡作为 keep 传给 removeThinking()，保证下面的失败/超时分支永远有卡片可渲染（可逆：.pre-M59b.bak）
  if (watchdogFired) streamMsg.thinking = false
  removeThinking(streamMsg)
  if (streamSessionId === sid) streamSessionId = null
  // 从当前视图与发起会话持久数组同步移除流式占位（会话独立连接：切走后仍正确收尾）
  const dropStreamMsg = () => {
    messages.value = messages.value.filter(x => x !== streamMsg)
    if (s) { s.messages = (s.messages || []).filter(x => x !== streamMsg) }
  }
  // M59：看门狗 90s 无输出触发的 abort 会被 store 当作"外部取消"（signal.aborted）→ 原实现谎报
  // 「已取消」并删卡，与刚弹出的「已超时」toast 自相矛盾。这里按 watchdogFired 二分：
  // 超时 = 持久失败态（保留卡 + 重试入口）；只有真·用户取消才走取消语义。
  if (r.cancelled && watchdogFired) {
    analysisStore.finishChatTask(sid, 'error')
    const tmsg = AI_TIMEOUT_TEXT
    const inViewT = messages.value.includes(streamMsg)
    if (inViewT) {
      streamMsg.raw = `**回答失败**：${tmsg}`
      streamMsg.html = renderAIReport(streamMsg.raw)
      streamMsg.streaming = false
      streamMsg.thinking = false
    } else {
      const tErrMsg = { role: 'assistant', raw: `**回答失败**：${tmsg}`, html: renderAIReport(`**回答失败**：${tmsg}`), summary: '', collapsed: false }
      if (s) { s.messages = (s.messages || []).map(x => x === streamMsg ? tErrMsg : x) }
    }
    saveSessions()
    clearPendingStrategy()
    return
  }
  if (r.cancelled) {
    analysisStore.finishChatTask(sid, 'cancelled')
    dropStreamMsg()
    showToast('已取消', 'info')
    clearPendingStrategy()   // 取消时不自动发起排队策略
    return
  }
  if (r.error) {
    analysisStore.finishChatTask(sid, 'error')
    // 友好错误提示：网络/SSL 类错误转成用户能懂的话（不暴露技术细节）
    const friendlyErr = friendlyErrText(r.error)
    const inView = messages.value.includes(streamMsg)
    if (inView) {
      streamMsg.raw = `**回答失败**：${friendlyErr}`
      streamMsg.html = renderAIReport(streamMsg.raw)
      streamMsg.streaming = false
      streamMsg.thinking = false
    } else {
      // 不在当前视图（用户已切走）→ 直接写入发起会话的持久数组
      const errMsg = { role: 'assistant', raw: `**回答失败**：${friendlyErr}`, html: renderAIReport(`**回答失败**：${friendlyErr}`), summary: '', collapsed: false }
      if (s) { s.messages = (s.messages || []).map(x => x === streamMsg ? errMsg : x) }
    }
    saveSessions()   // 失败也落库：切回可见失败原因，不丢上下文
    clearPendingStrategy()
    return
  }
  streamMsg.raw = r.result || accumulated
  streamMsg.html = renderAIReport(streamMsg.raw)
  streamMsg.summary = makeSummary(streamMsg.raw)
  streamMsg.streaming = false
  streamMsg.showCard = true
  streamMsg.thinking = false
  scrollToBottom()
  analysisStore.finishChatTask(sid, 'done')
  saveSessions()   // 会话独立连接：后台完成后立即持久化（切走/刷新也不丢）
  flushPendingStrategy()   // 回答完成 → 有排队策略则自动发起
}

function sendQuery(strategyKey = null) {
  const q = aiQuery.value.trim()
  if (!q || !cur.value || !cur.value.code) return
  aiQuery.value = ''
  pushUser(q)
  saveSessions()  // DM-115: 发送即落库（防 AI 思考 1 分钟期间切走/刷新丢消息；原只在流式结束时保存）
  // strategyKey 仅在策略卡片/策略按钮显式触发时传入；
  // 普通自定义提问/快捷指令/追问不传 → 后端不套用任何策略，仅按自定义内容提问
  startStream(q, strategyKey)
}

function regenMsg(m) {
  const idx = messages.value.indexOf(m)
  if (idx < 0) return
  // M60：智能分析（agent）卡没有对应的 user 消息 → 「重新生成」原为**死按钮**（找不到 userMsg 直接 return，
  // 点击零反馈）。改：agent 卡重跑智能分析（与点「智能分析」按钮同一路径）。
  if (m.agent) { runAutoAnalysis(); return }
  // 找到这条 AI 消息前面的用户问题
  let userMsg = null
  for (let i = idx - 1; i >= 0; i--) {
    if (messages.value[i].role === 'user') { userMsg = messages.value[i]; break }
  }
  if (!userMsg || !cur.value) return
  if (aiLoading.value) { showToast('正在处理上一条，请稍候', 'warning'); return }
  // T154：携带该 user 消息记录的策略 key —— 重新生成策略分析时复用同一策略框架
  //   （原实现恒传 null ⇒ 重生成掉框架，且新卡无策略徽章，与旧卡「策略框架：X」自相矛盾）
  startStream(userMsg.content, userMsg.strategy || null, idx)
}

function copyMsg(m) {
  const text = m.raw || m.content || ''
  navigator.clipboard?.writeText(text).then(() => showToast('已复制', 'success')).catch(() => showToast('复制失败', 'error'))
}
// 反馈：👍/👎 记录到股票记忆（越用越准的自我增强）
function feedback(m, up) {
  if (!cur.value || !cur.value.code) return
  if (m.fbUp || m.fbDown) { showToast('已反馈过', 'info'); return }
  m.fbUp = up; m.fbDown = !up
  // M83：改走 api()（M68 状态码语义）——原裸 fetch 不看 `r.ok`，5xx 非 JSON 体时
  //   `.json()` 抛英文 `Unexpected token '<'`（被 catch 吞成同一句"反馈记录失败"，
  //   用户看不到"服务故障可重试"还是"反馈被拒"）。本例**非 async 函数**，是 M82
  //   扫描器（只匹配 `async function`）的盲区，属本轮横向普查新发现。
  api('/api/analysis/feedback', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ code: cur.value.code, up })
  }).then(d => {
    if (d && d.ok) showToast(up ? '已记录 👍 感谢反馈，后续分析会参考' : '已记录 👎 后续分析会修正', 'success')
    else showToast('反馈记录失败', 'error')
  }).catch(() => showToast('反馈记录失败', 'error'))
}
function cancelAI() {
  taskCancelled = true
  if (streamSessionId) analysisStore.finishChatTask(streamSessionId, 'cancelled')  // DM-130：补调——原漏调致全局"AI分析中"角标残留
  if (abortController) { abortController.abort(); abortController = null }
  aiLoading.value = false
  streamingInProgress = false
  removeThinking()
  // DM-130：清视图 + 发起会话持久数组 + store buffer，防半截 streaming 残留"生成中"
  clearStreamingResidue(streamSessionId)
  clearPendingStrategy()   // 取消时清空排队策略
  showToast('已停止', 'info')
}
function showAIConfig() { aiConfigRef.value?.open() }

// ── 用量统计 ──
const showUsageModal = ref(false)
const usage = ref(null)
const usageError = ref(false)
async function showUsage() {
  showUsageModal.value = true
  usage.value = null
  usageError.value = false
  try {
    // M83：由裸 `fetch(...).then(r => r.json())` 改走 `api()`（M68 状态码语义）——原实现
    //   不消费 HTTP 状态码，5xx 且响应体无 `error` 键时 `usage.value = d` ⇒ 弹窗渲染空值，
    //   与"真·无用量记录"不可区分（T2 只覆盖了「200 带 error」这一种失败形态）。
    const d = await api('/api/ai/usage')
    // T2：接口以 HTTP 200 返回 {error} 时也视为失败，避免弹窗渲染出「成功率 %」这类空值
    if (d && d.error) { usageError.value = true; showToast(apiErrHint(d, '用量统计加载失败'), 'error') }
    else usage.value = d
  } catch (e) { usage.value = null; usageError.value = true; showToast('用量统计加载失败', 'error') }
}
function fmtTok(n) { n = Number(n)||0; if (n >= 1e6) return (n/1e6).toFixed(2)+'M'; if (n >= 1e3) return (n/1e3).toFixed(1)+'k'; return String(n) }
function dayBarH(tokens, byDay) {
  const max = Math.max(1, ...Object.values(byDay).map(d => d.tokens))
  const h = Math.round((tokens / max) * 70)
  return Math.max(2, h) + 'px'
}

// ── 智能分析任务流（自动串行执行 4 步分析） ──
async function runAutoAnalysis() {
  if (!cur.value || !cur.value.code) { showToast('请先选择股票', 'warning'); return }
  if (aiLoading.value) { showToast('正在处理上一条，请稍候', 'warning'); return }
  if (abortController) abortController.abort()
  const myCtrl = new AbortController()
  abortController = myCtrl
  aiLoading.value = true
  streamingInProgress = true

  // AI 智能体：自主规划 → 系统执行本地工具 → 流式撰写 → 动态补查
  // 消息卡结构：🧠 分析计划（思考过程）→ ⚙️ 获取数据状态 → 正式报告（流式）
  let agentPhase = 'planning'   // planning | executing | writing
  let planBuf = ''              // AI 自主规划文本（思考过程）
  let msg = null                // 消息卡（计划 + 报告 合一，blockquote 分隔）
  let msgRaw = ''
  let msgTimer = null
  const scheduleRender = () => {
    if (msgTimer) return
    msgTimer = setTimeout(() => {
      msgTimer = null
      if (msg) msg.html = renderAIReport(msgRaw)
    }, 150)
  }
  // DM-082：planning 阶段独立节流——原每 chunk 全链路 renderAIReport（实测 66ms/chunk，
  // 300 chunk ≈ 20s 主线程无响应），与撰写阶段同用 150ms 合并
  let planRenderTimer = null
  const schedulePlanRender = () => {
    if (planRenderTimer) return
    planRenderTimer = setTimeout(() => {
      planRenderTimer = null
      if (msg) { msg.raw = planBuf; msg.html = renderAIReport(planBuf) }
      scrollToBottom()
    }, 150)
  }
  // ── M60：无响应看门狗（与 startStream 同口径）──
  // 原智能分析路径**无本层看门狗**，只能等 store 的首块超时（120s）→ 用户最长干等 120s 才见提示，
  // 且该超时是 store 内部定时器触发的 abort（非用户取消）→ 走 else 分支得「AI 响应超时（120 秒未开始输出）」。
  // 统一为 90s + watchdogFired 标记：超时 = 持久失败态（下方 r.cancelled && watchdogFired 二分），
  // 只有真·用户取消才走取消语义。
  let firstEvent = false
  let watchdogFired = false
  const watchdog = setTimeout(() => {
    if (!firstEvent) {
      watchdogFired = true
      try { myCtrl.abort() } catch (e) {}
      showToast(AI_TIMEOUT_TOAST, 'warning')
    }
  }, AI_WATCHDOG_MS)
  // DM-111：runAutoAnalysis 与 startStream 对齐——消息卡必须挂入【发起会话】持久数组
  // + 注册全局后台任务，否则切会话/切页面时 msg 变孤儿对象输出丢失，且无"AI分析中"角标。
  // 同一 reactive 对象同时放入 session.messages 与当前视图 messages.value，引用共享同步更新。
  const _sid = activeSessionId.value
  streamSessionId = _sid
  const _sess = sessions.value.find(x => x.id === _sid)
  const ensureMsg = () => {
    if (!msg) {
      msg = reactive({ role: 'assistant', agent: true, raw: '', html: '<div class="ai-thinking"><i class="fas fa-spinner fa-spin"></i> AI 智能体启动中...</div>', thinking: true, streaming: true, collapsed: false, thinkingContent: '', showThinking: false })
      messages.value.push(msg)
      if (_sess) {
        const sMsgs = _sess.messages || (_sess.messages = [])
        if (!sMsgs.includes(msg)) sMsgs.push(msg)
      }
      try { if (typeof window !== 'undefined') window.__msg = msg } catch (e) {}
      scrollToBottom()
    }
  }
  analysisStore.registerChatTask(_sid, { controller: myCtrl, code: cur.value.code, name: cur.value.name })
  analysisStore.registerBuffer(_sid, _sess ? _sess.messages : messages.value)

  showToast('AI 智能体启动：自主规划分析方案', 'info')
  // 智能分析不套下拉策略（下拉已移除）：agent 内置五维框架+决策建议（AGENT_SYSTEM），默认 comprehensive 完整研报；
  // 需要专项策略分析时用 header「策略分析」入口（runStrategy 携带 strategy key）
  const r = await analysisStore.queryAIAgent(
    cur.value.code, cur.value.name, myCtrl.signal, currentModel.value || undefined, undefined,
    (kind, payload) => {
      if (!firstEvent) { firstEvent = true; clearTimeout(watchdog) }   // M60：首个事件到达即解除看门狗
      if (kind === 'phase') {
        if (payload === 'planning') {
          ensureMsg()
          msg.thinking = true
          msg.streaming = true
        } else if (payload.startsWith('executing:')) {
          agentPhase = 'executing'
          const tools = payload.slice(10).replace(/,/g, '、')
          showToast('正在获取本地数据: ' + tools, 'info')
          // 计划展示完 → 追加"获取数据"提示，然后进入正式报告
          ensureMsg()
          msg.thinking = false
          msgRaw = planBuf.trim()
            ? '> 🧠 **AI 分析计划**：\n\n' + planBuf.trim() + '\n\n> ⚙️ 已获取本地数据：' + tools + '\n\n---\n\n'
            : '> ⚙️ 已获取本地数据：' + tools + '\n\n---\n\n'
          msg.raw = msgRaw
          msg.html = renderAIReport(msgRaw)
        } else if (payload === 'writing') {
          agentPhase = 'writing'
        }
      } else if (kind === 'query') {
        // 动态补查：AI 请求补充数据
        ensureMsg()
        msgRaw += `\n\n> 🔄 AI 发现数据不足，正在补充【${payload}】数据后继续...\n\n`
        msg.raw = msgRaw
        msg.html = renderAIReport(msgRaw)
      } else if (kind === 'thinking') {
        // AI 推理过程（思考链）：累计到思考过程块，可展开/收起
        ensureMsg()
        msg.thinkingContent = (msg.thinkingContent || '') + payload
        msg.thinking = false
        msg.streaming = true
      } else if (kind === 'notice') {
        // T168：历史上下文可见性（agent 链路）——后端流首 `__NOTICE__`（中性），
        // 挂到本卡，复用模板 .ai-notice 胶囊（与 stream 链路同一渲染位、同一持久化白名单）。
        ensureMsg()
        msg.notice = payload
      } else if (kind === 'text') {
        // 诊断统计
        try { if (typeof window !== 'undefined') { window.__rt = window.__rt || { text: 0, plan: 0, write: 0, planLen: 0, writeLen: 0, phase: '' }; window.__rt.text++; window.__rt.phase = agentPhase; if (agentPhase === 'planning') { window.__rt.plan++; window.__rt.planLen += payload.length } else { window.__rt.write++; window.__rt.writeLen += payload.length } } } catch (e) {}
        if (agentPhase === 'planning') {
          // 规划阶段：流式展示 AI 思考过程（DM-082：150ms 节流渲染，不再每 chunk 全量重绘）
          planBuf += payload
          ensureMsg()
          schedulePlanRender()
        } else {
          // 撰写阶段：流式输出正式报告
          msgRaw += payload
          if (msg) {
            msg.raw = msgRaw
            msg.thinking = false
            msg.streaming = true
            scheduleRender()
            scrollToBottom()
          }
        }
      }
    }
  )
  if (msgTimer) { clearTimeout(msgTimer); msgTimer = null }
  // DM-082：planning 节流定时器同样要清——挂起回调会用旧 planBuf 覆盖 writing 阶段最新报告
  if (planRenderTimer) { clearTimeout(planRenderTimer); planRenderTimer = null }
  clearTimeout(watchdog)   // M60：流结束（成功/取消/超时/错误）清理看门狗
  aiLoading.value = false
  streamingInProgress = false
  if (abortController === myCtrl) abortController = null
  if (streamSessionId === _sid) streamSessionId = null

  // ── M60：失败渲染位置统一 ──
  // 原实现「有 msg 时原地写「中断」文案／否则 pushAI 另起一条」的判定用 `msg.streaming`，
  // 但 stream 结束后总会先执行「成功终态块」把 msg.streaming 置 false ⇒ 该原地分支**恒不可达**：
  // 有 msg 时也走 pushAI → **另起一条失败消息 + 原任务卡残留**（冻结的「AI 智能体启动中...」或半截报告）。
  // 修：把终态渲染挪到成功路径（下方），失败统一写回**本任务卡**（当前视图可见 + 持久会话数组同源）。
  const persistAgentFailure = (text) => {
    if (msg) {
      msg.raw = text
      msg.html = renderAIReport(text)
      msg.summary = makeSummary(text)
      msg.streaming = false
      msg.thinking = false
      const idx = messages.value.indexOf(msg)
      if (idx >= 0) messages.value[idx] = { ...msg, raw: text, html: msg.html, streaming: false, thinking: false }
    } else {
      // 首事件前就失败 ⇒ 无卡可写 → 新建一条失败卡（同时进当前视图与持久会话数组，切走不丢）
      const m = { role: 'assistant', agent: true, raw: text, html: renderAIReport(text), summary: makeSummary(text), collapsed: false }
      messages.value.push(m)
      if (_sess) { const sMsgs = _sess.messages || (_sess.messages = []); sMsgs.push(m) }
    }
    saveSessions()   // 失败也落库：切回可见失败原因，不丢上下文
  }

  // M60：看门狗 90s 无任何事件触发的 abort 会被 store 当作"外部取消"（signal.aborted）
  // → 原实现走「已停止」+ clearStreamingResidue（删卡），与刚弹的「已超时」toast 自相矛盾。
  // 与 startStream 同口径二分：超时 = 持久失败态（保留卡 + 重试入口）；只有真·用户取消才删卡。
  if (r.cancelled && watchdogFired) {
    analysisStore.finishChatTask(_sid, 'error')
    persistAgentFailure(`**智能分析失败**：${AI_TIMEOUT_TEXT}`)
    showToast('智能分析超时', 'warning')
    clearPendingStrategy()
    return
  }
  if (r.cancelled) {
    analysisStore.finishChatTask(_sid, 'cancelled')  // DM-120：与 startStream 对齐——原三分支漏调，全局"AI分析中"角标永久亮、任务计数错误
    // DM-130：清视图 + 发起会话持久数组 + store buffer——原只 filter 视图，半截 streaming 残留于
    // _sess.messages，切回该会话永久"生成中"（msg 是 reactive，restoreMsg 对 streaming 原样返回）
    clearStreamingResidue(_sid)
    showToast('已停止', 'info')
    clearPendingStrategy()
    return
  }
  if (r.error) {
    analysisStore.finishChatTask(_sid, 'error')
    persistAgentFailure(`**智能分析失败**：${friendlyErrText(r.error)}`)
    showToast('智能分析失败', 'error')
    clearPendingStrategy()
    return
  }
  // ── 成功：终态渲染（DM-111 的"全新普通对象替换数组项"确定性触发只保留在此路径）──
  if (msg) {
    const finalHtml = renderAIReport(msgRaw)
    msg.html = finalHtml
    msg.summary = makeSummary(msgRaw)
    msg.streaming = false
    msg.thinking = false
    const idx = messages.value.indexOf(msg)
    if (idx >= 0) {
      messages.value[idx] = { ...msg, html: finalHtml, raw: msgRaw, streaming: false, thinking: false, summary: msg.summary }
    }
    try { if (typeof window !== 'undefined') { window.__final = { rawLen: (msgRaw || '').length, htmlLen: finalHtml.length } } } catch (e) {}
  }
  analysisStore.finishChatTask(_sid, 'done')
  showToast('智能分析完成', 'success')
  flushPendingStrategy()   // 智能分析完成 → 有排队策略则自动发起
}

function zoomReport(html) {
  if (!html) return
  // DM-111：弹窗被浏览器拦截时 window.open 返回 null，原实现直接 w.document 抛 TypeError
  const w = window.open('', '_blank')
  if (!w) { showToast('弹窗被浏览器拦截，请允许本站弹出窗口后重试', 'warning'); return }
  w.document.write(`<!DOCTYPE html><html><head><title>AI分析报告</title><link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.4.0/css/all.min.css"><style>body{padding:20px;font-family:'Microsoft YaHei',sans-serif;color: #1e293b;line-height:1.7;max-width:900px;margin:0 auto}h1{font-size:18px;color:#4d6bfe;border-bottom:2px solid #e0e0e0;padding-bottom:6px}h2{font-size:15px;margin:14px 0 6px;border-bottom:1px solid #e0e0e0;padding-bottom:4px}table{width:100%;border-collapse:collapse;margin:8px 0;font-size:12px}th{background:#eef2ff;color:#3d5af1;padding:6px 10px;text-align:left;border-bottom:1px solid #dfe6f8}td{padding:5px 10px;border-bottom:1px solid #e0e0e0}tr:hover{background:#eef2ff}img{max-width:100%}</style></head><body>${html}</body></html>`)
}
function downloadMsg(m) {
  if (!m.raw) return
  if (m.streaming) { showToast('生成中暂不能下载，请稍候', 'warning'); return }
  const html = renderAIReport(m.raw)
  const full = `<!DOCTYPE html><html><head><meta charset="UTF-8"><title>AI报告</title><style>body{padding:20px;font-family:'Microsoft YaHei',sans-serif;color: #1e293b;line-height:1.7;max-width:900px;margin:0 auto}h1{font-size:18px;color:#4d6bfe;border-bottom:2px solid #e0e0e0;padding-bottom:6px}table{width:100%;border-collapse:collapse;margin:8px 0;font-size:12px}th{background:#eef2ff;color:#3d5af1;padding:6px 10px;text-align:left;border-bottom:1px solid #dfe6f8}td{padding:5px 10px;border-bottom:1px solid #e0e0e0}img{max-width:100%}</style></head><body>${html}</body></html>`
  const b = new Blob([full], { type: 'text/html;charset=utf-8;' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(b)
  a.download = `AI报告_${cur.value?.name || 'stock'}.html`
  a.click()
}
function exportSession() {
  const stock = cur.value
  const lines = [`# AI 分析对话导出`, `股票: ${stock ? stock.name + ' (' + stock.code + ')' : '—'}`, `时间: ${new Date().toLocaleString('zh-CN')}`, '']
  for (const m of messages.value) {
    if (m.thinking) continue
    if (m.role === 'user') lines.push(`## 👤 用户\n${m.content}\n`)
    else lines.push(`## 🤖 AI\n${m.raw || m.content}\n`)
  }
  const blob = new Blob([lines.join('\n')], { type: 'text/markdown;charset=utf-8;' })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = `AI对话_${stock ? stock.name : '会话'}.md`
  a.click()
}
</script>

<style scoped>
.ai-layout { display: flex; height: 100%; overflow: hidden; }

/* ── 左侧会话栏 ── */
.session-sidebar {
  width: 230px; flex-shrink: 0; background: var(--bg); border-right: 1px solid var(--border);
  display: flex; flex-direction: column; overflow: hidden; min-height: 0;
}
.sidebar-header { padding: 12px; display: flex; flex-direction: column; gap: 10px; border-bottom: 1px solid var(--border); }
.sidebar-logo { font-size: 15px; font-weight: 600; color: var(--text); display: flex; align-items: center; gap: 8px; }
.sidebar-logo i { color: var(--primary); }
.new-session-btn {
  padding: 8px; border: 1px solid var(--border); background: var(--input-bg); border-radius: 8px;
  font-size: 12px; color: var(--text2); cursor: pointer; transition: all .15s;
  display: flex; align-items: center; justify-content: center; gap: 6px;
}
.new-session-btn:hover { border-color: var(--primary); color: var(--primary); background: var(--primary-light); }
/* M34：手动刷新会话列表按钮（加载失败时的重试入口） */
.session-refresh {
  padding: 5px; border: 1px solid var(--border); background: var(--input-bg); border-radius: 8px;
  font-size: 11px; color: var(--text3); cursor: pointer; transition: all .15s;
  display: flex; align-items: center; justify-content: center; gap: 5px;
}
.session-refresh:hover { border-color: #f59e0b; color: #b45309; background: rgba(245,158,11,.12); }
/* M34：会话加载失败错误态（区分失败 vs 真·无会话）——琥珀色警示 + 点击重试 */
.session-load-err { display: flex; align-items: center; gap: 5px; font-size: 10.5px; color: #b45309; background: rgba(245,158,11,.12); border: 1px solid rgba(245,158,11,.35); padding: 3px 8px; border-radius: 8px; cursor: pointer; overflow: hidden; }
.session-load-err:hover { border-color: #f59e0b; background: rgba(245,158,11,.2); }
.session-empty-err { color: #b45309; cursor: pointer; }
.session-empty-err i { opacity: .85; }
.session-retry { font-size: 11px; text-decoration: underline; }
.session-list { flex: 1; overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 4px; }
.session-item {
  display: flex; align-items: center; justify-content: space-between; gap: 6px;
  padding: 8px 10px; border-radius: 8px; cursor: pointer; transition: background .15s;
}
.session-item:hover { background: var(--bg-tertiary); }
.session-item.active { background: var(--primary-light); border-left: 3px solid var(--primary); }
.session-info { min-width: 0; flex: 1; }
.session-title { font-size: 12px; font-weight: 600; color: var(--text); display: block; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.session-sub { font-size: 10px; color: var(--text3); }
.session-stock-tag {
  display: inline-flex;
  align-items: center;
  gap: 3px;
  background: var(--primary-light);
  color: var(--primary);
  padding: 0 5px;
  border-radius: 3px;
  font-weight: 600;
  margin-right: 4px;
}
/* 会话归属状态徽章 */
.session-badge {
  font-size: 10px;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 8px;
  white-space: nowrap;
  display: inline-flex;
  align-items: center;
  gap: 3px;
}
.badge-new { background: #dbeafe; color: #2563eb; }
.badge-history { background: #fef3c7; color: #b45309; }
.session-del { border: none; background: none; color: var(--text3); cursor: pointer; font-size: 11px; padding: 3px; border-radius: 4px; opacity: 0; transition: all .15s; }
.session-item:hover .session-del { opacity: 1; }
.session-del:hover { color: var(--danger); background: var(--rise-bg); }
.rename-input { width: 100%; padding: 2px 4px; border: 1px solid var(--primary); border-radius: 4px; font-size: 12px; outline: none; }
.session-empty { text-align: center; color: var(--text3); font-size: 12px; padding: 30px 0; display: flex; flex-direction: column; gap: 8px; align-items: center; }
/* T72：会话列表「显示更多」——桌面纵向列表底部常显；移动端横向条内联于末尾（flex-shrink:0 保不被压扁）。
   命中框 ≥32px（对齐 M8 触屏下限）。 */
.session-more { flex-shrink: 0; align-self: center; margin: 6px; padding: 6px 12px; min-height: 32px;
  display: inline-flex; align-items: center; gap: 5px; cursor: pointer; white-space: nowrap;
  background: var(--bg); color: var(--primary); border: 1px dashed var(--primary);
  border-radius: 6px; font-size: 12px; }
.session-more:hover { background: var(--primary-light); }
.sidebar-footer { padding: 10px 12px; border-top: 1px solid var(--border); }
.model-selector { display: flex; flex-direction: column; gap: 4px; }
.model-selector label { font-size: 11px; color: var(--text3); display: flex; align-items: center; gap: 4px; }
.model-selector select { width: 100%; padding: 6px 8px; border: 1px solid var(--border); border-radius: 6px; font-size: 12px; background: var(--input-bg); color: var(--text); }
.model-selector select:focus { outline: none; border-color: var(--primary); }

/* ── 主对话区 ── */
/* M73：窄屏纵向裁剪——≤860 时 .ai-layout 转 column，.chat-main 作为 flex 项 `min-height:auto`
   会按"内容最小高度"（header+chat-body 策略网格+footer ≈750px）拒绝收缩 ⇒ 底缘超出 .ai-layout
   （overflow:hidden）224px，**输入框与发送按钮被切到视口外、无滚动兜底、不可达**。
   补 min-height:0 让其收缩到可用高度（.chat-body 已 min-height:0/overflow:auto 自行滚动）。可逆。 */
.chat-main { flex: 1; display: flex; flex-direction: column; min-width: 0; min-height: 0; }
.chat-header {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
  padding: 10px 14px; background: var(--glass-bg); border-bottom: 1px solid var(--border);
}
.stock-context { display: flex; align-items: center; gap: 12px; min-width: 0; }
.stock-switch { display: flex; gap: 4px; align-items: center; }
.stock-info { display: flex; align-items: center; gap: 8px; min-width: 0; }
.stock-info.empty .stock-name { color: var(--text3); font-size: 13px; }
.stock-name { font-weight: 600; color: var(--text); font-size: 14px; }
.stock-code { color: var(--text3); font-size: 11px; background: var(--bg-tertiary); padding: 2px 6px; border-radius: 4px; }
.stock-price { font-weight: 700; font-size: 15px; }
.stock-chg { font-size: 12px; font-weight: 600; }
.header-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; }
.checkbox-label { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; color: var(--text2); cursor: pointer; }
.checkbox-label input { width: auto; accent-color: var(--primary); }
/* 常驻策略分析面板（header 入口，对话任意阶段可发起/切换策略） */
.strategy-panel-wrap { position: relative; }
.btn-strategy {
  background: linear-gradient(135deg, rgba(255,170,60,.16), rgba(255,120,60,.10));
  border: 1px solid rgba(255,160,60,.45); color: #c47a1e; font-weight: 600;
}
.btn-strategy:hover { background: linear-gradient(135deg, rgba(255,170,60,.28), rgba(255,120,60,.18)); border-color: rgba(255,150,50,.6); color: #b06a10; }
.strategy-panel {
  position: absolute; top: calc(100% + 6px); right: 0; z-index: 200;
  width: 430px; max-height: 70vh; overflow: auto;
  background: var(--glass-strong); border: 1px solid var(--border); border-radius: 12px;
  box-shadow: 0 12px 32px rgba(77,107,254,.18); padding: 12px;
}
.strategy-panel-title { font-size: 12px; font-weight: 700; color: var(--text); margin-bottom: 10px; display: flex; align-items: center; gap: 6px; }
.strategy-panel-note { margin-top: 10px; padding-top: 8px; border-top: 1px dashed var(--border); font-size: 11px; color: var(--text3); display: flex; align-items: center; gap: 6px; }
.strategy-panel .strategy-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }

.chat-body { flex: 1; min-height: 0; overflow-y: auto; padding: 16px; display: flex; flex-direction: column; gap: 12px; background: var(--bg-secondary); }
.chat-empty { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; color: var(--text3); }
.empty-icon { font-size: 44px; color: #cbd5e1; }
.empty-title { font-size: 16px; font-weight: 600; color: var(--text2); }
.empty-desc { font-size: 12px; color: var(--text3); }
.empty-tips { display: flex; flex-wrap: wrap; gap: 8px; justify-content: center; max-width: 560px; margin-top: 10px; }
.tip-item { padding: 8px 14px; background: var(--glass-bg); border: 1px solid var(--border); border-radius: 20px; font-size: 12px; color: var(--text2); cursor: pointer; transition: all .15s; }
.tip-item:hover { border-color: var(--primary); color: var(--primary); background: var(--primary-light); }
.tip-item i { margin-right: 4px; }

.msg-row { display: flex; gap: 10px; max-width: 85%; }
.msg-row.user { align-self: flex-end; justify-content: flex-end; }
.msg-row.ai { align-self: flex-start; }
.msg-bubble { padding: 10px 14px; border-radius: 10px; font-size: 13px; line-height: 1.7; }
.user-bubble { background: var(--primary); color: #fff; border-bottom-right-radius: 2px; }
.ai-bubble { background: var(--glass-bg); border: 1px solid var(--border); border-bottom-left-radius: 2px; width: 100%; }
.ai-avatar { width: 32px; height: 32px; border-radius: 50%; background: linear-gradient(135deg, var(--primary), var(--primary)); color: #fff; display: flex; align-items: center; justify-content: center; font-size: 14px; flex-shrink: 0; }
.ai-content { display: flex; flex-direction: column; gap: 6px; min-width: 0; flex: 1; }

/* ── AI 报告卡 ── */
.ai-card { background: var(--glass-bg); border: 1px solid var(--glass-border); border-radius: 12px; box-shadow: 0 2px 12px rgba(77,107,254,.08); overflow: hidden; }
.ai-card-hd { display: flex; align-items: center; justify-content: space-between; gap: 8px; padding: 8px 12px; background: linear-gradient(135deg, rgba(77,107,254,.09), rgba(125,155,255,.06)); border-bottom: 1px solid var(--border2); }
.ai-card-tag { font-size: 11px; font-weight: 700; color: var(--primary); display: flex; align-items: center; gap: 6px; letter-spacing: .02em; flex-shrink: 0; }
.ai-card-tag i { font-size: 11px; }
/* T154：策略框架中性标注（随提交走；仅策略模式出现）。窄屏下可截断，避免撑破卡头。 */
.ai-card-strategy { font-size: 10px; font-weight: 600; color: #b06a10; background: rgba(245,158,11,.12); border: 1px solid rgba(245,158,11,.35); border-radius: 999px; padding: 2px 8px; display: inline-flex; align-items: center; gap: 4px; flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.ai-card-strategy i { font-size: 9px; flex-shrink: 0; }
.ai-card-status { font-size: 10px; color: var(--text3); display: flex; align-items: center; gap: 4px; margin-left: auto; }
.ai-card-fold { border: none; background: none; color: var(--text3); cursor: pointer; font-size: 11px; padding: 2px 8px; border-radius: 5px; transition: all .15s; flex-shrink: 0; }
.ai-card-fold:hover { color: var(--primary); background: rgba(77,107,254,.1); }
/* M63：数据截断可见性胶囊（长提问超预算时后端下发 __NOTICE__ → 此渲一枚轻量提示） */
.ai-notice { display: flex; align-items: center; gap: 6px; margin: 6px 12px 0; padding: 5px 9px; font-size: 11px; line-height: 1.4; color: #b45309; background: rgba(245,158,11,.10); border: 1px solid rgba(245,158,11,.30); border-radius: 8px; }
.ai-notice i { flex-shrink: 0; }
.ai-card-bd { padding: 10px 12px; }
.ai-card-bd .ai-bubble { border: none; background: none; padding: 0; width: 100%; }
.ai-card-summary { padding: 10px 12px; font-size: 12px; color: var(--text2); cursor: pointer; display: flex; align-items: center; gap: 6px; line-height: 1.6; }
.ai-card-summary i { color: var(--primary); font-size: 11px; flex-shrink: 0; }
.ai-card-summary:hover { color: var(--primary); }
.ai-card.collapsed .data-card { display: none; }
.ai-card .msg-actions { padding: 0 12px 8px; }
.ai-card .follow-ups { padding: 0 12px 10px; }

.data-card { background: var(--glass-bg); border: 1px solid var(--border); border-radius: 8px; padding: 10px 12px; }
.card-row { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; }
.card-name { font-weight: 600; font-size: 13px; }
.card-code { color: var(--text3); font-size: 11px; }
.card-price { font-weight: 700; font-size: 15px; margin-left: auto; }
.card-chg { font-size: 12px; font-weight: 600; }
.card-stats { display: grid; grid-template-columns: repeat(6, 1fr); gap: 6px; }
.card-stat { display: flex; flex-direction: column; align-items: center; gap: 2px; padding: 4px; background: var(--bg); border-radius: 6px; min-width: 0; }
.cs-label { font-size: 10px; color: var(--text3); white-space: nowrap; }
.cs-val { font-size: 12px; font-weight: 600; color: var(--text); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
.card-time-stat .cs-val { font-size: 11px; }

.msg-actions { display: flex; gap: 6px; padding: 0 4px; }
.mini-btn { border: none; background: none; color: var(--text3); cursor: pointer; font-size: 12px; padding: 2px 6px; border-radius: 4px; }
.mini-btn:hover { color: var(--primary); background: var(--primary-light); }
/* 反馈 👍👎 */
.feedback-group { display: inline-flex; gap: 2px; margin-left: 6px; padding-left: 6px; border-left: 1px solid var(--border); }
.feedback-btn.fb-active { color: var(--primary); background: var(--primary-light); }
.feedback-btn.fb-active:hover { color: var(--primary); }
.follow-ups { display: flex; flex-wrap: wrap; gap: 6px; padding: 0 4px; }
.follow-btn { padding: 4px 10px; border: 1px dashed var(--border); background: var(--glass-bg); border-radius: 14px; font-size: 11px; color: var(--text2); cursor: pointer; transition: all .15s; }
.follow-btn:hover:not(:disabled) { border-color: var(--primary); border-style: solid; color: var(--primary); background: var(--primary-light); }
.follow-btn:disabled { opacity: .5; cursor: not-allowed; }
.ai-thinking { color: var(--text3); font-size: 12px; display: flex; align-items: center; gap: 6px; padding: 4px; }

/* ── AI 思考过程（可展开/收起） ── */
.ai-think-block { margin: 0 12px 6px; border: 1px dashed var(--border); border-radius: 8px; overflow: hidden; background: rgba(77,107,254,.03); }
.ai-think-hd { display: flex; align-items: center; gap: 6px; padding: 7px 10px; cursor: pointer; user-select: none; transition: background .15s; }
.ai-think-hd:hover { background: rgba(77,107,254,.07); }
.ai-think-title { font-size: 11px; font-weight: 700; color: var(--text2); display: flex; align-items: center; gap: 6px; }
.ai-think-title i { color: var(--primary); font-size: 11px; }
.ai-think-state { margin-left: auto; font-size: 10px; color: var(--text3); }
.ai-think-hd > i { color: var(--text3); font-size: 10px; }
.ai-think-bd { border-top: 1px dashed var(--border); padding: 8px 10px; max-height: 320px; overflow-y: auto; }
.ai-think-bd .md-content { font-size: 11px; color: var(--text2); line-height: 1.7; opacity: .9; }
.ai-think-bd .md-content p { margin: 0 0 4px; }
.ai-think-bd .md-content :deep(h1), .ai-think-bd .md-content :deep(h2), .ai-think-bd .md-content :deep(h3),
.ai-think-bd .md-content :deep(h4) { font-size: 12px; margin: 6px 0 4px; color: var(--text); }
.ai-think-bd .md-content :deep(table) { font-size: 10px; }
.ai-think-bd .md-content :deep(blockquote) { border-left: 2px solid var(--border); margin: 4px 0; padding-left: 8px; color: var(--text3); }

.chat-footer { background: var(--glass-bg); border-top: 1px solid var(--border); padding: 10px 14px; display: flex; flex-direction: column; gap: 8px; }
/* 提问队列状态条（策略切换排队等待时显示） */
.queue-bar {
  display: flex; align-items: center; gap: 8px; padding: 6px 12px; margin-bottom: 6px;
  background: linear-gradient(90deg, rgba(255,184,77,.14), rgba(255,184,77,.05));
  border: 1px solid rgba(255,170,60,.35); border-radius: 8px;
  font-size: 12px; color: var(--text2); cursor: pointer;
}
.queue-bar b { color: var(--primary); }
.queue-cancel { margin-left: auto; border: none; background: rgba(255,120,100,.15); color: #d4503c; border-radius: 4px; padding: 2px 8px; font-size: 11px; cursor: pointer; }
.queue-cancel:hover { background: rgba(255,120,100,.28); }
.input-bar { display: flex; gap: 8px; align-items: center; }
/* ── 策略口令 ── */
.strategy-grid { display: grid; grid-template-columns: repeat(2, 1fr); gap: 8px; width: 100%; max-width: 560px; margin-top: 10px; }
.strategy-card { background: var(--glass-bg); border: 1px solid var(--border); border-radius: 10px; padding: 9px 12px; cursor: pointer; transition: all .18s; display: flex; flex-direction: column; gap: 3px; text-align: left; }
.strategy-card:hover { border-color: var(--primary); box-shadow: var(--shadow-hover); transform: translateY(-1px); }
.strategy-card.active { border-color: var(--primary); background: var(--primary-light); }
.strategy-name { font-size: 12px; font-weight: 700; color: var(--primary); display: flex; align-items: center; gap: 5px; }
.strategy-desc { font-size: 10px; color: var(--text3); line-height: 1.4; }
/* M89：策略口令加载失败 chip（与选股页 .sel-strat-err 同款 amber 口径；失败可见 + 点此重试） */
.strategy-err {
  display: inline-flex; align-items: center; gap: 5px; flex-wrap: wrap;
  max-width: 100%; box-sizing: border-box;
  font-size: 11px; line-height: 1.5; color: #b45309;
  background: rgba(245,158,11,.12); border: 1px solid rgba(245,158,11,.35);
  padding: 4px 10px; border-radius: 8px; cursor: pointer;
}
.strategy-err:hover { border-color: #f59e0b; background: rgba(245,158,11,.2); }
/* M92：模型列表加载失败 chip（同 .strategy-err amber 口径；窄侧栏内须可换行不溢出） */
.model-err {
  display: flex; align-items: center; gap: 5px; flex-wrap: wrap;
  max-width: 100%; box-sizing: border-box; margin-top: 4px;
  font-size: 11px; line-height: 1.5; color: #b45309;
  background: rgba(245,158,11,.12); border: 1px solid rgba(245,158,11,.35);
  padding: 4px 10px; border-radius: 8px; cursor: pointer;
}
.model-err:hover { border-color: #f59e0b; background: rgba(245,158,11,.2); }
.strategy-panel .strategy-err { margin-bottom: 10px; }
.auto-scroll-label { display: inline-flex; align-items: center; gap: 4px; font-size: 11px; color: var(--text3); cursor: pointer; flex-shrink: 0; white-space: nowrap; }
.auto-scroll-label input { width: auto; accent-color: var(--primary); }
.input-bar input { flex: 1; padding: 10px 14px; border: 1px solid var(--border); border-radius: 20px; font-size: 13px; outline: none; transition: border-color .15s; background: var(--input-bg); color: var(--text); }
.input-bar input:focus { border-color: var(--primary); }
.input-bar input:disabled { background: var(--bg); }
.send-btn { width: 40px; height: 40px; border-radius: 50%; border: none; background: var(--primary); color: #fff; cursor: pointer; font-size: 14px; flex-shrink: 0; }
.send-btn:hover:not(:disabled) { background: var(--primary-hover); }
.send-btn:disabled { opacity: .5; cursor: not-allowed; }
.stop-btn { padding: 8px 14px; border: 1px solid var(--danger); background: var(--glass-bg); color: var(--danger); border-radius: 20px; cursor: pointer; font-size: 12px; flex-shrink: 0; }
.stop-btn:hover { background: var(--rise-bg); }

.up { color: var(--rise); }
.dn { color: var(--fall); }

/* ── 用量统计弹窗 ── */
.usage-overlay { position: fixed; top: 0; left: 0; right: 0; bottom: 0; background: var(--modal-overlay); backdrop-filter: blur(4px); -webkit-backdrop-filter: blur(4px); display: flex; align-items: center; justify-content: center; z-index: 1000; animation: fadeIn .2s ease; }
.usage-modal { width: 92%; max-width: 760px; max-height: 86vh; background: var(--glass-strong); backdrop-filter: blur(20px) saturate(150%); -webkit-backdrop-filter: blur(20px) saturate(150%); border-radius: 16px; border: 1px solid var(--glass-border); box-shadow: 0 16px 48px rgba(79,70,229,.18); display: flex; flex-direction: column; animation: slideUp .22s ease; }
.usage-hd { display: flex; align-items: center; justify-content: space-between; padding: 14px 18px; border-bottom: 1px solid var(--border2); background: linear-gradient(135deg, rgba(77,107,254,.09), rgba(125,155,255,.06)); border-radius: 16px 16px 0 0; font-size: 14px; font-weight: 600; color: var(--primary); }
.usage-hd i { margin-right: 6px; }
.usage-close { border: none; background: none; color: var(--text2); font-size: 16px; cursor: pointer; padding: 2px 8px; border-radius: 6px; }
.usage-close:hover { background: rgba(77,107,254,.1); color: var(--danger); }
.usage-bd { padding: 14px 18px; overflow-y: auto; flex: 1; }
.usage-loading { text-align: center; color: var(--text3); padding: 30px 0; }
.usage-err { color: var(--danger); }
.link-retry { color: var(--primary); cursor: pointer; margin-left: 4px; }
.usage-kpis { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; margin-bottom: 14px; }
.usage-kpi { background: rgba(77,107,254,.07); border: 1px solid rgba(77,107,254,.12); border-radius: 10px; padding: 10px 6px; text-align: center; }
.uk-label { display: block; font-size: 10px; color: var(--text3); margin-bottom: 4px; }
.uk-val { font-size: 16px; font-weight: 700; color: var(--primary); font-family: Consolas, monospace; }
.uk-val.err { color: var(--danger); }
.usage-sec { font-size: 12px; font-weight: 700; color: var(--text); margin: 14px 0 8px; display: flex; align-items: center; gap: 6px; }
.usage-sec i { color: var(--primary); font-size: 12px; }
.usage-table { width: 100%; border-collapse: collapse; font-size: 11px; }
.usage-table th { background: var(--primary-light); color: var(--primary); padding: 6px 8px; text-align: center; border-bottom: 1px solid var(--border); }
.usage-table td { padding: 5px 8px; text-align: center; border-bottom: 1px solid var(--border2); }
.usage-table tr:hover td { background: rgba(77,107,254,.06); }
.usage-empty { color: var(--text3); padding: 14px 0; }
.usage-ok { color: var(--success); font-weight: 700; }
.usage-fail { color: var(--danger); font-weight: 700; }
.usage-days { display: flex; align-items: flex-end; gap: 8px; padding: 6px 2px; }
.usage-day { flex: 1; display: flex; flex-direction: column; align-items: center; gap: 3px; }
.usage-day-bar { height: 76px; width: 100%; display: flex; align-items: flex-end; justify-content: center; background: rgba(77,107,254,.05); border-radius: 6px; }
.usage-day-fill { width: 60%; background: linear-gradient(180deg, #818cf8, var(--primary)); border-radius: 4px 4px 0 0; min-height: 2px; transition: height .3s; }
.usage-day-label { font-size: 10px; color: var(--text3); }
.usage-day-val { font-size: 10px; color: var(--text2); font-family: Consolas, monospace; }
.usage-day-rate { font-size: 10px; color: var(--text3); }
.usage-day-rate.bad { color: #ef4444; font-weight: 600; }

/* DM-079：移动端断点——375px 视口下 230px 侧边栏会把主区挤到 145px 破版，收窄为 150px */
@media (max-width: 768px) {
  .session-sidebar { width: 150px; }
  .session-sidebar .sidebar-item span { font-size: 12px; }
  .sidebar-header { padding: 8px; }
  .sidebar-logo { font-size: 13px; }
}
/* 1024px laptop: narrower session sidebar, compact header actions */
@media (max-width: 1024px) {
  .session-sidebar { width: 190px; }
  .sidebar-header { padding: 10px; gap: 8px; }
  .sidebar-logo { font-size: 14px; }
  .chat-header { padding: 8px 10px; gap: 8px; flex-wrap: wrap; }
  /* M70：.header-actions 基样式含 flex-shrink:0 ⇒ 窄屏即使 flex-wrap:wrap 也不被压缩、
     整块按 max-content 宽度撑出父容器（实测 375 溢出 147px、最右「导出」被 .ai-layout(overflow:hidden)
     裁掉）。补 flex-shrink:1 + min-width:0 使其受约束后内部换行（可逆）。 */
  .header-actions { gap: 6px; flex-wrap: wrap; flex-shrink: 1; min-width: 0; }
  .header-actions .btn { padding: 3px 8px; font-size: 11px; }
  .stock-name { font-size: 13px; }
  .strategy-panel { width: min(380px, calc(100vw - 32px)); }
  .strategy-panel .strategy-grid { gap: 6px; }
}
@media (max-width: 860px) {
  .ai-layout { flex-direction: column; }
  /* M73：窄屏纵向裁剪——.sidebar-header(实测 122px) + .sidebar-footer(73px) 已占满
     .session-sidebar 的 max-height:200px ⇒ .session-list 被压到 **4px 内容高**，会话名/日期
     整条被 overflow-y:hidden 裁掉且无滚动兜底（会话列表在手机上等于不存在）。
     ① 放宽侧栏上限；② 给列表一个可用高度下限（可逆）。 */
  .session-sidebar { width: 100%; max-height: 264px; border-right: none; border-bottom: 1px solid var(--border); }
  .session-list { flex-direction: row; overflow-x: auto; overflow-y: hidden; gap: 6px; padding: 6px; min-height: 56px; }
  .session-item { flex-shrink: 0; min-width: 160px; }
  .chat-header { flex-wrap: wrap; }
  /* T2b：触屏无 hover —— 会话删除按钮（默认 opacity:0 靠 hover 显示）在手机上永远看不见，
     导致移动端无法删除会话。窄屏强制常显。 */
  .session-del { opacity: 1; }
  /* M70：.stock-info 内多个 nowrap 子元素（代码/价/涨跌/会话徽章）在 375 放不下 → 溢出被
     .ai-layout(overflow:hidden) 裁掉（实测「历史会话」徽章溢出 56px）。补 flex-wrap 使其换行（可逆）。 */
  .stock-info { flex-wrap: wrap; }
}
/* M2c（2026-10-12·交互死角）：T2b 只用 max-width:860px 兜「手机」——但**横屏平板 / 触屏笔记本**
   （宽度 >860px 且无 hover）仍会把删除按钮藏成 opacity:0 → 触屏完全点不到。
   改为语义化查询 (hover: none) 兜住所有无 hover 设备；粗略指针下把命中框抬到 ≥32px（原 16x18 太小）。 */
@media (hover: none) {
  .session-del { opacity: 1; }
}
@media (pointer: coarse) {
  .session-del { padding: 0; min-width: 32px; min-height: 32px; display: inline-flex;
                 align-items: center; justify-content: center; font-size: 14px; }
}

/* T202：固定列网格在窄屏的「单元内容挤出」收口 —— 消息区在窄屏下内宽仅 175~353px：
   `.card-stats`(6列) 实测 375/390/414/480 四档单元被压到 32~47px、值（`1.23万亿`）被
   ellipsis 截断（clip 最大 22px）且网格溢出 1~4px ⇒ ≤560 降为 3 列（容器 353px 起 6 列才够）。
   `.usage-kpis`(5列) 实测 320 下网格溢出 25px ⇒ ≤360 降为 3 列（375 起 5 列已无溢出）。
   均排在基线规则之后（同特异度，后写者胜）。桌面口径不变。可逆。 */
@media (max-width: 560px) {
  .card-stats { grid-template-columns: repeat(3, 1fr); }
}
@media (max-width: 360px) {
  .usage-kpis { grid-template-columns: repeat(3, 1fr); }
}
</style>

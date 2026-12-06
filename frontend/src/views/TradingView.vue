<template>
  <div class="trading-layout">
    <div class="trading-left">
      <div class="scroll-area" ref="trdScrollRef">
        <div class="group-box">
          <div class="group-title">📈 股票查询</div>
          <div class="group-body">
            <div class="form-row"><label class="field-label">股票代码:</label>
              <div class="field-value"><input type="text" v-model="searchCode" placeholder="输入代码" @keydown.enter="searchStock"></div>
              <button class="btn btn-primary query-btn" @click="searchStock" :disabled="searching"><AppIcon :name="searching?'zap':'search'" :size="13" :class="searching?'app-spin':''" /> 查询</button>
            </div>
            <div class="form-row"><label class="field-label">股票名称:</label><div class="field-value stock-name">{{ cur?.name || '--' }}</div></div>
            <div class="form-row"><label class="field-label">当前价格:</label><div class="field-value stock-price" :class="profitClass(cur?.change)">{{ cur ? fmtQuotePrice(cur.price) : '--' }}</div></div>
            <div class="form-row"><label class="field-label">涨跌幅:</label><div class="field-value stock-change" :class="profitClass(cur?.change)">{{ cur ? (cur.change>=0?'+':'')+formatNum(cur.change)+' ('+formatNum(cur.changePercent)+'%)' : '--' }}</div></div>
          </div>
        </div>

        <div class="group-box">
          <div class="group-title">💳 交易输入</div>
          <div class="group-body">
            <div class="form-row-pair">
              <div class="form-field"><label class="field-label">交易类型:</label><select v-model="tradeType"><option value="buy">买入</option><option value="sell">卖出</option></select></div>
              <div class="form-field"><label class="field-label">交易数量:</label><input type="number" v-model.number="tradeAmount" min="100" step="100"></div>
            </div>
            <div class="form-row"><label class="field-label">交易价格:</label>
              <div class="price-input-group"><input type="number" v-model.number="tradePrice" step="0.001"><button class="refresh-btn" @click="useRealtimePrice" :disabled="!cur" title="使用实时价格">🔄</button></div>
            </div>
            <div class="form-row-pair">
              <div class="form-field"><label class="field-label">手续费:</label><input type="number" v-model.number="fee" step="0.01" min="0"></div>
              <div class="form-field"><label class="field-label">投资金额:</label><div class="field-value investment">{{ formatMoney(investmentAmount) }}</div></div>
            </div>
            <div class="form-row-pair btn-pair">
              <button class="btn btn-primary action-btn" @click="calcTrade" title="计算买卖数量/金额/费用"><i class="fas fa-calculator"></i> 计算交易</button>
              <button class="btn btn-primary action-btn" @click="addRecord" title="保存到交易记录"><i class="fas fa-plus"></i> 添加记录</button>
            </div>
          </div>
        </div>

        <div class="group-box">
          <div class="group-title">🎯 期望收益</div>
          <div class="group-body">
            <div class="form-row"><label class="field-label">目标价格:</label><input type="number" v-model.number="targetPrice" step="0.01" @input="onTargetPriceChange"></div>
            <div class="form-row"><label class="field-label">目标利润:</label><input type="number" v-model.number="targetProfit" step="0.01" @input="onTargetProfitChange"></div>
            <div class="form-row"><label class="field-label">目标收益率:</label><div class="field-value"><input type="number" v-model.number="targetReturnPct" step="0.01" @input="onTargetReturnChange" style="width:calc(100% - 30px)"><span style="margin-left:4px">%</span></div></div>
          </div>
        </div>
      </div>
    </div>

    <div class="trading-right">
      <div class="group-box records-box">
        <div class="group-title">📝 交易记录</div>
        <div class="group-body">
          <div class="record-btns">
            <button class="btn btn-sm btn-outline" @click="loadRecords" title="加载历史交易记录"><i class="fas fa-sync"></i> 刷新</button>
            <button class="btn btn-sm btn-outline" @click="exportRecords" title="导出交易记录"><i class="fas fa-download"></i> 导出</button>
            <button class="btn btn-sm btn-danger" @click="deleteSelected"><i class="fas fa-trash"></i> 删除选中</button>
            <button class="btn btn-sm btn-danger" @click="clearRecords"><i class="fas fa-trash"></i> 清空</button>
          </div>
          <div class="table-container">
            <table>
              <thead><tr><th style="width:35px"><input type="checkbox" :checked="allSelected" @change="toggleSelectAll"></th><th>日期</th><th>代码</th><th>名称</th><th>类型</th><th>数量</th><th>价格</th><th>总金额</th><th>手续费</th><th>现价</th><th>盈亏</th><th>收益率%</th><th class="ctx-th" aria-label="操作"></th></tr></thead>
              <tbody>
                <tr v-for="(r,i) in records" :key="i" :class="{selected:r._selected}" data-ctx-touch @dblclick="jumpToAnalysis(r.code)" @contextmenu.prevent="showCtx($event, r)" @pointerdown.right="showCtx($event, r)" title="右键：跳转K线/AI分析">
                  <td><input type="checkbox" v-model="r._selected"></td>
                  <td>{{ r.time }}</td><td>{{ r.code }}</td><td>{{ r.name }}</td>
                  <td :class="isBuy(r.type)?'type-buy':'type-sell'">{{ isBuy(r.type)?'买入':'卖出' }}</td>
                  <td>{{ r.amount ?? '--' }}</td><td>{{ fmtQuotePrice(r.price) }}</td><td>{{ r.amount != null ? formatMoney(r.amount*r.price) : '--' }}</td>
                  <td>{{ r.fee != null ? formatNum(r.fee) : '--' }}</td>
                  <td :class="r.currentPrice != null ? profitClass(r.currentPrice-r.price) : ''">{{ fmtQuotePrice(r.currentPrice) }}</td>
                  <td :class="profitClass(r.profit)">{{ r.profit != null ? formatMoney(r.profit) : '--' }}</td>
                  <td :class="profitClass(r.returnPct)">{{ r.returnPct != null ? formatNum(r.returnPct)+'%' : '--' }}</td>
                  <td class="ctx-td"></td>
                </tr>
              </tbody>
            </table>
          </div>
          <!-- 统计摘要 -->
          <div class="stats-bar" v-if="records.length">
            <span>共 {{ records.length }} 条记录</span>
            <span>|</span>
            <span>总投入: {{ formatMoney(totalInvestment) }}</span>
            <span>|</span>
            <span>总盈亏: <b :class="profitClass(totalProfit)">{{ formatMoney(totalProfit) }}</b></span>
            <span>|</span>
            <span>胜率: {{ winRate }}%</span>
          </div>
        </div>
      </div>

      <div class="bottom-panels">
        <div class="group-box">
          <div class="group-title">📊 计算结果</div>
          <div class="group-body"><div class="result-text" v-html="calcResult"></div></div>
        </div>
        <div class="group-box">
          <div class="group-title">📜 操作日志</div>
          <div class="group-body"><div class="log-text">{{ logMessages.join('\n') }}</div></div>
        </div>
      </div>
    </div>
  </div>

  <!-- 交易记录行右键菜单（跳转K线/AI分析） -->
  <Teleport to="body">
    <div v-if="ctxMenu.show" class="trd-ctx-menu" :style="{left: ctxMenu.x + 'px', top: ctxMenu.y + 'px'}" @click="ctxMenu.show = false">
      <div class="ctx-item" @click="copyCode(ctxMenu.stock?.code)"><i class="fas fa-layer-group"></i> 复制代码</div>
      <div class="ctx-item" @click="jumpKline(ctxMenu.stock?.code)"><i class="fas fa-chart-line"></i> K线图表</div>
      <div class="ctx-item" @click="jumpToAnalysis(ctxMenu.stock?.code)"><i class="fas fa-robot"></i> AI 分析</div>
      <div class="ctx-item" @click="jumpSimilar(ctxMenu.stock?.code)"><i class="fas fa-search"></i> 找同类股</div>
      <div class="ctx-item" @click="jumpProbe(ctxMenu.stock?.code)"><i class="fas fa-clock-rotate-left"></i> 历史回测</div>
      <div class="ctx-item" @click="jumpEvolve(ctxMenu.stock?.code)"><i class="fas fa-dna"></i> 策略进化</div>
    </div>
  </Teleport>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, onActivated, onDeactivated, watch } from 'vue'
import { useRouter } from 'vue-router'
import { useScrollRestore } from '../composables/useScrollRestore'
import { useTradingStore } from '../stores/trading'
import AppIcon from '../components/AppIcon.vue'
import api, { profitClass, showToast } from '../api'
import { friendlyErr } from '../utils/errmsg'
// T174：formatNum/formatMoney 原从 `../api` 取**第二份实现**（无千分位/空值→'0.00'）⇒ 与全站 SSOT 分叉。
//   现统一走 `utils/format`；「现价」用 `fmtQuotePrice`（价格不加千分位，≤0/非法 → '--'）。
import { formatNum, formatMoney, fmtQuotePrice } from '../utils/format'
import { fitMenuSoon } from '../utils/ctxAnchor'

const router = useRouter()

// T323：右键「复制代码」
async function copyCode(code) {
  if (!code) return
  const txt = String(code).trim()
  if (!txt) return
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(txt)
    } else {
      const ta = document.createElement('textarea')
      ta.value = txt
      ta.style.position = 'fixed'
      ta.style.opacity = '0'
      document.body.appendChild(ta)
      ta.select()
      document.execCommand('copy')
      document.body.removeChild(ta)
    }
    showToast('已复制 ' + txt, 'success')
  } catch (e) {
    showToast('复制失败，请手动选中代码', 'error')
  }
}
const tradingStore = useTradingStore()
// 交易类型兼容判断（历史脏数据 type 可能是中文"买入"而非 'buy'，QA S2）
function isBuy(type) { return type === 'buy' || type === '买入' }
const searchCode = ref('')
const searching = ref(false)
const tradeType = ref('buy')
const tradeAmount = ref(100)
const tradePrice = ref(10)
const fee = ref(5)
const targetPrice = ref(12)
const targetProfit = ref(0)
const targetReturnPct = ref(0)
const records = ref([])
const trdScrollRef = ref(null)
useScrollRestore(trdScrollRef)
// DM-124：全选改为受控绑定——原 v-model=selectAll 只在表头点击时更新，手动勾/取消行后表头状态不同步（易误删）
const allSelected = computed(() => records.value.length > 0 && records.value.every(r => r._selected))
const logMessages = ref([])
const calcResult = ref('<p style="color: #1e293b;text-align:center">点击"计算交易"查看结果</p>')
let refreshTimer = null

const cur = computed(() => tradingStore.currentStock)
const investmentAmount = computed(() => {
  const amt = tradeAmount.value * tradePrice.value
  return tradeType.value === 'buy' ? amt + fee.value : amt - fee.value
})
// DM-118：总投入 = 累计买入成本（原卖出记录也计入正投入，买卖同仓时虚高；卖出是资金回收，不应计入"投入"）
const totalInvestment = computed(() => records.value.reduce((s, r) => s + (r.type === 'buy' ? r.amount * r.price + (r.fee || 0) : 0), 0))
const totalProfit = computed(() => records.value.reduce((s, r) => s + r.profit, 0))
const winRate = computed(() => {
  if (!records.value.length) return 0
  const wins = records.value.filter(r => r.profit > 0).length
  return Math.round(wins / records.value.length * 100)
})

// 双向目标计算（DM-102：基准价用成交价 tradePrice 而非现价——现价随行情波动，
// 目标利润/收益率应相对用户实际买入/卖出成本计算；tradePrice 无效时回退现价）
function _basePrice() {
  return (tradePrice.value && tradePrice.value > 0) ? tradePrice.value : (cur.value?.price || 0)
}
let updatingTarget = false
function onTargetPriceChange() {
  if (updatingTarget) return
  const base = _basePrice()
  if (!base) return
  updatingTarget = true
  targetProfit.value = (targetPrice.value - base) * tradeAmount.value - fee.value
  targetReturnPct.value = base > 0 ? ((targetPrice.value - base) / base * 100) : 0
  updatingTarget = false
}
function onTargetProfitChange() {
  if (updatingTarget) return
  const base = _basePrice()
  if (!base) return
  updatingTarget = true
  targetPrice.value = base + (targetProfit.value + fee.value) / tradeAmount.value
  targetReturnPct.value = base > 0 ? ((targetPrice.value - base) / base * 100) : 0
  updatingTarget = false
}
function onTargetReturnChange() {
  if (updatingTarget) return
  const base = _basePrice()
  if (!base) return
  updatingTarget = true
  targetPrice.value = base * (1 + targetReturnPct.value / 100)
  targetProfit.value = (targetPrice.value - base) * tradeAmount.value - fee.value
  updatingTarget = false
}

// T249：接回 refreshTimer 30s 轮询 —— 此前 refreshTimer 声明(:145) + onDeactivated 清理都在，
//   但全文件零 setInterval（注释谎称「refreshTimer 在 cur 变化时由 watch 重建」，实际 watch(cur) 只同步 tradePrice），
//   交易计算页实时价（cur 现价 + 交易记录列表现价）永不自动刷新。
onMounted(async () => {
  await loadRecords()
  addLog('系统初始化完成')
  refreshTimer = setInterval(() => { if (document.visibilityState === 'visible') refreshPrices() }, 30000)
  _mountedOnce = true
})
onUnmounted(() => { if (refreshTimer) { clearInterval(refreshTimer); refreshTimer = null } })
// keep-alive 适配：切走暂停轮询（不空转），切回由 onActivated 恢复 + 立即刷新
onDeactivated(() => { if (refreshTimer) { clearInterval(refreshTimer); refreshTimer = null } })
let _mountedOnce = false
onActivated(() => {
  if (!_mountedOnce) return  // DM-079：首挂跳过（onMounted 已启轮询），防 keep-alive 双触发
  if (!refreshTimer) refreshTimer = setInterval(() => { if (document.visibilityState === 'visible') refreshPrices() }, 30000)
  refreshPrices()  // 切回立即刷新现价，避免长会话里价格静默过期
})

watch(cur, v => { if (v && v.price) tradePrice.value = v.price })

function addLog(msg) { logMessages.value.unshift(`[${new Date().toLocaleTimeString('zh-CN')}] ${msg}`); if (logMessages.value.length > 50) logMessages.value.pop() }

async function searchStock() {
  if (!searchCode.value) return; searching.value = true
  try {
    const d = await api(`/api/stock/realtime?code=${searchCode.value}`)
    if (d.error) { showToast(d.error,'error'); return }
    tradingStore.setCurrentStock(d); tradePrice.value = d.price||0
    addLog(`查询成功: ${d.name} ${d.price}`); showToast(`查询成功: ${d.name}`,'success')
  } catch(e) { showToast('查询失败: '+friendlyErr(e),'error') }
  finally { searching.value = false }
}

function useRealtimePrice() { if (cur.value) { tradePrice.value = cur.value.price; addLog('使用实时价格: '+cur.value.price) } }

function calcTrade() {
  if (!cur.value) { showToast('请先查询股票','error'); return }
  const qty = Number(tradeAmount.value), price = Number(tradePrice.value), f = Number(fee.value) || 0
  if (!qty || qty <= 0) { showToast('请输入有效数量', 'warning'); return }   // DM-115: 0/空数量算出 0 元不提示
  if (!price || price <= 0) { showToast('请输入有效价格', 'warning'); return }
  const total = qty * price, cost = total + f, profit = targetProfit.value, ret = targetReturnPct.value
  const breakeven = qty > 0 ? (cost / qty) : 0
  calcResult.value = `
    <div style="font-family:Consolas,monospace;font-size:12px;line-height:1.8">
      <div><b>交易计算结果</b></div>
      <div>━━━━━━━━━━━━━━━━━━━━</div>
      <div>股票: ${cur.value.name} (${cur.value.code})</div>
      <div>类型: ${tradeType.value==='buy'?'买入':'卖出'}</div>
      <div>数量: ${qty} 股</div>
      <div>价格: ${formatNum(price,3)}</div>
      <div>总金额: ${formatMoney(total)}</div>
      <div>手续费: ${formatMoney(f)}</div>
      <div>实际成本: ${formatMoney(cost)}</div>
      <div>保本价: ${formatNum(breakeven,3)}</div>
      <div>━━━━━━━━━━━━━━━━━━━━</div>
      <div>目标价格: ${formatNum(targetPrice.value,3)}</div>
      <div>预期利润: <span class="${profit>=0?'profit-pos':'profit-neg'}">${formatMoney(profit)}</span></div>
      <div>预期收益率: <span class="${ret>=0?'profit-pos':'profit-neg'}">${formatNum(ret)}%</span></div>
    </div>`
  addLog(`计算完成: ${tradeType.value==='buy'?'买入':'卖出'} ${qty}股 @${formatNum(price)}`)
}

let lastAddTime = 0
function addRecord() {
  if (!cur.value) { showToast('请先查询股票','error'); return }
  // DM-060：字段校验 + 防重复双击（500ms 内只允许一次）
  const now = Date.now()
  if (now - lastAddTime < 500) return
  const amt = Number(tradeAmount.value), prc = Number(tradePrice.value)
  if (!amt || amt <= 0) { showToast('请输入有效数量','warning'); return }
  if (!prc || prc <= 0) { showToast('请输入有效价格','warning'); return }
  lastAddTime = now
  const r = {
    time: new Date().toLocaleString('zh-CN'), code: cur.value.code, name: cur.value.name,
    type: tradeType.value, amount: amt, price: prc, fee: fee.value,
    currentPrice: cur.value.price, _selected: false
  }
  r.profit = r.type === 'buy' ? (r.currentPrice - r.price) * r.amount - r.fee : (r.price - r.currentPrice) * r.amount - r.fee
  // DM-102：收益率按买卖方向分流（原统一 (现价-成本)/成本——卖出记录盈亏符号与利润列相反）
  r.returnPct = r.price > 0 ? (r.type === 'buy'
    ? (r.currentPrice - r.price) / r.price * 100
    : (r.price - r.currentPrice) / r.price * 100) : 0
  records.value.unshift(r)
  saveRecords()
  addLog(`添加记录: ${r.type==='buy'?'买入':'卖出'} ${r.name} ${r.amount}股`); showToast('记录已添加','success')
}

function deleteSelected() {
  const count = records.value.filter(r => r._selected).length
  if (!count) { showToast('请先选择记录','warning'); return }
  if (!confirm(`确定删除选中的 ${count} 条记录？`)) return
  records.value = records.value.filter(r => !r._selected)
  saveRecords(); addLog(`删除 ${count} 条记录`); showToast(`已删除 ${count} 条记录`,'success')
}

function clearRecords() {
  if (!records.value.length) return
  if (!confirm('确定清空所有交易记录？此操作不可恢复。')) return
  records.value = []; saveRecords(); addLog('清空交易记录'); showToast('记录已清空','info')
}

function exportRecords() {
  if (!records.value.length) return
  const h = '日期,代码,名称,类型,数量,价格,总金额,手续费,现价,盈亏,收益率%\n'
  const rows = records.value.map(r=>`${r.time},${r.code},${r.name},${r.type==='buy'?'买入':'卖出'},${r.amount},${r.price},${r.amount*r.price},${r.fee},${r.currentPrice},${r.profit},${r.returnPct}`).join('\n')
  const b = new Blob(['\ufeff'+h+rows],{type:'text/csv;charset=utf-8;'})
  const a = document.createElement('a'); a.href = URL.createObjectURL(b); a.download = '交易记录.csv'; a.click()
  addLog('导出交易记录')
}

function saveRecords() {
  // T344：原实现 fire-and-forget（不 await 不判错）—— 保存失败用户完全无感，
  //   刷新页面才发现刚改的记录没了。补显式反馈。
  return tradingStore.saveRecords(records.value.map(r=>({time:r.time,code:r.code,name:r.name,type:r.type,amount:r.amount,price:r.price,fee:r.fee})))
    .then(r => {
      if (!r || r.error) {
        showToast('保存交易记录失败：' + ((r && r.error) || '服务不可达'), 'error')
        addLog('✗ 保存交易记录失败：' + ((r && r.error) || '服务不可达'))
      }
      return r
    })
    .catch(e => {
      showToast('保存交易记录失败：' + friendlyErr(e, '网络错误'), 'error')
    })
}

async function loadRecords() {
  // T344（2026-11-05）：**加载失败不得清空本地，否则后续任何增删都会抹掉后端历史**
  //   病灶：原实现无条件 `records.value = (tradingStore.records||[]).map(...)`。
  //   `tradingStore.loadRecords()` 失败时按设计**不覆盖** `this.records`（M34 同族），
  //   但这里的 `.map()` 会把 `records.value` 置成空数组 ⇒ 用户此时点「添加记录」：
  //   unshift 出 1 条 → saveRecords 全量 POST 1 条 ⇒ **后端原有 N 条被整体覆盖成 1 条**。
  //   修法：先判接口结果，失败就保留本地现状 + 明确提示「勿在此状态下增删」。
  const _r = await tradingStore.loadRecords()
  if (!_r || _r.error) {
    showToast('交易记录加载失败：' + ((_r && _r.error) || '服务不可达') + '。请先重试，勿在此状态下增删记录', 'error')
    addLog('✗ 加载交易记录失败，已保留本地数据（防止保存时覆盖后端）')
    return
  }
  // T246：现价/盈亏/收益率初始化为 null（未知）而非 0 —— 现价刷新失败时
  //   `if (d && d.price)` 跳过 ⇒ 保持 null ⇒ 模板渲染 '--'，不再把「获取失败」伪装成「盈亏 ¥0.00 / 收益率 0%」
  records.value = (tradingStore.records||[]).map(r=>({
    ...r, currentPrice: null, profit: null, returnPct: null, _selected: false
  }))
  // 并行刷新现价（applyRealtime 统一回填，T249 供 refreshPrices 复用）
  await Promise.all(records.value.map(rec =>
    api(`/api/stock/realtime?code=${rec.code}`).then(d => {
      if (d && d.price) applyRealtime(rec, d.price)
    }).catch(()=>{})
  ))
  addLog(`加载 ${records.value.length} 条交易记录`)
}

// 单记录现价/盈亏/收益率回填（loadRecords / refreshPrices 共用，避免三处重复）
// DM-111：卖出收益率必须按方向分流（原统一 (现价-成本)/成本 与利润列符号相反）
function applyRealtime(rec, price) {
  rec.currentPrice = price
  rec.profit = rec.type==='buy' ? (price-rec.price)*rec.amount-rec.fee : (rec.price-price)*rec.amount-rec.fee
  rec.returnPct = rec.price>0 ? (rec.type==='buy'
    ? (price-rec.price)/rec.price*100
    : (rec.price-price)/rec.price*100) : 0
}

// T249：刷新现价（当前查询股 cur + 交易记录列表现价），供 30s 轮询 / keep-alive 切回调用。
//   记录价格就地回填、不重置 _selected（对比 loadRecords 会重置选中态，故轮询不能直接调 loadRecords）。
//   cur 用 Object.assign 就地合并、不替换对象引用 ⇒ 不触发 watch(cur) ⇒ 不覆盖用户手填的 tradePrice。
async function refreshPrices() {
  if (cur.value && cur.value.code) {
    try {
      const d = await api(`/api/stock/realtime?code=${cur.value.code}`)
      if (d && !d.error && d.price) Object.assign(cur.value, d)
    } catch (e) {}
  }
  await Promise.all(records.value.map(rec =>
    api(`/api/stock/realtime?code=${rec.code}`).then(d => {
      if (d && d.price) applyRealtime(rec, d.price)
    }).catch(()=>{})
  ))
}

function toggleSelectAll() { const target = !allSelected.value; records.value.forEach(r => r._selected = target) }
function jumpToAnalysis(code) { router.push({path:'/analysis', query:{code}}) }
function jumpSimilar(code) { if (code) router.push({ path: '/similar', query: { code } }) }   // U245
function jumpProbe(code) { if (code) router.push({ path: '/similar', query: { code, mode: 'probe' } }) }   // U246
function jumpEvolve(code) { if (code) router.push({ path: '/evolve', query: { code } }) }   // T320
function jumpKline(code) { if (code) router.push({ path: '/kline', query: { code } }) }

// ── 记录行右键菜单 ──
const ctxMenu = ref({ show: false, x: 0, y: 0, stock: null })
function showCtx(e, r) {
  const MENU_W = 150, MENU_H = 80, pad = 6
  let x = e.clientX, y = e.clientY
  if (x + MENU_W > window.innerWidth - pad) x = window.innerWidth - MENU_W - pad
  if (y + MENU_H > window.innerHeight - pad) y = window.innerHeight - MENU_H - pad
  ctxMenu.value = { show: true, x: Math.max(pad, x), y: Math.max(pad, y), stock: r }
  fitMenuSoon(() => document.querySelector('.trd-ctx-menu'))
}
function _trdCtxClose() { ctxMenu.value.show = false }
function _trdDocCtxMenu() { ctxMenu.value.show = false }
onMounted(() => { document.addEventListener('click', _trdCtxClose); document.addEventListener('contextmenu', _trdDocCtxMenu, true) })
onUnmounted(() => { document.removeEventListener('click', _trdCtxClose); document.removeEventListener('contextmenu', _trdDocCtxMenu, true) })
</script>

<style scoped>
.trading-layout{display:flex;gap:0;flex:1;overflow:hidden}
.trading-left{width:420px;min-width:420px;max-width:520px;overflow:hidden;display:flex;flex-direction:column;border-right:1px solid var(--border)}
.trading-right{flex:1;display:flex;flex-direction:column;overflow:hidden}
.scroll-area{flex:1;overflow-y:auto;padding:8px}
.group-box{border:1px solid var(--glass-border);border-radius:10px;margin-bottom:10px;background:rgba(255,255,255,.6);backdrop-filter:blur(12px) saturate(140%);-webkit-backdrop-filter:blur(12px) saturate(140%)}
.group-title{font-size:13px;font-weight:600;color:var(--text);padding:8px 12px;background:var(--bg);border-bottom:1px solid var(--border);border-radius:6px 6px 0 0}
.group-body{padding:10px 12px}
.form-row{display:flex;align-items:center;margin-bottom:8px;gap:8px}
.form-row:last-child{margin-bottom:0}
.field-label{width:70px;font-size:12px;font-weight:600;color:var(--text2);flex-shrink:0}
.field-value{flex:1;font-size:13px;font-weight:600}
.form-row input,.form-row select{flex:1}
.stock-name{color:var(--primary);font-size:14px;font-weight:700}
.stock-price{font-size:24px;font-weight:700;font-family:Consolas,monospace}
.stock-change{font-size:14px;font-weight:600}
.form-row-pair{display:flex;gap:12px;margin-bottom:8px}
.form-field{flex:1;display:flex;align-items:center;gap:6px}
.form-field .field-label{width:auto;flex-shrink:0}
.form-field input,.form-field select{flex:1}
.price-input-group{display:flex;flex:1;gap:0}
.price-input-group input{border-radius:4px 0 0 4px;border-right:none}
.refresh-btn{width:38px;height:38px;border:1px solid var(--border);border-radius:0 4px 4px 0;background:var(--bg);cursor:pointer;font-size:16px;display:flex;align-items:center;justify-content:center}
.refresh-btn:hover{background:#e9ecef;color:var(--primary)}
.investment{font-size:16px;font-weight:700;font-family:Consolas,monospace}
.btn-pair{justify-content:flex-start;gap:12px}
.action-btn{min-width:140px;height:36px}
.records-box{flex:1;display:flex;flex-direction:column;overflow:hidden}
.records-box .group-body{flex:1;display:flex;flex-direction:column;overflow:hidden;padding:8px}
.record-btns{display:flex;gap:6px;margin-bottom:8px}
.table-container{flex:1;overflow:auto;min-width:0;overflow-x:auto}  /* DM-066：交易记录表格横向滚动，防移动端撑破 */
/* M85：触屏「更多操作」列 —— 钉在可见右缘（本表横向滚动，按钮不被带走）；fine 指针下按钮 display:none，仅剩 36px 空白 */
table th.ctx-th{position:sticky;right:0;width:36px;padding:6px 4px;background:var(--table-header-bg);z-index:3}
table td.ctx-td{position:sticky;right:0;width:36px;padding:6px 4px;text-align:center;background:var(--card);box-shadow:-6px 0 8px -6px rgba(15,23,42,.14)}
table tr:hover td.ctx-td{background:var(--card-hover)}
table tr.selected td.ctx-td{background:#e8eeff}
.stats-bar{display:flex;gap:10px;padding:6px 8px;background:var(--bg);border-radius:4px;font-size:11px;color:var(--text2);margin-top:6px}
.bottom-panels{display:flex;gap:0;height:250px;flex-shrink:0;border-top:1px solid var(--border)}
.bottom-panels .group-box{flex:1;display:flex;flex-direction:column;margin:0;border-radius:0;border:none;border-right:1px solid var(--border)}
.bottom-panels .group-box:last-child{border-right:none}
.bottom-panels .group-body{flex:1;overflow:auto}
.result-text{font-family:Consolas,monospace;font-size:12px;line-height:1.6;padding:8px}
.log-text{font-family:Consolas,monospace;font-size:11px;line-height:1.5;padding:8px;white-space:pre-wrap;color:var(--text2)}
.query-btn{min-width:70px;height:38px}

/* 移动端：左栏（420px 硬宽）不溢出，改为全宽 + 限高 */
@media (max-width: 640px) {
  .trading-layout{flex-direction:column}
  .trading-left{width:100%;min-width:0;max-width:100%;max-height:280px;border-right:none;border-bottom:1px solid var(--border)}
}

/* M39（2026-10-12·M10 轮 B-FINDING 收口）：≤1200px 触发列堆叠后，trading-left(≤280) +
   固定 `.bottom-panels{height:250px}` 在矮视口（768＝最常见笔记本 1366×768 / 平板横屏）吃掉大部分高度 →
   右栏内记录表 `.table-container` 实测仅 ~22px（0 行可见、首行 checkbox elementFromPoint 点不到）。
   收紧两个近固定的次要块（表格内可滚、左栏 .scroll-area 可滚），保证记录表可用。
   放在本 scoped style 内：与基础规则同优先级（[data-v-*] 选择器）且在后 → 不被全局规则/后续断点覆盖。 */
@media (max-width: 1200px) and (max-height: 820px) {
  .trading-left{max-height:200px}
  .bottom-panels{height:150px}
}
</style>

<!-- 交易记录右键菜单全局样式（Teleport 到 body，不继承 scoped） -->
<style>
.trd-ctx-menu { position: fixed; z-index: 9999; background: #fff; backdrop-filter: blur(16px); border: 1px solid #e6e9f2; border-radius: 10px; box-shadow: 0 8px 24px rgba(0,0,0,.12); padding: 4px 0; min-width: 150px; }
.trd-ctx-menu .ctx-item { padding: 6px 14px; font-size: 12px; cursor: pointer; display: flex; align-items: center; gap: 8px; color: #1e293b; }
.trd-ctx-menu .ctx-item:hover { background: rgba(77,107,254,.08); color: #4d6bfe; }
.trd-ctx-menu .ctx-item i { width: 16px; text-align: center; color: #1e293b; }
</style>

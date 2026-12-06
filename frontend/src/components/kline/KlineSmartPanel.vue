<template>
  <div>
    <div class="bt-tabs">
      <button class="bt-tab" :class="{on: smartTab==='strategy'}" @click="$emit('update:smartTab','strategy')"><i class="fas fa-cogs"></i> 策略选择</button>
      <button class="bt-tab" :class="{on: smartTab==='consensus'}" @click="$emit('update:smartTab','consensus')"><i class="fas fa-microscope"></i> 共振分析</button>
    </div>
    <template v-if="smartTab === 'strategy'">
      <div class="panel strategy-panel">
        <div class="panel-hd"><i class="fas fa-cogs"></i> 策略选择 <span class="sig-count">{{ enabledStrategies.length }}/{{ strategies.length }}</span></div>
        <div class="strategy-content">
          <div class="strategy-select-all">
            <label class="strategy-label select-all-label">
              <input type="checkbox" :checked="isAllSelected" :indeterminate="isPartialSelected" @change="$emit('toggleSelectAll')">
              <span class="strategy-dot" style="background:linear-gradient(135deg,#4d6bfe,#7d9bff)"></span>
              <span class="strategy-name" style="font-weight:700">全选</span>
              <span class="select-all-count">{{ enabledStrategies.length }}/{{ strategies.length }}</span>
            </label>
          </div>
          <div class="strategy-section">
            <div class="strategy-category" v-for="(items, cat) in strategyCategories" :key="cat">
              <div class="strategy-cat-title">
                <span>{{ cat }}</span>
                <span class="strategy-cat-count">{{ items.filter(s => enabledStrategies.includes(s.id)).length }}/{{ items.length }}</span>
              </div>
              <div class="strategy-item" :class="{ 'strategy-item-dep': s.recommended_disabled }" v-for="s in items" :key="s.id">
                <label class="strategy-label" :title="s.recommended_disabled ? ('建议停用：' + (s.disabled_reason || s.description)) : s.description">
                  <input type="checkbox" :checked="enabledStrategies.includes(s.id)" @change="$emit('toggleStrategy', s.id)">
                  <span class="strategy-dot" :style="{background: s.color}"></span>
                  <span class="strategy-name" :class="{ 'strategy-name-dep': s.recommended_disabled }">{{ s.name }}</span>
                  <span v-if="s.recommended_disabled" class="strategy-dep-badge" :title="s.disabled_reason">建议停用</span>
                </label>
              </div>
            </div>
          </div>
        </div>
      </div>
    </template>
    <template v-if="smartTab === 'consensus'">
      <div class="panel analysis-panel" v-if="smartAnalysis">
        <div class="panel-hd"><i class="fas fa-microscope"></i> 多策略共振分析 <span class="res-tip">9 策略同时扫描</span></div>
        <div class="panel-bd">
          <div class="res-timeline" :title="smartAnalysis.asOfFull ? ('末根K线 ' + smartAnalysis.asOfFull) : ''">
            <i class="far fa-calendar-alt"></i>
            <span class="res-tl-label">分析截至</span>
            <b class="res-tl-date">{{ smartAnalysis.date || '--' }}</b>
            <span class="res-tl-desc">基于当日最新K线 · 非历史快照</span>
          </div>
          <div class="mini-rows">
            <div class="mini-row res-top">
              <span class="mini-label"><i class="fas fa-microscope"></i> 共振结论</span>
              <span class="res-verdict" :class="smartAnalysis.consensusClass"><i :class="'fas ' + smartAnalysis.consensusIcon"></i> {{ smartAnalysis.consensus }}</span>
              <span class="res-votes"><span class="vote-buy">买 {{ smartAnalysis.buyVotes }}</span><span class="vote-hold">观望 {{ smartAnalysis.holdVotes }}</span><span class="vote-sell">卖 {{ smartAnalysis.sellVotes }}</span></span>
            </div>
            <div class="mini-row">
              <span class="mini-label"><i class="fas fa-arrows-left-right"></i> 买卖点位</span>
              <span class="mini-item">买 <b class="mini-pos">{{ smartAnalysis.buyZone }}</b></span>
              <span class="mini-item">卖 <b class="mini-neg">{{ smartAnalysis.sellZone }}</b></span>
              <span class="mini-item">止损 <b class="mini-neg">{{ smartAnalysis.stopLoss }}</b></span>
              <span class="mini-item">目标 <b class="mini-pos">{{ smartAnalysis.target }}</b></span>
            </div>
            <div class="mini-row" :class="smartAnalysis.positionClass">
              <span class="mini-label"><i class="fas fa-coins"></i> 仓位建议</span>
              <span class="mini-item"><b>{{ smartAnalysis.position }}</b></span>
            </div>
            <div class="mini-row">
              <span class="mini-label"><i class="fas fa-location-dot"></i> 关键价位</span>
              <span class="mini-item">压 <b class="mini-neg">{{ smartAnalysis.resistance }}</b>/<b class="mini-neg">{{ smartAnalysis.resistance2 }}</b></span>
              <span class="mini-item">撑 <b class="mini-pos">{{ smartAnalysis.support }}</b>/<b class="mini-pos">{{ smartAnalysis.support2 }}</b></span>
            </div>
            <div class="mini-row">
              <span class="mini-label"><i class="fas fa-chart-simple"></i> 涨跌预测</span>
              <span class="mini-item" :class="smartAnalysis.verdictClass">{{ smartAnalysis.verdict }}</span>
              <span class="mini-item"><span class="mini-pos">涨 {{ smartAnalysis.upProb }}%</span> / <span class="mini-neg">跌 {{ smartAnalysis.downProb }}%</span></span>
              <span class="mini-item">区间 <b>{{ smartAnalysis.predictLow }}~{{ smartAnalysis.predictHigh }}</b></span>
            </div>
            <div class="mini-row">
              <span class="mini-label"><i class="fas fa-shield-halved"></i> 风险</span>
              <span class="mini-item">波动率 {{ smartAnalysis.volatility }}</span>
              <span class="mini-badge" :class="smartAnalysis.riskClass">{{ smartAnalysis.riskLevel }}</span>
              <span class="mini-advice" :class="smartAnalysis.adviceClass"><i :class="smartAnalysis.adviceIcon"></i> {{ smartAnalysis.advice }}</span>
            </div>
          </div>
          <!-- M99：窗口含无涨跌幅交易日时的中性口径注记（判据/措辞同 M97 自选页 .range-note） -->
          <div v-if="smartAnalysis.irregularCount" class="irr-note">
            含 {{ smartAnalysis.irregularCount }} 个无涨跌幅交易日（新股上市前5日 / 退市整理等），关键价位 / 涨跌预测区间已含该口径
          </div>
          <div class="res-strats">
            <div class="res-strat" v-for="s in smartAnalysis.strategies" :key="s.name">
              <i class="fas res-strat-icon" :class="s.icon" :style="{color: s.dir==='buy'?'#dc2626':s.dir==='sell'?'#16a34a':'#64748b'}"></i>
              <span class="res-strat-name">{{ s.name }}</span>
              <span class="res-dir" :class="s.dir">{{ s.dir==='buy'?'买':s.dir==='sell'?'卖':'观望' }}</span>
              <div class="res-conf-wrap"><div class="res-conf" :class="s.dir" :style="{width: s.confidence + '%'}"></div></div>
              <span class="res-conf-num">{{ s.confidence }}%</span>
              <span class="res-reason">{{ s.reason }}</span>
            </div>
          </div>
        </div>
      </div>
      <div v-else class="side-empty"><i class="fas fa-brain"></i><span>暂无智能分析数据，请先查询股票</span></div>
    </template>
  </div>
</template>

<script setup>
defineProps({
  smartTab: String, smartAnalysis: Object,
  strategies: Array, strategyCategories: Object, enabledStrategies: Array,
  isAllSelected: Boolean, isPartialSelected: Boolean,
})
defineEmits(['update:smartTab', 'toggleSelectAll', 'toggleStrategy'])
</script>

<style scoped>
.bt-tabs { display: flex; gap: 2px; padding: 6px 6px 4px; background: #fafbfc; position: sticky; top: 0; z-index: 5; border-bottom: 1px solid var(--border); margin-bottom: 8px; }
.bt-tab { flex: 1; display: inline-flex; align-items: center; justify-content: center; gap: 4px; padding: 6px 8px; border-radius: 8px; border: 1px solid transparent; background: transparent; color: var(--text2); font-size: 11px; font-weight: 600; cursor: pointer; white-space: nowrap; transition: all .15s; }
.bt-tab:hover { background: rgba(77,107,254,.08); color: var(--primary); }
.bt-tab.on { background: linear-gradient(135deg, rgba(77,107,254,.14), rgba(124,58,237,.10)); color: var(--primary); border-color: rgba(77,107,254,.2); font-weight: 700; }
.panel { background: rgba(255,255,255,.72); margin: 4px 6px; border-radius: 12px; border: 1px solid var(--border); box-shadow: 0 1px 3px rgba(0,0,0,.06), 0 1px 2px rgba(0,0,0,.04); overflow: hidden; transition: all 0.2s ease; }
.panel:hover { box-shadow: 0 4px 12px rgba(0,0,0,.08), 0 2px 4px rgba(0,0,0,.04); transform: translateY(-1px); }
.panel-hd { padding: 10px 14px; font-size: 12px; font-weight: 600; color: var(--text); background: linear-gradient(135deg, var(--bg), var(--bg)); display: flex; align-items: center; gap: 8px; border-bottom: 1px solid var(--border); cursor: pointer; }
.panel-hd i { color: #3b82f6; font-size: 13px; }
.sig-count { margin-left: auto; background: var(--border); padding: 1px 6px; border-radius: 8px; font-size: 10px; color: var(--text2); }
.panel-bd { padding: 8px; }
.strategy-content { max-height: 300px; overflow-y: auto; padding: 6px; }
.strategy-select-all { padding: 6px 8px; margin-bottom: 6px; background: linear-gradient(135deg, #eff6ff, #f8faff); border-radius: 6px; border: 1px solid #bfdbfe; }
.select-all-label { font-size: 12px !important; }
.select-all-count { margin-left: auto; font-size: 10px; color: var(--text2); background: #e0e7ff; padding: 1px 6px; border-radius: 8px; }
.strategy-section { display: flex; flex-direction: column; gap: 4px; }
.strategy-category { margin-bottom: 6px; }
.strategy-cat-title { font-size: 11px; font-weight: 700; color: #4b5563; margin-bottom: 4px; padding-bottom: 3px; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; }
.strategy-cat-count { font-size: 9px; color: #9ca3af; font-weight: 500; }
.strategy-item { display: flex; flex-direction: column; gap: 1px; padding: 3px 6px; border-radius: 7px; transition: background .12s; }
.strategy-item:hover { background: rgba(79,110,247,.05); }
.strategy-label { display: flex; align-items: center; gap: 6px; cursor: pointer; font-size: 11px; }
.strategy-label input[type="checkbox"] { width: 14px; height: 14px; cursor: pointer; }
.strategy-dot { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; }
.strategy-name { color: #374151; font-weight: 500; }
.strategy-label:has(input:checked) .strategy-name:not(.strategy-name-dep) { color: #4f6ef7; font-weight: 700; }
/* T62：建议停用策略——灰显 + 角标 + 原因 tooltip（纯前端条件渲染，可逆） */
.strategy-name-dep { color: #9ca3af; }
.strategy-item-dep .strategy-dot { opacity: .45; }
.strategy-item-dep:has(input:checked) .strategy-name-dep { color: #6b7280; }
.strategy-dep-badge { font-size: 9px; font-weight: 700; color: #b45309; background: rgba(217,119,6,.12); border: 1px solid rgba(217,119,6,.3); border-radius: 6px; padding: 0 5px; margin-left: auto; flex-shrink: 0; cursor: help; white-space: nowrap; }
.res-tip { font-size: 10px; color: var(--text3); background: var(--bg); border-radius: 8px; padding: 1px 8px; margin-left: 6px; font-weight: 500; }
.res-timeline { display: flex; align-items: center; gap: 7px; padding: 7px 11px; margin-bottom: 8px; background: linear-gradient(135deg, #eff6ff, #f5f3ff); border: 1px solid #c7d2fe; border-radius: 8px; font-size: 11px; }
.res-timeline i { color: #4f6ef7; font-size: 12px; flex-shrink: 0; }
.res-tl-label { color: var(--text2); font-weight: 500; flex-shrink: 0; }
.res-tl-date { color: #1d4ed8; font-weight: 800; font-family: Consolas, monospace; font-size: 13px; letter-spacing: .3px; }
.res-tl-desc { margin-left: auto; color: var(--text3); font-size: 10px; flex-shrink: 0; }
.mini-rows { display: flex; flex-direction: column; gap: 5px; margin-top: 8px; }
.mini-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; background: #f8f9ff; border: 1px solid var(--border); border-radius: 8px; padding: 5px 9px; font-size: 11px; }
.mini-label { font-size: 10.5px; font-weight: 700; color: var(--primary); display: inline-flex; align-items: center; gap: 4px; flex-shrink: 0; }
.mini-label i { font-size: 9px; }
.mini-item { color: var(--text2); }
.mini-item b { color: var(--text); font-weight: 600; }
.mini-pos { color: #dc2626; font-weight: 600; }
.mini-neg { color: #16a34a; font-weight: 600; }
.mini-badge { font-size: 10px; font-weight: 700; border-radius: 6px; padding: 0 7px; }
.mini-badge.risk-badge-low { color: #16a34a; background: rgba(22,163,74,.1); }
.mini-badge.risk-badge-mid { color: #d97706; background: rgba(217,119,6,.1); }
.mini-badge.risk-badge-high { color: #dc2626; background: rgba(220,38,38,.1); }
.mini-advice { font-size: 10.5px; color: var(--text2); display: inline-flex; align-items: center; gap: 4px; }
.mini-advice i { font-size: 9px; }
.mini-row.res-top { background: linear-gradient(135deg, #f8f9ff, #eef2ff); }
.mini-row.res-top .res-verdict { font-size: 13px; }
.mini-row.pos-bull { border-color: rgba(220,38,38,.35); background: rgba(220,38,38,.04); }
.mini-row.pos-bear { border-color: rgba(22,163,74,.35); background: rgba(22,163,74,.04); }
.res-verdict { display: inline-flex; align-items: center; gap: 6px; font-size: 14px; font-weight: 800; }
.res-verdict i { font-size: 13px; }
.res-votes { margin-left: auto; display: flex; gap: 6px; font-size: 10.5px; font-weight: 600; }
.vote-buy { color: #dc2626; background: rgba(220,38,38,.08); border-radius: 6px; padding: 1px 7px; }
.vote-hold { color: #1e293b; background: rgba(100,116,139,.1); border-radius: 6px; padding: 1px 7px; }
.vote-sell { color: #16a34a; background: rgba(22,163,74,.08); border-radius: 6px; padding: 1px 7px; }
.res-strats { display: flex; flex-direction: column; gap: 4px; margin-bottom: 10px; }
/* M99：口径注记（同 FavoritesView `.range-note` 视觉语言） */
.irr-note { margin: 6px 8px 8px; font-size: 10px; line-height: 1.4; color: var(--text2); background: var(--bg-tertiary); border-left: 2px solid var(--border2); border-radius: 4px; padding: 4px 6px; }.res-strat { display: flex; align-items: center; gap: 6px; padding: 5px 8px; background: #fff; border: 1px solid var(--border); border-radius: 8px; font-size: 11px; }
.res-strat-icon { width: 14px; text-align: center; font-size: 11px; flex-shrink: 0; }
.res-strat-name { font-weight: 600; color: var(--text); width: 52px; flex-shrink: 0; }
.res-dir { font-size: 10px; font-weight: 700; border-radius: 6px; padding: 0 6px; flex-shrink: 0; }
.res-dir.buy { color: #dc2626; background: rgba(220,38,38,.1); }
.res-dir.sell { color: #16a34a; background: rgba(22,163,74,.1); }
.res-dir.hold { color: #1e293b; background: rgba(100,116,139,.1); }
.res-conf-wrap { flex: 1; height: 5px; background: #eef0f4; border-radius: 3px; overflow: hidden; min-width: 30px; }
.res-conf { height: 100%; border-radius: 3px; }
.res-conf.buy { background: linear-gradient(90deg, #f87171, #dc2626); }
.res-conf.sell { background: linear-gradient(90deg, #4ade80, #16a34a); }
.res-conf.hold { background: #94a3b8; }
.res-conf-num { font-size: 10px; font-weight: 700; color: var(--text3); width: 30px; text-align: right; flex-shrink: 0; }
.res-reason { font-size: 10px; color: var(--text3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.side-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 48px 16px; color: var(--text3); font-size: 12px; }
.side-empty i { font-size: 26px; opacity: .5; }
</style>

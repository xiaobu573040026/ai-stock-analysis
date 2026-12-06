<template>
  <!-- 三张独立卡（多根节点，父级 grid 排布并对齐） -->
  <div class="mb-card mb-card-breadth">
    <div class="mb-card-hd"><i class="fas fa-balance-scale"></i> 市场宽度</div>
    <div class="mb-score" :class="scoreCls">
      <span class="mb-score-val">{{ score >= 0 ? '+' : '' }}{{ score }}</span>
      <span class="mb-score-tag">{{ scoreLabel }}</span>
    </div>
    <div class="mb-scale">
      <span v-for="s in SCALE" :key="s" class="mb-scale-seg" :class="s"></span>
    </div>
    <div class="mb-breadth">
      <div class="mb-br-item up"><span class="mb-br-num">{{ movers.up }}</span><span class="mb-br-lbl">上涨</span></div>
      <div class="mb-br-item dn"><span class="mb-br-num">{{ movers.down }}</span><span class="mb-br-lbl">下跌</span></div>
      <div class="mb-br-item"><span class="mb-br-num">{{ movers.flat }}</span><span class="mb-br-lbl">平盘</span></div>
    </div>
    <div class="mb-bar"><div class="mb-bar-fill up" :style="{ width: (breadthPct ?? 50) + '%' }"></div></div>
    <div class="mb-bar-label" v-if="breadthPct !== null"><span class="up">{{ breadthPct }}% 上涨</span><span class="dn">{{ 100 - breadthPct }}% 下跌</span></div>
    <div class="mb-bar-label" v-else><span style="color:#1e293b">暂无行情数据</span></div>
  </div>

  <div class="mb-card mb-card-senti">
    <div class="mb-card-hd"><i class="fas fa-fire"></i> 市场情绪</div>
    <div class="mb-senti">
      <div class="mb-senti-item up">
        <span class="mb-senti-label">赚钱效应</span>
        <span class="mb-senti-val">{{ earnCount }}</span>
        <span class="mb-senti-desc">涨&gt;3%</span>
      </div>
      <div class="mb-senti-item dn">
        <span class="mb-senti-label">亏钱效应</span>
        <span class="mb-senti-val">{{ lossCount }}</span>
        <span class="mb-senti-desc">跌&gt;3%</span>
      </div>
      <div class="mb-senti-item">
        <span class="mb-senti-label">平均涨跌</span>
        <span class="mb-senti-val" :class="medianCls">{{ medianPct }}</span>
        <span class="mb-senti-desc">全市场</span>
      </div>
    </div>
    <div class="mb-senti-verdict" :class="verdictCls">
      <i :class="verdictIcon"></i> {{ verdict }}
    </div>
  </div>

  <div class="mb-card mb-card-dist">
    <div class="mb-card-hd"><i class="fas fa-chart-bar"></i> 涨跌分布</div>
    <div class="mb-dist-body">
      <div class="mb-dist-row" v-for="item in distItems" :key="item.label">
        <span class="mb-dist-label" :class="item.cls">{{ item.label }}</span>
        <div class="mb-dist-bar"><div class="mb-dist-fill" :class="item.cls" :style="{ width: distPct(item.val) + '%' }"></div></div>
        <span class="mb-dist-val">{{ item.val }}</span>
      </div>
    </div>
  </div>
</template>

<script setup>
import { computed } from 'vue'
import { calcBreadthScore, breadthLabel } from '../utils/marketCalc'

const props = defineProps({ movers: { type: Object, default: () => ({}) } })

const SCALE = ['s-neg2', 's-neg1', 's-zero', 's-pos1', 's-pos2']

const score = computed(() => calcBreadthScore(props.movers.up || 0, props.movers.down || 0, props.movers.flat || 0))
const scoreLabel = computed(() => breadthLabel(score.value))
const scoreCls = computed(() => {
  if (score.value <= -50) return 'score-neg2'
  if (score.value <= -20) return 'score-neg1'
  if (score.value < 20) return 'score-zero'
  if (score.value < 50) return 'score-pos1'
  return 'score-pos2'
})

const breadthPct = computed(() => {
  const total = (props.movers.up || 0) + (props.movers.down || 0) + (props.movers.flat || 0)
  if (total <= 0) return null  // DM-115: 空数据显示 --，不再误导 50/50
  return Math.round(props.movers.up / total * 100)
})

const earnCount = computed(() => (props.movers.dist?.gt0 || 0) + (props.movers.dist?.gt3 || 0) + (props.movers.dist?.gt5 || 0) + (props.movers.dist?.gt7 || 0))
const lossCount = computed(() => (props.movers.dist?.lt0 || 0) + (props.movers.dist?.lt3 || 0) + (props.movers.dist?.lt5 || 0) + (props.movers.dist?.lt7 || 0))

const medianPct = computed(() => {
  const a = props.movers.avg_pct
  if (a == null || isNaN(a)) return '--'
  return (a >= 0 ? '+' : '') + Number(a).toFixed(2) + '%'
})
const medianCls = computed(() => (props.movers.avg_pct || 0) >= 0 ? 'up' : 'dn')

const verdict = computed(() => {
  const e = earnCount.value, l = lossCount.value
  if (l === 0 && e > 0) return '普涨行情，赚钱效应强'
  if (e > l * 3) return '赚钱效应明显，市场偏强'
  if (e > l) return '赚钱效应占优，结构性机会'
  if (e === l) return '多空均衡，赚钱效应中性'
  if (l > e * 3) return '亏钱效应明显，市场偏弱'
  return '亏钱效应占优，谨慎观望'
})
const verdictCls = computed(() => (earnCount.value >= lossCount.value ? 'up' : 'dn'))
const verdictIcon = computed(() => (earnCount.value >= lossCount.value ? 'fas fa-smile' : 'fas fa-frown'))

const distItems = computed(() => {
  const d = props.movers.dist || {}
  return [
    { label: '≥7%', val: d.gt7 || 0, cls: 'up' },
    { label: '5~7%', val: d.gt5 || 0, cls: 'up' },
    { label: '3~5%', val: d.gt3 || 0, cls: 'up' },
    { label: '0~3%', val: d.gt0 || 0, cls: 'up' },
    { label: '平盘', val: d.eq0 || 0, cls: '' },
    { label: '0~-3%', val: d.lt0 || 0, cls: 'dn' },
    { label: '-3~-5%', val: d.lt3 || 0, cls: 'dn' },
    { label: '-5~-7%', val: d.lt5 || 0, cls: 'dn' },
    { label: '≤-7%', val: d.lt7 || 0, cls: 'dn' },
  ]
})
function distPct(val) { const maxVal = Math.max(...distItems.value.map(d => d.val), 1); return Math.round(val / maxVal * 100) }
</script>

<style scoped>
.mb-card { background: rgba(255,255,255,.42); -webkit-backdrop-filter: blur(18px) saturate(170%); backdrop-filter: blur(18px) saturate(170%); border: 1px solid rgba(255,255,255,.65); border-radius: 16px; box-shadow: 0 8px 32px rgba(31,38,135,.07), inset 0 1px 0 rgba(255,255,255,.55); padding: 12px 14px; display: flex; flex-direction: column; gap: 8px; transition: box-shadow .25s; }
.mb-card:hover { box-shadow: 0 12px 40px rgba(31,38,135,.12), inset 0 1px 0 rgba(255,255,255,.6); }
.mb-card-hd { font-size: 12.5px; font-weight: 700; color: #3a3a4e; display: flex; align-items: center; gap: 6px; padding-bottom: 6px; border-bottom: 1px solid rgba(255,255,255,.7); }
.mb-card-hd i { color: #4f6ef7; font-size: 11px; }

/* 宽度评分 */
.mb-score { display: flex; align-items: baseline; gap: 8px; padding: 4px 0 0; }
.mb-score-val { font-size: 26px; font-weight: 800; }
.mb-score-tag { font-size: 12px; font-weight: 600; padding: 2px 8px; border-radius: 6px; color: #fff; }
.score-neg2 .mb-score-val { color: #0b6b3c; } .score-neg2 .mb-score-tag { background: #0b6b3c; }
.score-neg1 .mb-score-val { color: #1f8a52; } .score-neg1 .mb-score-tag { background: #1f8a52; }
.score-zero .mb-score-val { color: #8c8c9a; } .score-zero .mb-score-tag { background: #8c8c9a; }
.score-pos1 .mb-score-val { color: #e88282; } .score-pos1 .mb-score-tag { background: #e88282; }
.score-pos2 .mb-score-val { color: #b92d2d; } .score-pos2 .mb-score-tag { background: #b92d2d; }
.mb-scale { display: flex; gap: 3px; }
.mb-scale-seg { flex: 1; height: 6px; border-radius: 3px; }
.s-neg2 { background: #0b6b3c; } .s-neg1 { background: #57b883; } .s-zero { background: #d5d5de; } .s-pos1 { background: #e88282; } .s-pos2 { background: #b92d2d; }
.mb-breadth { display: grid; grid-template-columns: repeat(3, 1fr); gap: 6px; }
.mb-br-item { text-align: center; padding: 7px 4px; background: #f8f9fc; border-radius: 6px; }
.mb-br-num { display: block; font-size: 17px; font-weight: 800; color: #1a1a2e; }
.mb-br-item.up .mb-br-num { color: var(--rise); } .mb-br-item.dn .mb-br-num { color: var(--fall); }
.mb-br-lbl { font-size: 10.5px; color: #8c8c9a; }
.mb-bar { height: 8px; background: var(--border); border-radius: 4px; overflow: hidden; }
.mb-bar-fill { height: 100%; border-radius: 4px; transition: width .5s; background: linear-gradient(90deg, var(--fall), var(--rise)); }
.mb-bar-label { display: flex; justify-content: space-between; font-size: 10.5px; color: #8c8c9a; }

/* 情绪 */
.mb-senti { display: flex; flex-direction: column; gap: 7px; flex: 1; }
.mb-senti-item { display: flex; align-items: center; gap: 10px; padding: 8px 10px; background: #f8f9fc; border-radius: 6px; }
.mb-senti-label { font-size: 12px; color: #5a5a6e; font-weight: 500; min-width: 56px; }
.mb-senti-val { font-size: 15px; font-weight: 800; color: #1a1a2e; }
.mb-senti-item.up .mb-senti-val { color: var(--rise); } .mb-senti-item.dn .mb-senti-val { color: var(--fall); }
.mb-senti-desc { font-size: 10.5px; color: #8c8c9a; margin-left: auto; }
.mb-senti-verdict { padding: 8px 10px; border-radius: 8px; font-size: 12px; font-weight: 600; text-align: center; }
.mb-senti-verdict.up { background: rgba(225,29,72,.07); color: var(--rise); }
.mb-senti-verdict.dn { background: rgba(16,142,68,.07); color: var(--fall); }

/* 涨跌分布 */
.mb-dist-body { display: flex; flex-direction: column; gap: 6px; flex: 1; }
.mb-dist-row { display: flex; align-items: center; gap: 8px; }
.mb-dist-label { width: 46px; font-size: 10.5px; text-align: right; font-weight: 600; flex-shrink: 0; }
.mb-dist-label.up { color: var(--rise); } .mb-dist-label.dn { color: var(--fall); }
.mb-dist-bar { flex: 1; height: 14px; background: #f0f2f5; border-radius: 4px; overflow: hidden; }
.mb-dist-fill { height: 100%; border-radius: 4px; transition: width .5s; }
.mb-dist-fill.up { background: var(--rise); } .mb-dist-fill.dn { background: var(--fall); }
.mb-dist-val { width: 36px; text-align: right; font-size: 11.5px; font-weight: 600; color: #3a3a4e; flex-shrink: 0; }
.up { color: var(--rise); } .dn { color: var(--fall); }
</style>

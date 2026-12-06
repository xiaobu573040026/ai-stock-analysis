<template>
  <div class="panel side-panel" v-if="stockInfo">
    <div class="quote-section">
      <div class="quote-sec-title">
        <i class="fas fa-bolt"></i> 行情快照
        <!-- T708：商品必须标出计价单位（元/克、美元/桶…），否则「758.28」看不出是什么单位 -->
        <span v-if="isCmd && stockInfo['单位']" class="q-unit">{{ stockInfo['单位'] }}</span>
      </div>
      <!-- T188：跨源不同步的显式披露。本卡片原把「最新价/涨跌额/涨跌幅」（取自 kline 末根）
           与「昨收/今开/最高/最低/成交量/成交额」（取自实时源）并排渲染且零标注；
           当 K 线长期断更（长期停牌 / 北交所旧码换新码，实测 430047 诺思兰德 → 920047）时
           同屏并存两个相差数倍的价格（实测 25.24 于 8.17）。此处按数据日差距给出提示，
           不改任何数值来源（两源各自都可能不可靠，换源只会换一种误导）。 -->
      <div class="quote-stale" v-if="staleKline">
        <i class="fas fa-triangle-exclamation"></i>
        <span>
          K线数据截至 <b>{{ klineDate }}</b>（早于今日）。
          「最新价/涨跌额/涨跌幅」取自该日收盘，「昨收/今开/最高/最低/成交量/成交额」取自实时源，
          两者可能不同源 —— 常见于长期停牌，或代码已更换（如北交所 43/83 开头已启用 920 新码段）。
        </span>
      </div>
      <div class="quote-grid">
        <div class="q-item"><span class="q-label">最新价</span><span class="q-val" :class="chgColor">{{ fmtClose }}</span></div>
        <div class="q-item"><span class="q-label">涨跌幅<span v-if="isCmd && pctBaseText" class="q-tip">（{{ pctBaseText }}）</span></span><span class="q-val" :class="chgColor">{{ pctText }}</span></div>
        <div class="q-item"><span class="q-label">涨跌额</span><span class="q-val" :class="chgColor">{{ chgText }}</span></div>
        <div class="q-item"><span class="q-label">今开</span><span class="q-val">{{ stockInfo['今开'] || stockInfo['open'] || '--' }}</span></div>
        <div class="q-item"><span class="q-label">最高</span><span class="q-val profit-pos">{{ stockInfo['最高'] || stockInfo['high'] || '--' }}</span></div>
        <div class="q-item"><span class="q-label">最低</span><span class="q-val profit-neg">{{ stockInfo['最低'] || stockInfo['low'] || '--' }}</span></div>
        <div class="q-item"><span class="q-label">{{ isCmd ? '昨结' : '昨收' }}</span><span class="q-val">{{ (isCmd ? stockInfo['昨结'] : stockInfo['昨收']) || '--' }}</span></div>
        <div class="q-item"><span class="q-label">成交量</span><span class="q-val">{{ formatVolume(stockInfo['成交量'] || stockInfo['volume']) }}</span></div>
        <div class="q-item" v-if="isCmd"><span class="q-label">持仓量</span><span class="q-val">{{ formatVolume(stockInfo['持仓量']) }}</span></div>
        <div class="q-item" v-if="!isCmd"><span class="q-label">成交额</span><span class="q-val">{{ formatAmount(stockInfo['成交额'] || stockInfo['amount']) }}</span></div>
        <div class="q-item" v-if="!isCmd"><span class="q-label">振幅</span><span class="q-val">{{ fmtPercent(stockInfo['振幅']) }}</span></div>
        <div class="q-item" v-if="!isCmd"><span class="q-label">换手率</span><span class="q-val">{{ fmtTurnover(stockInfo['换手率'] ?? stockInfo['turnover']) }}</span></div>
      </div>
    </div>
    <div class="quote-section" v-if="!isCmd">
      <div class="quote-sec-title"><i class="fas fa-balance-scale"></i> 估值指标</div>
      <div class="quote-grid">
        <div class="q-item"><span class="q-label">市盈率(动)</span><span class="q-val">{{ stockInfo['pe'] || stockInfo['市盈率-动态'] || '--' }}</span></div>
        <div class="q-item"><span class="q-label">市净率</span><span class="q-val">{{ stockInfo['pb'] || stockInfo['市净率'] || '--' }}</span></div>
        <div class="q-item"><span class="q-label">总市值</span><span class="q-val">{{ formatAmount(stockInfo['market_cap'] || stockInfo['总市值']) }}</span></div>
        <div class="q-item"><span class="q-label">流通市值</span><span class="q-val">{{ formatAmount(stockInfo['流通市值']) }}</span></div>
      </div>
    </div>
    <div class="quote-section" v-if="!stockInfo['单位']">
      <div class="quote-sec-title"><i class="fas fa-file-invoice-dollar"></i> 财务指标</div>
      <div class="quote-grid">
        <div class="q-item" v-if="stockInfo['BASIC_EPS']"><span class="q-label">每股收益(EPS)</span><span class="q-val">{{ stockInfo['BASIC_EPS'] }}</span></div>
        <div class="q-item" v-if="stockInfo['TOTAL_OPERATE_INCOME']"><span class="q-label">营业总收入</span><span class="q-val">{{ formatAmount(stockInfo['TOTAL_OPERATE_INCOME']) }}</span></div>
        <div class="q-item" v-if="stockInfo['PARENT_NETPROFIT']"><span class="q-label">归母净利润</span><span class="q-val">{{ formatAmount(stockInfo['PARENT_NETPROFIT']) }}</span></div>
        <div class="q-item" v-if="stockInfo['WEIGHTAVG_ROE']"><span class="q-label">净资产收益率</span><span class="q-val">{{ stockInfo['WEIGHTAVG_ROE'] }}%</span></div>
        <div class="q-item" v-if="stockInfo['YSTZ']"><span class="q-label">营收同比</span><span class="q-val">{{ stockInfo['YSTZ'] }}%</span></div>
        <div class="q-item" v-if="stockInfo['SJLTZ']"><span class="q-label">净利同比</span><span class="q-val">{{ stockInfo['SJLTZ'] }}%</span></div>
        <div class="q-item" v-if="stockInfo['REPORTDATE']"><span class="q-label">报告期</span><span class="q-val">{{ stockInfo['REPORTDATE'] }}</span></div>
      </div>
    </div>
    <div class="quote-section" v-if="!stockInfo['单位']">
      <div class="quote-sec-title"><i class="fas fa-building"></i> 股本与公司</div>
      <!-- T235：退市警示。名称以「退」结尾（退市整理期/终止上市命名规则）→ 股本/市值字段为空、
           行情为退市前残留快照，须显式提示，避免把「总股本 --」与残留市值当正常数据同屏误读。 -->
      <div class="quote-stale" v-if="isDelisted">
        <i class="fas fa-triangle-exclamation"></i>
        <span>该股票<b>已退市</b>（名称带「退」后缀）。股本/市值字段可能为空，行情为退市前残留快照，仅供参考。</span>
      </div>
      <div class="quote-grid">
        <div class="q-item"><span class="q-label">股票名称</span><span class="q-val highlight">{{ stockInfo['股票简称'] || stockInfo['name'] || stockName }}</span></div>
        <div class="q-item"><span class="q-label">股票代码</span><span class="q-val">{{ stockCode }}</span></div>
        <!-- T173：`行业/总股本/流通股` 原为 `v-if` 整行消失 —— 缺失时用户既看不到值也看不到「没有」，
             与同面板其它字段（缺失显 `--`）口径不一致，且无法区分「源没给」与「App 无此字段」。
             改为**恒显 + 缺失回退 `--`**（`formatAmount` 对 falsy 本已返回 `--`）。 -->
        <div class="q-item"><span class="q-label">所属行业</span><span class="q-val">{{ stockInfo['行业'] || '--' }}</span></div>
        <div class="q-item" v-if="stockInfo['上市日期']"><span class="q-label">上市日期</span><span class="q-val">{{ stockInfo['上市日期'] }}</span></div>
        <div class="q-item"><span class="q-label">总股本</span><span class="q-val">{{ formatAmount(stockInfo['总股本']) }}</span></div>
        <div class="q-item"><span class="q-label">流通股</span><span class="q-val">{{ formatAmount(stockInfo['流通股']) }}</span></div>
      </div>
    </div>
  </div>
  <div v-else class="side-empty"><i class="fas fa-chart-line"></i><span>暂无行情数据，请先查询股票</span></div>
</template>

<script setup>
import { computed } from 'vue'
import { fmtPercent } from '../../utils/format'
import { isStaleKlineDate } from '../../utils/quoteState'
const props = defineProps({
  stockInfo: Object, stockName: String, stockCode: String,
  latestClose: [Number, String], latestChg: Number, latestPct: String,
  formatVolume: Function, formatAmount: Function,
  // T188：K 线末根交易日（'YYYY-MM-DD'）；与今日相差过大即判定「K线断更」并披露跨源不同步
  klineDate: String,
})
// T188：K线断更判定 —— 阈值为 `utils/quoteState.js` 的唯一真相源（15 自然日，含长假余量标定说明）；
//   与 `KlineToolbar` 的 badge 共用同一函数，杜绝两处各自漂移。
const staleKline = computed(() => isStaleKlineDate(props.klineDate))
// T235：退市判定 —— 名称以「退」结尾（A股退市整理期/终止上市命名规则）。
const isDelisted = computed(() => {
  const n = String(props.stockInfo?.['股票简称'] || props.stockName || '').trim()
  return n.endsWith('退')
})
// T158：换手率/振幅统一走 utils/format.js 的 fmtPercent（2 位小数单一口径；原为原样拼 '%'）
// DM-117：换手率缺失时显示 '--' 而非 '--%'（% 是单位，缺数据不应拼单位）
function fmtTurnover(v) { return fmtPercent(v) }
// ── DM-130：行情展示健壮化（F 项）——2 位小数 + null/缺失降级 '--' + 数值可用才上红/绿 ──
const fmtClose = computed(() => { const v = props.latestClose; if (v == null || isNaN(Number(v))) return '--'; return Number(v).toFixed(2) })
const fmtChg = computed(() => { const v = props.latestChg; if (v == null || isNaN(Number(v))) return '--'; return Number(v).toFixed(2) })
const chgSign = computed(() => { const v = props.latestChg; return v != null && v > 0 ? '+' : '' })
const fmtPct = computed(() => { const v = props.latestPct; if (v == null || v === '' || isNaN(Number(v))) return '--'; return Number(v).toFixed(2) })
const chgColor = computed(() => { const v = props.latestChg; if (v == null || isNaN(Number(v))) return ''; return v >= 0 ? 'profit-pos' : 'profit-neg' })

// ── T708：大宗商品模式 ──
// 判据：`_cmdInfo()` 一定带「单位」（股票信息里没有这个字段）。
// 商品没有 换手率/市盈率/市净率/总市值/流通市值/振幅，硬显示一堆 `--` 只会让人以为数据坏了；
// 而涨跌幅口径也不同（期货按**昨结算**，股票按昨收）—— 两者曾在商品页与 K 线页同屏出现
// 「-2.61%」和「-1.34%」两个值，属于典型的口径冲突。
const isCmd = computed(() => !!props.stockInfo?.['单位'])
const cmdPct = computed(() => Number(props.stockInfo?.['涨跌幅']))
const pctText = computed(() => {
  if (isCmd.value) {
    const v = cmdPct.value
    if (props.stockInfo?.['涨跌幅'] == null || isNaN(v)) return '--'
    return (v > 0 ? '+' : '') + v.toFixed(2) + '%'
  }
  return chgSign.value + fmtPct.value + '%'
})
const chgText = computed(() => {
  if (isCmd.value) {
    const v = Number(props.stockInfo?.['涨跌额'])
    if (props.stockInfo?.['涨跌额'] == null || isNaN(v)) return '--'
    return (v > 0 ? '+' : '') + (Math.abs(v) < 10 ? v.toFixed(3) : v.toFixed(2))
  }
  return chgSign.value + fmtChg.value
})
const pctBaseText = computed(() => props.stockInfo?.['涨跌幅口径'] || '')
</script>

<style scoped>
.quote-section { margin-bottom: 10px; }
/* T188：跨源不同步提示（黄色告警条，纯披露、不阻塞） */
.quote-stale { display: flex; align-items: flex-start; gap: 6px; margin: 0 8px 6px; padding: 6px 8px; font-size: 10.5px; line-height: 1.5; color: #92400e; background: #fffbeb; border: 1px solid rgba(245,158,11,.38); border-radius: 6px; }
.quote-stale i { margin-top: 1px; color: #d97706; font-size: 11px; flex-shrink: 0; }
.quote-stale b { font-weight: 700; }
.quote-sec-title { font-size: 11px; font-weight: 700; color: var(--primary); padding: 6px 8px 4px; display: flex; align-items: center; gap: 5px; }
/* T708：口径标注（如「（较昨结）」），小一号灰字跟在标签后 */
.q-tip { font-weight: 400; color: var(--text3); font-size: 9.5px; margin-left: 1px; }
/* T708：计价单位徽章（元/克 · 美元/桶 …） */
.q-unit { margin-left: auto; padding: 1px 6px; border-radius: 5px; font-size: 9.5px; font-weight: 600;
  color: var(--primary); background: var(--primary-light); }
.quote-sec-title i { font-size: 10px; }
.quote-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 1px; background: var(--border); border: 1px solid var(--border); border-radius: 8px; overflow: hidden; }
.q-item { background: #fff; padding: 5px 8px; display: flex; justify-content: space-between; align-items: center; gap: 6px; }
.q-label { font-size: 10.5px; color: var(--text3); }
.q-val { font-size: 11.5px; font-weight: 600; color: var(--text); }
.q-val.highlight { color: var(--primary); font-weight: 700; }
.profit-pos { color: #ef4444; }
.profit-neg { color: #22c55e; }
.side-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 48px 16px; color: var(--text3); font-size: 12px; }
.side-empty i { font-size: 26px; opacity: .5; }
</style>

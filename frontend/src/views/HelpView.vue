<template>
  <div class="codebook-layout">
    <!-- ═══ 左侧：密码本目录（分组导航 + 搜索） ═══ -->
    <aside class="cb-sidebar">
      <div class="cb-hd">
        <span class="cb-logo"><i class="fas fa-book-open"></i></span>
        <div class="cb-hd-txt">
          <span class="cb-title">速查密码本</span>
          <span class="cb-sub">标记 · 信号 · 策略 · 指标 一查即懂</span>
        </div>
      </div>
      <!-- M43：整框可点 —— 点容器任意处（含图标条带 / 纵向 padding）聚焦输入框；纯行为、无视觉变更 -->
      <div class="cb-search" @click="e => { const i = e.currentTarget.querySelector('input'); if (i) i.focus() }">
        <i class="fas fa-search"></i>
        <input v-model="kw" placeholder="搜索标记 / 信号 / 策略 / 指标..." />
      </div>
      <nav class="cb-nav">
        <div v-for="grp in navGroups" :key="grp.name" class="cb-nav-group">
          <div class="cb-nav-group-title">{{ grp.name }}</div>
          <button v-for="s in grp.items" :key="s.id" class="cb-nav-btn"
                  :class="{ active: cur === s.id }" @click="cur = s.id">
            <i class="fas" :class="s.icon"></i>
            <span class="cb-nav-label">{{ s.name }}</span>
            <span class="cb-nav-count">{{ s.count }}</span>
          </button>
        </div>
      </nav>
      <div class="cb-foot">
        <i class="fas fa-shield-halved"></i> 仅供分析参考，不构成投资建议
      </div>
    </aside>

    <!-- ═══ 右侧：内容区（密码本条目） ═══ -->
    <main class="cb-main">
      <!-- ═══ 指标密码本 ═══ -->
      <div v-if="secShow('indicators')" class="cb-sec">
        <div class="cb-sec-hd">
          <h3><i class="fas fa-chart-line"></i> 技术指标密码本</h3>
          <span class="cb-sec-desc">每个指标：是什么 · 图上怎么读 · 实战用法 · 常见陷阱</span>
        </div>
        <div v-for="ind in indicatorDocs" :key="ind.name" class="cb-card" :style="{ '--acc': ind.color }">
          <div class="cb-card-hd">
            <span class="cb-card-name">{{ ind.name }}</span>
            <span class="cb-tag" :style="{ color: ind.color, background: ind.color + '1a', borderColor: ind.color + '44' }">{{ ind.tag }}</span>
          </div>
          <div class="cb-rows">
            <div class="cb-row"><span class="cb-k">是什么</span><span class="cb-v">{{ ind.what }}</span></div>
            <div class="cb-row"><span class="cb-k">怎么读</span><span class="cb-v">{{ ind.how }}</span></div>
            <div class="cb-row"><span class="cb-k">买卖信号</span><span class="cb-v" :style="{ color: ind.sigColor || '#b45309' }">{{ ind.sig }}</span></div>
            <div class="cb-row" v-if="ind.pit"><span class="cb-k">常见陷阱</span><span class="cb-v cb-pit">{{ ind.pit }}</span></div>
          </div>
        </div>
      </div>

      <!-- ═══ 策略密码本 ═══ -->
      <div v-if="secShow('strategies')" class="cb-sec">
        <div class="cb-sec-hd">
          <h3><i class="fas fa-bullseye"></i> 选股策略密码本</h3>
          <span class="cb-sec-desc">每个策略：触发条件 · 买入信号 · 卖出信号 · 配合用法</span>
        </div>
        <div v-for="s in strategyDocs" :key="s.name" class="cb-card">
          <div class="cb-card-hd">
            <span class="cb-card-name">{{ s.name }}</span>
            <span class="cb-tag">{{ s.cat }}</span>
            <!-- T86：与 K线页 T62「建议停用」角标口径一致（纯前端条件渲染，可逆） -->
            <span v-if="s.dep" class="cb-dep-badge" :title="s.depReason">建议停用</span>
          </div>
          <div class="cb-rows">
            <div class="cb-row"><span class="cb-k">触发条件</span><span class="cb-v">{{ s.cond }}</span></div>
            <div class="cb-row"><span class="cb-k">买入信号</span><span class="cb-v cb-buy">{{ s.buy }}</span></div>
            <div class="cb-row" v-if="s.sell"><span class="cb-k">卖出信号</span><span class="cb-v cb-sell">{{ s.sell }}</span></div>
            <div class="cb-row" v-if="s.use"><span class="cb-k">配合用法</span><span class="cb-v">{{ s.use }}</span></div>
            <div class="cb-row" v-if="s.dep"><span class="cb-k">停用建议</span><span class="cb-v cb-dep-v">建议停用 · {{ s.depReason }}（默认不生效，仍可勾选）</span></div>
          </div>
        </div>
      </div>

      <!-- ═══ 缠论密码本 ═══ -->
      <div v-if="secShow('chan')" class="cb-sec">
        <div class="cb-sec-hd">
          <h3><i class="fas fa-project-diagram"></i> 缠论密码本</h3>
          <span class="cb-sec-desc">结构层级 · 每个标记长什么样 · 组合在一起是什么信号</span>
        </div>

        <div class="cb-card cb-feature">
          <div class="cb-card-hd"><span class="cb-card-name"><i class="fas fa-sitemap"></i> 结构层级</span></div>
          <div class="cb-chain">
            <span class="cb-chain-item"><b>分型</b>转折最小信号</span>
            <i class="fas fa-arrow-right"></i>
            <span class="cb-chain-item"><b>笔</b>相邻顶底分型</span>
            <i class="fas fa-arrow-right"></i>
            <span class="cb-chain-item"><b>线段</b>三笔构成</span>
            <i class="fas fa-arrow-right"></i>
            <span class="cb-chain-item"><b>中枢</b>多空争夺区</span>
            <i class="fas fa-arrow-right"></i>
            <span class="cb-chain-item"><b>买卖点</b>背驰转折</span>
          </div>
        </div>

        <!-- 图上标记图例（密码本核心表） -->
        <div class="cb-card cb-feature">
          <div class="cb-card-hd"><span class="cb-card-name"><i class="fas fa-palette"></i> 图上标记图例（K线图开缠论后）</span></div>
          <table class="cb-table">
            <tr><th>标记</th><th>图上样子</th><th>含义 / 代表什么</th></tr>
            <tr>
              <td><b>顶分型</b></td>
              <td><span class="fx-chip fx-top">顶</span> 橙点（K线上方）</td>
              <td>中间K线最高、两边更低 = 短期见顶转折信号。密集出现说明上攻乏力。</td>
            </tr>
            <tr>
              <td><b>底分型</b></td>
              <td><span class="fx-chip fx-bottom">底</span> 青点（K线下方）</td>
              <td>中间K线最低、两边更高 = 短期见底转折信号。密集出现说明下跌衰竭。</td>
            </tr>
            <tr>
              <td><b>笔</b></td>
              <td><span class="legend-line" style="background:#0ea5e9"></span> 蓝色折线</td>
              <td>相邻顶底分型之间的一笔（≥5根独立K线）= 最小走势单位，蓝色线标明短期方向。</td>
            </tr>
            <tr>
              <td><b>线段</b></td>
              <td><span class="legend-line" style="background:#10b981"></span> 绿色实线</td>
              <td>三笔构成一线段 = 更大级别方向，比笔更稳定，绿线是当前大趋势骨架。</td>
            </tr>
            <tr>
              <td><b>笔中枢</b></td>
              <td><span class="legend-rect" style="background:rgba(245,158,11,.22);border-color:#f59e0b"></span> 橙色矩形块</td>
              <td>笔级别多空争夺区，矩形上下沿 = 关键支撑/压力。突破上沿=强势，跌破下沿=弱势。</td>
            </tr>
            <tr>
              <td><b>线段中枢</b></td>
              <td><span class="legend-rect" style="background:rgba(139,92,246,.25);border-color:#8b5cf6"></span> 紫色矩形块</td>
              <td>线段级别（更高级别）的中枢，比笔中枢更持久更可信。紫色醒目提示大级别争夺区。</td>
            </tr>
            <tr>
              <td><b>买入点</b></td>
              <td><span class="sig-buy">▲红箭头</span> 1买/2买/3买</td>
              <td>红色上箭头 = 买入信号。带"线"前缀（线1买）= 线段级信号，级别更高更可靠。</td>
            </tr>
            <tr>
              <td><b>卖出点</b></td>
              <td><span class="sig-sell">▼绿箭头</span> 1卖/2卖/3卖</td>
              <td>绿色下箭头 = 卖出信号。带"线"前缀 = 线段级卖出，级别更高。</td>
            </tr>
            <tr>
              <td><b>背驰</b></td>
              <td><span class="bc-chip bc-top">顶背驰</span> 琥珀箭头<br><span class="bc-chip bc-bottom">底背驰</span> 紫箭头</td>
              <td>价格新高/新低但动能减弱 = 趋势衰竭预警，常出现在买卖点之前（先行信号）。</td>
            </tr>
          </table>
        </div>

        <!-- 组合信号（密码本核心） -->
        <div class="cb-card cb-feature">
          <div class="cb-card-hd"><span class="cb-card-name"><i class="fas fa-puzzle-piece"></i> 组合在一起，是什么信号</span></div>
          <div v-for="c in chanCombos" :key="c.name" class="cb-combo">
            <span class="cb-combo-tag">{{ c.name }}</span>
            <div class="cb-combo-txt">
              <div class="cb-combo-signal">{{ c.signal }}</div>
              <div class="cb-combo-why">{{ c.why }}</div>
            </div>
          </div>
        </div>

        <!-- 实战节奏 -->
        <div class="cb-card cb-feature">
          <div class="cb-card-hd"><span class="cb-card-name"><i class="fas fa-fire"></i> 实战操作节奏</span></div>
          <div class="cb-rows">
            <div class="cb-row"><span class="cb-k">1买出现后</span><span class="cb-v">底背驰确认 → 首次转折建仓（最强买点），跌破1买低点止损。</span></div>
            <div class="cb-row"><span class="cb-k">3买出现后</span><span class="cb-v">突破中枢回踩不破 → 加仓/追涨（趋势中继确认），跌破中枢上沿止损。</span></div>
            <div class="cb-row"><span class="cb-k">顶背驰 + 1卖</span><span class="cb-v">大级别见顶 → 减仓/清仓，不抢反弹。</span></div>
            <div class="cb-row"><span class="cb-k">中枢内震荡</span><span class="cb-v">紫色中枢区间高抛低吸，等方向选择（放量突破上沿 or 跌破下沿）。</span></div>
            <div class="cb-row"><span class="cb-k">密集分型无中枢</span><span class="cb-v">无方向震荡市，缠论信号可靠性低，多看少动。</span></div>
          </div>
          <div class="cb-tip"><i class="fas fa-exclamation-triangle"></i> 盘中信号基于动态K线，收盘后以最终K线为准——"盘中出信号、收盘消失"属正常，盘中仅供参考。</div>
        </div>
      </div>

      <!-- ═══ 缠论信号密码本 ═══ -->
      <div v-if="secShow('chanSignals')" class="cb-sec">
        <div class="cb-sec-hd">
          <h3><i class="fas fa-satellite-dish"></i> 缠论信号密码本</h3>
          <span class="cb-sec-desc">6 类买卖点 + 背驰 + 分型：每个信号的图例、强度、操作</span>
        </div>
        <div v-for="cs in chanSignalDocs" :key="cs.name" class="cb-card" :style="{ '--acc': cs.color }">
          <div class="cb-card-hd">
            <span class="cb-card-name">{{ cs.name }}</span>
            <span class="cb-strength" :style="{ color: cs.color, background: cs.color + '1a' }">强度 {{ cs.strength }}</span>
          </div>
          <div class="cb-rows">
            <div class="cb-row"><span class="cb-k">图例</span><span class="cb-v">{{ cs.icon }}</span></div>
            <div class="cb-row"><span class="cb-k">信号含义</span><span class="cb-v">{{ cs.mean }}</span></div>
            <div class="cb-row"><span class="cb-k">操作建议</span><span class="cb-v">{{ cs.action }}</span></div>
            <div class="cb-row"><span class="cb-k">注意</span><span class="cb-v cb-pit">{{ cs.note }}</span></div>
          </div>
        </div>
      </div>

      <!-- ═══ 选股信号密码本 ═══ -->
      <div v-if="secShow('stockSignals')" class="cb-sec">
        <div class="cb-sec-hd">
          <h3><i class="fas fa-list-check"></i> 选股信号密码本</h3>
          <span class="cb-sec-desc">智能选股扫描出的信号长什么样、代表什么、怎么用</span>
        </div>
        <div v-for="ss in stockSignalDocs" :key="ss.name" class="cb-card">
          <div class="cb-card-hd">
            <span class="cb-card-name">{{ ss.name }}</span>
            <span class="cb-tag">{{ ss.cat }}</span>
            <!-- T86：与 K线页 T62「建议停用」角标口径一致（纯前端条件渲染，可逆） -->
            <span v-if="ss.dep" class="cb-dep-badge" :title="ss.depReason">建议停用</span>
          </div>
          <div class="cb-rows">
            <div class="cb-row"><span class="cb-k">信号样子</span><span class="cb-v">{{ ss.icon }}</span></div>
            <div class="cb-row"><span class="cb-k">信号含义</span><span class="cb-v">{{ ss.mean }}</span></div>
            <div class="cb-row"><span class="cb-k">怎么用</span><span class="cb-v">{{ ss.use }}</span></div>
            <div class="cb-row" v-if="ss.dep"><span class="cb-k">停用建议</span><span class="cb-v cb-dep-v">建议停用 · {{ ss.depReason }}（默认不生效，仍可勾选）</span></div>
          </div>
        </div>
        <div class="cb-tip"><i class="fas fa-lightbulb"></i> 选股评分 = 各策略权重 × 时间衰减 × 同日信号加成，0-100 分。评分越高说明越多策略共振看多。</div>
      </div>

      <div v-if="kw && filterEmpty" class="cb-empty">没有匹配 "{{ kw }}" 的内容，换个关键词试试</div>
    </main>
  </div>
</template>

<script setup>
import { ref, computed } from 'vue'

const cur = ref('chanSignals')
const kw = ref('')

// 密码本目录：只有干货章节（指标/策略/缠论/缠论信号/选股信号），移除快速上手等无关导航
const navGroups = [
  { name: '核心', items: [
    { id: 'chan', name: '缠论密码本', icon: 'fa-project-diagram', count: '标记+组合' },
    { id: 'chanSignals', name: '缠论信号', icon: 'fa-satellite-dish', count: '6类买点+背驰' },
  ]},
  { name: '选股', items: [
    { id: 'strategies', name: '选股策略', icon: 'fa-bullseye', count: '14策略' },
    { id: 'stockSignals', name: '选股信号', icon: 'fa-list-check', count: '信号样子' },
  ]},
  { name: '指标', items: [
    { id: 'indicators', name: '技术指标', icon: 'fa-chart-line', count: '10指标' },
  ]},
]
const sections = navGroups.flatMap(g => g.items)

// ═══ 缠论组合信号（密码本核心） ═══
const chanCombos = [
  { name: '中枢 + 3买', signal: '最强做多确认信号', why: '价格突破中枢上沿后回踩不破（第三类买点），常伴随放量——趋势中继，可加仓。跌破中枢上沿则信号失效。' },
  { name: '1买 + 底背驰', signal: '最强反转买入信号', why: '底背驰确认下跌动能耗尽，1买确认转折，两者共振=趋势反转第一买点。跌破1买低点止损。' },
  { name: '线段顶背驰 + 1卖', signal: '大级别见顶信号', why: '线段级背驰比笔级更可靠，配合1卖=减仓/离场信号，不抢反弹。' },
  { name: '多中枢同向上移', signal: '上升趋势延续信号', why: '多个中枢重心依次抬高=大级别上升趋势；重心下移=下降趋势。顺势操作。' },
  { name: '笔在紫色中枢内反复', signal: '区间震荡信号', why: '价格在线段中枢区间内来回=多空拉锯，高抛低吸区间操作，等方向选择。' },
  { name: '密集分型 + 无中枢', signal: '无方向信号', why: '结构杂乱无中枢=震荡市，缠论信号可靠性低，多看少动。' },
]

// ═══ 缠论 6 类信号详细 ═══
const chanSignalDocs = [
  { name: '1买（第一类买点）', color: '#dc2626', strength: '★★★★★', icon: '▲ 红箭头 · 笔级/线段级（线1买）', mean: '下跌趋势出现底背驰后的第一个转折点——跌势结束、上涨开始的起点。', action: '底背驰确认后分批建仓；跌破1买最低点止损。最强买入信号。', note: '1买往往在恐慌中诞生，需背驰配合，避免"下跌中继"误判。' },
  { name: '2买（第二类买点）', color: '#ef4444', strength: '★★★★☆', icon: '▲ 红箭头 · 笔级/线段级（线2买）', mean: '1买之后的回调不创新低（不破1买低点）再次向上——趋势确认的回踩买点。', action: '1买已建仓可加仓；未建仓的回踩不破前低处买入。止损=1买低点。', note: '2买比1买安全（趋势已初步确认），但涨幅可能小于1买。' },
  { name: '3买（第三类买点）', color: '#f97316', strength: '★★★★☆', icon: '▲ 红箭头 · 笔级/线段级（线3买）', mean: '价格突破中枢上沿后，回踩不跌破中枢上沿再次向上——中枢突破确认、趋势中继。', action: '突破回踩确认时买入/加仓；跌破中枢上沿止损。适合顺势追涨。', note: '3买是"顺势"买点，趋势越强越可靠；中枢越大突破越有效。' },
  { name: '1卖（第一类卖点）', color: '#16a34a', strength: '★★★★★', icon: '▼ 绿箭头 · 笔级/线段级（线1卖）', mean: '上涨趋势出现顶背驰后的第一个转折点——涨势结束、下跌开始的起点。', action: '顶背驰确认后减仓/清仓；反弹不过1卖高点可再减。最强卖出信号。', note: '1卖常在狂热中诞生，需顶背驰配合，避免"上涨中继"误判。' },
  { name: '2卖（第二类卖点）', color: '#22c55e', strength: '★★★★☆', icon: '▼ 绿箭头 · 笔级/线段级（线2卖）', mean: '1卖之后的反弹不创新高再次向下——趋势确认的回抽卖点。', action: '1卖已减仓可继续减；反弹不破前高处卖出。止损/回补参考1卖高点。', note: '2卖比1卖更明确（趋势已确认），但卖出价位可能更低。' },
  { name: '3卖（第三类卖点）', color: '#059669', strength: '★★★★☆', icon: '▼ 绿箭头 · 笔级/线段级（线3卖）', mean: '价格跌破中枢下沿后，反抽不重新站上中枢下沿再次向下——中枢破位确认、下跌中继。', action: '反抽不破中枢下沿处卖出/减仓；站回中枢下沿则信号失效。适合顺势止损。', note: '3卖是"顺势"卖点，跌破中枢后反抽是最佳离场点。' },
  { name: '顶背驰', color: '#d97706', strength: '★★★☆☆', icon: '▼ 琥珀箭头 · 顶背驰/线段顶背驰', mean: '价格创新高但MACD等动能指标不创新高——上涨动能衰竭预警。', action: '顶背驰出现=减仓预警，等待1卖确认；线段级顶背驰=大级别见顶。', note: '背驰是"先行信号"，可能背驰后再背驰（多次衰竭），需配合买卖点确认。' },
  { name: '底背驰', color: '#9333ea', strength: '★★★☆☆', icon: '▲ 紫箭头 · 底背驰/线段底背驰', mean: '价格创新低但动能指标不创新低——下跌动能衰竭，反弹概率上升。', action: '底背驰出现=关注买点，等待1买确认；线段级底背驰=大级别见底。', note: '背驰后可能继续背驰（阴跌），必须等结构转折（1买）才动手。' },
  { name: '顶/底分型', color: '#0ea5e9', strength: '★★☆☆☆', icon: '● 橙点=顶 / 青点=底（K线上/下方）', mean: '中间K线最高/最低的转折形态——趋势转折的最小单位，笔的起点。', action: '分型本身不是买卖点，是结构构件：顶分型+下移=走弱，底分型+上移=转强。', note: '单独分型意义有限，必须结合笔/线段/中枢使用，避免"见顶顶分型"空欢喜。' },
]

// ═══ 选股信号（策略触发后图上长什么样） ═══
const stockSignalDocs = [
  { name: 'MACD金叉死叉', cat: '趋势跟踪', icon: 'MACD副图 DIF(蓝)上穿DEA(橙)=金叉，红柱转强', mean: '短期动能由弱转强（金叉=买）、由强转弱（死叉=卖）。', use: '金叉买入、死叉卖出；配合零轴位置（零轴上金叉更强）。' },
  { name: 'MA5/20金叉死叉', cat: '趋势跟踪', icon: '主图 MA5(橙)上穿MA20(蓝)=金叉', mean: '短线均线上穿中期均线=短期趋势转多；下穿=转空。', use: '金叉买入，跌破20日线离场；多头排列（5>10>20）持股。' },
  { name: 'RSI超买超卖', cat: '超买超卖', icon: 'RSI副图 数值<30超卖 / >70超买', mean: 'RSI进入超卖区后回升=反弹买点；超买区回落=回调卖点。', use: '超卖回升买入、超买回落卖出；背离时更可靠。', dep: true, depReason: '独立回测年化为负（-0.07%），且从未进过买/卖点零件测试 TOP3' },
  { name: '布林带突破', cat: '超买超卖', icon: '主图 价格突破BOLL上/下轨', mean: '跌破下轨后回升=超卖反弹；突破上轨=强势延续（可能加速）。', use: '下轨反弹买入、上轨遇阻减仓；带宽收窄=变盘前兆。' },
  { name: '突破压力位', cat: '突破信号', icon: '主图 价格放量突破近期高点平台', mean: '放量突破前高压力=资金进场，打开上行空间。', use: '突破确认（放量+收盘站稳）买入；假突破（缩量/长上影）警惕。' },
  { name: '均线粘合突破', cat: '突破信号', icon: '主图 多根均线粘合后向上发散', mean: '均线粘合=多空平衡，向上发散=方向选择向上。', use: '发散初期买入；向下发散则离场。粘合越久突破越强。' },
  { name: 'MACD背离', cat: '背离信号', icon: '价格新低 MACD不新低=底背离', mean: '价格与动能指标方向背离=原趋势衰竭预警。', use: '底背离（买）顶背离（卖）；配合结构转折确认。' },
  { name: 'RSI背离', cat: '背离信号', icon: '价格新低 RSI不新低=底背离', mean: '价格与RSI背离=超买超卖动能衰竭。', use: '底背离买入、顶背离卖出；多次背离更极端。' },
  { name: 'MACD零轴上金叉', cat: 'A股特色', icon: 'MACD 零轴上方 DIF上穿DEA', mean: '多头市场中金叉=强势确认，比零轴下金叉可靠。', use: '零轴上金叉买入（趋势跟随）；零轴下金叉仅反弹。', dep: true, depReason: '独立回测年化中位仅 +0.23%（约等于白干），且从未进过买/卖点零件测试 TOP3' },
  { name: '双金叉共振', cat: 'A股特色', icon: 'MACD金叉 + MA金叉 同时出现', mean: '两个体系同时金叉=共振看多，信号强度翻倍。', use: '共振确认买入；单指标金叉待确认。' },
  { name: '超跌放量反弹', cat: '数据验证', icon: '大跌后 放量长阳拉起', mean: '超跌+放量反弹=恐慌抛售后资金抢筹。', use: '放量阳线确认后买入；无量反弹不追。' },
  { name: '均线偏离修复', cat: '数据验证', icon: '价格远离MA20后回归', mean: '乖离过大=回归均线需求，超跌偏离是反弹机会。', use: '偏离修复买入；高乖离追高警惕回落。' },
  { name: '连跌企稳', cat: '数据验证', icon: '连续阴线后收出止跌阳线', mean: '连跌后企稳=卖压衰竭，可能反转。', use: '企稳阳线确认买入；再创新低则观望。' },
  { name: 'MACD底部反转', cat: '数据验证', icon: 'MACD 底部结构抬升', mean: 'MACD底部抬高（价格未必新低）=底背离结构。', use: '结构确认买入；破位离场。' },
  { name: '王者策略 v7.1', cat: '王者策略', icon: '多条件共振综合信号', mean: '多个策略条件同时满足=高置信度综合信号。', use: '王者信号出现优先关注，配合缠论确认买卖点。' },
]

// ═══ 指标密码本（详细版，带颜色/陷阱） ═══
const indicatorDocs = [
  { name: 'MA 均线', tag: '趋势', color: '#0891b2', what: 'N日收盘价平均：MA5/10/20/30/60分别代表短/中/长趋势，主图叠加。', how: '价格在均线上=偏多、下方=偏空；多头排列（5>10>20>60）=强势趋势；均线粘合=变盘。', sig: 'MA5上穿MA10=短线金叉；站上MA60=中期转多；跌破=转空。', pit: '震荡市均线反复缠绕，金叉死叉频繁失效——趋势市用均线，震荡市少用。' },
  { name: 'MACD', tag: '趋势', color: '#4f6ef7', what: 'DIF(快线)与DEA(慢线)差离+红绿柱，衡量趋势动能强弱。', how: '零轴上=多头市场、下=空头；柱体放大=动能增强、缩短=动能衰减。', sig: 'DIF上穿DEA=金叉（买）；下穿=死叉（卖）；零轴上金叉更强（A股特色）。', pit: 'MACD滞后于价格（均线类），顶/底背离比金叉死叉更早预警。' },
  { name: 'KDJ', tag: '摆动', color: '#d97706', what: '随机指标（K/D/J三线0-100），衡量超买超卖。', how: 'K<20超卖、K>80超买；金叉死叉配合位置判断。', sig: '超卖区金叉=反弹买点；超买区死叉=回调卖点。', pit: '强势股KDJ会长期钝化在高位（超买不跌），弱市低位钝化——别机械按超买超卖操作。' },
  { name: 'RSI', tag: '摆动', color: '#7c3aed', what: '相对强弱指数（0-100），衡量近期涨跌动能比。', how: 'RSI>70超买、<30超卖；50为多空分界；顶/底背离=趋势反转预警。', sig: '超卖后回升=买入；超买后回落=卖出。', pit: '单边市RSI会钝化；背离需结合价格结构，不能单独当信号。' },
  { name: 'BOLL 布林带', tag: '波动', color: '#059669', what: '中轨=MA20，上下轨=±2倍标准差，衡量波动区间。', how: '贴轨=强势/弱势；带宽收窄=变盘前兆（挤压后爆发）。', sig: '跌破下轨回升=超卖反弹；突破上轨=强势延续。', pit: '"开口"行情沿轨运行会"越轨"——突破上轨不代表马上回落。' },
  { name: 'CCI', tag: '摆动', color: '#ea580c', what: '顺势指标（±100为中心），衡量价格偏离均价幅度。', how: 'CCI>100超买、<-100超卖；从低位上穿+100=强势启动。', sig: '-100上穿=买入；+100下穿=卖出。', pit: 'CCI对单日异常敏感，盘中抖动大，收盘确认更稳。' },
  { name: 'WR 威廉', tag: '摆动', color: '#0d9488', what: '威廉指标（0-100反向），衡量收盘价在周期高低区间位置。', how: 'WR>80超卖、<20超买。', sig: '超卖区上穿=买点；超买区下穿=卖点。', pit: '与KDJ同源（都基于高低区间），两者信号一致才可信。' },
  { name: 'DMI 趋向', tag: '趋势强度', color: '#dc2626', what: '+DI/-DI/ADX三线，衡量趋势方向与强度。', how: 'ADX>25=趋势强；+DI>-DI=多头主导；ADX<20=震荡市。', sig: 'ADX走强+金叉=趋势跟随机会；ADX<20少做趋势。', pit: 'ADX只衡量强度不指示方向，须配合+DI/-DI判断多空。' },
  { name: 'OBV 量能潮', tag: '量能', color: '#4d7c0f', what: '累计成交量（涨加跌减），反映资金进出。', how: 'OBV与价格同向=量价配合；背离=动能衰减。', sig: '价新高OBV不新高=顶背离（卖）；价新低OBV不新低=底背离（买）。', pit: 'OBV是累计值，长期会偏离，看"趋势与背离"而非绝对值。' },
  { name: 'SAR 抛物线', tag: '止损', color: '#6b7280', what: '抛物线止损点（价格上方/下方翻转即变盘）。', how: '价格在SAR上方=多头持有；下方=空头离场。', sig: 'SAR翻转向上=买点；翻转向下=卖点/止损参考。', pit: 'SAR适合趋势跟踪，震荡市频繁翻转被反复打脸——趋势市使用。' },
]

// ═══ 策略密码本（详细版，含触发/买卖/配合） ═══
const strategyDocs = [
  { name: 'MACD金叉死叉', cat: '趋势跟踪', cond: 'DIF上穿DEA=金叉触发买入；下穿=死叉触发卖出。', buy: '金叉（买）', sell: '死叉（卖）', use: '零轴上金叉更可靠；配合成交量放大确认。' },
  { name: 'MA5/20金叉死叉', cat: '趋势跟踪', cond: 'MA5上穿MA20=金叉；下穿=死叉。', buy: '金叉（买）', sell: '死叉（卖）', use: '金叉后回踩不破MA20可加仓；跌破离场。' },
  { name: 'RSI超买超卖', cat: '超买超卖', cond: 'RSI<30超卖后回升 / RSI>70超买后回落。', buy: '超卖回升（买）', sell: '超买回落（卖）', use: '配合KDJ/WR共振；背离时更强。', dep: true, depReason: '独立回测年化为负（-0.07%），且从未进过买/卖点零件测试 TOP3' },
  { name: '布林带突破', cat: '超买超卖', cond: '价格突破BOLL下轨后回升 / 突破上轨。', buy: '突破下轨回升（买）', sell: '突破上轨遇阻（卖）', use: '带宽收窄后突破=爆发；放量突破更可信。' },
  { name: '突破压力位', cat: '突破信号', cond: '放量突破近期高点/平台压力位。', buy: '突破（买）', sell: '跌破平台（卖）', use: '收盘站稳+放量确认；缩量突破警惕假突破。' },
  { name: '均线粘合突破', cat: '突破信号', cond: '多根均线粘合（多空平衡）后向上发散。', buy: '粘合向上发散（买）', sell: '向下发散（卖）', use: '粘合越久突破越强；发散初期介入。' },
  { name: 'MACD背离', cat: '背离信号', cond: '价格新高/新低而MACD不跟随。', buy: '底背离（买）', sell: '顶背离（卖）', use: '背离+结构转折（缠论1买/1卖）共振最可靠。' },
  { name: 'RSI背离', cat: '背离信号', cond: '价格与RSI走势背离。', buy: '底背离（买）', sell: '顶背离（卖）', use: '与MACD背离同时出现=双背离，信号更强。' },
  { name: 'MACD零轴上金叉', cat: 'A股特色', cond: 'MACD在零轴上方DIF上穿DEA。', buy: '零轴上金叉（买）', sell: '零轴下死叉（卖）', use: '多头市场强势确认；零轴下金叉仅反弹不追。', dep: true, depReason: '独立回测年化中位仅 +0.23%（约等于白干），且从未进过买/卖点零件测试 TOP3' },
  { name: '双金叉共振', cat: 'A股特色', cond: 'MACD金叉 + MA金叉同日出现。', buy: '双金叉（买）', sell: '双死叉（卖）', use: '共振信号翻倍可靠；单指标金叉待确认。' },
  { name: '超跌放量反弹', cat: '数据验证', cond: '连续下跌后出现放量长阳。', buy: '反弹启动（买）', sell: '反弹乏力（卖）', use: '放量是核心；无量反弹不追。' },
  { name: '均线偏离修复', cat: '数据验证', cond: '价格偏离MA20过大后回归。', buy: '偏离修复（买）', sell: '高乖离回落（卖）', use: '超跌偏离是反弹机会；追高乖离警惕回落。' },
  { name: '连跌企稳', cat: '数据验证', cond: '连续阴线后收止跌阳线。', buy: '企稳（买）', sell: '再创新低（卖）', use: '企稳阳线确认；缩量止跌更可信。' },
  { name: 'MACD底部反转', cat: '数据验证', cond: 'MACD底部结构抬高（价格未新低）。', buy: '底部反转（买）', sell: '破位（卖）', use: '配合量能放大；结构越久越可靠。' },
  { name: '王者策略 v7.1', cat: '王者策略', cond: '多条件（均线+MACD+量能+形态）共振。', buy: '共振（买）', sell: '共振破坏（卖）', use: '高置信度综合信号，优先关注；配合缠论确认买卖点。' },
]

// DM-121：空态 = 有关键词 且 全部 section 均无命中——原只要关键词非空就显示"没有匹配"，搜到内容时也误报
const filterEmpty = computed(() => !!kw.value && (!vis.value || vis.value.size === 0))

// 搜索关键词表
const SEC_TEXT = {
  indicators: '指标MA均线MACDKDJRSI布林BOLLCCI威廉WRDMI OBV SAR',
  strategies: '策略金叉死叉突破背离超买超卖王者选股建议停用',
  chan: '缠论分型笔线段中枢买卖点1买2买3买背驰图例标记组合',
  chanSignals: '缠论信号1买2买3买1卖2卖3卖背驰顶背驰底背驰分型',
  stockSignals: '选股信号金叉突破背离反弹企稳',
}
const vis = computed(() => {
  if (!kw.value) return null
  const k = kw.value.toLowerCase()
  const hit = new Set()
  for (const s of sections) {
    if ((SEC_TEXT[s.id] || '').toLowerCase().includes(k)) hit.add(s.id)
  }
  return hit
})
const secShow = (id) => cur.value === id && (!vis.value || vis.value.has(id))
</script>

<style scoped>
/* ═══ 密码本布局：左右分栏 ═══ */
.codebook-layout { display: flex; height: calc(100vh - 100px); background: linear-gradient(180deg, #fdfdff, #f6f8fc); }
.cb-sidebar {
  width: 240px; flex-shrink: 0; min-height: 0;
  display: flex; flex-direction: column;
  background: rgba(255,255,255,.9);
  border-right: 1px solid var(--border);
  backdrop-filter: blur(12px) saturate(150%);
}
.cb-hd { display: flex; align-items: center; gap: 10px; padding: 16px 16px 8px; }
.cb-logo { width: 38px; height: 38px; border-radius: 11px; display: flex; align-items: center; justify-content: center; background: linear-gradient(135deg, #4f6ef7, #7c3aed); color: #fff; font-size: 16px; box-shadow: 0 4px 12px rgba(79,110,247,.3); }
.cb-hd-txt { display: flex; flex-direction: column; min-width: 0; }
.cb-title { font-size: 15px; font-weight: 800; color: var(--text); }
.cb-sub { font-size: 10px; color: var(--text3); white-space: nowrap; }
.cb-search { display: flex; align-items: center; gap: 6px; margin: 10px 12px 6px; background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 6px 10px; color: var(--text2); transition: border-color .15s, box-shadow .15s; }
.cb-search:focus-within { border-color: #4f6ef7; box-shadow: 0 0 0 3px rgba(79,110,247,.13); }
.cb-search input { border: none; outline: none; background: none; flex: 1; font-size: 12.5px; min-width: 0; }
.cb-nav { flex: 1; overflow-y: auto; padding: 2px 10px 12px; }
.cb-nav-group { margin-bottom: 12px; }
.cb-nav-group-title { font-size: 10px; font-weight: 800; color: var(--text3); letter-spacing: .08em; padding: 8px 10px 4px; text-transform: uppercase; }
.cb-nav-btn {
  display: flex; align-items: center; gap: 9px; width: 100%;
  padding: 9px 10px; margin-bottom: 3px;
  border: none; border-radius: 9px;
  background: transparent; font-size: 12.5px; color: var(--text2);
  cursor: pointer; text-align: left; position: relative;
  transition: all .14s;
}
.cb-nav-btn i { width: 16px; text-align: center; color: var(--text3); font-size: 12px; }
.cb-nav-btn:hover { background: rgba(79,110,247,.07); color: #4f6ef7; }
.cb-nav-btn:hover i { color: #4f6ef7; }
.cb-nav-btn.active { background: linear-gradient(135deg, rgba(79,110,247,.15), rgba(124,58,237,.10)); color: #4f6ef7; font-weight: 700; }
.cb-nav-btn.active i { color: #4f6ef7; }
.cb-nav-btn.active::before { content: ''; position: absolute; left: -10px; top: 50%; transform: translateY(-50%); width: 3px; height: 22px; border-radius: 3px; background: linear-gradient(180deg, #4f6ef7, #7c3aed); }
.cb-nav-label { flex: 1; }
.cb-nav-count { font-size: 9.5px; color: var(--text3); background: var(--bg); border-radius: 8px; padding: 1px 7px; }
.cb-foot { padding: 10px 14px; font-size: 10px; color: var(--text3); border-top: 1px dashed var(--border); display: flex; align-items: center; gap: 6px; }

/* ═══ 右侧内容 ═══ */
.cb-main { flex: 1; min-width: 0; overflow-y: auto; padding: 20px 26px 50px; }
.cb-sec-hd { margin-bottom: 16px; }
.cb-sec-hd h3 { font-size: 17px; font-weight: 800; margin: 0 0 4px; display: flex; align-items: center; gap: 9px; }
.cb-sec-hd h3 i { color: #4f6ef7; }
.cb-sec-desc { font-size: 11.5px; color: var(--text3); }

/* 密码本卡片 */
.cb-card { background: #fff; border: 1px solid var(--border); border-left: 3px solid var(--acc, #4f6ef7); border-radius: 12px; padding: 14px 16px; margin-bottom: 12px; box-shadow: 0 1px 4px rgba(15,23,42,.04); transition: box-shadow .15s, transform .15s; }
.cb-card:hover { box-shadow: 0 6px 20px rgba(79,110,247,.10); transform: translateY(-1px); }
.cb-card-hd { display: flex; align-items: center; gap: 8px; margin-bottom: 10px; }
.cb-card-name { font-size: 14px; font-weight: 800; color: var(--text); }
.cb-card-name i { color: #4f6ef7; margin-right: 4px; }
.cb-tag { font-size: 10px; font-weight: 700; color: #4f6ef7; background: rgba(79,110,247,.1); border: 1px solid rgba(79,110,247,.22); border-radius: 8px; padding: 1px 8px; }
/* T86：密码本「建议停用」角标 —— 与 K线页 KlineSmartPanel `.strategy-dep-badge` 同款配色/语义（纯前端条件渲染，可逆） */
.cb-dep-badge { font-size: 10px; font-weight: 700; color: #b45309; background: rgba(217,119,6,.12); border: 1px solid rgba(217,119,6,.3); border-radius: 8px; padding: 1px 8px; margin-left: auto; cursor: help; white-space: nowrap; }
.cb-dep-v { color: #b45309; }
.cb-rows { display: flex; flex-direction: column; gap: 6px; }
.cb-row { display: flex; gap: 10px; font-size: 12.5px; line-height: 1.7; }
.cb-k { flex-shrink: 0; width: 62px; font-weight: 700; color: var(--text3); font-size: 11.5px; padding-top: 1px; }
.cb-v { flex: 1; color: var(--text2); }
.cb-buy { color: #dc2626; font-weight: 600; }
.cb-sell { color: #16a34a; font-weight: 600; }
.cb-pit { color: #b45309; }
.cb-strength { font-size: 10.5px; font-weight: 700; border-radius: 8px; padding: 1px 8px; }
.cb-tip { background: rgba(245,158,11,.08); border: 1px solid rgba(245,158,11,.25); border-radius: 10px; padding: 9px 13px; font-size: 12px; color: #b45309; margin-top: 10px; line-height: 1.7; }
.cb-tip i { margin-right: 4px; }
.cb-empty { padding: 60px; text-align: center; color: var(--text3); }

/* 缠论专用 */
.cb-feature { border-left: 3px solid #7c3aed; }
.cb-chain { display: flex; align-items: center; flex-wrap: wrap; gap: 8px; font-size: 12px; color: var(--text3); }
.cb-chain-item { display: inline-flex; flex-direction: column; background: var(--bg); border: 1px solid var(--border); border-radius: 9px; padding: 6px 12px; }
.cb-chain-item b { color: var(--text); font-size: 12.5px; }
.cb-chain i { color: #7c3aed; }
.cb-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.cb-table th, .cb-table td { border: 1px solid var(--border); padding: 9px 12px; text-align: left; vertical-align: top; line-height: 1.65; }
.cb-table th { background: #f8f9ff; font-size: 11.5px; }
.cb-table td:first-child { white-space: nowrap; font-weight: 600; }
.cb-combo { display: flex; gap: 12px; align-items: flex-start; padding: 10px 0; border-bottom: 1px dashed #eef0f4; }
.cb-combo:last-child { border-bottom: none; }
.cb-combo-tag { flex-shrink: 0; font-size: 11.5px; font-weight: 800; color: #7c3aed; background: rgba(124,58,237,.1); border: 1px solid rgba(124,58,237,.25); border-radius: 9px; padding: 3px 10px; margin-top: 1px; }
.cb-combo-txt { flex: 1; }
.cb-combo-signal { font-size: 12.5px; font-weight: 800; color: var(--text); }
.cb-combo-why { font-size: 12px; color: var(--text2); margin-top: 2px; line-height: 1.65; }

/* 图例色块 */
.fx-chip { display: inline-flex; align-items: center; justify-content: center; width: 22px; height: 22px; border-radius: 50%; font-size: 10px; font-weight: 800; color: #fff; margin-right: 4px; vertical-align: middle; }
.fx-top { background: #f97316; }
.fx-bottom { background: #06b6d4; }
.legend-line { display: inline-block; width: 26px; height: 3px; border-radius: 2px; vertical-align: middle; margin-right: 5px; }
.legend-rect { display: inline-block; width: 30px; height: 14px; border: 1.5px solid; border-radius: 3px; vertical-align: middle; margin-right: 5px; }
.sig-buy { color: #dc2626; font-weight: 800; }
.sig-sell { color: #16a34a; font-weight: 800; }
.bc-chip { display: inline-block; font-size: 10px; font-weight: 700; border-radius: 6px; padding: 1px 7px; margin-right: 4px; }
.bc-top { color: #d97706; background: rgba(217,119,6,.12); }
.bc-bottom { color: #9333ea; background: rgba(147,51,234,.12); }

/* 移动端 */
@media (max-width: 640px) {
  .codebook-layout { flex-direction: column; height: auto; }
  .cb-sidebar { width: 100%; border-right: none; border-bottom: 1px solid var(--border); max-height: 44vh; }
  .cb-nav { display: flex; overflow-x: auto; }
  .cb-nav-group { flex-shrink: 0; }
  .cb-nav-btn.active::before { display: none; }
  .cb-main { padding: 14px 14px 30px; }
  .cb-foot { display: none; }
}
</style>

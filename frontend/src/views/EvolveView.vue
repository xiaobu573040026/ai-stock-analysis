<template>
  <div class="evolve-layout">
    <!-- 左：输入参数 -->
    <div class="evolve-side">
      <div class="side-head">
        <div class="side-title"><i class="fas fa-dna"></i> 策略进化</div>
      </div>

      <div class="side-block">
        <div class="code-row">
          <input v-model="code" class="code-inp" placeholder="输入股票代码，如 600036" maxlength="8" :disabled="running"
                 @keyup.enter="onPreview" @input="preview = null" />
          <button class="btn-run" @click="run" :disabled="running || !validCode">
            <i class="fas" :class="running ? 'fa-spinner fa-spin' : 'fa-play'"></i>
            {{ running ? '分析中' : '开始分析' }}
          </button>
        </div>
        <div class="fld-hint" :class="preview ? (preview.enough ? 'ok' : 'warn') : 'dim'">
          <template v-if="preview">{{ preview.message }}<template v-if="!preview.failed"> · {{ qualityLabel(preview.quality) }}<template v-if="!preview.enough">，勾选下方自动补齐</template></template></template>
          <template v-else>支持 600036 / sh600036</template>
        </div>
        <div class="fld-hint chan" v-if="preview && preview.chan && preview.chan.total">
          缠论买卖点 {{ preview.chan.total }} 个（买 {{ preview.chan.buy }} / 卖 {{ preview.chan.sell }}）
        </div>
      </div>

      <div class="param-tabs">
        <button :class="{ on: activeParam === 'search' }" @click="activeParam = 'search'" :disabled="running">搜索强度</button>
        <button :class="{ on: activeParam === 'folds' }" @click="activeParam = 'folds'" :disabled="running">折数</button>
        <button :class="{ on: activeParam === 'slippage' }" @click="activeParam = 'slippage'" :disabled="running">滑点</button>
      </div>
      <div class="param-body">
      <div v-show="activeParam === 'search'">
        <div class="seg">
          <button v-for="h in searchHints" :key="h.v" :class="{ on: params.search === h.v }" :disabled="running"
                  @click="setParam('search', h.v)" :title="h.desc">{{ h.label }}</button>
        </div>
        <div class="fld-hint dim" v-if="currentHint">{{ currentHint }}</div>
      </div>

      <div v-show="activeParam === 'folds'">
        <div class="seg">
          <button v-for="n in [2,3,4,5]" :key="n" :class="{ on: params.folds === n }" :disabled="running"
                  @click="setParam('folds', n)">{{ n }} 折</button>
        </div>
        <!-- T90/T96/T97：口径说明（原「2 折快、5 折稳」与实测不符）。6 标的 × 2/3/4/5/8 折实测
             （T13 确定性修复后复验 + T97 补入 4 折）：区分度 2/3 折最好（3 档），4/5/8 折降到 2 档。
             ⚠️「与跨折共识一致率」对投票集敏感——同一批数据把 4 折并入后，2/3 折从 1.00 掉到 0.83、
             4/5/8 反而升到 1.00（600652 的 wash/weak 在 {2,3}vs{4,5,8} 分布、加一折即改众数 tie-break）
             → 该指标不足以给折数排序，故文案改挂**对投票集稳健**的「区分度」。折数越多每段越短、
             结论越敏感、耗时越长（实测均耗时 2→8 折 14.6s→18.7s）。与 T89 首屏 fold_note 互补。 -->
        <div class="fld-hint dim">把历史切成几段做样本外验证。默认 3 折区分度最好；折数越多每段越短、越慢</div>
      </div>

      <div v-show="activeParam === 'slippage'">
        <div class="seg">
          <button v-for="s in [{v:1,l:'正常'},{v:2,l:'加倍'},{v:4,l:'四倍'}]" :key="s.v"
                  :class="{ on: params.slippage_mult === s.v }" :disabled="running"
                  @click="setParam('slippage_mult', s.v)">{{ s.l }}</button>
        </div>
        <!-- T2d：滑点与「搜索强度/验证折数」一样是常改参数，但唯独它没有说明文字 ——
             三块并列时视觉不齐，用户也不知道该选哪档。补一句白话（触屏 title 看不到）。 -->
        <div class="fld-hint dim">按 A股实际费率；调高看「更保守情形」下的表现</div>
      </div>

      </div>
      <div class="side-block">
        <label class="ck"><input type="checkbox" v-model="params.auto_fetch" /><span>数据不足时自动补齐</span></label>
      </div>

      <!-- DM-131：策略池与成本模型实况（来自 /api/evolve/options，非硬编码） -->
      <!-- DM-149 修正误解：这里原来只是一排标签，缠论还被高亮成蓝紫色，
           看起来像"已选中缠论 / 需要自己挑"。实际是【只读展示】——
           系统自动使用全部策略搜索，用户不需要也不能在这里选。
           现在加一行明确说明，并把缠论改成中性标记（不再是"选中感"高亮）。 -->
      <div class="side-block" v-if="poolNames.length">
        <label class="fld-label">策略池（{{ poolItems.length }} 个 · 搜索用 {{ searchCount }} 个）</label>
        <div class="pool" v-show="poolOpen">
          <!-- DM-869：同源成员照常展示（用户仍可单独回测），但不重复计入组合搜索，
               标签弱化 + 右上角「同」角标，鼠标悬停给出口径原因。 -->
          <span v-for="it in poolItems" :key="it.id" class="pool-tag"
                :class="{ chan: it.isChan, dup: it.dup }"
                :title="it.tip">{{ it.label }}<i v-if="it.isChan" class="pool-spec">特</i><i v-else-if="it.dup" class="pool-spec pool-spec-dup">同</i></span>
        </div>
        <button class="pool-toggle" @click="poolOpen = !poolOpen">
          {{ poolOpen ? '收起' : '展开' }}策略池 · 引擎自动搜索全部，无需选择
          <i class="fas" :class="poolOpen ? 'fa-chevron-up' : 'fa-chevron-down'"></i>
        </button>
      </div>

      
    </div>

    <!-- 右：报告 -->
    <div class="evolve-main">
      <!-- DM-131：完成后不再显示"正在分析"+100% 进度条（语义错误：已经跑完了还在说"正在"）。
           原条件 v-if="running || taskLog.length" 会因 taskLog 残留而永久挂着进度面板。
           现在：running 时显示进度；已出结果时把日志收成一行可展开的"本次轨迹"，信息不丢。 -->
      <div class="panel" v-if="running || (taskLog.length && !result && !error && !stopNote)">
        <div class="pnl-row">
          <span class="pnl-title">正在分析 {{ runCode || currentCode }}</span>
          <span class="pnl-right">
            <span class="pnl-num">{{ progress }}% · {{ elapsed }}s</span>
            <!-- T73：运行中给出「停止」入口 —— 原实现运行期只能干等/刷新（长任务 search=1.0 可达 30s+） -->
            <button v-if="running" class="pnl-stop" type="button" @click="stop"
                    title="停止等待本次分析（后台计算可能仍在收尾）">
              <i class="fas fa-stop"></i> 停止
            </button>
          </span>
        </div>
        <div class="pbar"><div class="pbar-in" :style="{ width: progress + '%' }"></div></div>
        <div class="plog" ref="logBox">
          <div v-for="(l, i) in taskLog" :key="i" class="plog-l">{{ l.msg }}</div>
        </div>
      </div>

      <!-- T73：停止后的中性提示（后台可能仍在收尾，不谎称"已完成"、不谎称"已彻底终止"） -->
      <div class="panel stop-hint" v-if="!running && stopNote && !result && !error">
        <i class="fas fa-circle-info"></i> {{ stopNote }}
        <button class="stop-rerun" type="button" @click="run" :disabled="!validCode">重新分析</button>
      </div>

      <div class="pnl-done" v-if="!running && result && taskLog.length">
        <span class="pnl-done-t">运行 {{ elapsed }}s · {{ taskLog.length }} 步</span>
        <button class="pnl-done-b" @click="showLog = !showLog">{{ showLog ? '收起轨迹' : '查看轨迹' }}</button>
        <div class="plog" v-if="showLog">
          <div v-for="(l, i) in taskLog" :key="i" class="plog-l">{{ l.msg }}</div>
        </div>
      </div>

      <div class="panel panel-err" v-if="error">
        <span><i class="fas fa-circle-exclamation"></i> {{ error }}</span>
        <button class="err-retry" @click="run" :disabled="running || !validCode">
          <i class="fas fa-rotate-right"></i> 重试
        </button>
      </div>

      <div class="panel panel-empty" v-if="!running && !result && !error && !stopNote">
        <div class="empty-hero">
          <div class="empty-ico-wrap"><i class="fas fa-microscope empty-ico"></i></div>
          <div class="empty-t">给这只股票做一次「策略体检」</div>
          <div class="empty-s">自动搜索最优策略配方，用没参与训练的历史验证真实水平</div>
        </div>
        <div class="empty-steps">
          <div class="step"><i class="fas fa-magnifying-glass"></i><div class="step-txt"><b>搜索配方</b><span>从 {{ poolNames.length || 28 }} 个策略里找该股最优组合</span></div></div>
          <div class="step"><i class="fas fa-chart-line"></i><div class="step-txt"><b>模拟交易</b><span>按 A股真实费率回放历史每一天</span></div></div>
          <div class="step"><i class="fas fa-list-check"></i><div class="step-txt"><b>诚实验证</b><span>只用没训练过的年份考试</span></div></div>
          <div class="step"><i class="fas fa-scale-balanced"></i><div class="step-txt"><b>给出结论</b><span>适不适合用缠论做T，一目了然</span></div></div>
        </div>
      </div>

      <div class="panel stale-hint" v-if="result && !result.error && !running && validCode && currentCode !== resultCode">
        <i class="fas fa-triangle-exclamation"></i>
        下方报表属于「{{ resultCode }}」；当前输入为「{{ currentCode }}」——点「开始分析」更新
      </div>

      <template v-if="result && !result.error">
        <!-- T74：人话版摘要（首屏顶部）—— 结论大字 → 数字卡片 → 风险 → 一句建议。
             plain_summary 由后端与结论**同源**派生（level 直接取自 verdict_v2.level），
             因此不是"第二个结论"，DM-156「两个结论打架」的风险不存在 ——
             它只是把同一结论翻译成人话。工程版细节（审计证据/配方/基准）默认折叠在下方。 -->
        <div v-if="result.plain_summary" class="panel ps"
             :class="'ps-' + (result.plain_summary.level || 'red')">
          <div class="ps-head">
            <span class="ps-dot">{{ v2Icon(result.plain_summary.level) }}</span>
            <div class="ps-headtext">
              <div class="ps-tag">一句话结论</div>
              <div class="ps-one">{{ result.plain_summary.headline }}</div>
            </div>
          </div>

          <!-- T76：致命项硬信号 —— 工程版默认折叠，但"这些不过，结论作废"必须留在首屏。
               blockers 由后端与结论同源派生（= verdict_v2.p0_fail），此处仅展示，不做二次判定。 -->
          <div v-if="result.plain_summary.blockers && result.plain_summary.blockers.length"
               class="ps-block">
            <i class="fas fa-triangle-exclamation"></i>
            <b>{{ result.plain_summary.blockers.length }} 项致命审计未通过</b>（这些不过，结论作废）：
            <span class="ps-block-items">{{ result.plain_summary.blockers.map(plainTerm).join('、') }}</span>
          </div>

          <!-- T178：行动项上移 —— T159 实测 375 手机上「怎么办」排在最末（距顶 1.56 屏），
               用户得先滚过一屏数字与风险才知道该干什么。这里把「怎么办」提到「结论 + 致命项」之后：
               先给"结论作不作废"，再给"那我该怎么办"，明细（配方状态 / 数字卡 / 风险 / 披露）随后。
               文案与后端 `plain_summary.advice` 同源、此处仅调整渲染位置，不做二次判定（DM-156）。 -->
          <div v-if="result.plain_summary.advice" class="ps-advice">
            <i class="fas fa-arrow-right"></i> <b>怎么办：</b>{{ result.plain_summary.advice }}
          </div>

          <!-- T77：配方状态行 —— 工程版折叠后，lifecycle（四态 + 趋势 delta）会被藏进工程版；
               这里把"现在该不该用 + 在变好还是变差"留在首屏。lifecycle 由后端与结论同源透传
               （= rep.lifecycle），此处仅展示，不做二次判定（DM-156）。 -->
          <div v-if="result.plain_summary.lifecycle && result.plain_summary.lifecycle.label"
               class="ps-life">
            <span class="ps-life-tag">配方状态</span>
            <span class="ps-life-label">{{ result.plain_summary.lifecycle.label }}</span>
            <span class="ps-life-trend" v-if="result.plain_summary.lifecycle.direction">
              {{ result.plain_summary.lifecycle.direction }}
              <template v-if="result.plain_summary.lifecycle.delta_score !== null && result.plain_summary.lifecycle.delta_score !== undefined">
                （较上次 {{ result.plain_summary.lifecycle.delta_score > 0 ? '+' : '' }}{{ result.plain_summary.lifecycle.delta_score.toFixed(1) }} 分）
              </template>
            </span>
          </div>

          <!-- T89：折数敏感性稳定性提示 —— 工程版折叠后，"结论基于几折"被藏进工程版；
               T65 实测只换折数就会改变分级/DSR → 把这条提醒留在首屏结论处。
               fold_note 由后端与结论同源派生（复用 rep.reproducibility.n_folds），
               此处仅展示，不做二次判定（DM-156）。 -->
          <div v-if="result.plain_summary.fold_note" class="ps-fold">
            <i class="fas fa-circle-info"></i>
            {{ result.plain_summary.fold_note }}
          </div>

          <div v-if="result.plain_summary.key_numbers && result.plain_summary.key_numbers.length"
               class="ps-nums">
            <div v-for="(kn, i) in result.plain_summary.key_numbers" :key="i" :class="['ps-num', { minor: i >= 3 }]">
              <div class="ps-num-label">{{ kn.label }}</div>
              <div class="ps-num-value">{{ kn.value }}</div>
              <div class="ps-num-plain">{{ kn.plain }}</div>
            </div>
          </div>

          <div v-if="result.plain_summary.risks && result.plain_summary.risks.length" class="ps-risks">
            <div class="ps-sec-t"><i class="fas fa-triangle-exclamation"></i> 要当心的</div>
            <ul><li v-for="(rk, i) in result.plain_summary.risks" :key="i">{{ rk }}</li></ul>
          </div>

          <!-- T138：成交口径披露上首屏 —— T137 已把「未建模单日成交量上限」写进
               工程版「可执行性」卡与人话版文本，但首屏摘要面板看不到。exec_note 由后端与
               结论同源透传（= EXEC_DISCLOSURE + EXEC_CAPACITY_HINT，不做二次判定 → DM-156）；
               此处仅展示，v-if 非空即渲染。（DM-210：新增前端读字段 → fixture 已重算派生） -->
          <div v-if="result.plain_summary.exec_note" class="ps-exec">
            <i class="fas fa-circle-info"></i>
            <span>{{ result.plain_summary.exec_note }}</span>
          </div>
        </div>

        <!-- T74：工程版报告折叠开关 —— 仅当存在人话版摘要时出现
             （旧报告无 plain_summary → engVisible 恒真，整体平铺，行为不变） -->
        <div v-if="result.plain_summary" class="eng-bar">
          <span class="eng-bar-t"><i class="fas fa-microscope"></i> 工程版报告（策略配方 · 审计证据 · 基准对照）</span>
          <button class="eng-bar-b" @click="showEng = !showEng">
            <i class="fas" :class="showEng ? 'fa-chevron-up' : 'fa-chevron-down'"></i>
            {{ showEng ? '收起' : '展开' }}
          </button>
        </div>

        <div v-show="engVisible">
        <!-- DM-160：配方生命周期状态 —— 最顶，一个词回答"现在该不该用" -->
        <div v-if="result.lifecycle" class="panel lc" :class="'lc-' + result.lifecycle.state">
          <div class="lc-head">
            <span class="lc-label">{{ result.lifecycle.label }}</span>
            <!-- T69：与 plain_summary.key_numbers「值不值得信」的 "N / 100" 口径统一。
                 原写法在同一份报告里对同一数字给出两种格式（首屏 "25 / 100"、工程版 "25"），
                 用户无从判断满分是多少。score 为 None（confidence 缺失）时不补单位。 -->
            <span class="lc-score">可信度 {{ result.lifecycle.score }}<template v-if="typeof result.lifecycle.score === 'number'"> / 100</template></span>
            <span class="lc-trend" v-if="result.lifecycle.trend">
              {{ result.lifecycle.trend.direction }}
              <!-- T69：与 plain_summary 同一路径的双重判空对齐 —— 原仅判 !== null，
                   trend.delta_score 键缺失（旧存档报告）时会落到 undefined.toFixed 抛错。 -->
              <template v-if="result.lifecycle.trend.delta_score !== null && result.lifecycle.trend.delta_score !== undefined">
                （{{ result.lifecycle.trend.delta_score > 0 ? '+' : ''
                }}{{ result.lifecycle.trend.delta_score.toFixed(1) }} 分）
              </template>
            </span>
            <span class="lc-hist" v-if="result.lifecycle.history_n > 1">
              历史 {{ result.lifecycle.history_n }} 次
            </span>
          </div>
          <ul class="lc-why" v-if="result.lifecycle.reasons && result.lifecycle.reasons.length">
            <!-- T69：原 slice(0, 3) 会静默丢弃第 4 条 —— 后端 failed 态恒为「1 条状态 + 3 条 caveat」=4 条
                 （lifecycle.py:143-145），第 4 条恰是 DSR 等 P0 原因；后端 format_lifecycle 全量渲染，
                 前端也全量渲染，去掉与后端重复的多余截断。 -->
            <li v-for="(r, i) in result.lifecycle.reasons" :key="i">{{ r }}</li>
          </ul>
          <div class="lc-act" v-if="result.lifecycle.actions && result.lifecycle.actions.length">
            <div v-for="(a, i) in result.lifecycle.actions.slice(0, 3)" :key="i">
              <i class="fas fa-arrow-right"></i> {{ a }}
            </div>
          </div>
        </div>

        <!-- DM-147 V2 结论区：30 秒读懂。放在最顶，红黄绿灯 + 致命项 + 下一步 -->
        <div v-if="result.verdict_v2" class="panel v2-verdict" :class="'v2-' + result.verdict_v2.level">
          <div class="v2-head">
            <span class="v2-dot">{{ v2Icon(result.verdict_v2.level) }}</span>
            <div class="v2-headtext">
              <div class="v2-label">{{ v2Label(result.verdict_v2.level) }}</div>
              <div class="v2-one">{{ result.verdict_v2.verdict }}</div>
            </div>
            <button class="v2-gloss-btn" @click="showGloss = !showGloss">
              <i class="fas fa-book"></i> 术语表
            </button>
          </div>

          <div v-if="result.verdict_v2.p0_fail && result.verdict_v2.p0_fail.length"
               class="v2-p0">
            <i class="fas fa-triangle-exclamation"></i>
            <b>{{ result.verdict_v2.p0_fail.length }} 项致命审计未通过</b>（这些不过，结论作废）：
            <span class="v2-p0-items">{{ result.verdict_v2.p0_fail.join('、') }}</span>
          </div>

          <ul v-if="result.verdict_v2.why && result.verdict_v2.why.length" class="v2-why">
            <li v-for="(w, i) in result.verdict_v2.why" :key="i">{{ w }}</li>
          </ul>

          <!-- DM-156：最该拿走的一条 —— 这套配方的价值来自哪一部分 -->
          <div v-if="result.verdict_v2.value_source" class="v2-value">
            <i class="fas fa-lightbulb"></i>
            <span><b>这套配方值在哪：</b>{{ result.verdict_v2.value_source }}</span>
          </div>

          <div v-if="result.verdict_v2.action" class="v2-action">
            <i class="fas fa-arrow-right"></i> <b>那能用它做什么：</b>{{ result.verdict_v2.action }}
          </div>
        </div>

        <!-- DM-147 V2 审计卡片：按 P0/P1/P2 分组，每张卡带人话解释 -->
        <div v-if="result.rigor_cards && result.rigor_cards.length" class="panel">
          <div class="pnl-title mb">
            <i class="fas fa-list-check"></i> 关键审计（按是否致命排序，P0 不过就不用往下看）
            <button class="v2-gloss-btn inline" @click="showDetail = !showDetail">
              <i class="fas" :class="showDetail ? 'fa-chevron-up' : 'fa-chevron-down'"></i>
              {{ showDetail ? '收起证据' : '展开证据' }}
            </button>
          </div>
          <div v-for="lv in ['P0', 'P1', 'P2']" :key="lv" class="v2-tier">
            <template v-if="result.rigor_cards.filter(c => c.level === lv).length">
              <div class="v2-tier-h" :class="'t-' + lv">
                {{ lv }} {{ lv === 'P0' ? '致命项（不过则结论作废）'
                                    : (lv === 'P1' ? '重要项（削弱可信度）' : '参考项（不改变结论）') }}
                <!-- DM-156：P2 是"只记录事实、不做判定"的层级，
                     显示"0 未过 / 2"会让人误以为两项都通过了。
                     改成明确说明。 -->
                <span class="v2-tier-n" v-if="lv === 'P2'">仅记录，不做判定</span>
                <span class="v2-tier-n" v-else>
                  {{ result.rigor_cards.filter(c => c.level === lv && c.passed === false).length }} 未过 /
                  {{ result.rigor_cards.filter(c => c.level === lv).length }}
                </span>
              </div>
              <div class="v2-card" v-for="(c, i) in result.rigor_cards.filter(x => x.level === lv)"
                   :key="lv + i" :class="{ fail: c.passed === false, pass: c.passed === true }">
                <div class="v2-card-t">
                  <span class="v2-card-mark">{{ c.passed === null ? '' : (c.passed ? '✅' : '❌') }}</span>
                  {{ c.title }}
                </div>
                <pre v-if="showDetail" class="v2-card-d">{{ c.detail }}</pre>
              </div>
            </template>
          </div>
          <div v-if="!showDetail" class="v2-hint">
            <i class="fas fa-hand-pointer"></i> 点「展开证据」看每项的详细解释（讲人话，不用懂统计术语）
          </div>
        </div>

        <!-- T132：体检补充说明 —— confidence.caveats（T69 盘点 P5）
             这 8 条是「关键审计」卡片之外的可操作提示（如"安慰剂只换 60 次·建议 ≥200"、
             "OOS 只有 3 折"、"Embargo 已避开末尾强平"），原先只在 lifecycle.reasons 里
             间接露出前 3 条，其余用户完全看不到。这里同源透传后端 `confidence.caveats`、
             逐条展示，不做二次判定（DM-156：不改变结论，只把证据补全）。 -->
        <div class="panel"
             v-if="result.confidence && Array.isArray(result.confidence.caveats) && result.confidence.caveats.length">
          <div class="pnl-title mb">
            <i class="fas fa-notes-medical"></i> 体检补充说明（{{ result.confidence.caveats.length }} 条）
          </div>
          <!-- T132②：CPCV 未纳入 —— 单独点名（DM-258：跑不跑 CPCV 会改变结论可信度 level，
               而 rigor_cards 9 张里没有 CPCV 卡，用户无从得知）。源= confidence.cpcv_included
               布尔字段，仅 false 时显示；仅做事实陈述，不重算结论。 -->
          <div v-if="result.confidence.cpcv_included === false" class="cf-cpcv">
            <i class="fas fa-circle-info"></i>
            本次<b>未跑 CPCV</b>（换各种时间切法的稳健性没测）—— <b>跑不跑会改变结论可信度</b>，建议补跑
          </div>
          <ul class="cf-list">
            <li v-for="(cv, i) in result.confidence.caveats" :key="i">{{ cv }}</li>
          </ul>
          <div class="fld-hint dim mt">这些是审计卡之外的补充提示 —— 帮你知道「这份结论还差什么才算硬」</div>
        </div>

        <!-- DM-147 术语对照表：看不懂的词都在这 -->
        <div v-if="showGloss" class="panel">
          <div class="pnl-title mb"><i class="fas fa-book"></i> 术语对照表</div>
          <div class="v2-gloss">
            <div v-for="(d, k) in GLOSSARY" :key="k" class="v2-gloss-row">
              <div class="v2-gloss-t">{{ k }}</div>
              <div class="v2-gloss-d">{{ d }}</div>
            </div>
          </div>
        </div>

        <!-- DM-156：这里原本是 V1 结论面板（grade + headline + reasons），
             与顶部 V2 结论面板说的是同一件事，只是措辞不同 ——
             结果是同一份报告出现两个结论（"🔴 不要用" 与 "○ 勉强可用"），
             用户反馈"表述冲突、像一堆堆叠的报告"。
             V1 的信息已经全部被覆盖：
               · 结论 → V2 面板的红黄绿灯
               · 依据 → V2 面板的"为什么"
               · 归因 → 下方"策略配方"面板
             故整块删除，不再重复。 -->

        <!-- DM-157：零件诊断 —— 回答"哪个零件不能用、换成什么" -->
        <div class="panel" v-if="result.component_audit && !result.component_audit.error
                                && result.component_audit.baseline !== undefined">
          <div class="pnl-title mb">
            <i class="fas fa-screwdriver-wrench"></i> 零件诊断 —— 哪个零件拖后腿、换成什么
          </div>
          <div class="ca-base">
            当前配方年化 <b>{{ pct(result.component_audit.baseline) }}</b>
            <span class="dim">（诊断区间 {{ result.component_audit.baseline_trades }} 笔交易）</span>
          </div>
          <div v-if="result.component_audit.note" class="ca-note">
            <i class="fas fa-triangle-exclamation"></i> {{ result.component_audit.note }}
          </div>
          <table class="ca-tbl">
            <thead><tr><th>零件</th><th class="num">最多能改善</th><th>换成什么</th><th>试了几个</th></tr></thead>
            <tbody>
              <tr v-for="k in ['buy','sell','exit']" :key="k"
                  v-if="result.component_audit.importance
                        && result.component_audit.importance[k]
                        && result.component_audit.importance[k].best !== null">
                <td>{{ {buy:'买点策略', sell:'卖点策略', exit:'出场参数'}[k] }}</td>
                <td class="num" :class="result.component_audit.importance[k].best > 0 ? 'up' : 'dim'">
                  {{ pct(result.component_audit.importance[k].best) }}
                </td>
                <td>
                  {{ result.component_audit.importance[k].best_label }}
                  <span v-if="result.component_audit.bottleneck === k" class="ca-tag">瓶颈</span>
                </td>
                <td class="dim">{{ result.component_audit.importance[k].n }} 个</td>
              </tr>
            </tbody>
          </table>
          <ul class="ca-sug">
            <li v-for="(s, i) in (result.component_audit.suggestions || [])" :key="i">{{ s }}</li>
          </ul>
        </div>

        <div class="panel">
          <div class="pnl-title mb"><i class="fas fa-prescription-bottle-medical"></i> 策略配方</div>
          <div class="combo-box">{{ result.benchmark.combo }}</div>
          <div class="attr" :class="{ bad: result.benchmark.attribution.signal_edge <= 0 }">
            <i class="fas fa-magnifying-glass"></i>
            <span>买点贡献 <b>{{ pct(result.benchmark.attribution.signal_edge) }}</b>，
            风控贡献 <b>{{ pct(result.benchmark.attribution.passive_avg_excess) }}</b>
            —— {{ result.benchmark.attribution.verdict }}</span>
          </div>
        </div>

        <div class="panel">
          <div class="pnl-title mb"><i class="fas fa-graduation-cap"></i> 诚实验证（训练段找配方 → 测试段考试）</div>
          <table class="tbl">
            <thead><tr>
              <th style="width:44px">折</th><th>测试区间（未参与训练）</th>
              <th class="num" style="width:108px">训练表现（年化）</th>
              <th class="num" style="width:108px">考试表现（年化）</th>
              <th class="num" style="width:108px">买入持有（年化）</th>
              <th class="num" style="width:104px">超额（年化）</th></tr></thead>
            <tbody>
              <tr v-for="f in result.folds" :key="f.fold">
                <td class="ctr">{{ f.fold }}</td>
                <td class="mono">{{ f.test_range[0] }} ~ {{ f.test_range[1] }}</td>
                <td class="num dim">{{ pct(f.is_train_return) }}</td>
                <td class="num strong" :class="f.oos_return > 0 ? 'up' : 'down'">{{ pct(f.oos_return) }}</td>
                <td class="num">{{ pct(f.oos_bh_return) }}</td>
                <td class="num strong" :class="f.excess > 0 ? 'up' : 'down'">{{ pct(f.excess) }}</td>
              </tr>
            </tbody>
          </table>
          <div class="fld-hint dim mt">「训练表现」专门挑该区间最优，不具参考价值；只有「考试表现」和「超额」有意义</div>
        </div>

        <div class="panel">
          <div class="pnl-title mb"><i class="fas fa-balance-scale"></i> 多基准对照</div>
          <table class="tbl">
            <thead><tr>
              <th style="width:130px">方案</th>
              <th class="num" style="width:84px">年化</th>
              <th class="num" style="width:92px">最大回撤</th>
              <th class="num" style="width:72px">夏普</th>
              <th class="num" style="width:60px">次数</th>
              <th class="num" style="width:72px">胜率</th>
              <th class="num" style="width:88px">均持仓(天)</th>
              <th>说明</th></tr></thead>
            <tbody>
              <tr class="row-best">
                <td><b>寻优结果</b></td>
                <td class="num strong" :class="result.benchmark.combo_result.return > 0 ? 'up' : 'down'">{{ pct(result.benchmark.combo_result.return) }}</td>
                <td class="num">{{ pct(result.benchmark.combo_result.drawdown) }}</td>
                <td class="num">{{ num(result.benchmark.combo_result.sharpe) }}</td>
                <td class="num">{{ result.benchmark.combo_result.trades }}</td>
                <td class="num">{{ pct(result.benchmark.combo_result.win_rate) }}</td>
                <td class="num">{{ num(result.benchmark.combo_result.avg_hold_days) }}</td>
                <td class="note-col">系统搜索出的配方</td>
              </tr>
              <tr v-for="b in result.benchmark.benchmarks" :key="b.name">
                <td>{{ b.name }}</td>
                <td class="num" :class="b.return > 0 ? 'up' : 'down'">{{ pct(b.return) }}</td>
                <td class="num">{{ pct(b.drawdown) }}</td>
                <td class="num">{{ num(b.sharpe) }}</td>
                <td class="num">{{ b.trades }}</td>
                <td class="num">{{ pct(b.win_rate) }}</td>
                <td class="num">{{ num(b.avg_hold_days) }}</td>
                <td class="note-col">{{ b.note }}</td>
              </tr>
            </tbody>
          </table>
          <div class="fld-hint dim mt">必须和「空仓不动」「满仓+仅止损」比 —— 它们不择时只靠风控。跑不赢说明好成绩来自躲过下跌</div>
        </div>

        <div class="panel">
          <div class="pnl-title mb"><i class="fas fa-coins"></i> 成本与数据</div>
          <div class="kv-row">
            <span class="kv-i">佣金 {{ wan(result.cost_assumption.commission) }}</span>
            <span class="kv-i">印花税 {{ wan(result.cost_assumption.stamp_tax) }}（卖出）</span>
            <span class="kv-i">滑点 {{ wan(result.cost_assumption.slippage) }}{{ params.slippage_mult > 1 ? ` ×${params.slippage_mult}` : '' }}</span>
            <span class="kv-i">最低佣金 {{ result.cost_assumption.min_commission }} 元</span>
            <span class="kv-i">数据 {{ result.bars }} 根 · {{ qualityLabel(result.quality) }}</span>
            <span class="kv-i">一字板不可成交 ✓</span>
          </div>
          <!-- DM-133 可复现性：报告必须能拿同样输入重跑出同样数字 -->
          <div class="kv-row mt" v-if="result.reproducibility">
            <span class="kv-i">随机种子 {{ result.reproducibility.seed }}</span>
            <span class="kv-i">区间 {{ result.reproducibility.data_range[0] }} ~ {{ result.reproducibility.data_range[1] }}</span>
            <span class="kv-i">{{ result.reproducibility.n_folds }} 折 · 训练段≥{{ result.reproducibility.train_min }} 根</span>
            <span class="kv-i">搜索 R{{ result.reproducibility.search.n_random }}/H{{ result.reproducibility.search.n_hill }}/E{{ result.reproducibility.search.n_evol }}</span>
            <span class="kv-i" v-if="result.reproducibility.git">版本 {{ result.reproducibility.git }}</span>
          </div>
          <div class="fld-hint dim mt">滑点调到「加倍」以上看保守情形</div>
        </div>

        <!-- DM-133 严谨性审计（V1 版）
             DM-156：这一整块与顶部 V2 的「关键审计」卡片面板**完全重复**
             （同一批审计项，只是排版不同）—— 是"报告像一堆堆叠"的第二大来源。
             现在降级为**向后兼容 fallback**：只有在后端没给 `rigor_cards`
             （旧任务存档）时才显示；新任务一律走 V2 卡片面板。 -->
        <div class="panel"
             v-if="result.rigor && !result.rigor.error
                   && (!result.rigor_cards || !result.rigor_cards.length)">
          <div class="pnl-title mb"><i class="fas fa-microscope"></i> 严谨性审计（旧版渲染）</div>

          <!-- ① 执行时点前视 -->
          <template v-if="Array.isArray(result.rigor.lag) && result.rigor.lag.length">
            <div class="sub-title">执行时点（信号后延迟 N 根成交，逼近实盘）</div>
            <table class="tbl">
              <thead><tr>
                <th style="width:64px">延迟</th>
                <th class="num" style="width:92px">收益</th>
                <th class="num" style="width:96px">最大回撤</th>
                <th class="num" style="width:72px">夏普</th>
                <th class="num" style="width:96px">较当日成交</th>
                <th>判读</th></tr></thead>
              <tbody>
                <tr v-for="x in result.rigor.lag" :key="x.lag" :class="{ 'row-warn': x.lag === 0 }">
                  <td class="ctr">{{ x.lag === 0 ? '当日' : x.lag + ' 根' }}</td>
                  <td class="num strong" :class="x.return > 0 ? 'up' : 'down'">{{ pct(x.return) }}</td>
                  <td class="num">{{ pct(x.drawdown) }}</td>
                  <td class="num">{{ num(x.sharpe) }}</td>
                  <td class="num" :class="(x.delta_vs_lag0 || 0) < 0 ? 'down' : 'up'">
                    {{ x.delta_vs_lag0 === undefined ? '—' : pct(x.delta_vs_lag0) }}</td>
                  <td class="note-col">{{ x.lag === 0 ? '回测口径（收盘即成交）' : '实盘最早可执行' }}</td>
                </tr>
              </tbody>
            </table>
            <div class="fld-hint dim">当日成交一列若明显高于延迟列，说明回测吃到了"信号日=极值点"的红利，实盘拿不到</div>
          </template>

          <!-- ② 多重比较 + ③ 置信区间 -->
          <div class="rigor-grid">
            <div class="rigor-card" v-if="result.rigor.dsr && !result.rigor.dsr.error">
              <div class="rc-t">多重比较校正</div>
              <!-- 颜色语义：DSR 是"可信度"不是涨跌。通过→红(好)，不通过→橙(警告)。
                   不能用 up/down —— 那套是涨跌色，会把"不通过"显示成绿色(跌)，读起来像好消息。 -->
              <div class="rc-v" :class="result.rigor.dsr.passes ? 'okc' : 'warnc'">
                DSR {{ result.rigor.dsr.dsr.toFixed(3) }}
              </div>
              <div class="rc-s">搜索 {{ result.rigor.dsr.n_trials }} 个组合</div>
              <div class="rc-s">样本夏普 {{ result.rigor.dsr.sr_annual.toFixed(2) }} ·
                运气上限 {{ result.rigor.dsr.sr0_annual.toFixed(2) }}</div>
              <div class="rc-s" :class="result.rigor.dsr.passes ? 'okc' : 'warnc'">
                {{ result.rigor.dsr.passes ? '扣除搜索运气后仍显著' : '不能排除"搜出来的最好运气"' }}</div>
              <!-- T116：精度错觉治理 —— DSR 也是"点估计"（固定搜索种子 42 那条路径的结果）。
                   T115 实测同一输入换一条搜索路径，dsr 跨种子极差 0.081~0.660 →
                   在数值下方明示，别把小数点后三位当精确值。与 T89 fold_note（折数轴）互补。 -->
              <div class="rc-s dim">（点估计：换个随机起点重跑，DSR 可差 0.08~0.66，别把三位小数当精确值）</div>
            </div>

            <div class="rigor-card" v-if="result.rigor.excess_ci">
              <div class="rc-t">OOS 超额 95% 区间</div>
              <!-- 跨 0 → 橙(不确定)；不含 0 且为正 → 红(好)；不含 0 且为负 → 绿(差) -->
              <div class="rc-v" :class="ciClass(result.rigor.excess_ci)">
                {{ pct(result.rigor.excess_ci.lo) }} ~ {{ pct(result.rigor.excess_ci.hi) }}
              </div>
              <div class="rc-s">{{ result.rigor.excess_ci.n }} 折样本 · bootstrap {{ result.rigor.excess_ci.n_boot }} 次</div>
              <div class="rc-s" :class="ciClass(result.rigor.excess_ci)">
                {{ result.rigor.excess_ci.crosses_zero ? '跨 0，不能断言有优势'
                   : (result.rigor.excess_ci.lo > 0 ? '整体为正' : '整体为负') }}</div>
            </div>

            <!-- DM-134 可执行性：一字板不可成交（A股硬约束） -->
            <div class="rigor-card" v-if="result.rigor.exec && !result.rigor.exec.error">
              <div class="rc-t">可执行性（涨跌停）</div>
              <div class="rc-v" :class="execBlocked(result.rigor.exec) ? 'warnc' : 'okc'">
                {{ execBlocked(result.rigor.exec) ? '有阻断' : '无阻断' }}
              </div>
              <div class="rc-s">一字板阻断 入 {{ result.rigor.exec.blocked_entry }} /
                出 {{ result.rigor.exec.blocked_exit }}</div>
              <div class="rc-s">收益差额 {{ pct(result.rigor.exec.delta_return) }}
                （无限流动性 → 计入涨跌停）</div>
              <div class="rc-s" :class="execBlocked(result.rigor.exec) ? 'warnc' : 'okc'">
                {{ execBlocked(result.rigor.exec)
                   ? '部分交易实盘无法成交，回测偏乐观' : '该组合的交易实盘都能成交' }}</div>
            </div>

            <!-- DM-135 安慰剂检验：选中的组合是否真的优于随机组合 -->
            <div class="rigor-card" v-if="result.rigor.placebo && !result.rigor.placebo.error">
              <div class="rc-t">安慰剂检验（{{ result.rigor.placebo.n_perm }} 随机组合对照）</div>
              <div class="rc-v" :class="result.rigor.placebo.significant ? 'okc' : 'warnc'">
                z = {{ result.rigor.placebo.z.toFixed(2) }}
              </div>
              <div class="rc-s">选中超额 {{ pct(result.rigor.placebo.best_excess) }} ·
                随机均值 {{ pct(result.rigor.placebo.placebo_mean) }}</div>
              <div class="rc-s">分位 {{ Math.round(result.rigor.placebo.percentile * 100) }}%
                （{{ result.rigor.placebo.n_perm }} 个随机组合中）</div>
              <div class="rc-s" :class="result.rigor.placebo.significant ? 'okc' : 'warnc'">
                {{ result.rigor.placebo.significant ? '显著优于随机组合' : '与随机组合无法区分' }}</div>
            </div>

            <!-- DM-136 参数邻域稳定性：孤峰 vs 平台 -->
            <div class="rigor-card" v-if="result.rigor.neighborhood && !result.rigor.neighborhood.error">
              <div class="rc-t">参数稳定性（{{ result.rigor.neighborhood.n_variants }} 个邻域变体）</div>
              <div class="rc-v" :class="result.rigor.neighborhood.grade === 'robust' ? 'okc'
                                     : (result.rigor.neighborhood.grade === 'fragile' ? 'warnc' : '')">
                {{ { robust: '平台', moderate: '一般', fragile: '孤峰' }[result.rigor.neighborhood.grade] || result.rigor.neighborhood.grade }}
              </div>
              <div class="rc-s">邻域中位 {{ pct(result.rigor.neighborhood.return_median) }} ·
                最差 {{ pct(result.rigor.neighborhood.delta_min) }}</div>
              <div class="rc-s">最差扰动：{{ result.rigor.neighborhood.worst_variant.desc }}</div>
              <div class="rc-s" :class="result.rigor.neighborhood.grade === 'robust' ? 'okc'
                                     : (result.rigor.neighborhood.grade === 'fragile' ? 'warnc' : '')">
                {{ result.rigor.neighborhood.grade === 'robust' ? '参数不敏感，非过拟合到特定值'
                   : (result.rigor.neighborhood.grade === 'fragile' ? '存在孤峰维度，实盘参数略有偏差即失效' : '有敏感维度但未崩') }}</div>
            </div>

            <!-- DM-137 样本独立性：重叠持仓是否让常规检验失真 -->
            <div class="rigor-card" v-if="result.rigor.independence && !result.rigor.independence.error">
              <div class="rc-t">样本独立性（日收益自相关）</div>
              <div class="rc-v" :class="result.rigor.independence.independent ? 'okc' : 'warnc'">
                ρ₁ {{ result.rigor.independence.rho1.toFixed(3) }}
              </div>
              <div class="rc-s">块自助 / 普通自助区间宽度比
                {{ result.rigor.independence.width_ratio.toFixed(2) }}×</div>
              <div class="rc-s">有效样本量 {{ Math.round(result.rigor.independence.n_eff) }}
                / {{ result.rigor.independence.n }}（块长 {{ result.rigor.independence.block_size }}）</div>
              <div class="rc-s" :class="result.rigor.independence.independent ? 'okc' : 'warnc'">
                {{ result.rigor.independence.independent
                   ? '独立性成立，常规检验有效'
                   : '独立性不成立，常规检验高估显著性' }}</div>
            </div>
          </div>

          <!-- DM-137 数据边界声明（如实披露数据的不完美之处） -->
          <div class="bd-box" v-if="result.rigor.boundary && result.rigor.boundary.pool">
            <div class="bd-t"><i class="fas fa-circle-info"></i> 数据边界</div>
            <div class="bd-row"><span class="bd-k">复权</span><span>{{ result.rigor.boundary.adjust }}</span></div>
            <div class="bd-row"><span class="bd-k">停牌</span><span>{{ result.rigor.boundary.suspension }}</span></div>
            <div class="bd-row"><span class="bd-k">成交</span><span>{{ result.rigor.boundary.price_limit }}</span></div>
            <div class="bd-row" v-if="result.rigor.boundary.pool.available">
              <span class="bd-k">股票池</span>
              <span>覆盖 {{ result.rigor.boundary.pool.pool_with_data }} /
                {{ result.rigor.boundary.pool.pool_total }}，其中退市股
                {{ result.rigor.boundary.pool.delisted_with_data }} /
                {{ result.rigor.boundary.pool.delisted_total }}</span>
            </div>
            <div class="bd-row bd-bias"><span class="bd-k">偏差范围</span>
              <span>{{ result.rigor.boundary.bias_scope }}</span></div>
          </div>

          <ul class="rigor-verdict" v-if="result.rigor.verdict && result.rigor.verdict.length">
            <li v-for="(v, i) in result.rigor.verdict" :key="i">{{ v }}</li>
          </ul>
        </div>
        </div><!-- /T74 工程版折叠（v-show=engVisible） -->
      </template>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, nextTick } from 'vue'
import { useRoute } from 'vue-router'
import api, { showToast } from '../api'

const code = ref('600036')
const route = useRoute()   // T319：右键跳转带 ?code= 时自动填充并分析
const loadingPreview = ref(false)
const preview = ref(null)
const running = ref(false)
const progress = ref(0)
const elapsed = ref(0)
const taskLog = ref([])
/* DM-131：结果出来后的运行轨迹默认折叠。轨迹有保留价值（能看出引擎走了哪几步），
   但默认展开会把真正要看的结论挤到首屏以下——折叠是一行摘要 + 点击展开。 */
const showLog = ref(false)
const taskId = ref('')
const result = ref(null)
/* T2：记录当前 result 对应哪个代码，用于「输入框已改、报表还是上一次的」过时提示 */
const resultCode = ref('')
/* T2b：记录「本次任务实际在跑的代码」——输入框在运行中可被改动，
   进度条必须显示真正在跑的那个代码，否则显示的是输入框里随后敲进去的新代码，误导。 */
const runCode = ref('')
const error = ref('')
/* T73：停止后留在界面上的中性提示（toast 只活 3s，长任务停止需要一条常驻说明） */
const stopNote = ref('')
/* T2：任务日志容器，出新行时自动滚到底，最新进度不用手动翻 */
const logBox = ref(null)
const searchHints = ref([
  { v: 0.3, label: '快速', desc: '约 4 秒，只看方向' },
  { v: 1.0, label: '标准', desc: '约 12 秒，日常使用' },
  { v: 2.0, label: '彻底', desc: '约 45 秒，结论更稳' },
])
const params = ref({ folds: 3, search: 1.0, slippage_mult: 1.0, auto_fetch: true })
/* T2b：分段控件设定参数——点击「已选中」的同一档不再清空已出的报告。
   原实现无条件 `result = null`：用户点一下自己当前选中的档位，什么都没改却白丢一次报告。 */
function setParam(key, val) {
  if (params.value[key] === val) return
  params.value[key] = val
  result.value = null
}
/* T2：搜索强度说明常驻可见（原来只写在 title，触屏/移动端看不到） */
const currentHint = computed(() => (searchHints.value.find((h) => h.v === params.value.search) || {}).desc || '')

/* ── DM-147 报告可读性 V2 ──────────────────────────────────────
   诉求：原报告术语多、结论埋得深、审计平铺看不懂。V2 三件事：
     ① 顶部红黄绿灯结论 + 「下一步该干什么」
     ② 审计按 P0/P1/P2 分级，P0 不过直接说"结论作废"
     ③ 术语表默认收起，看不懂随时点开
   证据默认折叠：先给判断，想深究再点开，避免首屏被审计表淹没。 */
const showGloss = ref(false)
const showDetail = ref(false)
/* T74：工程版报告折叠 —— 有「人话版摘要」时默认收起，让首屏只剩人话结论；
   旧报告（无 plain_summary）或用户主动展开时，显示全部工程细节（行为同改前）。 */
const showEng = ref(false)
const engVisible = computed(() => !(result.value && result.value.plain_summary) || showEng.value)

const v2Icon = (lv) => ({ red: '🔴', yellow: '🟡', green: '🟢' }[lv] || '⚪')
const v2Label = (lv) => ({ red: '不要用', yellow: '有条件可用', green: '可以考虑用' }[lv] || lv)

/* 术语表：与后端 report_v2.GLOSSARY 同步（后端是纯文本报告用的，
   前端这份是交互式抽屉，措辞一致便于对照）。 */
const GLOSSARY = {
  'OOS / 样本外': '没参与过策略挑选的那段历史数据，相当于考卷没被学生提前看过。它才是真实水平。',
  'DSR / 消水夏普': '搜索了 N 个策略组合时，「最好的那个」天然会显得好；DSR 扣掉这份运气加成。低于 0.95 基本可判定为运气。',
  '安慰剂检验': '随机造一批策略组合当对照组，看真实选中的那个是不是明显更强。分位 <5% 才算真的强。',
  '置信区间': '真实值大概落在哪个范围。如果这个范围跨过 0，就无法断定策略真的更优。',
  '执行时点': '信号当天收盘才发出，成交只能发生在之后。若只有「当天买」才有收益，说明赚的是事后才知道的钱。',
  '参数稳定性': '把所有参数微调一点再回测。好策略像山丘（周围差不多），差策略像针尖（一动就崩）。',
  '样本独立性': '有自相关时，常规统计检验会高估显著性。一阶自相关 ρ₁ 的绝对值超过 0.10 就要警惕。',
  'n_eff / 有效样本量': '有自相关时，实际相当于多少个独立样本。5753/5753 = 无自相关影响；3000/5753 = 只剩一半信息量。',
  '一字板': '开盘即涨停/跌停全天封死。涨停买不进、跌停卖不掉。本系统已建模此约束。',
  '买入持有': '买了就不动，一直持有。对照组。策略跑不赢它 = 不值得折腾。',
  '‱ / 万分之几': '佣金 2.5‱ = 0.025% = 每万元收 2.5 元。',
  '回撤': '从最高点跌下来的幅度。衡量「最难受的时候有多难受」。',
  '夏普比率': '每承担一份波动换来多少收益。>1 算不错，<0 说明还不如存银行。',
  'ρ₁ / 一阶自相关': '今天涨跌和昨天涨跌的相关性。接近 0 = 今天的事基本不影响明天。',
}

/* DM-131：策略池 + 成本模型。
   作用不只是"填空白"——老板有权在按下按钮前就知道系统到底在哪些策略里搜、
   按什么费率扣钱。这两项都是后端 options 接口的实况，不在前端硬编码。 */
const poolNames = ref([])
/* DM-869：策略池明细。后端同时给了「全部」（strategies）与「实际参与组合搜索的池」
   （search_pool），以及同源映射 redundant_with / redundant_reasons。
   展示全部（用户可能就想单独回测某个冗余成员），但把「真正搜多少个」说清楚。 */
const poolItems = ref([])
const searchCount = computed(() => poolItems.value.filter((x) => !x.dup).length)
const poolOpen = ref(false)   // T307：策略池默认折叠，避免 28 标签密集堆砌
const advOpen = ref(false)   // T307：高级信息（搜索空间/成本/读法）默认折叠
const paramsOpen = ref(false)   // T310：分析参数默认折叠，减少左栏空间占用

// T318：术语 → 白话映射（面向小白）。后端字段保持不变，仅前端展示时翻译。
const PLAIN_TERMS = {
  'OOS 超额置信区间': '回测成绩可能只是运气，不确定真能更优',
  '执行时点（信号当天真的能买到吗）': '信号当天按那个价，实际可能买不到',
  '参数稳定性（配方动一点会怎样）': '参数稍微改一点就崩，像碰巧凑出来的',
  '样本独立性（统计检验靠得住吗）': '用来考试的数据段够不够独立',
  '选择流程（PBO · 挑出来的冠军靠不靠得住）': '从一大堆方案里挑的，可能只是最走运的那个',
  '安慰剂检验（最关键的一项）': '用随机信号做对照，排除纯靠运气',
  '多重比较惩罚（搜索了多少个组合）': '试了很多组合，已扣掉「碰运气」加成',
  '可执行性（一字板买不进卖不掉）': '涨停跌停时买不进也卖不掉',
  '数据边界（这个结论的可信范围）': '这份结论只在这段历史成立',
}
function plainTerm(t) { return PLAIN_TERMS[t] || t }

// T318：术语 → 白话映射（面向小白）。后端字段保持不变，仅前端展示时翻译。
const activeParam = ref('search')   // T312：参数 tab 当前项（搜索强度/折数/滑点）
const cost = ref(null)
/* DM-149：搜索空间实况。用户问过"是不是要自己选策略 / 能不能把所有组合都测一遍"，
   所以把真实规模摆在界面上：28 策略 → 7 亿组合 → 穷举要数年。
   数字来自后端 /api/evolve/options，不在前端硬编码。 */
const searchSpace = ref(null)
/* T2：搜索空间覆盖率文案 —— 原式 `total / trials / 10000` 在 trials=0（未搜索/异常）时算出 Infinity。
   改为 computed：缺值显示 '—'，正常给出「约 N 万分之一」（比例很小时用 1/N 表达）。 */
const coverageText = computed(() => {
  const t = searchSpace.value && searchSpace.value.total
  const n = searchSpace.value && searchSpace.value.trials
  if (!t || !n) return '—'
  const ratio = t / n
  return ratio >= 1e4 ? '约 ' + Math.round(ratio / 1e4) + ' 万分之一' : '约 1/' + Math.round(ratio)
})
/* T2：侧栏 options 拉取失败提示（原为空 catch → 三块信息凭空消失且无提示） */
const optionsErr = ref(false)
async function loadOptions() {
  try {
    const o = await api('/api/evolve/options')
    /* M36：api() 失败不 reject、恒 resolve `{error}`（DM-361/M31 已证此处 catch 是死的）。
       原实现紧随其后就 `(o.strategies || []).map(...)` —— 失败时 `o.strategies` 为 undefined
       → poolNames/cost/searchSpace 被**静默清空**（侧栏三块信息凭空消失），
       而 `optionsErr` 只在死 catch 里置 true → **提示永远不显示**（用户不知为何空了）。
       此处显式消费 `o.error`：失败置 true 且 **在赋值前 return**（保留已有旧值、不覆盖）。 */
    if (!o || o.error) { optionsErr.value = true; return }
    optionsErr.value = false
    const _rw = o.redundant_with || {}
    const _rr = o.redundant_reasons || {}
    const _search = new Set(o.search_pool || o.strategies || [])
    poolItems.value = (o.strategies || []).map((s) => {
      const isChan = s === 'chan_bsp' || s === 'chan_seg_bsp'
      // 兜底：后端没给 search_pool 时，只按 redundant_with 判断，避免把全部标成「同」
      const dup = !!_rw[s] || (o.search_pool ? !_search.has(s) : false)
      return {
        id: s,
        label: o.strategy_labels?.[s] || s,
        isChan,
        dup,
        tip: _rr[s] || (dup
          ? '与 ' + (_rw[s] || '同族策略') + ' 信号高度重叠，不重复计入搜索'
          : (isChan ? '缠论（笔级别 / 线段级别）' : '')),
      }
    })
    poolNames.value = poolItems.value.map((x) => x.label)
    cost.value = o.cost_model || null
    searchSpace.value = o.search_space || null
    if (o.search_hints?.length) searchHints.value = o.search_hints
  } catch (e) { optionsErr.value = true }
}
onMounted(() => {
  loadOptions()
  // T319：右键「策略进化」跳转过来时带 ?code=xxx → 自动填充并立即分析
  const c = route.query.code
  if (c) {
    code.value = String(c)
    nextTick(() => { if (validCode.value) run() })
  }
})
let timer = null
/* T73：轮询代号 —— 停止 / 重新提交时自增，使**在途**的 status 响应失效，
   避免「点了停止后，上一拍迟到的响应又把状态改回来 / 覆写停止提示」（同 DM-470/472 在途竞态家族）。 */
let pollGen = 0

const digits = computed(() => (code.value.match(/\d/g) || []).join(''))
const validCode = computed(() => digits.value.length === 6)
const currentCode = computed(() => digits.value)

const qualityLabel = (q) => ({ full: '充足', thin: '偏短', insufficient: '不足' }[q] || q || '-')
const gradeText = (g) => ({ strong: '★ 值得使用', weak: '○ 勉强可用', wash: '△ 没有优势', fail: '× 不要用' }[g] || g)
/* DM-133：置信区间配色语义 —— 跨0=不确定(橙)，不含0且为正=好(红/A股涨色)，为负=差(绿/A股跌色)。
   不用 up/down 直接套：那套按"数值正负"给色，会把"跨0"这种关键的不确定状态漏掉。 */
const ciClass = (ci) => {
  if (!ci || ci.lo === undefined) return ''
  if (ci.crosses_zero) return 'warnc'
  return ci.lo > 0 ? 'okc' : 'down'
}
/* DM-134：是否被一字板阻断过（入场或出场任一） */
const execBlocked = (ex) => !!ex && ((ex.blocked_entry || 0) + (ex.blocked_exit || 0) > 0)
const pct = (v) => (v === null || v === undefined || Number.isNaN(v)) ? '—' : (v * 100).toFixed(2) + '%'
const num = (v) => (v === null || v === undefined || Number.isNaN(v)) ? '—' : Number(v).toFixed(2)
const wan = (v) => (v === null || v === undefined || Number.isNaN(v)) ? '—' : (v * 10000).toFixed(1) + '‱'

async function onPreview() {
  if (!validCode.value) return
  loadingPreview.value = true
  try {
    /* M37：api() 失败不 reject、恒 resolve `{error}`（DM-361/M31 已证此处 catch 是死的）。
       原实现失败时把 preview 直接赋成 `{error:'…'}`（**无 message/quality/enough 三键**）
       → 模板读 `preview.message`=undefined → 提示行只渲出「 · -，勾选下方自动补齐」：
       真正的失败原因（服务未响应）不可见，且与"数据不足"不可区分、还误劝用户勾选自动补齐。
       此处显式消费 `o.error`：成功用原响应；失败构造同形对象并置 `failed:true`，
       提示行显示「检查失败：<原因>」且不再追加误导性提示。 */
    const o = await api('/api/evolve/preview', {
      method: 'POST', body: JSON.stringify({ code: digits.value }),
    })
    preview.value = (o && !o.error)
      ? o
      : { message: '检查失败：' + ((o && o.error) || '无响应'), quality: 'insufficient', enough: false, failed: true }
  } finally {
    loadingPreview.value = false
  }
}

async function run() {
  if (!validCode.value || running.value) return
  running.value = true; progress.value = 0; elapsed.value = 0
  runCode.value = digits.value
  taskLog.value = []; result.value = null; error.value = ''; resultCode.value = ''; showEng.value = false
  stopNote.value = ''   // T73：新一轮开始，清掉上一轮的「已停止」提示
  let polling = false
  try {
    const r = await api('/api/evolve/submit', {
      method: 'POST', body: JSON.stringify({ code: digits.value, ...params.value }),
    })
    if (r.cached) { result.value = r.report; resultCode.value = currentCode.value; showToast('命中缓存', 'info'); return }
    /* M33：api() 失败不 reject、恒 resolve `{error}`（DM-361/M31 已证此处 catch 是死的）。
       原实现 `taskId.value = r.task_id` 在失败时 = undefined → poll() 每 800ms `if(!taskId) return`
       空转、`running` 永不复位 → 「开始分析」按钮被永久灰成「分析中…」、零提示。此处显式消费 r.error。
       （注意：必须放在 cached 分支之后 —— 命中缓存无 task_id，不能误判为失败。） */
    if (!r || r.error || !r.task_id) {
      const msg = (r && r.error) ? r.error : '服务未返回任务号'
      error.value = '提交失败：' + msg
      showToast(error.value, 'error')
      return  // polling 保持 false → finally 复位 running（按钮复活）
    }
    taskId.value = r.task_id
    polling = true
    poll()
  } catch (e) {
    error.value = '提交失败：' + (e.message || e)
    showToast(error.value, 'error')
  } finally {
    /* T2：running 的复位点必须在「任务真正结束」，不能在提交 finally。
       原实现提交一返回就 running=false，导致：① 后台还在跑时「开始分析」按钮复活 → 可重复提交长任务；
       ② 进度面板消失、空态闪现（提交返回到首帧轮询之间有窗口）。进入轮询后由 poll() 复位。 */
    if (!polling) running.value = false
  }
}

/* T73：停止等待本次分析。
   设计（诚实、无谎报）：
     · 先在本地收手（不等后端返回）—— 停表 + 复位按钮，「开始分析」立即重新可用；
     · 再 best-effort 通知后端把该任务标记为 cancelled（`/api/evolve/cancel`）：
       标记后后端收尾不再翻状态、不写结果缓存；送达与否不影响用户已恢复控制。
     · 文案不写"已终止计算"：演化在后台线程跑同步计算，服务端只做任务级标记，
       计算会在当前阶段自行结束 —— 这一点如实告诉用户，避免"停了却还在占 CPU / 又弹报表"的困惑。 */
async function stop() {
  if (!running.value) return
  const id = taskId.value
  if (timer) { clearInterval(timer); timer = null }
  pollGen++                      // T73：作废在途轮询响应（防迟到响应覆写状态/提示）
  running.value = false
  taskId.value = ''
  stopNote.value = '已停止等待。后台本次计算可能仍在收尾；可直接「重新分析」或换个代码再跑'
  showToast('已停止等待', 'info')
  if (!id) return
  const r = await api(`/api/evolve/cancel/${id}`, { method: 'POST' })
  if (r && r.error) {
    // 本地已收手，此处仅如实标注"停止请求没送达"（不打断、不重试）
    stopNote.value = '已停止等待（本地生效）；停止请求未送达后端：' + r.error
  }
}

function poll() {
  if (timer) clearInterval(timer)
  const gen = ++pollGen          // T73：本次轮询代号
  timer = setInterval(async () => {
    if (!taskId.value) return
    try {
      const s = await api(`/api/evolve/status/${taskId.value}`)
      /* T73：若期间用户已「停止」或又提交了新任务（pollGen 变化）→ 丢弃这条迟到响应，
         不碰 running / progress / stopNote（否则停止提示会被覆写、或"停了又冒出报表"）。 */
      if (gen !== pollGen) return
      /* M33：status 失败同样恒 resolve `{error}` → 原实现 `s.status` 恒 undefined，
         只判 done/error 的清除分支永不进入 → setInterval 永不清、running 永久 true
         （真正的「无限轮询」：每 800ms 一直打 /status 却永不收敛）。显式消费 s.error：停表 + 复位 + 提示。 */
      if (!s || s.error) {
        clearInterval(timer); timer = null
        error.value = '查询进度失败：' + ((s && s.error) || '无响应')
        showToast(error.value, 'error')
        running.value = false
        return
      }
      progress.value = s.progress; elapsed.value = s.elapsed
      if (s.log && s.log.length) {
        taskLog.value = s.log.map((x) => x.msg)
        // T2：日志自动滚到底，最新一步不用手动翻
        nextTick(() => { const el = logBox.value; if (el) el.scrollTop = el.scrollHeight })
      }
      if (s.status === 'done' || s.status === 'error' || s.status === 'cancelled') {
        clearInterval(timer); timer = null
        const rep = s.report
        if (s.status === 'cancelled') {
          /* T73：任务在服务端已被标记取消（另一客户端点了停止 / 本端停止的迟到响应）→ 中性收尾。
             **不覆写**已有的停止提示：用户自己停止时给出的说明更具体（含"后台可能仍在收尾"）。 */
          if (!stopNote.value) stopNote.value = '本次分析已停止'
        } else if (rep && rep.error) {
          /* T2：失败时不把进度条冲到 100%（原实现先 100 再报错，用户看到"100% 却失败"很困惑） */
          error.value = rep.error; showToast('分析失败：' + rep.error, 'error')
        } else {
          progress.value = 100; result.value = rep; resultCode.value = currentCode.value
        }
        running.value = false
      }
    } catch (e) {
      clearInterval(timer); timer = null
      error.value = '查询进度失败：' + (e.message || e)
      running.value = false
    }
  }, 800)
}

onUnmounted(() => { if (timer) clearInterval(timer); timer = null; pollGen++ })
</script>

<style scoped>
/* 与项目其它页面一致：根容器铺满可用高度（不用居中窄条）。
   ⚠️ 关键：.tab-content 是 display:flex;flex-direction:column（style.css:39），本容器是它的
   【直接 flex item】，纵向主轴上若不写 flex:1，就只会取内容高度（实测 612px），
   页面下方恒留白 324px。此前三轮误在内部 .panel-empty 上试 min-height/flex:1，方向全错——
   内层再拉满也拉不过外层给的高度上限。 */
.evolve-layout {
  /* T315：局部重建文字层级 —— 全局 --text2/--text3 与 --text 同为 #1e293b（层级全平），
     在本页作用域内覆盖为真正的次级/辅助灰，层级立刻拉开，且不影响其他页面。 */
  --text2: #334155;
  --text3: #64748b;
  display: flex; gap: 12px; flex: 1; min-height: 0; align-items: stretch;
}

/* 侧栏 340px —— 对齐 SelectionView（项目最宽的 340）与 McpView（300）。
   ⚠️ 不再写自身 padding：.tab-content 已提供 14/16 的页面级内边距，重复写会双层缩进。
   ⚠️ 不写 align-self:flex-start —— 那会让白底只包内容高度（实测 612px），下方 290px
      露出灰色 .tab-content 底，形成"半截卡片"割裂感。改为全高列布局，
      再用 .tips{margin-top:auto} 把「怎么读结果」推到底部，空白均匀分布在内容之间。
   ⚠️ 不再写 position:sticky —— 滚动容器是 .tab-content，本容器高度已等于它，内部 sticky 无意义。 */
.evolve-side { flex: 0 0 340px; max-width: 340px; display: flex; flex-direction: column;
  background: var(--card); border: 1px solid var(--border); border-radius: 12px;
  padding: 16px; overflow-y: auto; box-shadow: 0 1px 3px rgba(0,0,0,.05), 0 4px 14px rgba(30,41,59,.07); }
.evolve-main { flex: 1; min-width: 0; display: flex; flex-direction: column; }
/* 空态面板撑满主区列高（外层 .evolve-layout 已 flex:1 拿到完整视口高度，这里才有效）。
   justify-content:flex-start 而非 center —— 面板高 878px，内容仅 ~200px，
   垂直居中会让上方空出 340px、下方空出 340px，视觉上"内容浮在中间"、页面显空。
   改为顶部对齐：图标落在面板上三分之一处，是页面自然起手位置。
   DM-131：原 .panel-empty 在本文件出现两次（此处 flex:1 + 排版属性分散在下方 40 行处），
   排版属性会静默覆盖此处的 flex:1 吗？不会（flex 与 justify 是不同属性），
   但分散定义迟早踩坑 —— 已合并为下方单一条目，此处仅保留 flex:1。 */
.panel-empty { flex: 1; }

.side-head { margin-bottom: 14px; padding-bottom: 12px; border-bottom: 1px solid var(--border2); }
.group-title { position: relative; font-size: 13px; font-weight: 650; color: var(--text); margin: 14px 0 8px; padding-left: 12px; }
.g-click { cursor: pointer; }
.group-title::before { content: ''; position: absolute; left: 0; top: 1px; bottom: 1px; width: 4px; border-radius: 2px; background: var(--primary); }
.param-tabs { display: flex; gap: 4px; background: var(--bg-secondary); border-radius: 8px; padding: 3px; margin-bottom: 10px; }
.param-tabs button { flex: 1; padding: 5px 0; font-size: 11.5px; background: transparent; border: none; border-radius: 6px; color: var(--text2); cursor: pointer; transition: all .15s; }
.param-tabs button.on { background: #fff; color: var(--primary); font-weight: 600; box-shadow: 0 1px 3px rgba(30,41,59,.14); }
.param-body { margin-bottom: 10px; }
.side-block { margin-bottom: 10px; }
.adv-toggle { width: 100%; border: 1px solid #e8edf5; background: #f8fafc; border-radius: 8px;
  padding: 8px 11px; font-size: 12px; color: #475569; cursor: pointer; display: flex;
  align-items: center; justify-content: space-between; transition: all .15s; }
.adv-toggle:hover { border-color: var(--primary); color: var(--primary); }
.side-group.adv { margin-top: 12px; border-top: 1px solid var(--border2); padding-top: 4px; }
.side-block:last-child { margin-bottom: 0; }
.side-title { font-size: 15px; font-weight: 700; color: #0f172a; letter-spacing: .01em; margin-bottom: 4px; }
.side-title i { color: var(--primary); margin-right: 6px; }
.side-desc { font-size: 11px; color: var(--text3); line-height: 1.6; }

.fld-label { display: block; font-size: 12px; color: #334155; font-weight: 500; margin-bottom: 6px; }
.code-row { display: flex; gap: 8px; align-items: center; }
.code-inp { flex: 1; min-width: 0; height: 36px; padding: 0 12px; font-size: 13.5px;
  font-family: var(--font-mono); background: #fff; color: #0f172a; letter-spacing: .02em;
  border: 1px solid #e2e8f0; border-radius: 8px; outline: none; transition: border-color .15s, box-shadow .15s; }
.code-inp:hover { border-color: #cbd5e1; }
.code-inp:focus { border-color: var(--primary); box-shadow: 0 0 0 3px rgba(77,107,254,.12); }
.code-btn { width: 34px; height: 32px; flex: 0 0 34px; border: 1px solid var(--border);
  background: var(--bg-tertiary); color: var(--text2); border-radius: 4px; cursor: pointer; }
.code-btn:hover { border-color: var(--primary); color: var(--primary); }

.fld-hint { font-size: 11px; color: #64748b; margin-top: 5px; line-height: 1.55; }
.fld-hint.ok { color: var(--rise); }
.fld-hint.warn { color: var(--primary-light); }
.fld-hint.dim { color: var(--text3); }
.fld-hint.chan { color: var(--primary); }
.mt { margin-top: 9px; }

.seg { display: flex; background: var(--bg-secondary); border: none; border-radius: 8px; padding: 3px; gap: 2px; }
.seg button { flex: 1; padding: 6px 0; font-size: 12px; background: transparent;
  color: var(--text2); border: none; border-radius: 6px; cursor: pointer; transition: all .15s; }
.seg button:hover:not(:disabled):not(.on) { color: var(--text); }
.seg button.on { background: #fff; color: var(--primary); font-weight: 600; box-shadow: 0 1px 3px rgba(30,41,59,.14); }
/* T2c：运行中分段按钮被 :disabled 禁用，但原来没有 disabled 样式 → 点了毫无变化，
   用户以为按钮坏了。补上与 .btn-run:disabled 一致的灰化 + 禁用光标。 */
.seg button:disabled { opacity: .5; cursor: not-allowed; }

.ck { display: flex; align-items: center; gap: 6px; margin: 0; font-size: 12px;
  color: var(--text2); cursor: pointer; }

.btn-run { flex: 0 0 auto; height: 36px; padding: 0 16px; font-size: 13px; font-weight: 600; background: var(--primary-grad); color: #fff; border: none; border-radius: 8px; cursor: pointer; box-shadow: 0 3px 10px rgba(77,107,254,.3); white-space: nowrap; }
.btn-run:hover:not(:disabled) { filter: brightness(1.1); }
.btn-run:disabled { opacity: .55; cursor: not-allowed; box-shadow: none; }
.btn-run i { margin-right: 6px; }
/* 按钮与提示块之间的呼吸位由 .side-block 的 margin-bottom 承担，不再额外加 */

.pool { display: flex; flex-wrap: wrap; gap: 4px; }
.pool-tag { font-size: 10.5px; line-height: 1.4; padding: 2.5px 6px; border-radius: 3px;
  background: var(--bg-tertiary); color: var(--text2); border: 1px solid var(--border); white-space: nowrap; }
.pool-tag.chan { color: var(--primary); border-color: var(--primary); font-weight: 500; }
/* DM-869：同源成员视觉弱化（不删——用户仍可单独回测），右上角灰「同」 */
.pool-tag.dup { opacity: .6; }
.pool-spec-dup { background: var(--text3); }
/* DM-149：缠论原来是整块高亮，视觉上像"已被选中"，让人误以为要自己挑策略。
   改为原色标签 + 右上角一个小「特」字标记 —— 只说明它特殊，不暗示选中。 */
.pool-spec { font-style: normal; font-size: 9px; margin-left: 3px; padding: 0 3px;
  border-radius: 2px; background: var(--primary); color: #fff; vertical-align: super; }

/* DM-149 搜索空间实况 */
.space { display: grid; gap: 4px; }
.sp-row { display: flex; justify-content: space-between; font-size: 12px; color: var(--text3); }
.sp-row b { color: var(--text); font-weight: 600; }

.cost { display: flex; flex-wrap: wrap; gap: 4px 10px; font-size: 11px; color: var(--text3); }
.cost b { color: var(--text2); font-weight: 500; }

/* margin-top:auto —— 在全高列布局里把提示块推到底部，侧栏空白均匀分布而非全堆在下方。
   ⚠️ 依赖 .evolve-side 是 flex 列容器；若改回 align-self:flex-start，此项失效。 */
.tips { padding: 10px; background: var(--bg-tertiary); border-radius: 4px; margin-top: auto; }
.tip-title { font-size: 12px; color: var(--text2); margin-bottom: 6px; }
.tips ul { margin: 0; padding-left: 16px; }
.tips li { font-size: 11px; color: var(--text3); line-height: 1.75; }
.tips b { color: var(--text2); }

.panel { background: var(--bg); border: 1px solid var(--border); border-radius: 6px; padding: 14px; margin-bottom: 12px; }

/* ── DM-147 V2 报告可读性样式 ───────────────────────────────
   设计意图：红黄绿灯是「唯一必须看到的东西」，所以给它最粗的左边框 +
   浅色底；审计卡片默认折叠，靠层级缩进体现 P0 > P1 > P2 的严重性差。 */
.v2-verdict { border-left: 5px solid var(--border); }
.v2-verdict.v2-red { border-left-color: var(--danger); background: var(--rise-bg); }
.v2-verdict.v2-yellow { border-left-color: var(--warning); }
.v2-verdict.v2-green { border-left-color: var(--rise); }

.v2-head { display: flex; align-items: center; gap: 12px; }
.v2-dot { font-size: 22px; line-height: 1; }
.v2-headtext { flex: 1; min-width: 0; }
.v2-label { font-size: 12px; color: var(--text3); letter-spacing: .5px; }
.v2-one { font-size: 17px; font-weight: 700; color: var(--text); margin-top: 2px; }

.v2-gloss-btn { flex: none; padding: 5px 11px; font-size: 12px; cursor: pointer;
  background: var(--bg); color: var(--text2); border: 1px solid var(--border);
  border-radius: 5px; transition: .15s; }
.v2-gloss-btn:hover { border-color: var(--primary); color: var(--primary); }
.v2-gloss-btn.inline { float: right; margin-top: -4px; }

.v2-p0 { margin-top: 11px; padding: 9px 11px; font-size: 12.5px; line-height: 1.7;
  background: var(--bg); border: 1px solid var(--danger); border-radius: 5px; color: var(--text2); }
.v2-p0 i { color: var(--danger); margin-right: 5px; }
.v2-p0 b { color: var(--danger); }
.v2-p0-items { color: var(--text2); }

.v2-why { margin: 11px 0 0; padding-left: 18px; font-size: 13px; line-height: 1.85; color: var(--text2); }

.v2-action { margin-top: 11px; padding: 9px 11px; font-size: 13px; line-height: 1.7;
  background: var(--primary-lighter); border-left: 3px solid var(--primary); border-radius: 0 5px 5px 0; }
.v2-action i { color: var(--primary); margin-right: 5px; }

/* DM-156：价值来源提示条 —— 最该被看到的一条结论 */
.v2-value { margin-top: 11px; padding: 10px 12px; font-size: 13px; line-height: 1.75;
  background: #fffbeb; border-left: 3px solid var(--warning);
  border-radius: 0 5px 5px 0; color: var(--text2); }
.v2-value i { color: var(--warning); margin-right: 6px; }
.v2-value b { color: var(--text); }

/* DM-160 配方生命周期状态 */
.lc { border-left: 5px solid var(--border); }
.lc-healthy { border-left-color: var(--ok); background: var(--ok-bg); }
.lc-watch { border-left-color: var(--warning); background: var(--warn-bg); }
.lc-decaying { border-left-color: #ea580c; background: #fff7ed; }
.lc-failed { border-left-color: var(--danger); background: var(--rise-bg); }
.lc-head { display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }
.lc-label { font-size: 16px; font-weight: 700; color: var(--text); }
.lc-score { font-size: 12.5px; color: var(--text3); font-family: var(--mono); }
.lc-trend { font-size: 12.5px; color: var(--text2); }
.lc-hist { font-size: 11.5px; color: var(--text3); }
.lc-why { margin: 9px 0 0; padding-left: 18px; }
.lc-why li { font-size: 12.5px; color: var(--text2); line-height: 1.8; }
.lc-act { margin-top: 9px; padding-top: 9px; border-top: 1px dashed var(--border); }
.lc-act div { font-size: 12.5px; color: var(--text2); line-height: 1.85; }
.lc-act i { color: var(--primary); margin-right: 5px; }

/* DM-157 零件诊断 */
.ca-base { font-size: 13px; color: var(--text2); margin-bottom: 8px; }
.ca-base b { font-family: var(--mono); color: var(--text); }
.ca-base .dim { color: var(--text3); font-size: 12px; }
.ca-note { background: var(--warn-bg); border: 1px solid var(--warning); border-radius: 5px;
  padding: 8px 11px; font-size: 12.5px; color: var(--text2); margin-bottom: 10px; line-height: 1.7; }
.ca-note i { color: var(--warning); margin-right: 5px; }
.ca-tbl { width: 100%; border-collapse: collapse; font-size: 12.5px; margin-bottom: 9px; }
.ca-tbl th { background: var(--bg3); text-align: left; padding: 6px 9px;
  font-weight: 600; color: var(--text3); border-bottom: 1px solid var(--border); }
.ca-tbl td { padding: 6px 9px; border-bottom: 1px solid var(--border); color: var(--text2); }
.ca-tbl td.num { font-family: var(--mono); text-align: right; }
.ca-tbl .dim { color: var(--text3); }
.ca-tag { font-size: 10px; background: var(--danger); color: #fff; padding: 1px 5px;
  border-radius: 3px; margin-left: 5px; }
.ca-sug { margin: 6px 0 0; padding-left: 17px; }
.ca-sug li { font-size: 12.5px; color: var(--text2); line-height: 1.8; margin-bottom: 3px; }

.v2-tier { margin-top: 10px; }
.v2-tier-h { font-size: 12px; font-weight: 700; color: var(--text2);
  padding: 5px 0 5px 9px; border-left: 3px solid var(--border); margin-bottom: 6px; }
.v2-tier-h.t-P0 { border-left-color: var(--danger); color: var(--danger); }
.v2-tier-h.t-P1 { border-left-color: var(--warning); color: #b45309; }
.v2-tier-h.t-P2 { border-left-color: var(--border2); color: var(--text3); }
.v2-tier-n { float: right; font-weight: 400; color: var(--text3); }

.v2-card { padding: 8px 11px; margin-bottom: 6px; font-size: 13px;
  background: var(--bg); border: 1px solid var(--border); border-radius: 5px; }
.v2-card.fail { border-color: var(--danger); }
.v2-card.pass { border-color: var(--rise); }
.v2-card-t { font-weight: 600; color: var(--text); }
.v2-card-mark { margin-right: 5px; }
.v2-card-d { margin: 7px 0 0; padding: 9px 11px; font-family: var(--mono, monospace);
  font-size: 12px; line-height: 1.75; color: var(--text2); background: var(--primary-lighter);
  border-radius: 4px; white-space: pre-wrap; word-break: break-word; }
.v2-hint { margin-top: 9px; font-size: 12px; color: var(--text3); }
.v2-hint i { margin-right: 4px; }

/* T132：体检补充说明（confidence.caveats）+ CPCV 未跑点名 */
.cf-cpcv { display: flex; align-items: baseline; gap: 6px; font-size: 12.5px; line-height: 1.7;
  color: var(--primary-light); background: var(--primary-lighter); border-left: 3px solid var(--primary);
  border-radius: 4px; padding: 8px 11px; margin-bottom: 8px; }
.cf-cpcv b { color: var(--primary); }
.cf-list { margin: 4px 0 0; padding-left: 17px; }
.cf-list li { font-size: 12.5px; color: var(--text2); line-height: 1.8; margin-bottom: 3px; }

.v2-gloss { display: grid; gap: 7px; }
.v2-gloss-row { display: grid; grid-template-columns: 152px 1fr; gap: 10px;
  padding: 7px 0; border-bottom: 1px dashed var(--border); font-size: 12.5px; line-height: 1.7; }
.v2-gloss-t { font-weight: 700; color: var(--primary); }
.v2-gloss-d { color: var(--text2); }
.pnl-title { font-size: 13px; font-weight: 500; color: var(--text); }
.pnl-title i { color: var(--primary); margin-right: 6px; }
.pnl-title.mb { margin-bottom: 10px; }
.pnl-row { display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px; }
.pnl-title, .pnl-row .pnl-title { font-size: 13px; }
.pnl-num { font-size: 12px; color: var(--text3); font-family: var(--font-mono); }
/* T73：进度行右侧「百分比 · 停止」编组（原 row 只有标题+数字） */
.pnl-right { display: flex; align-items: center; gap: 10px; }
.pnl-stop { display: inline-flex; align-items: center; gap: 4px; font-size: 12px; cursor: pointer;
  padding: 4px 10px; background: var(--bg); color: var(--text2); border: 1px solid var(--border);
  border-radius: 5px; }
.pnl-stop:hover { border-color: var(--primary); color: var(--primary); }

.pbar { height: 4px; background: var(--bg-tertiary); border-radius: 2px; overflow: hidden; }
.pbar-in { height: 100%; background: var(--primary); transition: width 0.3s; }
.plog { margin-top: 9px; max-height: 116px; overflow-y: auto; }
.plog-l { font-size: 11px; color: var(--text3); font-family: var(--font-mono); line-height: 1.8; }

/* DM-131：完成后的一行式轨迹条（替代常驻的"正在分析"进度面板） */
.pnl-done { display: flex; align-items: center; gap: 10px; padding: 6px 10px; margin-bottom: 10px;
  background: var(--bg-tertiary); border: 1px solid var(--border); border-radius: 4px; flex-wrap: wrap; }
.pnl-done-t { font-size: 11px; color: var(--text3); font-family: var(--font-mono); }
.pnl-done-b { font-size: 11px; color: var(--primary); background: none; border: none;
  cursor: pointer; padding: 0; }
.pnl-done-b:hover { text-decoration: underline; }
.pnl-done .plog { flex-basis: 100%; margin-top: 4px; max-height: 150px; }

.panel-err { border-color: var(--danger); color: var(--danger); font-size: 13px;
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.panel-err i { margin-right: 6px; }
/* T2：错误态内置重试入口（原来只有一行纯文本，用户得自己回左侧重新点） */
.err-retry { flex: none; padding: 5px 12px; font-size: 12px; cursor: pointer;
  background: var(--bg); color: var(--danger); border: 1px solid var(--danger); border-radius: 5px; }
.err-retry:disabled { opacity: .5; cursor: not-allowed; }
/* T2：输入框改了、下方报表还是上一次代码的 —— 过时提示条 */
.stale-hint { border-color: var(--warning); background: var(--warn-bg); color: #b45309;
  font-size: 12.5px; line-height: 1.6; }
.stale-hint i { margin-right: 6px; color: var(--warning); }
/* T73：停止后的中性提示条 + 重新分析按钮 */
.stop-hint { color: var(--text2); font-size: 12.5px; line-height: 1.6;
  display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.stop-hint i { margin-right: 6px; color: var(--text3); }
.stop-rerun { flex: none; padding: 5px 12px; font-size: 12px; cursor: pointer;
  background: var(--bg); color: var(--primary); border: 1px solid var(--primary); border-radius: 5px; }
.stop-rerun:disabled { opacity: .5; cursor: not-allowed; }
.link-retry { color: var(--primary); cursor: pointer; margin-left: 4px; }
/* ⚠️ 与上文 332 行的 flex:1 是同一条规则的两处来源——此处补齐排版属性，
   justify-content:flex-start 理由见上行注释。padding-top 收到 40px，避免贴面板顶太死。 */
.panel-empty { text-align: center; padding: 48px 24px; min-height: 420px;
  display: flex; flex-direction: column; align-items: center; justify-content: center; }
.empty-hero { margin-bottom: 26px; }
.empty-ico-wrap { width: 72px; height: 72px; border-radius: 20px; background: var(--primary-light);
  display: flex; align-items: center; justify-content: center; margin: 0 auto 16px; }
.empty-ico { font-size: 32px; color: var(--primary); }
.empty-t { font-size: 16px; font-weight: 600; color: var(--text); margin-bottom: 6px; }
.empty-s { font-size: 12.5px; color: var(--text3); }
.empty-steps { margin-top: 6px; text-align: left; display: flex; flex-direction: column; gap: 12px; width: 100%; max-width: 460px; }
.step { font-size: 12px; color: var(--text2); display: flex; align-items: flex-start; gap: 12px; line-height: 1.5; }
.step > i { flex: 0 0 34px; width: 34px; height: 34px; border-radius: 9px; background: var(--bg-secondary);
  color: var(--primary); font-size: 14px; display: flex; align-items: center; justify-content: center; }
.step-txt b { display: block; font-size: 12.5px; color: var(--text); font-weight: 600; margin-bottom: 2px; }
.step-txt span { font-size: 11.5px; color: var(--text3); }
.pool-toggle { width: 100%; border: 1px solid #e8edf5; background: #f8fafc; border-radius: 8px;
  padding: 8px 11px; font-size: 12px; color: #475569; cursor: pointer; display: flex;
  align-items: center; justify-content: space-between; transition: all .15s; }
.pool-toggle:hover { border-color: var(--primary); color: var(--primary); }

.verdict { display: flex; gap: 14px; align-items: flex-start; }
.verdict.g-strong { border-color: var(--rise); }
.verdict.g-weak { border-color: var(--primary-light); }
.verdict.g-wash { border-color: var(--border2); }
.verdict.g-fail { border-color: var(--danger); }
.v-badge { flex: 0 0 auto; font-size: 14px; font-weight: 500; padding: 8px 15px;
  border-radius: 4px; color: #fff; white-space: nowrap; }
.g-strong .v-badge { background: var(--rise); }
.g-weak .v-badge { background: var(--primary-light); }
.g-wash .v-badge, .g-fail .v-badge { background: var(--text3); }
.v-body { flex: 1; min-width: 0; }
.v-title { font-size: 14px; color: var(--text); font-weight: 500; }
.v-sub { font-size: 12px; color: var(--text3); margin-top: 3px; }
.v-reasons { margin: 9px 0 0; padding-left: 17px; }
.v-reasons li { font-size: 12px; color: var(--text2); line-height: 1.85; }

.combo-box { font-family: var(--font-mono); font-size: 12px; background: var(--bg-tertiary);
  border: 1px solid var(--border); border-radius: 4px; padding: 11px 13px; color: var(--text); line-height: 1.75; }
.attr { margin-top: 10px; font-size: 12px; color: var(--text2); line-height: 1.7; }
.attr i { color: var(--primary); margin-right: 6px; }
.attr b { font-family: var(--font-mono); color: var(--text); }
.attr.bad { color: var(--danger); }
.attr.bad b { color: var(--danger); }

.kv-row { display: flex; flex-wrap: wrap; gap: 8px 18px; }
.kv-i { font-size: 12px; color: var(--text2); font-family: var(--font-mono); }

.tbl { width: 100%; border-collapse: separate; border-spacing: 0; font-size: 12.5px;
  border: 1px solid #e8edf5; border-radius: 10px; overflow: hidden; }
.tbl th { text-align: left; padding: 10px 12px; background: #f8fafc; color: #334155;
  font-weight: 600; font-size: 12px; border-bottom: 1px solid #e2e8f0; white-space: nowrap;
  color: var(--text3); font-weight: 400; }
.tbl th.num, .tbl td.num { text-align: right; font-family: var(--font-mono); white-space: nowrap; font-variant-numeric: tabular-nums; }
.tbl td { padding: 9px 12px; border-bottom: 1px solid #f1f5f9; color: #475569; }
.tbl tbody tr:last-child td { border-bottom: none; }
.tbl tbody tr:hover td { background: #f8fafc; }
.tbl td:first-child { font-weight: 500; color: #1e293b; }
/* 末列若是文字说明则左对齐（.num 数字列除外，避免折数表的「超额」被拉左） */
.tbl th:last-child:not(.num), .tbl td:last-child:not(.num) { text-align: left; }
/* 末列若是文字说明则左对齐（.num 数字列除外，避免折数表的「超额」被拉左） */
.tbl th:last-child:not(.num), .tbl td:last-child:not(.num) { text-align: left; }
.tbl td.ctr { text-align: center; color: var(--text3); }
.tbl tr.row-best td { background: #eff6ff; }
.mono { font-family: var(--font-mono); }
.dim { color: var(--text3); }
.up { color: var(--rise); }
.down { color: var(--fall); }
.strong { font-weight: 500; }
.note-col { color: var(--text3); }

/* ── DM-133 严谨性审计 ── */
.sub-title { font-size: 12px; color: var(--text2); font-weight: 500; margin: 6px 0 6px; }
.tbl tr.row-warn td { background: #fffbeb; }   /* 高亮"当日成交"这一行（回测口径） */
.rigor-grid { display: flex; gap: 12px; margin-top: 14px; flex-wrap: wrap; }
.rigor-card { flex: 1 1 220px; min-width: 200px; padding: 10px 12px; border-radius: 5px;
  background: var(--bg-tertiary); border: 1px solid var(--border); }
.rc-t { font-size: 11px; color: var(--text3); margin-bottom: 5px; }
.rc-v { font-size: 17px; font-weight: 600; color: var(--text); line-height: 1.25; }
.rc-s { font-size: 11px; color: var(--text3); margin-top: 3px; line-height: 1.5; }
.warnc { color: var(--warning); }     /* 跨 0 = 不确定，用警告色而非涨跌色（--warning 定义在 styles/variables.css:21） */
.okc { color: var(--rise); }          /* 通过/为正 = 好；A股语境红=好 */

/* ── DM-137 数据边界声明块 ── */
.bd-box { margin-top: 14px; padding: 10px 12px; border-radius: 5px;
  background: var(--bg-tertiary); border: 1px solid var(--border); }
.bd-t { font-size: 12px; font-weight: 500; color: var(--text2); margin-bottom: 7px; }
.bd-t i { color: var(--text3); margin-right: 5px; }
.bd-row { display: flex; gap: 10px; font-size: 11px; color: var(--text3);
  line-height: 1.7; margin-bottom: 2px; }
.bd-k { flex: 0 0 56px; color: var(--text2); font-weight: 500; }
.bd-bias span:last-child { color: var(--warning); }   /* 偏差范围是最该被看见的一行 */
.rigor-verdict { margin: 12px 0 0; padding-left: 18px; }
.rigor-verdict li { font-size: 12px; color: var(--text2); line-height: 1.7; }

/* ── T74 人话版摘要（首屏顶部）+ 工程版折叠 ── */
.ps { border-left: 5px solid var(--border); }
/* T317：首屏只留「结论 / 怎么办 / 核心数字 / 风险」——技术说明在工程版已有对应面板，首屏隐藏 */
.ps > .ps-life, .ps > .ps-fold, .ps > .ps-exec { display: none; }
.ps.ps-red { border-left-color: var(--danger); background: var(--rise-bg); }
.ps.ps-yellow { border-left-color: var(--warning); background: var(--warn-bg); }
.ps.ps-green { border-left-color: var(--rise); background: var(--ok-bg); }
.ps-head { display: flex; align-items: center; gap: 12px; }
.ps-dot { font-size: 26px; line-height: 1; }
.ps-headtext { flex: 1; min-width: 0; }
.ps-tag { font-size: 11px; color: var(--text3); letter-spacing: .5px; }
.ps-one { font-size: 19px; font-weight: 700; color: var(--text); margin-top: 3px; line-height: 1.4; }

/* T76：致命项硬信号（首屏常显，不随工程版折叠） */
.ps-block { margin-top: 12px; padding: 9px 12px; font-size: 12.5px; line-height: 1.7;
  color: var(--danger); background: var(--rise-bg);
  border: 1px solid var(--danger); border-radius: 5px; }
.ps-block i { margin-right: 5px; }
.ps-block-items { color: var(--text2); }

/* T77：配方状态行（首屏常显，不随工程版折叠） */
.ps-life { display: flex; align-items: center; gap: 8px; flex-wrap: wrap;
  margin-top: 10px; font-size: 12.5px; color: var(--text2); }
.ps-life-tag { font-size: 11px; color: var(--text3); padding: 1px 7px;
  border: 1px solid var(--border); border-radius: 10px; }
.ps-life-label { font-weight: 600; color: var(--text); }
.ps-life-trend { color: var(--text3); }

/* T89：折数敏感性稳定性提示（首屏常显，随结论一并给出"这份结论只对当前折数成立"） */
.ps-fold { display: flex; align-items: flex-start; gap: 6px; margin-top: 9px;
  font-size: 12px; line-height: 1.7; color: var(--text3); }
.ps-fold i { margin-top: 4px; color: var(--warning); flex: 0 0 auto; }

.ps-nums { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 10px; margin-top: 14px; }
.ps-num { padding: 10px 12px; background: var(--bg); border: 1px solid var(--border); border-radius: 6px; }
.ps-num-label { font-size: 11px; color: var(--text3); }
.ps-num-value { font-size: 18px; font-weight: 700; color: var(--text);
  font-family: var(--font-mono); margin: 3px 0 4px; }
.ps-num-plain { font-size: 11.5px; color: var(--text2); line-height: 1.6;
  display: -webkit-box; -webkit-line-clamp: 3; -webkit-box-orient: vertical; overflow: hidden; }
/* T317：后两个次要指标（可信度/样本）弱化，前三个核心数字保持实心卡片 */
.ps-num.minor { background: transparent; border-style: dashed; }
.ps-num.minor .ps-num-value { font-size: 15px; font-weight: 600; color: #475569; }
.ps-num.minor .ps-num-plain { font-size: 10.5px; color: #94a3b8; }

.ps-risks { margin-top: 14px; }
.ps-sec-t { font-size: 12px; font-weight: 600; color: var(--primary-light); margin-bottom: 5px; }
.ps-sec-t i { margin-right: 5px; color: var(--warning); }
.ps-risks ul { margin: 0; padding-left: 18px; }
.ps-risks li { font-size: 12.5px; color: var(--text2); line-height: 1.8; }

.ps-advice { margin-top: 13px; padding: 10px 12px; font-size: 13px; line-height: 1.7;
  background: var(--primary-lighter); border-left: 3px solid var(--primary);
  border-radius: 0 5px 5px 0; }
.ps-advice i { color: var(--primary); margin-right: 5px; }

/* T138：成交口径披露（首屏一行）—— 与「要当心的」同层，弱化配色（信息性而非告警） */
.ps-exec { margin-top: 12px; padding: 8px 12px; font-size: 12.5px; line-height: 1.7;
  color: var(--text2); background: var(--bg2, rgba(127,127,127,.06));
  border-left: 3px solid var(--border, rgba(127,127,127,.35)); border-radius: 0 5px 5px 0; }
.ps-exec i { color: var(--text2); margin-right: 6px; opacity: .8; }

.eng-bar { display: flex; align-items: center; justify-content: space-between; gap: 10px;
  margin: 2px 0 10px; padding: 7px 12px; background: var(--bg-tertiary);
  border: 1px solid var(--border); border-radius: 5px; flex-wrap: wrap; }
.eng-bar-t { font-size: 12px; color: var(--text3); }
.eng-bar-t i { color: var(--primary); margin-right: 5px; }
.eng-bar-b { flex: none; padding: 4px 12px; font-size: 12px; cursor: pointer;
  background: var(--bg); color: var(--primary); border: 1px solid var(--primary);
  border-radius: 5px; }
.eng-bar-b:hover { filter: brightness(1.08); }

@media (max-width: 1100px) {
  .evolve-layout { flex-direction: column; }
  /* T72：基类 `.evolve-side { flex:0 0 340px; max-width:340px }` 的 max-width 未在此复位 ⇒
     列布局下侧栏仍被卡在 340px（实测 375 视口：side 340 vs 容器 355）＝右侧留 15px 空档、卡片不满宽。
     补 max-width:none 使其真正 width:100%（可逆：删掉即回退）。 */
  .evolve-side { flex: 1; width: 100%; max-width: none; position: static; }
}

/* T159：窄屏（≤640px）数字卡横向排布 —— 375 下 5 张卡单列堆叠占 674px（首屏面板的 45%），
   把「要当心的 / 披露行 / 怎么办」整体推出首屏（实测「怎么办」落在距顶 1.79 屏）。
   窄屏改 2 列 + 紧凑 ⇒ 实测面板 1481→1295px（−186px）、数字卡 674→493px（−27%），
   首屏从「约 2 张卡」变为「4/5 张卡」。桌面/平板（>640px）不受影响（原 auto-fit 180px 不变）。
   可逆：删掉本块即回退。 */
@media (max-width: 640px) {
  .ps-nums { grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 8px; margin-top: 10px; }
  .ps-num { padding: 8px 10px; }
  .ps-num-label { font-size: 10.5px; }
  .ps-num-value { font-size: 16px; margin: 2px 0 3px; }
  .ps-num-plain { font-size: 11px; line-height: 1.5; }
}

/* T179：最小机型（≤360px，如 320）补齐 2 列 —— T159 的 `minmax(140px,1fr)` 需容器内宽 ≥288px
   才落 2 列，而真链路实测 320 视口下 `.ps-nums` 内宽仅 **266px** ⇒ auto-fit 退回 1 列，
   「数字卡压 2 列」的密度改善在最小机型上失效（卡片重新竖排 5 行）。本块用 `repeat(2, minmax(0,1fr))`
   强制恰 2 列（不依赖容器宽；实测 2 列下无横向溢出、单元宽 ≈129px）。
   必须排在 `max-width:640px` 块**之后**（同特异度，后写者胜）。可逆：删掉本块即回退。 */
@media (max-width: 360px) {
  .ps-nums { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
</style>

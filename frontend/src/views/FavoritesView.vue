<template>
  <ErrorBoundary>
  <div class="favorites-layout">
    <!-- ═══════════ 左侧：自选列表（保留） ═══════════ -->
    <div class="favorites-left" ref="leftPanelRef">
      <div class="card fav-card">
        <div class="card-title-row">
          <h3 class="card-title"><i class="fas fa-star"></i> 我的自选 <span class="fav-count">{{ filteredList.length }}/{{ favoritesStore.list.length }}</span></h3>
          <div class="title-actions">
            <!-- M67：数据所属交易日（区别于 lastPriceUpdate=刷新时刻）。凌晨/盘前/隔日二者会分叉，
                 只显「刷新于 X」会把上一交易日收盘价渲得像刚有行情（M55/M58 同族）。 -->
            <span class="fav-datadate" v-if="dataDate" :title="`下方行情数据所属交易日（服务端刷新时刻：${lastPriceUpdate || '—'}）`">数据日 {{ dataDate }}</span>
            <span class="price-update-time" v-if="lastPriceUpdate" title="行情数据刷新时间（服务端时刻）"><i class="fas fa-clock"></i> {{ lastPriceUpdate }}</span>
            <button class="btn btn-sm btn-outline" @click="refreshAll" title="刷新全部实时价格"><i class="fas fa-sync-alt"></i></button>
          </div>
        </div>
        <div class="fav-toolbar">
          <div class="input-group">
            <input type="text" v-model="addCode" placeholder="代码/名称添加" @keydown.enter="addFav">
            <button class="btn btn-sm btn-primary" @click="addFav" title="添加股票到自选列表"><i class="fas fa-plus"></i></button>
          </div>
        </div>
        <div class="fav-toolbar">
          <select v-model="curGroup" class="group-select" title="分组切换">
            <option v-for="g in groups" :key="g" :value="g">{{ g }}</option>
          </select>
          <div class="input-group search-box">
            <i class="fas fa-search search-ico"></i>
            <input type="text" v-model="searchText" placeholder="搜索代码/名称">
          </div>
        </div>
        <div class="industry-chips" v-if="industryList.length">
          <button class="ind-nav" @click="scrollChips(-1)" title="查看前一组标签"><i class="fas fa-chevron-left"></i></button>
          <div class="industry-scroll" ref="chipsScrollRef">
            <button class="ind-chip" :class="{on: curIndustry===''}" @click="curIndustry=''">全部</button>
            <button v-for="ind in industryList" :key="ind" class="ind-chip" :class="{on: curIndustry===ind}" @click="curIndustry=ind">{{ ind }}</button>
          </div>
          <button class="ind-nav" @click="scrollChips(1)" title="查看更多标签"><i class="fas fa-chevron-right"></i></button>
        </div>
        <!-- M34：列表加载失败（保留旧列表）时的错误提示条 + 重试；与"真·无自选"区分 -->
        <div v-if="favLoadErr && favoritesStore.list.length" class="fav-load-err" @click="reloadFavorites" title="点击重试加载自选列表">
          <i class="fas fa-triangle-exclamation"></i>
          <span>自选列表刷新失败：{{ favLoadErr }}（当前显示上次数据，点击重试）</span>
        </div>
        <div v-if="favoritesStore.list.length" class="table-container" ref="tableContainerRef">
          <table class="fav-table">
            <thead>
              <tr>
                <th class="sortable" :class="sortKey==='code'?'sorted':''" @click="toggleSort('code')">代码<span class="sort-arrow" v-if="sortKey==='code'">{{ sortDir==='asc'?'▲':'▼' }}</span></th>
                <th>名称</th>
                <th class="sortable" :class="sortKey==='price'?'sorted':''" @click="toggleSort('price')">现价</th>
                <th class="sortable" :class="sortKey==='change'?'sorted':''" @click="toggleSort('change')">涨跌幅</th>
                <th class="sortable" :class="sortKey==='volume'?'sorted':''" @click="toggleSort('volume')">成交量</th>
                <th class="sortable" :class="sortKey==='mcap'?'sorted':''" @click="toggleSort('mcap')">市值</th>
                <th class="ctx-th" aria-label="操作"></th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="f in sortedList" :key="f.code" data-ctx-touch @click="selectStock(f)" @contextmenu.prevent="showContextMenu($event, f)" @pointerdown.right="showContextMenu($event, f)"
                @mouseenter="showIndTip($event, f.industry)" @mouseleave="hideIndTip()" :class="{selected:selCode===f.code}">
                <td class="code-cell">{{ shortCode(f.code) }}</td>
                <td class="name-cell">
                  <div class="name-wrap">
                    <span class="fav-name">{{ f.name }}</span>
                    <!-- T692（2026-11-21 回退修复）：`` 曾于 T691 被塞进名称列且**桌面也常显**
                         ⇒ 每行名字后面多出一个 20×20 的「⋯」（用户："瞎搞做了三个点按钮"）。
                         现在两个入口分工明确，互不重叠：
                           · `.ctx-more-inline`（本行）—— 只在 coarse 指针（触屏）显示；
                             窄屏时末列会被挤出可視区、要横向滑动才点得到，所以触屏走这一个。
                           · 末列 `.ctx-td` 的 `` —— 只在 coarse 显示（fine 下 display:none，
                             见 assets/style.css），且触屏时被隐藏，避免两个入口并存。 -->
                    <!-- T163：停牌/未开盘（有价无成交）——与真实平盘区分（原先逐字同形 = 误导） -->
                    <!-- T276：零成交且数据日 >15 天 ⇒ 「残值价」（与洞察页同口径，不再只说「尚无成交」） -->
                    <span v-if="f._noTrade" class="fav-notrade" :class="{ 'fav-stale': f._staleQuote }" :title="f._staleQuote ? QUOTE_STALE_HINT : NO_TRADE_HINT">{{ f._staleQuote ? QUOTE_STALE_LABEL : NO_TRADE_LABEL }}</span>
                  </div>
                  <div v-if="sigOf(f.code).length" class="fav-sigs">
                    <span v-for="sg in sigOf(f.code).slice(0, 2)" :key="sg.type" class="fav-sig" :class="sg.level">{{ sg.text }}</span>
                    <span v-if="sigOf(f.code).length > 2" class="fav-sig-more" :title="'还有 ' + (sigOf(f.code).length - 2) + ' 个信号'">+{{ sigOf(f.code).length - 2 }}</span>
                  </div>
                </td>
                <td :class="f._noTrade ? (f._staleQuote ? 'notrade stale-price' : 'notrade') : profitClass(f._changePct||0)" :title="f._staleQuote ? QUOTE_STALE_HINT : ''">{{ fmtPrice(f._price) }}</td>
                <td :class="f._noTrade ? 'notrade' : profitClass(f._changePct||0)">{{ f._noTrade ? '--' : fmtPct(f._changePct) }}</td>
                <td class="num-cell">{{ fmtVol(f._volume) }}</td>
                <td class="num-cell">{{ fmtMcap(f._mcap) }}</td>
                <td class="ctx-td"></td>
              </tr>
            </tbody>
          </table>
          <!-- 行业悬浮提示（固定在列表容器右上角内侧：位置稳定、内容完整、不遮挡鼠标）
              注意：必须 Teleport 到 body——.fav-card 有 backdrop-filter 会创建包含块，
              内部 fixed 元素会被错误地相对卡片定位（right/top 坐标系错乱） -->
          <Teleport to="body">
            <div v-if="hoverInd" class="fav-ind-tip" :style="{right: indTipPos.right + 'px', top: indTipPos.top + 'px'}">
              <i class="fas fa-industry"></i> {{ shortIndustry(hoverInd) }}
            </div>
          </Teleport>
        </div>
        <!-- M34：加载失败且无旧数据时，错误空态（区别于"真·无自选"），点击重试 -->
        <div v-else-if="favLoadErr" class="fav-empty fav-empty-err" @click="reloadFavorites" title="点击重试加载自选列表">
          <i class="fas fa-triangle-exclamation"></i>
          <span>自选列表加载失败：{{ favLoadErr }}</span>
          <span class="fav-empty-retry">点击重试</span>
        </div>
        <div v-else class="fav-empty"><i class="fas fa-star"></i><span>暂无自选，输入代码添加</span></div>
      </div>
    </div>

    <!-- ═══════════ 右侧：信息看板（全新设计 v2） ═══════════ -->
    <div class="favorites-right" ref="favRightRef">
      <div class="indices-strip">
        <div class="index-item" v-for="idx in indicesList" :key="idx.name" :title="idx.valid ? '' : '指数数据源暂不可用'">
          <span class="index-name">{{ idx.name }}</span>
          <span class="index-price" :class="idx.change>=0?'up':idx.change<0?'down':'flat'">{{ idx.valid ? fmtQuotePrice(idx.price) : '—' }}</span>
          <span class="index-chg" :class="idx.chgPct>0?'up':idx.chgPct<0?'down':'flat'">{{ idx.valid ? (idx.chgPct>0?'+':'') + formatNum(idx.chgPct) + '%' : '—' }}</span>
        </div>
      </div>

      <!-- 未选中引导 -->
      <div v-if="!selStock" class="board-empty">
        <i class="fas fa-mouse-pointer"></i>
        <div class="board-empty-title">点击左侧股票查看信息看板</div>
        <div class="board-empty-sub">行情 · 基本面 · 资金流 · 近期交易 · 新闻 一屏尽览</div>
      </div>

      <!-- 信息看板 -->
      <div v-else class="info-board">
        <!-- 加载遮罩 -->
        <div v-if="detailLoading" class="board-loading"><i class="fas fa-spinner fa-spin"></i> 加载 {{ selStock.name }} 数据...</div>

        <!-- T267：查无此股（后端 detail `code_not_found`，T264 下发）——**整段替代式空态**。
             原实现只把两源错误文案塞进 M16 通用 banner（`rtErr`/`biErr` 两行）+ 无条件「重试」：
             错码重试一万次也不会出现（30s 负缓存还会让它秒回 ⇒ 用户以为「点了没反应」），
             且下方 10 张派生卡仍会渲成 `--` / `¥0.00` 的半成品（DM-373「失败 vs 无数据」家族）。
             此处按 reason 分叉：查无此股 → 专用空态、**无重试**、不渲任何派生卡；源故障仍走下方可重试 banner。 -->
        <div v-if="codeNotFound" class="board-card full fav-notfound" :title="negativeCached ? '该结果来自 30 秒内的重复查询（负缓存），重复点击会立即返回' : ''">
          <i class="fas fa-search"></i>
          <div class="fav-notfound-body">
            <div class="fav-notfound-title">未找到该代码对应的股票</div>
            <div class="fav-notfound-sub">代码「{{ shortCode(selStock.code) }}」不在当前股票清单中，也没有行情与基本面数据。请核对代码是否输错；若该股已退市或换码，请把它从自选中删除。</div>
            <div class="fav-notfound-hint" v-if="negativeCached">该结果已缓存，30 秒内重复点击会直接返回</div>
            <!-- T274：空态让用户「从自选中删除」却不给入口 —— 删除入口原本只在左侧行的
                 右键菜单（`.ctx-item` / `ctxRemoveFav`），第一次用户找不到，只能对着文案干瞪眼。
                 此按钮复用同一条 `removeFav`（含确认弹窗 + 失败消费），删完清空选中、回到引导态。 -->
            <div class="fav-notfound-actions">
              <button class="btn btn-sm btn-outline fav-notfound-del" @click="removeFav(selStock.code)" title="从自选列表移除这只股票（会先弹出确认）">
                <i class="fas fa-trash"></i> 从自选中移除
              </button>
            </div>
          </div>
        </div>

        <template v-if="!codeNotFound">
        <!-- ① 价格主卡（全宽） -->
        <div class="board-card price-card" :class="profitClass(rt?.change)">
          <div class="price-main">
            <div class="price-name">{{ selStock.name }} <span class="price-code">{{ shortCode(selStock.code) }}</span>
              <i v-if="selStock.industry" class="ind-tag" :title="selStock.industry">{{ shortIndustry(selStock.industry) }}</i>
              <!-- T276：残值价 badge —— 同一只退市股在这里与洞察页给出同一句话（不再是只写「尚无成交」） -->
              <span v-if="rtStale" class="hd-tag rt-stale" :title="QUOTE_STALE_HINT">{{ QUOTE_STALE_LABEL }}</span>
            </div>
            <div class="price-big" :class="{ 'price-stale': rtStale }" :title="rtStale ? QUOTE_STALE_HINT : ''">{{ rt?.price != null ? fmt(rt.price) : '--' }}</div>
            <div class="price-chg" :class="{ 'chg-stale': rtStale }">{{ rtStale ? (QUOTE_STALE_LABEL + '（停牌/退市前最后成交价，涨跌幅不适用）') : (rtNoTrade ? '尚无成交（未开盘 / 停牌）' : (rt?.change != null ? ((rt.change>=0?'+':'')+fmt(rt.change)) + '　' + fmt(rt.changePercent) + '%' : '--')) }}</div>
          </div>
          <div class="price-meta">
            <div class="price-quick">
              <span>昨收 {{ fmt(rt?.prev_close) }}</span><span>今开 {{ rtNoTrade ? '--' : fmt(rt?.open) }}</span><span>最高 {{ rtNoTrade ? '--' : fmt(rt?.high) }}</span><span>最低 {{ rtNoTrade ? '--' : fmt(rt?.low) }}</span>
            </div>
            <div class="price-actions">
              <span class="update-time"><i class="fas fa-clock"></i> {{ fmtTimeOnly(rt?.time) }}</span>
              <!-- M94：尚无成交（停牌/未开盘）时，`rt.time` 是抓取时刻，非行情所属日 —— 并列显示
                   「数据截止 X」（个股末根 bar 日）避免用户误以为「刚更新」（M93 裁决②）。
                   T189：长期停牌股该 bar 日可远早于今日（实测 002388→2026-09-30）⇒ 断更时加披露，
                   阈值/文案复用 `utils/quoteState.js` 唯一真相源（同 T188 K线面）。 -->
              <span v-if="rtNoTrade && detailDate" class="detail-datadate" :class="{ 'data-stale': detailStale }" :title="detailStale ? STALE_KLINE_HINT : '行情数据所属交易日（该股最后有成交的交易日；左侧为抓取时刻）'"><i class="fas fa-calendar-day"></i> 数据截止 {{ detailDate }}<template v-if="detailStale"> · {{ STALE_KLINE_LABEL }}</template></span>
              <button class="btn btn-sm btn-outline" @click="jumpToKline(selStock.code)"><i class="fas fa-chart-area"></i> K线</button>
              <button class="btn btn-sm btn-outline" @click="jumpToAnalysis(selStock.code)"><i class="fas fa-robot"></i> 分析</button>
              <button class="btn btn-sm btn-outline" @click="refreshDetail" :disabled="detailLoading"><i class="fas fa-sync-alt" :class="detailLoading?'fa-spin':''"></i> 刷新</button>
            </div>
          </div>
        </div>

        <!-- T236：已退市警示。名称以「退」结尾（退市整理期/终止上市命名规则）→ 估值卡市值/股本已归 0，
             此处显式提示，避免「--」被读成「数据缺失」或把残留快照当正常数值（与 KlineQuotePanel 同口径）。 -->
        <div v-if="!detailLoading && delisted" class="board-card full board-error">
          <i class="fas fa-triangle-exclamation"></i>
          <div class="board-error-body">该股票<b>已退市</b>（名称带「退」后缀）。估值/股本字段已置空，行情为退市前残留快照，仅供参考。</div>
        </div>

        <!-- M16：数据源故障不再静默空白——后端 detail 返回 realtime_error/basic_info_error 时给出提示+重试入口 -->
        <!-- M21：并入 kline / profile 两条子链失败——否则 7 张派生卡只会显示「暂无…」，用户分不清"源故障"与"真没有" -->
        <!-- M38：detail 链真失败（rtErr/biErr）时 ②实时行情/④成本计算/⑪公司概况 卡片级文案与「真·无数据」区分
             （原 ② 渲 `--`、④ 渲误导性 `¥0.00`、⑪ 渲「暂无公司信息」且无警示），并让 banner 点名受影响卡。
             ③估值 属**混合来源卡**（rt + bi + 后补 profile 的 bps/总股本）→ 按 M22/DM-367 口径**不做整卡失败态**，不进点名清单。 -->
        <div v-if="!detailLoading && (rtErr || biErr || klineErr || profileErr)" class="board-card full board-error">
          <i class="fas fa-triangle-exclamation"></i>
          <div class="board-error-body">
            <div v-if="rtErr" class="board-error-line">实时行情：{{ rtErr }}（影响：实时行情 · 成本计算）</div>
            <div v-if="biErr" class="board-error-line">基本信息：{{ biErr }}（影响：公司概况）</div>
            <div v-if="klineErr" class="board-error-line">K线数据：{{ klineErr }}（影响：区间表现 · 涨跌统计 · 近期交易 · 换手活跃）</div>
            <div v-if="profileErr" class="board-error-line">基本面数据：{{ profileErr }}（影响：基本面 · 资金流向 · 新闻与信号）</div>
          </div>
          <button class="btn btn-sm btn-outline" @click="refreshDetail(selStock)" :disabled="detailLoading">
            <i class="fas fa-sync-alt" :class="detailLoading ? 'fa-spin' : ''"></i> 重试
          </button>
        </div>

        <!-- ②③④ 行情/估值/成本 -->
        <div class="board-card">
          <div class="card-hd"><i class="fas fa-exchange-alt"></i> 实时行情
            <!-- T276：残值价优先于「尚无成交」——退市/换码股的重点是「这不是今日价」 -->
            <span v-if="rtStale" class="hd-tag rt-stale" :title="QUOTE_STALE_HINT">{{ QUOTE_STALE_LABEL }}（非今日成交）</span>
            <span v-else-if="rtNoTrade" class="hd-tag rt-notrade">尚无成交（未开盘 / 停牌）</span>
          </div>
          <div v-if="rt" class="kv-grid">
            <div class="kv"><span class="k">昨收</span><span class="v">{{ fmt(rt?.prev_close) }}</span></div>
            <div class="kv"><span class="k">今开</span><span class="v">{{ rtNoTrade ? '--' : fmt(rt?.open) }}</span></div>
            <div class="kv"><span class="k">最高</span><span class="v" :class="rtNoTrade ? '' : 'up'">{{ rtNoTrade ? '--' : fmt(rt?.high) }}</span></div>
            <div class="kv"><span class="k">最低</span><span class="v" :class="rtNoTrade ? '' : 'down'">{{ rtNoTrade ? '--' : fmt(rt?.low) }}</span></div>
            <div class="kv"><span class="k">成交量</span><span class="v">{{ fmtVol(rt?.volume) }}</span></div>
            <div class="kv"><span class="k">成交额</span><span class="v">{{ fmtVol(rt?.amount) }}</span></div>
            <div class="kv"><span class="k">振幅</span><span class="v">{{ amp }}</span></div>
            <div class="kv"><span class="k">换手率</span><span class="v">{{ fmtPercent(rt?.turnover) }}</span></div>
          </div>
          <div v-else-if="detailLoading" class="card-empty card-pending">行情数据加载中…</div>
          <div v-else-if="rtErr" class="card-empty card-error">实时行情获取失败，见顶部提示</div>
          <div v-else class="card-empty">暂无实时行情</div>
        </div>
        <div class="board-card">
          <div class="card-hd"><i class="fas fa-chart-pie"></i> 估值</div>
          <div class="kv-grid">
            <div class="kv"><span class="k">市盈率(动)</span><span class="v">{{ valuation.pe }}</span></div>
            <div class="kv"><span class="k">市净率</span><span class="v">{{ valuation.pb }}</span></div>
            <div class="kv"><span class="k">总市值</span><span class="v">{{ valText(valuation.mcap) }}</span></div>
            <div class="kv"><span class="k">流通市值</span><span class="v">{{ valText(valuation.fcap) }}</span></div>
            <div class="kv"><span class="k">总股本</span><span class="v">{{ valText(valuation.share) }}</span></div>
            <div class="kv"><span class="k">流通股</span><span class="v">{{ valText(valuation.fshare) }}</span></div>
          </div>
        </div>
        <div class="board-card">
          <div class="card-hd"><i class="fas fa-calculator"></i> 成本计算</div>
          <template v-if="rt">
            <div class="kv-grid">
              <div class="kv"><span class="k">买入100股</span><span class="v">{{ formatMoney((rt?.price||0)*100) }}</span></div>
              <div class="kv"><span class="k">买入500股</span><span class="v">{{ formatMoney((rt?.price||0)*500) }}</span></div>
              <div class="kv"><span class="k">买入1000股</span><span class="v">{{ formatMoney((rt?.price||0)*1000) }}</span></div>
              <div class="kv"><span class="k">涨跌额</span><span class="v" :class="profitClass(rt?.change)">{{ (rt?.change||0)>=0?'+':'' }}{{ fmt(rt?.change) }}</span></div>
              <div class="kv"><span class="k">涨停价</span><span class="v">{{ fmtZt(rt?.prev_close, selStock?.code, isSTStock) }}</span></div>
              <div class="kv"><span class="k">跌停价</span><span class="v">{{ fmtDt(rt?.prev_close, selStock?.code, isSTStock) }}</span></div>
            </div>
            <div class="cost-note">金额未含手续费/佣金</div>
          </template>
          <div v-else-if="detailLoading" class="card-empty card-pending">行情数据加载中…</div>
          <div v-else-if="rtErr" class="card-empty card-error">实时行情获取失败，成本无法计算，见顶部提示</div>
          <div v-else class="card-empty">暂无实时行情，无法计算成本</div>
        </div>

        <!-- ⑤ 基本面（中文显示） -->
        <div class="board-card">
          <div class="card-hd"><i class="fas fa-building"></i> 基本面 <span class="hd-tag" v-if="fundData?.report_date">{{ fundData.report_date }}</span></div>
          <div v-if="fundDisplay" class="kv-grid">
            <div class="kv" v-for="(row, i) in fundDisplay" :key="i"><span class="k">{{ row.label }}</span><span class="v" :class="row.cls">{{ row.text }}</span></div>
          </div>
          <div v-else-if="profilePending" class="card-empty card-pending">基本面数据加载中…</div>
          <div v-else-if="profileErr" class="card-empty card-error">财报数据获取失败，见顶部提示</div>
          <div v-else class="card-empty">暂无财报数据</div>
        </div>


        <!-- ⑥ 资金流向（跨2列：主力+方向条 / 4分项 / 5日） -->
        <div class="board-card span2 flow-card">
          <div class="card-hd"><i class="fas fa-arrow-trend-up"></i> 资金流向 <span class="hd-tag" v-if="flowData?.date">{{ flowData.date }}</span></div>
          <div v-if="flowData" class="flow-v2">
            <div class="flow-row1">
              <span class="flow-num" :class="numClass(flowData.main_net)">{{ fmtYi(flowData.main_net) }}</span>
              <span class="flow-tag" :class="numClass(flowData.main_net)">{{ flowData.main_net>=0?'净流入':'净流出' }}</span>
              <span class="flow-pct" v-if="flowData.main_pct!==undefined" :class="numClass(flowData.main_pct)">{{ fmtPct(flowData.main_pct) }}</span>
              <div class="flow-bar">
                <div class="flow-bar-fill" :class="numClass(flowData.main_net)" :style="{width: flowPct(flowData) + '%'}"></div>
              </div>
              <span class="flow-5d" :class="numClass(flowData.main_5d)">5日 {{ fmtYi(flowData.main_5d) }}</span>
              <span class="flow-5d" :class="numClass(flowData.super_5d)">超大5日 {{ fmtYi(flowData.super_5d) }}</span>
            </div>
            <div class="flow-break">
              <div class="flow-chip" v-for="item in flowBreakdown" :key="item.label">
                <span class="fc-k">{{ item.label }}</span>
                <span class="fc-v" :class="numClass(parseFloat(item.val))">{{ item.val }}</span>
              </div>
            </div>
          </div>
          <div v-else-if="profilePending" class="card-empty card-pending">资金流向数据加载中…</div>
          <div v-else-if="profileErr" class="card-empty card-error">资金流向获取失败，见顶部提示</div>
          <div v-else class="card-empty">暂无资金流向数据</div>
        </div>

        <!-- ⑦ 区间表现（跨2列，6格：区间涨跌 + 今年来 + 52周位置） -->
        <div class="board-card span2 range-card">
          <div class="card-hd"><i class="fas fa-arrows-up-down"></i> 区间表现 <span class="hd-tag">近5/20/60日 · 今年来 · 52周</span></div>
          <div v-if="rangeItems.length" class="range-grid range6">
            <div class="range-item" v-for="(r, k) in rangeItems" :key="k">
              <span class="range-k">{{ r.label }}</span>
              <span class="range-v" :class="r.price ? 'neutral' : numClass(r.val)">
                <template v-if="r.price">{{ fmtN(r.val) }}<i class="range-sub" :class="r.dist!=null && r.dist!==0 ? numClass(r.dist) : ''">{{ r.dist!=null ? fmtPct(r.dist) : '' }}</i></template>
                <template v-else>{{ fmtPct(r.val) }}</template>
              </span>
            </div>
          </div>
          <div v-else-if="klinePending" class="card-empty card-pending">区间数据加载中…</div>
          <div v-else-if="klineNewListing" class="card-empty">新上市，暂无历史K线</div>
          <div v-else-if="klineErr" class="card-empty card-error">区间数据获取失败，见顶部提示</div>
          <div v-else class="card-empty">暂无区间数据</div>
          <div v-if="rangeItems.length && irregularDays.length" class="range-note">含 {{ irregularDays.length }} 个无涨跌幅交易日（新股上市前5日 / 退市整理等），本卡区间值已含该口径</div>
        </div>

        <!-- ⑫ 涨跌统计（跨2列，kline 实时算：近20日涨跌天数/最大单日涨跌） -->
        <div class="board-card span2">
          <div class="card-hd"><i class="fas fa-arrows-alt-v"></i> 涨跌统计 <span class="hd-tag">近20日</span></div>
          <div v-if="winStats" class="kv-grid">
            <div class="kv"><span class="k">上涨天数</span><span class="v up">{{ winStats.up }}</span></div>
            <div class="kv"><span class="k">下跌天数</span><span class="v down">{{ winStats.down }}</span></div>
            <div class="kv"><span class="k">最大单日涨幅</span><span class="v up">{{ fmtPct(winStats.maxUp) }}</span></div>
            <div class="kv"><span class="k">最大单日跌幅</span><span class="v down">{{ fmtPct(winStats.maxDown) }}</span></div>
            <div class="kv"><span class="k">连涨天数</span><span class="v up">{{ winStats.streakUp }}</span></div>
            <div class="kv"><span class="k">连跌天数</span><span class="v down">{{ winStats.streakDown }}</span></div>
          </div>
          <div v-else-if="klinePending" class="card-empty card-pending">统计数据加载中…</div>
          <div v-else-if="klineNewListing" class="card-empty">新上市，暂无历史K线</div>
          <div v-else-if="klineErr" class="card-empty card-error">统计数据获取失败，见顶部提示</div>
          <div v-else class="card-empty">暂无统计</div>
          <div v-if="irregularRecent20.length" class="range-note">近20日含 {{ irregularRecent20.length }} 个无涨跌幅交易日，「最大单日涨/跌幅」已含该口径</div>
        </div>

        <!-- ⑬ 换手活跃（跨2列：换手率/量比/成交额/放量倍数/振幅） -->
        <div class="board-card span2 act-card">
          <div class="card-hd"><i class="fas fa-fire"></i> 换手活跃</div>
          <div v-if="actStats" class="kv-grid">
            <div class="kv"><span class="k">换手率</span><span class="v">{{ actStats.turnover }}</span></div>
            <div class="kv"><span class="k">量比(5日均)</span><span class="v" :class="actStats.hasKline ? numClass(actStats.volRatio-1) : ''">{{ actStats.ratio }}</span></div>
            <div class="kv"><span class="k">成交额</span><span class="v">{{ fmtVol(actStats.amount) }}</span></div>
            <div class="kv"><span class="k">成交量</span><span class="v">{{ fmtVol(actStats.volume) }}</span></div>
            <div class="kv"><span class="k">振幅</span><span class="v">{{ actStats.amp }}</span></div>
          </div>
          <div v-else-if="klinePending" class="card-empty card-pending">活跃度数据加载中…</div>
          <div v-else-if="klineNewListing" class="card-empty">新上市，暂无历史K线</div>
          <div v-else-if="klineErr" class="card-empty card-error">活跃度数据获取失败，见顶部提示</div>
          <div v-else class="card-empty">暂无数据</div>
        </div>

        <!-- ⑧ 近10日行情（跨2列） -->
        <div class="board-card span2">
          <div class="card-hd"><i class="fas fa-chart-bar"></i> 近期交易</div>
          <div v-if="recentKline.length" class="mini-table-wrap">
            <table class="mini-table">
              <thead><tr><th>日期</th><th>开</th><th>高</th><th>低</th><th>收</th><th>涨跌幅</th><th>成交量</th></tr></thead>
              <tbody>
                <tr v-for="k in recentKline" :key="k.time">
                  <td>{{ k.time }}</td>
                  <td>{{ fmtN(k.open) }}</td>
                  <td class="up">{{ fmtN(k.high) }}</td>
                  <td class="down">{{ fmtN(k.low) }}</td>
                  <td class="strong">{{ fmtN(k.close) }}</td>
                  <td :class="profitClass(k.chg)">{{ fmtPct(k.chg) }}</td>
                  <td>{{ fmtVol(k.volume) }}</td>
                </tr>
              </tbody>
            </table>
          </div>
          <div v-else-if="klinePending" class="card-empty card-pending">行情数据加载中…</div>
          <div v-else-if="klineNewListing" class="card-empty">新上市，暂无历史K线</div>
          <div v-else-if="klineErr" class="card-empty card-error">行情数据获取失败，见顶部提示</div>
          <div v-else class="card-empty">暂无行情数据</div>
        </div>

        <!-- ⑪ 公司概况（跨2列，填满中排） -->
        <div class="board-card span2">
          <div class="card-hd"><i class="fas fa-industry"></i> 公司概况</div>
          <div v-if="companyInfo && Object.keys(companyInfo).length" class="kv-grid">
            <div class="kv" v-for="(v,k) in companyInfo" :key="k"><span class="k">{{ k }}</span><span class="v long" :class="pctClass(k, v)" :title="v">{{ v }}</span></div>
          </div>
          <div v-else-if="detailLoading" class="card-empty card-pending">公司信息加载中…</div>
          <div v-else-if="biErr" class="card-empty card-error">公司信息获取失败，见顶部提示</div>
          <div v-else class="card-empty">暂无公司信息</div>
        </div>
        <!-- ⑩ 新闻资讯 × 情绪信号（全宽独占区块） -->
        <div class="board-card full">
          <div class="card-hd"><i class="fas fa-newspaper"></i> 新闻与信号 <span class="hd-tag">情绪关联 · 仅供参考</span></div>
          <div v-if="newsWithSignal.length" class="news-list">
            <a v-for="(n,i) in newsWithSignal" :key="i" class="news-item" :href="n.url||'#'" target="_blank" rel="noopener">
              <span class="news-sig" :class="n.senti.type">{{ n.senti.tag }}</span>
              <span class="news-title" :title="n.title">{{ n.title }}</span>
              <span class="news-signal" v-if="n.senti.signal" :class="n.senti.type">→ {{ n.senti.signal }}</span>
              <span class="news-time">{{ n.time||n.date||'' }}</span>
              <span class="news-src" v-if="n.source">{{ n.source }}</span>
            </a>
          </div>
          <div v-else-if="profilePending" class="card-empty card-pending">新闻数据加载中…</div>
          <div v-else-if="profileErr" class="card-empty card-error">新闻数据获取失败，见顶部提示</div>
          <div v-else class="card-empty">暂无新闻数据</div>
        </div>
        </template>
      </div>
    </div>

    <!-- 右键菜单 -->
    <Teleport to="body">
      <div v-if="contextMenu.visible" class="context-menu" :style="{left:contextMenu.x+'px',top:contextMenu.y+'px'}" @click="contextMenu.visible=false">
        <div class="ctx-item" @click="copyCode(contextMenu.stock?.code)"><i class="fas fa-layer-group"></i> 复制代码</div>
        <div class="ctx-item" @click="jumpToKline(contextMenu.stock?.code)"><i class="fas fa-chart-area"></i> K线图表分析</div>
        <div class="ctx-item" @click="jumpToAnalysis(contextMenu.stock?.code)"><i class="fas fa-robot"></i> 智能分析</div>
        <div class="ctx-item" @click="jumpToSimilar(contextMenu.stock?.code)"><i class="fas fa-search"></i> 找同类股</div>
        <div class="ctx-item" @click="jumpToProbe(contextMenu.stock?.code)"><i class="fas fa-clock-rotate-left"></i> 历史回测</div>
        <div class="ctx-item" @click="jumpToEvolve(contextMenu.stock?.code)"><i class="fas fa-dna"></i> 策略进化</div>
        <div class="ctx-divider"></div>
        <div class="ctx-item" v-for="g in groups" :key="g" @click="moveToGroup(contextMenu.stock, g)" :class="{active: (contextMenu.stock?.group||'默认组')===g}">
          <i class="fas fa-folder"></i> {{ g }}
        </div>
        <div class="ctx-divider"></div>
        <div class="ctx-item" @click="refreshDetail(contextMenu.stock)"><i class="fas fa-sync-alt"></i> 刷新详情</div>
        <div class="ctx-item danger" @click="removeFav(contextMenu.stock?.code)"><i class="fas fa-trash"></i> 删除</div>
      </div>
    </Teleport>
  </div>
  </ErrorBoundary>
  <!-- T302 异动雷达悬浮球 + 详情面板 -->
  <!-- T693（2026-11-21 回退修复）：入口由 @mousedown 改为 @pointerdown —— 鼠标/触屏/触控笔统一走 Pointer Events，
       触屏上不再依赖浏览器把 touch 合成为 mouse 事件（不合成的浏览器里 mousedown 永不触发 ⇒「点了没反应」）。
       touch-action:none 见 .sig-ball 样式，保证拖动时页面不跟着滚。 -->
  <div v-if="signalCount > 0" class="sig-ball" :class="{ open: sigPanelOpen }"
       :style="ballStyle" @pointerdown.prevent="onBallDown" @contextmenu.prevent
       title="自选股异动雷达（点击展开 / 可拖动）">
    <i class="fas fa-bolt"></i>
    <span class="sig-ball-n">{{ signalCount }}</span>
  </div>
  <transition name="sigpanel">
    <div v-if="sigPanelOpen" class="sig-panel" :style="panelStyle">
      <div class="sig-panel-hd">异动雷达 <span>{{ signalCount }} 条信号</span></div>
      <div class="sig-panel-body">
        <div v-for="(v, code) in sigMap" :key="code" class="sig-panel-item">
          <span class="sp-name">{{ v.name }}</span>
          <span class="sp-code">{{ shortCode(code) }}</span>
          <span v-for="sg in v.signals" :key="sg.type" class="fav-sig" :class="sg.level">{{ sg.text }}</span>
        </div>
      </div>
    </div>
  </transition>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, onActivated, onDeactivated, watch } from 'vue'
import ErrorBoundary from '../components/common/ErrorBoundary.vue'
import { useRouter } from 'vue-router'
import { useFavoritesStore } from '../stores/favorites'
import { useScrollRestore } from '../composables/useScrollRestore'
import api, { profitClass, showToast } from '../api'
// M68：失败对象 → 带行动指引文案（4xx 改输入 / 5xx 可重试）
import { apiErrHint } from '../utils/errmsg'
// T697：右键菜单渲染后按真实包围盒夹取进视口（修「靠下的行菜单被切掉」）
import { fitMenuSoon } from '../utils/ctxAnchor'
import { fmtTimeOnly, fmtShort, nowStr, formatNum, formatMoney, fmtQuotePrice, formatPrice as fmtPrice, fmtPct, fmtVol, fmtPercent } from '../utils/format'
// T163：停牌/未开盘（尚无成交）判据的唯一真相源（列表行 + 详情面板共用，对齐 M93/DM-463）
import { isNoTrade, NO_TRADE_LABEL, NO_TRADE_HINT } from '../utils/quoteState'
// T189：追加「数据日断更」判据/文案（同一 SSOT，同 T163/T188 共用做法）
import { isStaleKlineDate, STALE_KLINE_LABEL, STALE_KLINE_HINT } from '../utils/quoteState'
// T276：残值价判据/文案（零成交 ∧ 数据日 > 15 天）—— 与洞察面板 / 列表行 / MCP 同口径
import { isStaleQuote, QUOTE_STALE_LABEL, QUOTE_STALE_HINT } from '../utils/quoteState'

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
const favoritesStore = useFavoritesStore()
const addCode = ref('')
const searchText = ref('')
const curGroup = ref('默认组')
const curIndustry = ref('')
const sortKey = ref('code')
const sortDir = ref('asc')
const selCode = ref('')
const selStock = ref(null)
const detailData = ref({ realtime: null, basic_info: {} })
const profileData = ref(null)
const klineData = ref(null)
const detailLoading = ref(false)
const contextMenu = ref({ visible: false, x: 0, y: 0, stock: null })
const lastPriceUpdate = ref('')  // 问题5：列表价格刷新时间标注
const dataDate = ref('')  // M67：数据所属交易日（区别于 lastPriceUpdate=刷新时刻，凌晨/盘前/隔日会分叉）
// M34：自选列表「加载失败」错误态（区分失败 vs 真·无自选）——失败时保留旧列表并展示重试
const favLoadErr = ref('')
// M34：加载自选列表并维护错误态（供 onMounted / 刷新按钮 / 错误条重试 / 增删后统一调用）
async function reloadFavorites() {
  const r = await favoritesStore.load()
  favLoadErr.value = (r && r.ok) ? '' : ((r && r.error) || '自选列表加载失败')
  return r
}
// 行业悬浮提示（问题：列表内移除行业 tag 占位，鼠标滑到股票行悬浮显示行业）
const hoverInd = ref(null)
const indTipPos = ref({ x: 0, y: 0 })
let indTimer = null
// 行业悬浮提示（问题：原来跟随鼠标光标 → 被鼠标遮挡、位置随机、内容不完整）。
// 新方案：固定在列表容器右上角内侧（固定屏幕位置，不跟鼠标），150ms 延迟防快速滑动闪烁。
function showIndTip(e, ind) {
  clearTimeout(indTimer)
  if (!ind) { hoverInd.value = null; return }
  indTimer = setTimeout(() => {
    hoverInd.value = ind
    // 固定锚点：容器右上角内侧（right 定位精确右对齐，不跟鼠标、不被遮挡、容器内完整显示）
    const c = tableContainerRef.value
    if (!c) { indTipPos.value = { right: 12, top: 12 }; return }
    const r = c.getBoundingClientRect()
    indTipPos.value = { right: window.innerWidth - r.right + 10, top: r.top + 42 }
  }, 150)
}
function hideIndTip() { clearTimeout(indTimer); hoverInd.value = null }
let autoTimer = null
let detailReqId = 0

const rt = computed(() => detailData.value?.realtime || null)
const bi = computed(() => detailData.value?.basic_info || {})
// T236：退市标记（后端 detail.delisted）——估值卡据此把残留市值归 0 + 显「已退市」警示条。
const delisted = computed(() => !!detailData.value?.delisted)
// T267：查无此股标记（后端 detail `code_not_found`，T264 下发）。此前前端零消费 ⇒ 错码只走
//   M16 通用 banner（两行错误 + 无条件「重试」），重试对错码是假希望且派生卡仍渲 `--` 半成品。
//   严格 `=== true`：旧后端无该键时按「未判定」处理 ⇒ 保持原有 banner + 重试路径（向后兼容）。
const codeNotFound = computed(() => detailData.value?.code_not_found === true)
// T267：负缓存命中（30s 内重复查询秒回）——仅用于空态副标题/悬停说明，不参与渲染分支。
const negativeCached = computed(() => detailData.value?.negative_cached === true)
// M16：后端 detail 契约（favorites.py:253）已含 realtime_error/basic_info_error（2026-10-09 新增），
//      原全前端零消费 → 数据源故障被静默渲染成空白看板。此处透出，供模板错误态渲染。
const rtErr = computed(() => detailData.value?.realtime_error || null)
const biErr = computed(() => detailData.value?.basic_info_error || null)
// M94：个股「数据所属日」（后端 detail 新增字段·口径=个股末根 bar 日，非市场日）——
//      停牌/未开盘时该股无成交，`realtime.time` 是**抓取时刻**（M93 裁决②：002388 停牌于 09-30
//      却显示 10-13 12:05）⇒ 用户误以为「刚更新」。此处消费 `data_date` 显示「数据截止 X」。
const detailDate = computed(() => detailData.value?.data_date || '')
// T189：详情「数据截止」日远早于今日 ⇒ 断更（长期停牌 / 换码）。判据唯一真相源同上。
const detailStale = computed(() => isStaleKlineDate(detailDate.value))
// M21：profile / kline 两条子链失败时，ref 被赋 `{error:…}`（api() 失败不 reject → 原 `.catch` 是死代码），
//      下游 computed 全取到 undefined → 7 张派生卡退化成「暂无…」，与「真·无数据」逐字相同、零错误信号。
//      此处**同源透传** error 字段（不做二次判定 → 不触 DM-156），供模板错误条渲染。
// T236：新上市股 kline 返 `{error:'新上市，暂无历史K线', is_new_listing:true}`（T235 后端口径），
//   这是「真·暂无历史K线」的合法空态，不是「源故障」。若仍按 `?.error` 透传，会把中性空态当成
//   失败渲染「区间数据获取失败」错误条 + 四卡错误态（DM-373「失败 vs 无数据」家族的同形翻版）。
//   故 is_new_listing 时 klineErr 归 null（不触发错误条），另立 klineNewListing 供卡片渲中性空态。
const klineNewListing = computed(() => klineData.value?.is_new_listing === true)
const klineErr = computed(() => (klineData.value?.is_new_listing ? null : klineData.value?.error || null))
const profileErr = computed(() => profileData.value?.error || null)
// M23：profile 是**后补层**（4 个外部源，慢于 kline/detail）→ null 期间 funds/flow/news 均为空，
//      ⑤基本面/⑥资金流向/⑩新闻与信号三卡会先渲染「暂无…」，profile 返回后再跳成真值 = 用户看到
//      "暂无"闪一下；profile 极慢时更是长时间停在"暂无"，与"真·无数据"不可区分。
//      此处给出"待补齐"中间态判据：profile 未回且未失败 → 三卡渲染「加载中…」；有数据才渲染真值；
//      profileErr 时本中间态不自激活，交由 M21 顶部错误条接管（不叠加）。
const profilePending = computed(() => !profileErr.value && profileData.value === null)
// M25：kline 虽属"快速层"，但冷启非瞬时（5–13s，见 M5）。klineData===null 期间 ⑦区间表现/⑫涨跌统计/
//      ⑧近期交易/⑬换手活跃 会先渲染「暂无…」，与"真·无数据"逐字相同 → 同族假空态（M23 只治了后补层⑤⑥⑩）。
//      同源判据（未返回且非错误）→ 四卡渲染「加载中…」；klineErr（M21 错误条接管）或已有数据时不触发。
const klinePending = computed(() => !klineErr.value && klineData.value === null)
const fundData = computed(() => profileData.value?.fundamental || null)
const newsList = computed(() => profileData.value?.news || [])
const flowData = computed(() => profileData.value?.capital_flow || null)
const signals = computed(() => klineData.value?.signals || [])

const indicesList = computed(() => {
  const idx = favoritesStore.indices || {}
  // M2 修复（2026-10-12）：指数数据缺失（后端不可用 / 冷启未返回）时，原实现回退成
  //   `price: idx[code]?.price || 0` → 渲染成「0.00 0.00%」，用户会误读为「指数真的是 0」，
  //   且与同库 MarketIndexBar.vue（缺数据渲染 `--` + 「指数数据源暂不可用」）口径不一致。
  //   改为标记 valid，模板在无效时渲染占位「—」+ title 提示。
  const one = (name, code) => {
    const v = idx[code]
    const has = !!(v && Number(v.price) > 0)
    return {
      name,
      // DM-102：change 是涨跌点数（显示数值），changePercent 才是涨跌幅（显示 %）
      price: has ? v.price : 0,
      change: (v && v.change != null) ? v.change : 0,
      chgPct: (v && v.changePercent != null) ? v.changePercent : 0,
      valid: has
    }
  }
  return [
    one('上证指数', 'sh000001'),
    one('深证成指', 'sz399001'),
    one('创业板指', 'sz399006')
  ]
})

const groups = computed(() => {
  const gs = new Set(['默认组'])
  favoritesStore.list.forEach(f => gs.add(f.group || '默认组'))
  return [...gs]
})
const industryList = computed(() => {
  const set = new Set()
  favoritesStore.list.forEach(f => { if (f.industry) set.add(f.industry) })
  return [...set]
})
const filteredList = computed(() => {
  let arr = favoritesStore.list.filter(f => (f.group || '默认组') === curGroup.value)
  if (curIndustry.value) arr = arr.filter(f => f.industry === curIndustry.value)
  if (searchText.value.trim()) {
    const q = searchText.value.trim().toLowerCase()
    arr = arr.filter(f => (f.code || '').toLowerCase().includes(q) || (f.name || '').toLowerCase().includes(q))
  }
  return arr
})
// T302：自选股异动雷达 —— 每只自选股的历史信号（新低/新高/连涨连跌/量能）
const sigMap = ref({})
const sigPanelOpen = ref(false)
const signalCount = computed(() => Object.values(sigMap.value).reduce((n, v) => n + (v.signals ? v.signals.length : 0), 0))
async function loadSignals() {
  // T696（2026-11-21）：加一次重试 —— 实测冷启动（后端刚起来 / 进程池还在预热）时
  //   首次 /api/favorites/signals 可能超时或 5xx，而本函数**只调一次**、失败后不再重试
  //   ⇒ 异动悬浮球整页不出现（`v-if="signalCount > 0"`），用户看到的就是「球没了 / 点了没反应」。
  //   重试间隔 2.5s、最多 2 次；仍失败则静默（不影响主列表，下次进页面或 onActivated 会再拉）。
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const r = await api('/api/favorites/signals', { timeout: 25000 })   // T672：冷扫实测 8.8s，原 8s 超时导致异动整体不显示
      if (r && r.stocks && Object.keys(r.stocks).length) { sigMap.value = r.stocks; return }
      if (r && r.stocks) { sigMap.value = r.stocks; return }
    } catch (e) { /* 信号扫描失败不影响主列表 */ }
    if (attempt < 2) await new Promise(res => setTimeout(res, 2500))
  }
}
function sigOf(code) { return (sigMap.value[code] && sigMap.value[code].signals) || [] }

// T302b：悬浮球可拖动（>4px 视为拖动，否则视为点击切换面板）
const ballPos = ref(null)
const ballStyle = computed(() => ballPos.value
  ? { left: ballPos.value.x + 'px', top: ballPos.value.y + 'px', right: 'auto', bottom: 'auto' }
  : {})
// 面板智能定位：根据球在屏幕的位置自动选展开方向，避免被边缘遮挡
//   垂直：球在上半屏 → 面板在球下方；球在下半屏 → 面板在球上方
//   水平：球在左半屏 → 面板左对齐球；球在右半屏 → 面板右对齐球
const panelStyle = computed(() => {
  if (!ballPos.value) return {}
  const BALL = 48, GAP = 8
  const bx = ballPos.value.x, by = ballPos.value.y
  const vw = window.innerWidth, vh = window.innerHeight
  const st = { left: 'auto', right: 'auto', top: 'auto', bottom: 'auto' }
  // 水平
  if (bx + BALL / 2 < vw / 2) {
    st.left = Math.max(8, bx) + 'px'
  } else {
    st.right = Math.max(8, vw - bx - BALL) + 'px'
  }
  // 垂直
  if (by + BALL / 2 < vh / 2) {
    st.top = Math.min(vh - 8, by + BALL + GAP) + 'px'
  } else {
    st.bottom = Math.max(8, vh - by + GAP) + 'px'
  }
  return st
})
let _ballDrag = null
/* T693（2026-11-21 回退修复）——「悬浮球点击没反应」的两条真实成因，逐条封死：
   ① 只监听 mouse 事件：触屏/触控笔设备上若浏览器未合成 mousedown，球就是死的 ⇒ 改用 Pointer Events + setPointerCapture。
   ② 位置只在 onMounted 写一次且不 clamp：窗口变矮（844→700 实测）、旋屏、开 DevTools、老年模式放大后，
      球会停在视口外（实测 bottom:-60px）—— 用户看得见的球其实已经点不到 ⇒ 每次写位置都 clamp，且随 resize/orientationchange 重新 clamp。 */
const BALL_SIZE = 48
const BALL_MARGIN = 8
function _clampBall(x, y) {
  const maxX = Math.max(BALL_MARGIN, window.innerWidth - BALL_SIZE - BALL_MARGIN)
  const maxY = Math.max(BALL_MARGIN, window.innerHeight - BALL_SIZE - BALL_MARGIN)
  return { x: Math.min(Math.max(BALL_MARGIN, x), maxX), y: Math.min(Math.max(BALL_MARGIN, y), maxY) }
}
function placeBallDefault() {
  ballPos.value = _clampBall(window.innerWidth - BALL_SIZE - 20, window.innerHeight - BALL_SIZE - 84)
}
function reclampBall() { if (ballPos.value) ballPos.value = _clampBall(ballPos.value.x, ballPos.value.y) }

function onBallDown(e) {
  if (typeof e.button === 'number' && e.button > 0) return      // 只响应主键 / 触摸
  const el = e.currentTarget
  const rect = el.getBoundingClientRect()
  _ballDrag = { sx: e.clientX, sy: e.clientY, ox: rect.left, oy: rect.top, moved: false, id: e.pointerId }
  try { el.setPointerCapture && el.setPointerCapture(e.pointerId) } catch (err) { /* 部分浏览器无指针捕获 */ }
  const move = (ev) => {
    if (!_ballDrag) return
    if (ev.pointerId != null && _ballDrag.id != null && ev.pointerId !== _ballDrag.id) return
    const dx = ev.clientX - _ballDrag.sx, dy = ev.clientY - _ballDrag.sy
    if (Math.abs(dx) + Math.abs(dy) > 4) _ballDrag.moved = true
    if (_ballDrag.moved) ballPos.value = _clampBall(_ballDrag.ox + dx, _ballDrag.oy + dy)
  }
  const up = (ev) => {
    if (!_ballDrag) return
    if (ev && ev.pointerId != null && _ballDrag.id != null && ev.pointerId !== _ballDrag.id) return
    const wasClick = !_ballDrag.moved
    _ballDrag = null
    try { el.releasePointerCapture && el.releasePointerCapture(e.pointerId) } catch (err) { /* 忽略 */ }
    document.removeEventListener('pointermove', move)
    document.removeEventListener('pointerup', up)
    document.removeEventListener('pointercancel', up)
    if (wasClick) sigPanelOpen.value = !sigPanelOpen.value
  }
  document.addEventListener('pointermove', move)
  document.addEventListener('pointerup', up)
  document.addEventListener('pointercancel', up)
}
function closeSigPanel() { sigPanelOpen.value = false }
function onDocClickForSig(e) {
  if (sigPanelOpen.value && !e.target.closest('.sig-ball') && !e.target.closest('.sig-panel')) {
    sigPanelOpen.value = false
  }
}

const sortedList = computed(() => {
  const arr = [...filteredList.value]
  const dir = sortDir.value === 'asc' ? 1 : -1
  const keyMap = { code: f => f.code || '', price: f => f._price || 0, change: f => f._changePct || 0, volume: f => f._volume || 0, mcap: f => f._mcap || 0 }
  const getter = keyMap[sortKey.value] || (f => 0)
  arr.sort((a, b) => {
    const va = getter(a), vb = getter(b)
    if (typeof va === 'string') return va.localeCompare(vb) * dir
    return (va - vb) * dir
  })
  return arr
})

function toggleSort(key) {
  if (sortKey.value === key) sortDir.value = sortDir.value === 'asc' ? 'desc' : 'asc'
  else { sortKey.value = key; sortDir.value = key === 'code' ? 'asc' : 'desc' }
}

// ── 看板数据派生 ──
// ── 估值派生（行情字段 + 财务 BPS 计算 PB） ──
const valuation = computed(() => {
  const pe = rt.value?.pe || bi.value['市盈率-动态'] || null
  const price = rt.value?.price || 0
  const bps = fundData.value?.bps
  const pb = (price && bps) ? (price / bps) : null
  // DM-033：总股本用东财 F10 REG_CAPITAL（权威稳定），市值=总股本×现价（不依赖腾讯波动字段）；
  // 无总股本时回退腾讯 market_cap；流通股本=市值/现价（全流通近似）
  const totalShare = fundData.value?.total_share || 0
  // T236：退市股（delisted）totalShare=0 → 原回退链落到 rt.market_cap（腾讯残留快照 2400 万），
  //   与「总股本 0」自相矛盾。已退市时市值/流通市值一律归 0（前端 valText 显 '--'，
  //   与 T235 后端 `_fetch_stock_info` 市值归 0 同口径）。
  const mcap = delisted.value ? 0 : ((totalShare && price) ? totalShare * price : (rt.value?.market_cap || bi.value['总市值'] || 0))
  return {
    pe: pe ? Number(pe).toFixed(2) : '--',
    pb: pb ? pb.toFixed(2) : '--',
    mcap,
    // DM-049：流通市值优先用腾讯实时流通市值（float_market_cap），无则回退总市值近似
    fcap: delisted.value ? 0 : ((rt.value?.float_market_cap || 0) > 0 ? rt.value.float_market_cap : mcap),
    share: totalShare,
    fshare: (rt.value?.float_market_cap || 0) > 0 && price ? (rt.value.float_market_cap / price) : ((mcap && price) ? (mcap / price) : 0),
  }
})

const amp = computed(() => {
  if (!rt.value || !rt.value.high || !rt.value.low || !rt.value.prev_close || rt.value.prev_close === 0) return '--'
  return fmtPercent((rt.value.high - rt.value.low) / rt.value.prev_close * 100)
})

// M93：停牌 / 未开盘（尚无成交）时，数据源把「今开 / 最高 / 最低」恒置 0，而现价取停牌前最后收盘
//   （price>0）⇒ 卡片会把「0.00 0.00 0.00」当成真实数值渲染，用户误读为「今天开在 0 / 全天零波动」
//   （与 M2 指数缺数据渲染 0.00 同族，属 DM-373「失败/无数据 vs 真实数值」家族）。
//   判据：有昨收（price>0）但本轮完全无成交（open/high/low/volume/amount 全 0）⇒ 尚无成交。
//   渲染为「--」+ 卡片级提示，不再冒充 0.00 的真实数值（盘前同样命中，不误报为"停牌"）。
const rtNoTrade = computed(() => isNoTrade(rt.value))
// T276：残值价 = 尚无成交 ∧ 个股数据日已停更 >15 天。与 `rtNoTrade` 分开：
//   盘前「尚无成交」仍按未开盘表述（data_date 是上一交易日 ⇒ 本判据 false）；
//   退市/换码（300029 数据日 2026-07-09、430047 2025-09-30）才标「残值价」。
const rtStale = computed(() => isStaleQuote(rt.value, detailDate.value))

// DM-049：ST/*ST 股涨跌停 5%（名称含 ST 判定）
const isSTStock = computed(() => /ST/i.test((selStock.value?.name || '') + (selStock.value?.code || '')))

// ── 基本面中文映射（服务端英文 key → 中文显示） ──
const FUND_LABELS = {
  report_date: '报告期', eps: '每股收益', bps: '每股净资产', roe: '加权ROE',
  revenue: '营业总收入', net_profit: '归母净利润',
  rev_growth: '营收增速', profit_growth: '净利增速',
}
const fundDisplay = computed(() => {
  const f = fundData.value
  if (!f || !Object.keys(f).length) return null
  const rows = []
  for (const [k, v] of Object.entries(f)) {
    if (!FUND_LABELS[k] || v === undefined || v === null || v === '' || isNaN(v)) continue
    let txt
    if (k === 'revenue' || k === 'net_profit') txt = fmtYi(v)
    else if (k.includes('growth')) txt = fmtPct(v)
    else txt = fmtN(v)
    rows.push({ label: FUND_LABELS[k], text: txt, cls: k.includes('growth') ? numClass(v) : '' })
  }
  return rows
})

const companyInfo = computed(() => {
  const b = bi.value; if (!b) return {}
  const r = {}
  const labelMap = {
    '股票简称': '股票简称', '证券代码': '证券代码', 'SECURITY_CODE': '证券代码', 'REPORTDATE': '报告期',
    'BASIC_EPS': '每股收益', 'EPS(元)': '每股收益', 'WEIGHTAVG_ROE': '加权ROE', 'ROE(%)': '加权ROE',
    'TOTAL_OPERATE_INCOME': '营业总收入', '营收(元)': '营业总收入', 'PARENT_NETPROFIT': '归母净利润', '净利润(元)': '归母净利润',
    'YSTZ': '营收增速', '营收增速(%)': '营收增速', 'SJLTZ': '净利增速', '利润增速(%)': '净利增速',
    'UPDATE_DATE': '更新日期', '最新价': '最新价', '昨收': '昨收', '今开': '今开', '最高': '最高', '最低': '最低',
    '涨跌额': '涨跌额', '涨跌幅': '涨跌幅', '成交量': '成交量', '成交额': '成交额', '振幅': '振幅',
    '行业': '所属行业', '上市日期': '上市日期', '总股本': '总股本', '流通股': '流通股', '主营业务': '主营业务', '所属地域': '所属地域',
  }
  for (const [k, label] of Object.entries(labelMap)) {
    const v = b[k]
    if (v !== undefined && v !== '' && v !== null && v !== 0 && String(v) !== 'None' && String(v) !== 'nan') {
      const isPct = label.includes('增速') || label === '涨跌幅' || label === '振幅'
      const isDate = ['报告期','更新日期','上市日期'].includes(label)
      const isMoney = ['营业总收入','归母净利润','总股本','流通股','成交额','成交量'].some(x => label.includes(x))
      let display
      if (typeof v === 'number') {
        if (isMoney) display = fmtBig(v)
        else if (isPct) display = fmtPct(v)
        else display = fmtN(v, 2)
      } else display = String(v)
      if (isDate) display = String(display).slice(0, 10)
      if (r[label] !== undefined) continue
      r[label] = display
    }
  }
  if (Object.keys(r).length === 0) {
    for (const k of Object.keys(b)) {
      if (k === 'source') continue
      const v = b[k]
      if (v !== undefined && v !== null && v !== '' && String(v) !== 'None' && String(v) !== 'nan') r[k] = typeof v === 'number' ? fmtN(v, 2) : String(v)
    }
  }
  return r
})

// ── 区间表现（kline 实时计算）：近5/20/60日 + 今年来 + 52周高/低（带距现价位置） ──
const rangeItems = computed(() => {
  const kl = klineData.value?.kline
  if (!kl || kl.length < 6) return []
  const last = kl[kl.length - 1].close
  const pick = n => kl.length > n ? kl[kl.length - 1 - n].close : null
  const pct = (base) => base ? (last - base) / base * 100 : null
  const year = String(kl[kl.length - 1].time).slice(0, 4)
  const yStart = kl.find(k => String(k.time).slice(0, 4) === year)
  const items = [
    { label: '近5日', val: pct(pick(5)) },
    { label: '近20日', val: pct(pick(20)) },
    { label: '近60日', val: pct(pick(60)) },
    { label: '今年来', val: yStart ? pct(yStart.close) : null },
  ]
  const h52 = Math.max(...kl.slice(-250).map(k => k.high))
  const l52 = Math.min(...kl.slice(-250).map(k => k.low))
  if (h52) items.push({ label: '52周最高', val: h52, price: true, dist: pct(h52) })
  if (l52) items.push({ label: '52周最低', val: l52, price: true, dist: pct(l52) })
  return items
})

// 新闻情绪关联：利好词→买入信号 / 利空词→卖出信号
const BULL_WORDS = ['利好','政策','增持','回购','中标','预增','扭亏','签约','合作','获批','核准','突破','新高','超预期','分红','送转','补贴','支持','鼓励','上调','盈利','涨停','扩产','投产','收购','重组','翻倍','领涨','放量','改善','增长','订单','业绩']
const BEAR_WORDS = ['减持','利空','亏损','处罚','立案','退市','风险','诉讼','质押','违约','下调','暴跌','跌停','计提','减值','警告','调查','冻结','终止','失败','下滑','萎缩','预警','问询','监管','警示']
function newsSentiment(title) {
  const t = title || ''
  for (const w of BULL_WORDS) { if (t.includes(w)) return { tag: '利好', signal: '买入关注', type: 'buy' } }
  for (const w of BEAR_WORDS) { if (t.includes(w)) return { tag: '利空', signal: '卖出规避', type: 'sell' } }
  return { tag: '中性', signal: '', type: 'neutral' }
}
const newsWithSignal = computed(() => (newsList.value || []).map(n => ({ ...n, senti: newsSentiment(n.title) })))

const recentKline = computed(() => {
  const kl = klineData.value?.kline
  if (!kl || !kl.length) return []
  return kl.slice(-10).map((k, i, arr) => ({ ...k, time: String(k.time).slice(0, 10), chg: i > 0 && arr[i-1].close ? ((k.close - arr[i-1].close) / arr[i-1].close * 100) : 0 }))
})

// ── 涨跌统计（近20日：涨跌天数/最大单日涨跌/连涨连跌） ──
const winStats = computed(() => {
  const kl = klineData.value?.kline
  if (!kl || kl.length < 6) return null
  const seg = kl.slice(-20)
  const chgs = []
  for (let i = 1; i < seg.length; i++) {
    const prev = seg[i - 1].close
    if (prev) chgs.push((seg[i].close - prev) / prev * 100)
  }
  if (!chgs.length) return null
  let up = 0, down = 0, streakUp = 0, streakDown = 0
  chgs.forEach(c => { if (c > 0) up++; else if (c < 0) down++ })
  for (let i = chgs.length - 1; i >= 0; i--) {
    if (chgs[i] > 0) { streakUp++; if (streakDown) break }
    if (chgs[i] < 0) { streakDown++; if (streakUp) break }
  }
  if (chgs[chgs.length - 1] < 0) streakUp = 0
  if (chgs[chgs.length - 1] > 0) streakDown = 0
  return { up, down, maxUp: Math.max(...chgs), maxDown: Math.min(...chgs), streakUp, streakDown }
})

// ── M97：无涨跌幅交易日（|单日涨跌| > 31% ⇒ 超出任意板块涨跌幅上限） ──
// 601091（沈鼓集团·2026-09-17 上市）2026-09-18 单日 +177.7%、h/l=5.6 —— 曾疑为「源侧坏行」，
//   实测为**全面注册制主板新股前 5 个交易日不设涨跌幅**的真实行情（第 6 日 09-24 起恰好 ±10%）。
// 该形态（新股上市前5日 / 退市整理期 / 1996 前无限制市场）是**真实数据、不得删除**；
// 但它会让「52周最高 / 最大单日涨幅」等派生值显得离谱 ⇒ 在卡片给一句**中性口径注记**
//   （只注明口径，不宣称异常、不改数字 —— 对照 DM-373「失败 vs 真实数值」家族）。
const IRREGULAR_CHG_PCT = 31   // 任意板块上限：主板 10 / 创业板科创 20 / 北交所 30 ⇒ >31% 必为无涨跌幅日
const irregularDays = computed(() => {
  const kl = klineData.value?.kline
  if (!kl || kl.length < 2) return []
  const out = []
  for (let i = 1; i < kl.length; i++) {
    const prev = kl[i - 1].close
    if (!prev) continue
    const chg = (kl[i].close - prev) / prev * 100
    if (Math.abs(chg) > IRREGULAR_CHG_PCT) out.push({ i, time: String(kl[i].time).slice(0, 10), chg: Number(chg.toFixed(1)) })
  }
  return out
})
// 近 20 日段内是否含无涨跌幅日（⑫ 涨跌统计「最大单日涨/跌幅」的口径提示）
const irregularRecent20 = computed(() => {
  const kl = klineData.value?.kline
  if (!kl) return []
  const lo = kl.length - 20
  return irregularDays.value.filter(d => d.i >= lo)
})

// ── 换手活跃（换手率/量比/成交额/量-5日均量/振幅） ──
// M22：卡内 5 项里 换手率/成交额/成交量/振幅 **只来自实时行情 rt**，仅「量比(5日均)」需 kline。
//   原判据 `!rt || !last → null` 使 kline 失败时**即使 realtime 正常整卡也空**（株连过度降级）。
//   拆依赖：只要求 rt 存在；kline 缺失时「量比」行显 `--`，其余 4 项照常渲染。
const actStats = computed(() => {
  const kl = klineData.value?.kline
  const last = kl && kl.length ? kl[kl.length - 1] : null
  if (!rt.value) return null                       // 无实时行情 → 无法渲染任何一项（回退 pending/error/空态）
  const hasKline = !!(kl && last)
  const volRatio = (() => {
    if (!hasKline || kl.length < 6) return null     // kline 缺失/不足 → 量比未知
    const avg5 = kl.slice(-6, -1).reduce((s, k) => s + (k.volume || 0), 0) / 5
    return avg5 > 0 ? (last.volume || 0) / avg5 : null
  })()
  const turnover = fmtPercent(rt.value.turnover)
  // 量比：腾讯 [49] 部分股票为错值（601390=18514），改用前端 5 日均量比（真实稳定）
  const ratio = volRatio == null ? '--'
    : volRatio >= 1.5 ? fmtN(volRatio) + 'x 放量'
      : volRatio <= 0.6 ? fmtN(volRatio) + 'x 缩量'
        : fmtN(volRatio) + 'x'
  const amp = rt.value.high && rt.value.low && rt.value.prev_close ? fmtPercent((rt.value.high - rt.value.low) / rt.value.prev_close * 100) : '--'
  return {
    turnover, ratio,
    amount: rt.value.amount || 0,
    volume: rt.value.volume || 0,
    volRatio,
    volRatioText: ratio,
    amp,
    hasKline,
  }
})

// 行业标签左右滚动
const chipsScrollRef = ref(null)
function scrollChips(dir) {
  const el = chipsScrollRef.value
  if (!el) return
  el.scrollBy({ left: dir * 160, behavior: 'smooth' })
}

// 左侧滚轮自识别：纵向优先；纵向到底/到顶且横向溢出时自动转横向
// 用事件委托挂到稳定的 .favorites-left（table-container 会随 v-if 重建，直接挂其上有监听丢失风险）
const leftPanelRef = ref(null)
const tableContainerRef = ref(null)
const favRightRef = ref(null)
// DM-111：keep-alive 切页滚动保持（表格+右侧详情）
useScrollRestore(tableContainerRef)
useScrollRestore(favRightRef)
function onLeftWheel(e) {
  const tc = (e.target && e.target.closest) ? e.target.closest('.table-container') : null
  if (!tc) return
  const maxY = tc.scrollHeight - tc.clientHeight
  const atEdge = (e.deltaY > 0 && tc.scrollTop >= maxY - 1) || (e.deltaY < 0 && tc.scrollTop <= 1)
  const canX = tc.scrollWidth > tc.clientWidth
  if (atEdge && canX && Math.abs(e.deltaY) > Math.abs(e.deltaX)) {
    e.preventDefault()
    tc.scrollLeft += e.deltaY
  }
}

function flowPct(f) {
  const total = Math.abs(f.main_net) + Math.abs(f.super_net||0) + Math.abs(f.big_net||0) + Math.abs(f.mid_net||0) + Math.abs(f.small_net||0)
  if (!total) return 0
  return Math.min(100, Math.max(8, Math.abs(f.main_net) / total * 100))
}

// 资金流 4 分项（恒显 4 格；缺失显示 --，数据真实不编造）
const flowBreakdown = computed(() => {
  const f = flowData.value
  if (!f) return []
  const fmtVal = v => (v === undefined || v === null || isNaN(v)) ? '--' : fmtYi(v)
  return [
    { label: '超大单', val: fmtVal(f.super_net) },
    { label: '大单', val: fmtVal(f.big_net) },
    { label: '中单', val: fmtVal(f.mid_net) },
    { label: '小单', val: fmtVal(f.small_net) },
  ]
})

onMounted(async () => {
  // 滚轮委托先同步挂上（favorites-left 恒定渲染，不依赖数据加载；放 await 前避免测试/用户早操作时监听缺失）
  if (leftPanelRef.value) leftPanelRef.value.addEventListener('wheel', onLeftWheel, { passive: false })
  document.addEventListener('click', hideContextMenu)
  await reloadFavorites()
  await refreshPrices(false)
  loadSignals()
  // T693：浮球初始位置统一走 placeBallDefault（含视口 clamp），并随窗口尺寸变化重新 clamp
  if (!ballPos.value) placeBallDefault()
  window.addEventListener('resize', reclampBall)
  window.addEventListener('orientationchange', reclampBall)
  document.addEventListener('click', onDocClickForSig)
  autoTimer = setInterval(() => { if (document.visibilityState === 'visible') refreshPrices(false) }, 30000)
  // DM-079：keep-alive 下首挂时 onMounted 与 onActivated 都会触发 → 双触发重复请求；标记首挂由 onMounted 负责
  _mountedOnce = true
})
onUnmounted(() => {
  document.removeEventListener('click', hideContextMenu)
  // T693：补齐 onDocClickForSig / resize 监听的解绑 —— 原实现只解了 hideContextMenu，
  //   document 上的 click 监听会随 keep-alive LRU 淘汰/重挂而累积（同一面板每次点击被多个闭包处理）。
  document.removeEventListener('click', onDocClickForSig)
  window.removeEventListener('resize', reclampBall)
  window.removeEventListener('orientationchange', reclampBall)
  if (leftPanelRef.value) leftPanelRef.value.removeEventListener('wheel', onLeftWheel)
  // 2026-10-09（前端状态审计）：补 autoTimer 清理。原只在 onDeactivated 清——
  // keep-alive 切换走 deactivated 没问题，但组件被真正销毁（如路由数超过
  // <keep-alive :max>，LRU 淘汰最久未用的）时只剩 onUnmounted，定时器会永久残留，
  // 30 秒轮询继续跑在已卸载的组件上。当前 max=11 恰等于路由数所以未暴露。
  if (autoTimer) { clearInterval(autoTimer); autoTimer = null }
})
// keep-alive 适配（UX 迭代）：切走暂停自动刷新、切回恢复+静默刷新
onDeactivated(() => { if (autoTimer) { clearInterval(autoTimer); autoTimer = null } })
let _mountedOnce = false
onActivated(() => {
  if (!_mountedOnce) return  // DM-079：首挂跳过（onMounted 已刷），防双触发
  // T693：keep-alive 切回时窗口尺寸可能已变 —— 先重新 clamp 浮球位置，再按可见性刷新
  reclampBall()
  if (document.visibilityState === 'visible') refreshPrices(false)
  if (!autoTimer) autoTimer = setInterval(() => { if (document.visibilityState === 'visible') refreshPrices(false) }, 30000)
})
watch(selStock, async (v) => { if (v?.code) await loadDetail(v.code) })

async function addFav() {
  if (!addCode.value || !addCode.value.trim()) { showToast('请输入股票代码或名称', 'warning'); return }
  // T706（实测）：后端对商品代码（hf_/nf_/gds_）返回 400「无效的股票代码」——防护是对的，
  // 但提示没告诉用户该去哪。这里在提交前拦一道，给可执行的指引。
  const _raw = addCode.value.trim()
  if (/^(hf_|nf_|gds_)/i.test(_raw)) {
    showToast('商品不在自选股里跟踪 —— 请到「大宗商品」页查看（自选仅支持 A 股）', 'info')
    return
  }
  const r = await favoritesStore.add(_raw, '', '', curGroup.value)
  if (r.error) showToast(r.error, 'error')
  else { showToast('添加成功', 'success'); addCode.value = ''; await reloadFavorites(); await refreshPrices(false) }
}
async function removeFav(code) {
  const name = favoritesStore.list.find(f => f.code === code)?.name || code
  if (!confirm(`确定删除自选「${name}」？`)) return
  const r = await favoritesStore.remove(code)
  // T274：删除失败必须被消费 —— 原实现无论成败都弹「删除成功」（M68 同族假成功）：
  //   失败时用户看到成功、刷新后这只票又回来了；空态里的「从自选中移除」会让这个假成功更刺眼。
  if (r && r.error) { showToast('删除失败：' + apiErrHint(r, '未知错误'), 'error'); return }
  showToast('删除成功', 'success')
  await reloadFavorites(); await refreshPrices(false)
  if (selStock.value?.code === code) { selCode.value = ''; selStock.value = null; detailData.value = { realtime: null, basic_info: {} }; profileData.value = null; klineData.value = null }
}
async function refreshAll() { await reloadFavorites(); await refreshPrices(true) }
async function refreshPrices(toast) {
  const r = await favoritesStore.refreshPrices()
  // M17：刷新失败时**不推进** lastPriceUpdate（否则用户看到"刚刷新过"的假时间 + 旧价），
  //   并（手动刷新时）给出提示。原实现无条件把时间置为当前时刻 → 时间戳误导。
  if (!r || !r.ok) {
    if (toast) showToast(`价格刷新失败：${(r && r.error) || '请稍后重试'}`, 'error')
    return r
  }
  // M17：时间来源改用后端 updated（同源透传）；后端未给则回退本地时刻
  lastPriceUpdate.value = fmtShort(r.updated || nowStr())
  // M67：数据所属交易日（后端 favorites/prices 已下发 data_date，前端此前零消费）——
  //   与 updated(刷新时刻) 语义分列；失败分支已在上面 return ⇒ 此处只在成功时刷新，
  //   失败自然保留旧值（不清空、不退回本地"今天"）。
  dataDate.value = r.data_date || ''
  if (toast) showToast('价格刷新完成', 'success')
  return r
}
function selectStock(f) {
  selCode.value = f.code
  selStock.value = { code: f.code, name: f.name || '', _price: f._price || 0, _change: f._change || 0, _volume: f._volume || 0, _mcap: f._mcap || 0, added_time: f.added_time || '', last_update: f.last_update || '', remark: f.remark || '', group: f.group || '默认组', industry: f.industry || '' }
  // 立即清空旧股票数据，防止切换瞬间残留上一只的数值（数据停留冲突）
  detailData.value = { realtime: null, basic_info: {} }
  profileData.value = null
  klineData.value = null
}
function jumpToKline(code) { if (code) router.push({ path: '/kline', query: { code } }) }
function showContextMenu(e, f) {
  // T697（2026-11-21）：先按鼠标位置渲染，再由 fitMenuSoon 在渲染后**实测**菜单包围盒并推回视口内。
  //   原实现 `y = Math.min(clientY, innerHeight - 220)`：常量 220 与真实菜单高度（实测 309px）不符
  //   ⇒ 从列表第 6 行往下右键时，菜单底部溢出视口 42~89px，「分组 / 刷新详情 / 删除」被切掉，
  //   用户体感就是「菜单没出来 / 菜单不全」。
  contextMenu.value = { visible: true, x: e.clientX, y: e.clientY, stock: f }
  fitMenuSoon(() => document.querySelector('.context-menu'))
}
function hideContextMenu() { contextMenu.value.visible = false }
function jumpToAnalysis(code) { if (code) router.push({ path: '/analysis', query: { code } }) }
function jumpToSimilar(code) { if (code) router.push({ path: '/similar', query: { code } }) }   // U245
function jumpToProbe(code) { if (code) router.push({ path: '/similar', query: { code, mode: 'probe' } }) }   // U246
function jumpToEvolve(code) { if (code) router.push({ path: '/evolve', query: { code } }) }   // T320
async function moveToGroup(stock, group) {
  if (!stock) return
  // M68：原实现**丢弃响应**——移动分组失败（404 不在自选 / 500）时仍改本地 group
  // 并弹「已移动到…」，用户看到"成功"、`reloadFavorites()` 一刷又回原组（假成功）。
  // 现：先消费失败（含状态码语义），失败即中止（不改本地值、不弹成功）。
  const r = await api('/api/favorites/group', { method: 'POST', body: JSON.stringify({ code: stock.code, group }) })
  if (r && r.error) { showToast('移动分组失败：' + apiErrHint(r, '未知错误'), 'error'); return }
  stock.group = group
  if (selStock.value?.code === stock.code) selStock.value.group = group
  await reloadFavorites()
  showToast(`已移动到「${group}」`, 'success')
}

async function loadDetail(code) {
  const myReq = ++detailReqId
  detailLoading.value = true
  // 分层加载：detail+kline 秒级先行（缓存命中），profile（外部4源）异步后补
  // M9：看板只用近 10 日/近 250 根 OHLCV（近期交易·区间表现·涨跌统计·换手活跃），
  //     原无差别拉全量 kline（6018 根 / 1.62MB / 冷 5–13s + talib 1.7s CPU）。
  //     改 indicators=0&limit=300：后端轻量分支跳过 talib/信号，仍含当日实时 bar，~15KB。
  // T346（2026-11-05）：`.catch()` 兜 `api()` 是**死代码** ——
  //   `api()` 的**所有**失败路径都 `return {error: ...}`（HTTP 4xx/5xx / 超时 / 网络错 / JSON 解析失败），
  //   全程 `resolve`、**从不 reject**（见 api/index.js:_apiImpl 的 5 个 return）。
  //   于是 M16 写的 `realtime_error` 从未被填过 ⇒ 真网络故障时右侧看板**整片空白且错误条不显示**
  //   （模板 line 187 的条件是 `rtErr || biErr || klineErr || profileErr`）。
  //   修法：改成 `.then()` 显式判 `d.error` —— detail 这条链只有它真断（kline/profile 的
  //   `klineErr`/`profileErr` 读的是顶层 `d.error`，恰好还能用，但同样留着死 catch 会误导，一并改）。
  //   注：后端「查无此股」是 **HTTP 200 + 结构化 realtime_error**（实测 /api/stock/detail/999999），
  //   不带顶层 `error` 键 ⇒ 下面的判据不会把它误判成网络故障。
  const fast = Promise.all([
    api(`/api/stock/detail/${code}`).then(d => (d && d.error)
      ? { realtime: null, basic_info: {}, realtime_error: d.error, basic_info_error: null, data_date: '' }
      : d),
    api(`/api/stock/kline?code=${code}&ktype=day&indicators=0&limit=300`).then(d => (d && d.error)
      ? { kline: [], signals: [], error: d.error }
      : d),
  ])
  const slow = api(`/api/stock/profile?code=${code}`).then(d => (d && d.error) ? { error: d.error } : d)
  try {
    const [detail, kline] = await fast
    if (myReq !== detailReqId) return
    // T236：补 delisted 标记（后端 /api/stock/detail 返回，名称以「退」结尾）。原实现丢弃此字段，
    //   退市股 totalShare=0 时估值卡 mcap 回退到 rt.market_cap（腾讯残留快照 2400 万）自相矛盾。
    // T267：补 code_not_found / negative_cached（T264 新增，原实现整体丢弃 ⇒ 前端无法分叉空态）。
    detailData.value = { realtime: detail.realtime || null, basic_info: detail.basic_info || {}, realtime_error: detail.realtime_error || null, basic_info_error: detail.basic_info_error || null, data_date: detail.data_date || '', delisted: detail.delisted === true, code_not_found: detail.code_not_found === true, negative_cached: detail.negative_cached === true }
    klineData.value = kline
    // 行业兜底：列表刷新未拿到行业时，用 detail 基本信息补全（右侧看板行业标签依赖 selStock.industry）
    const biInd = detail.basic_info?.['行业'] || detail.basic_info?.['所属行业']
    if (biInd && selStock.value && !selStock.value.industry) selStock.value.industry = biInd
    detailLoading.value = false  // 核心数据到位即解除加载态
    // 后补 profile（基本面/新闻/资金流）
    const profile = await slow
    if (myReq !== detailReqId) return
    profileData.value = profile
  } catch (e) {
    if (myReq === detailReqId) { detailData.value = { realtime: null, basic_info: {}, realtime_error: '详情加载失败（网络或服务不可达），可重试', basic_info_error: null, data_date: '' }; profileData.value = null; klineData.value = null }
  } finally {
    if (myReq === detailReqId) detailLoading.value = false
  }
}
// DM-124：刷新详情用右键目标股票（原用看板选中 selStock——右键 A 股却刷新选中的 B 股，数据串台）
// M24：原实现无条件 `showToast('详情已刷新','success')` —— 即使 refreshPrices 内部失败（M17 已让 store
//   返回 {ok,error}，但此处丢弃返回值）或 detail/kline/profile 子链仍失败（M21 错误条还挂在顶部），
//   用户点「重试」后仍看到绿色「详情已刷新」，价格其实没刷到 → 与 M17「失败不报成功」口径矛盾。
//   现按真实结果出提示：价格链失败优先点名；否则子链仍有失败项（与 M21 错误条联动）给 warning；全成功才 success。
async function refreshDetail(stock) {
  const code = stock?.code || selStock.value?.code
  if (!code) return
  const [priceR] = await Promise.all([refreshPrices(false), loadDetail(code)])
  // T267：查无此股时后端把同一句「未找到该代码对应的标的」同时写进 realtime_error / basic_info_error，
  //   若继续走下方 subFails 汇总会报「部分数据获取失败（2 项）」—— 把「代码错」误述成「源故障」，
  //   与专用空态（无重试）口径自相矛盾。此处单独收口，不报失败项数。
  if (codeNotFound.value) {
    showToast('未找到该代码对应的股票，请核对代码是否正确', 'warning')
    return
  }
  const subFails = [rtErr.value, biErr.value, klineErr.value, profileErr.value].filter(Boolean)
  if (priceR && !priceR.ok) {
    showToast(`详情已重载，但价格刷新失败：${priceR.error || '请稍后重试'}`, 'warning')
  } else if (subFails.length) {
    showToast(`详情已重载，但部分数据获取失败（${subFails.length} 项），见顶部提示`, 'warning')
  } else {
    showToast('详情已刷新', 'success')
  }
}

function fmt(v) { return formatNum(v) }
function fmtN(v, d = 2) { return formatNum(v, d) }
function shortIndustry(ind) { return (ind || '').replace(/^[A-Za-z]\d+\s*/, '') }
// fmtPrice/fmtPct/fmtPct2 已统一从 ../utils/format 导入（DM-103 格式化去重）
// T158：大数短格式（成交量/成交额/市值/营收…）收敛到 utils/format.js 的 fmtVol 单一真相源 ——
//   原这里各写一份，全站「万」档出现 0/1/2 位三值并存、且 useKline/AnalysisView 等缺「万亿」档。
function fmtMcap(v) { return fmtVol(v) }
// T236：退市股估值/股本字段显 '--'（数据已归 0 且无意义），与 T235 KlineQuotePanel「已退市」警示口径一致。
function valText(v) { return delisted.value ? '--' : fmtMcap(v) }
function fmtYi(v) { return fmtVol(v) }   // 资金净流入/营收等（元）：走 SSOT；符号由原值带出（维持不补 '+'）
function fmtBig(v) { return fmtVol(v) }
// T174：原 `fmtM` 与 `api/index.js::formatMoney` 逐字重复 ⇒ 收敛到 utils/format 单一真相源
function fmtZt(v, code, isST) { if (!v) return '--'; return (v * (1 + ztRatio(code, isST))).toFixed(2) }
function fmtDt(v, code, isST) { if (!v) return '--'; return (v * (1 - ztRatio(code, isST))).toFixed(2) }
// DM-052：A股涨跌停比例按板块/ST 区分——科创(688)/创业板(300,301) 20%；北交所(4,8开头) 30%；主板 ST 5% 非 ST 10%
// DM-102：自选 code 带 sh/sz/bj 前缀（sz300750），原正则 ^300 匹配不上 → 创业板/科创/北交所全落 10% 档——先剥前缀
function ztRatio(code, isST) {
  const c = String(code || '').replace(/^(sh|sz|bj)/, '')
  if (/^(300|301|688|689)/.test(c)) return 0.2
  if (/^(4|8|920)/.test(c)) return 0.3  // 北交所：4/8 开头传统段 + 920 新代码段
  return isST ? 0.05 : 0.1
}
function shortCode(code) { return (code || '').replace(/^(sh|sz|bj)/, '') }
function numClass(v) { if (v === undefined || v === null || isNaN(v)) return ''; return v >= 0 ? 'up' : 'down' }
function pctClass(k, v) {
  if (k && (k.includes('增速') || k === '涨跌幅' || k === '振幅')) {
    const n = parseFloat(String(v || '').replace('%',''))
    if (!isNaN(n)) return n >= 0 ? 'up' : 'down'
  }
  return ''
}
</script>

<style scoped>
.favorites-layout { display: flex; gap: 12px; height: calc(100vh - 100px); padding: 10px; }
/* 左侧面板：纯内容自适应（width:fit-content 贴合表格内容，min-width:0 无固定兜底 → 名字不浪费空间；
   overflow-x:auto 提供左右滚动条兜底；max-width 防极端内容撑破布局） */
/* 左侧面板：纯内容自适应（width:fit-content 贴合表格内容，min-width:0 无固定兜底 → 名字不浪费空间；
   overflow-x:auto 提供左右滚动条兜底；max-width 防极端内容撑破布局）
   T692：撤回 T690 追加的 `position:relative; z-index:2` —— 那是为绝对定位的「⋯」按钮抬层级，
   按钮已回正常流，左面板不该再自建 stacking context（避免与右栏/悬浮层级互相压盖）。 */
.favorites-left { width: fit-content; min-width: 0; max-width: 560px; flex-shrink: 0; display: flex; flex-direction: column; min-height: 0; overflow-x: auto; overflow-y: auto; }
/* 移动端：scoped 宽度规则必须让位（全局 media 规则被 scoped 高优先级盖住 → 375 视口溢出 81px） */
@media (max-width: 640px) {
  .favorites-left { min-width: 0; width: 100%; max-width: 100%; }
}
.favorites-right { flex: 1; min-width: 0; display: flex; flex-direction: column; gap: 8px; min-height: 0; overflow-y: auto; }
.card { background: var(--glass-bg); border: 1px solid var(--border); border-radius: 12px; }
.fav-card { display: flex; flex-direction: column; min-height: 0; flex: 1; overflow: hidden; }
.card-title-row { display: flex; align-items: center; justify-content: space-between; padding: 10px 14px 6px; }
.title-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; justify-content: flex-end; row-gap: 4px; }
.price-update-time { font-size: 11px; color: var(--text3); display: inline-flex; align-items: center; gap: 4px; white-space: nowrap; }
.price-update-time i { color: var(--primary); }
/* M67：数据日胶囊（与刷新时刻语义分列）——中性色、可随窄屏换行不撑破标题栏 */
.fav-datadate { font-size: 11px; font-weight: 600; color: var(--text3); background: rgba(100,116,139,.10); border: 1px solid rgba(100,116,139,.28); border-radius: 7px; padding: 1px 7px; white-space: nowrap; font-variant-numeric: tabular-nums; }
.card-title { font-size: 14px; font-weight: 700; color: var(--text); margin: 0; display: flex; align-items: center; gap: 6px; }
.card-title i { color: #f59e0b; }
.fav-count { font-size: 11px; color: var(--text3); background: var(--bg); padding: 1px 6px; border-radius: 8px; }
.fav-toolbar { display: flex; gap: 6px; padding: 4px 10px; }
.fav-toolbar .input-group { flex: 1; }
.input-group { display: flex; gap: 4px; }
.input-group input, .group-select { flex: 1; min-width: 0; padding: 5px 8px; border: 1px solid var(--border); border-radius: 8px; font-size: 12px; background: var(--input-bg); color: var(--text); }
.input-group input:focus, .group-select:focus { outline: none; border-color: var(--primary); }
.group-select { flex: 0 0 92px; }
.search-box { position: relative; }
.search-ico { position: absolute; left: 8px; top: 50%; transform: translateY(-50%); font-size: 11px; color: var(--text3); z-index: 1; }
.search-box input { padding-left: 24px; }
.industry-chips { display: flex; align-items: center; gap: 4px; padding: 4px 10px; flex-shrink: 0; }
.industry-scroll { display: flex; gap: 4px; overflow-x: auto; scrollbar-width: thin; flex: 1; min-width: 0; padding-bottom: 2px; }
.ind-nav { flex-shrink: 0; width: 22px; height: 22px; border: 1px solid var(--border); border-radius: 6px; background: var(--card); color: var(--text2); font-size: 10px; cursor: pointer; display: flex; align-items: center; justify-content: center; }
.ind-nav:hover { border-color: var(--primary); color: var(--primary); }
.ind-chip { padding: 2px 8px; border-radius: 10px; border: 1px solid var(--border); background: var(--card); color: var(--text2); font-size: 10px; cursor: pointer; white-space: nowrap; }
.ind-chip:hover { border-color: var(--primary); color: var(--primary); }
.ind-chip.on { background: linear-gradient(135deg,#4d6bfe,#7d9bff); border-color: transparent; color: #fff; }
.table-container { flex: 1; overflow: auto; min-height: 0; padding: 0 6px 6px; scrollbar-width: thin; scrollbar-color: rgba(77,107,254,.35) transparent; }
.table-container::-webkit-scrollbar { width: 6px; height: 6px; }
.table-container::-webkit-scrollbar-thumb { background: rgba(77,107,254,.3); border-radius: 3px; }
.table-container::-webkit-scrollbar-thumb:hover { background: rgba(77,107,254,.55); }
.table-container::-webkit-scrollbar-track { background: transparent; }
.fav-table { width: 100%; min-width: 0; table-layout: auto; border-collapse: collapse; font-size: 12px; }
/* table-layout:auto（内容自适应）：行业 tag 已移出列表，6 列内容都短（代码/名称/价格/涨跌/量/市值），
   列宽按内容自然收缩 → 面板随内容自适应，名字左右不浪费空间。历史 table-layout:fixed + 固定列宽
   （46/130/52/56/64/60=408px）导致名称列 130px 固定、名字左右空隙大。
   防撑宽：td 已有 nowrap+ellipsis，名称列加 max-width 兜底极端长名。 */
.fav-table th { position: sticky; top: 0; background: var(--header-grad); padding: 6px 8px; text-align: left; color: var(--text2); font-weight: 600; border-bottom: 1px solid var(--border); z-index: 2; white-space: nowrap; }
.fav-table th.sortable { cursor: pointer; user-select: none; }
.fav-table th.sortable:hover { color: var(--primary); }
.fav-table th.sorted { color: var(--primary); }
.sort-arrow { font-size: 8px; margin-left: 2px; }
.fav-table td { padding: 6px 8px; border-bottom: 1px solid var(--border2); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
/* 名称列：内容自适应宽度 + 极端长名兜底（>140px 截断省略）
   T692：删除 T691 追加的 `overflow: visible` 与 `padding-right: 20px` —— 那是为把「⋯」按钮
   塞进名称列而覆盖 ellipsis 的补丁；按钮已移回末列，此处恢复截断语义。 */
.fav-table td.name-cell { white-space: nowrap; line-height: 1.35; overflow: hidden; max-width: 140px; }
/* T163：名称 + 「尚无成交」标记同一行——名字可省略、标记不压缩（flex + min-width:0） */
.fav-table td.name-cell .name-wrap { display: flex; align-items: center; gap: 5px; }
.fav-table td.name-cell .fav-name { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; }
.fav-table td.name-cell .fav-notrade { flex: none; font-size: 10px; font-weight: 500; color: var(--warning, #d97706); background: rgba(217,119,6,.10); border: 1px solid rgba(217,119,6,.30); border-radius: 5px; padding: 1px 4px; line-height: 1.2; }
/* T163：有价无成交 → 现价/涨跌幅列弱化（涨跌幅置 --，不再冒充 +0.00%） */
.fav-table td.notrade { color: var(--text3, #94a3b8); }
/* 行业悬浮提示样式已移至文件末尾全局 <style> 块（Teleport 到 body 后不继承 scoped 属性） */
/* 右侧价格卡行业标签（透明背景设计，沿用 ind-tag） */
.price-name .ind-tag { margin-left: 6px; vertical-align: 1px; }
.fav-table tr { cursor: pointer; }
.fav-table tr:hover { background: rgba(77,107,254,.05); }
.fav-table tr.selected { background: rgba(77,107,254,.12); box-shadow: inset 2px 0 0 var(--primary); }
/* M85：触屏「更多操作」列 —— 末列唯一入口；fine 指针下按钮 display:none（见 assets/style.css .ctx-more），
   本列仅剩 40px 空白（与 2026-10-28 基线一致）。
   T692（回退修复）：删除 T688~T691 的四层补丁 ——
     · td.ctx-td 曾被改成 `position:absolute; right:2px; z-index:5`（为把按钮塞进名称列后仍可点），
       绝对定位脱流后在窄屏会把按钮压到行外/被 .card 覆盖；
     · th.ctx-th 曾被从 sticky 改 static、又追加 `.fav-name + .ctx-more{width:20px}`、
       `.favorites-left{position:relative;z-index:2}`、`tbody tr{position:relative}`，
       全部是为「名称列内按钮」服务的连带补丁。
   现统一回到「static 正常流 + 40px 固定列宽」：既不在桌面制造视觉噪音，也不依赖 sticky 的表格边界行为。 */
.fav-table th.ctx-th { position: static; width: 40px; padding: 6px 3px; background: var(--header-grad); }
.fav-table td.ctx-td { position: static; width: 40px; padding: 6px 3px; text-align: center; background: #fff; }
.fav-table th.ctx-th, .fav-table td.ctx-td { box-sizing: border-box; }
/* T692：名称列内的「更多操作」入口 —— **默认不显示**（桌面 fine 指针零视觉变化），
   仅 coarse 指针（触屏）出现：窄屏下末列会被挤出可視区，必须横向滑动才点得到，所以触屏用这一处。
   触屏下同时隐藏末列，保证每行只有一个入口（不重复、不歧义）。 */
.ctx-more-inline { display: none; }
@media (pointer: coarse) {
  .ctx-more-inline { display: inline-flex; width: 28px; height: 28px; margin-left: 4px; font-size: 10px; vertical-align: middle; }
  .fav-table th.ctx-th, .fav-table td.ctx-td { display: none; }
}
.fav-table tr:hover td.ctx-td { background: #f2f5ff; }
.fav-table tr.selected td.ctx-td { background: #e8eeff; }
.code-cell { font-family: Consolas,monospace; color: var(--text3); font-size: 11px; }
.name-cell { font-weight: 700; color: var(--text); }
.ind-tag { font-style: normal; font-size: 10px; color: var(--accent, #4f6ef7); margin-left: 5px; background: rgba(79,110,247,.08); border: 1px solid rgba(79,110,247,.28); border-radius: 5px; padding: 1px 5px; white-space: nowrap; vertical-align: 1px; }
.num-cell { font-family: Consolas,monospace; text-align: right; }
.op-cell { text-align: center; white-space: nowrap; }
.op-cell .btn { padding: 2px 5px; font-size: 10px; }
.fav-empty { text-align: center; color: var(--text3); padding: 40px 16px; }
.fav-empty i { font-size: 30px; opacity: .25; display: block; margin-bottom: 10px; }
/* M34：自选列表加载失败（区分失败 vs 真·无自选）——琥珀色警示 + 点击重试 */
.fav-load-err { display: flex; align-items: center; gap: 6px; margin-bottom: 6px; font-size: 11px; color: #b45309; background: rgba(245,158,11,.12); border: 1px solid rgba(245,158,11,.35); padding: 4px 9px; border-radius: 8px; cursor: pointer; }
.fav-load-err:hover { border-color: #f59e0b; background: rgba(245,158,11,.2); }
.fav-load-err span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.fav-empty-err { color: #b45309; cursor: pointer; }
.fav-empty-err i { opacity: .85; }
.fav-empty-retry { font-size: 11px; text-decoration: underline; }

/* ═══════ 右侧：指数条 ═══════ */
/* M70：窄屏（≤375）指数胶囊一排放不下 → 原 flex 不换行、被 .favorites-right(overflow:hidden) 裁掉
   最右一枚（实测 375 溢出 24px）。补 flex-wrap 使其换行（可逆：删掉 wrap 即回退）。 */
.indices-strip { display: flex; gap: 16px; row-gap: 6px; flex-wrap: wrap; padding: 8px 12px; background: var(--glass-bg); border: 1px solid var(--border); border-radius: 10px; flex-shrink: 0; }
.index-item { display: flex; align-items: baseline; gap: 6px; font-size: 12px; }
.index-name { color: var(--text2); font-weight: 600; }
.index-price { font-family: Consolas,monospace; font-weight: 600; }
.index-chg { font-family: Consolas,monospace; font-size: 11px; }
.up { color: var(--rise); }
.down { color: var(--fall); }
.flat { color: var(--text2); }

/* ═══════ 右侧：信息看板（v2 全新） ═══════ */
.board-empty { flex: 1; display: flex; flex-direction: column; align-items: center; justify-content: center; color: var(--text3); gap: 8px; }
.board-empty i { font-size: 40px; opacity: .2; }
.board-empty-title { font-size: 14px; color: var(--text2); }
.board-empty-sub { font-size: 12px; }

.info-board { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; align-content: start; position: relative; padding-bottom: 20px; }
.board-loading { position: sticky; top: 0; z-index: 5; background: var(--glass-strong); backdrop-filter: blur(4px); padding: 8px; text-align: center; font-size: 12px; color: var(--text2); border-radius: 8px; grid-column: 1 / -1; }

.board-card { background: var(--glass-bg); border: 1px solid var(--border); border-radius: 8px; padding: 9px 12px; min-width: 0; }
.board-card.span2 { grid-column: span 2; }
/* M16：详情数据源故障提示条（全宽·琥珀色·与 card-title 警示色一致） */
.board-error { display: flex; align-items: center; gap: 8px; border-color: #f59e0b; background: rgba(245,158,11,.08); }
.board-error > i { color: #f59e0b; font-size: 13px; flex-shrink: 0; }
.board-error-body { flex: 1; min-width: 0; font-size: 12px; color: var(--text2); line-height: 1.5; }
.board-error-line { overflow-wrap: anywhere; }
.board-card.full { grid-column: 1 / -1; }
/* T267：查无此股 —— 整段替代式空态（中性灰，非琥珀警示：错码不是「数据源故障」）。
   与 `.board-error`（琥珀 + 重试）刻意区分：同一错码重试无意义。 */
.fav-notfound { display: flex; align-items: center; gap: 12px; padding: 18px 16px; }
.fav-notfound > i { font-size: 26px; color: var(--text3); opacity: .5; flex-shrink: 0; }
.fav-notfound-body { min-width: 0; }
.fav-notfound-title { font-size: 14px; font-weight: 700; color: var(--text); margin-bottom: 4px; }
.fav-notfound-sub { font-size: 12px; color: var(--text2); line-height: 1.6; overflow-wrap: anywhere; }
.fav-notfound-hint { margin-top: 4px; font-size: 11px; color: var(--text3); }
/* T274：空态内的「从自选中移除」入口（此前删除入口只在左侧行右键菜单，第一次用户找不到） */
.fav-notfound-actions { margin-top: 10px; display: flex; flex-wrap: wrap; gap: 8px; }
.fav-notfound-del { color: #dc2626; border-color: rgba(220, 38, 38, .35); }
.fav-notfound-del:hover:not(:disabled) { background: rgba(220, 38, 38, .08); border-color: #dc2626; box-shadow: none; }
.card-hd { font-size: 12px; font-weight: 700; color: var(--text); display: flex; align-items: center; gap: 6px; padding-bottom: 5px; margin-bottom: 6px; border-bottom: 1px solid var(--border2); }
.card-hd i { color: var(--primary); font-size: 11px; }
.board-card.flow-card, .board-card.range-card, .board-card.act-card { align-self: start; }
.hd-tag { font-size: 10px; font-weight: 400; color: var(--text3); margin-left: auto; }
.rt-notrade { color: var(--warning); }
/* T276：残值价（停牌/退市前最后价）—— 比「尚无成交」更重的琥珀色，提示「这不是今日价」 */
.rt-stale { color: #92400e; font-weight: 700; margin-left: 6px; }
.hd-tag.rt-stale { margin-left: auto; }
.card-empty { color: var(--text3); font-size: 11px; padding: 14px 0; text-align: center; }
/* M23：profile 后补层待补齐中间态（未返回 ≠ 无数据）——比"暂无"更淡，暗示"取数中" */
.card-pending { opacity: .6; }
/* M27：子链真失败（klineErr/profileErr）时卡片文案必须与「真·无数据」区分——警示色 + 指向顶部错误条 */
.card-error { color: #f59e0b; }

.kv-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 1px 12px; }
.cost-note { margin-top: 4px; font-size: 11px; color: var(--text3); text-align: right; }
.kv { display: flex; justify-content: space-between; align-items: center; padding: 3px 0; border-bottom: 1px dashed #f3f4f6; font-size: 12px; min-width: 0; }
.kv:last-child { border-bottom: none; }
.k { color: var(--text2); font-size: 12px; font-weight: 500; flex-shrink: 0; margin-right: 6px; }
/* 问题：卡片内容完整显示（不再 ellipsis 截断：2 列网格下每卡 420px+，值完整展示；
   长文本兜底用 .long 换行，数字保持 nowrap 不破型） */
.v { font-weight: 700; color: var(--text); font-family: Consolas,monospace; text-align: right; white-space: nowrap; overflow: visible; text-overflow: clip; min-width: 0; }
.v.long { white-space: normal; word-break: break-all; text-align: right; font-family: inherit; font-weight: 500; }

/* ① 价格主卡 */
.price-card { grid-column: 1 / -1; display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap; padding: 12px 16px; }
.price-main { display: flex; align-items: center; gap: 14px; }
.price-name { font-size: 16px; font-weight: 700; }
.price-code { font-size: 11px; color: var(--text3); font-weight: 400; }
.price-big { font-size: 30px; font-weight: 700; font-family: Consolas,monospace; line-height: 1; }
/* T276：残值价弱化（不再是醒目的今日价）+ 变化行改中性色 */
.price-big.price-stale { color: var(--text3, #94a3b8); }
.price-chg.chg-stale { color: #92400e; font-weight: 600; font-size: 12px; }
.fav-notrade.fav-stale { color: #92400e; background: rgba(146, 64, 14, .10); border-color: rgba(146, 64, 14, .35); }
.fav-table td.stale-price { color: var(--text3, #94a3b8); opacity: .85; }
.price-chg { font-size: 14px; font-weight: 600; }
.price-meta { display: flex; flex-direction: column; gap: 8px; align-items: flex-end; }
.price-quick { display: flex; gap: 14px; font-size: 11px; color: var(--text2); flex-wrap: wrap; }
.price-quick span { font-family: Consolas,monospace; }
.price-actions { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.update-time { font-size: 10px; color: var(--text3); margin-right: 4px; }
/* M94：停牌/未开盘时并列显示「数据截止 X」（个股末根 bar 日）；nowrap 元素 ⇒ 靠 .price-actions
   的 flex-wrap 兜底，避免 375 窄屏横向溢出（M67/M70 教训）。 */
.detail-datadate { font-size: 10px; color: var(--warning); margin-right: 4px; white-space: nowrap; }
/* T189：断更态（数据截止日远早于今日）—— 加粗描边，与「正常无成交」区分 */
.detail-datadate.data-stale { color: #92400e; font-weight: 700; }

/* ⑥ 资金流（单列紧凑：主力+方向条 / 4分项2x2 / 5日行） */
.flow-v2 { display: flex; flex-direction: column; gap: 6px; }
.flow-row1 { display: flex; align-items: baseline; gap: 8px; flex-wrap: wrap; }
.flow-num { font-size: 20px; font-weight: 700; font-family: Consolas,monospace; line-height: 1; }
.flow-tag { font-size: 11px; font-weight: 700; padding: 2px 6px; border-radius: 4px; flex-shrink: 0; }
.flow-tag.up { background: rgba(239,68,68,.12); }
.flow-tag.down { background: rgba(34,197,94,.12); }
.flow-pct { font-size: 11px; font-family: Consolas,monospace; font-weight: 600; flex-shrink: 0; }
.flow-bar { height: 8px; background: #f1f3f5; border-radius: 4px; overflow: hidden; }
.flow-bar-fill { height: 100%; border-radius: 4px; }
.flow-bar-fill.up { background: linear-gradient(90deg,#ef4444,#f87171); }
.flow-bar-fill.down { background: linear-gradient(90deg,#22c55e,#4ade80); }
.flow-break { display: grid; grid-template-columns: repeat(4, 1fr); gap: 4px; }
.flow-chip { display: flex; align-items: baseline; justify-content: space-between; gap: 4px; padding: 3px 6px; background: var(--bg-tertiary); border: 1px solid var(--border2); border-radius: 6px; min-width: 0; }
.fc-k { font-size: 10px; color: var(--text2); white-space: nowrap; flex-shrink: 0; }
.fc-v { font-family: Consolas,monospace; font-size: 12px; font-weight: 700; white-space: nowrap; }
.flow-5d-row { display: flex; justify-content: space-between; gap: 6px; font-size: 11px; font-family: Consolas,monospace; font-weight: 600; white-space: nowrap; }
.flow-5d { font-size: 11px; font-family: Consolas,monospace; font-weight: 600; white-space: nowrap; flex-shrink: 0; }

/* ⑦ 区间表现：6格竖排（label 上 value 下），52周高低小字独立行，防溢出 */
.range-grid { display: grid; grid-template-columns: repeat(6, 1fr); gap: 4px; }
.range-grid.range6 { grid-template-columns: repeat(6, 1fr); }
.range-item { display: flex; flex-direction: column; align-items: flex-start; gap: 1px; padding: 5px 7px; background: var(--bg-tertiary); border-radius: 6px; border: 1px solid var(--border2); min-width: 0; overflow: hidden; }
.range-k { font-size: 10px; color: var(--text2); white-space: nowrap; flex-shrink: 0; max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
.range-v { font-size: 13px; font-weight: 700; font-family: Consolas,monospace; white-space: nowrap; max-width: 100%; overflow: hidden; text-overflow: ellipsis; line-height: 1.3; }
.range-v.neutral { color: var(--text); }
.range-sub { display: block; font-style: normal; font-size: 9px; font-weight: 600; line-height: 1.2; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 100%; }
/* M97：派生卡口径注记（无涨跌幅交易日）——中性提示，不宣称异常、不改数字 */
.range-note { margin-top: 5px; font-size: 10px; line-height: 1.4; color: var(--text2); background: var(--bg-tertiary); border-left: 2px solid var(--border2); border-radius: 4px; padding: 4px 6px; }

/* ⑧ 近10日 */
.mini-table-wrap { overflow-x: auto; }
.mini-table { width: 100%; border-collapse: collapse; font-size: 11px; }
.mini-table th { background: var(--bg-tertiary); padding: 4px 6px; text-align: right; color: var(--text2); font-weight: 600; border-bottom: 1px solid var(--border); }
.mini-table th:first-child { text-align: left; }
.mini-table td { padding: 4px 6px; text-align: right; font-family: Consolas,monospace; border-bottom: 1px solid var(--border2); }
.mini-table td:first-child { text-align: left; font-family: inherit; color: var(--text2); }
.mini-table td.strong { font-weight: 700; }

/* ⑩ 新闻 × 情绪信号 */
.news-list { display: flex; flex-direction: column; }
.news-item { display: flex; align-items: center; gap: 8px; padding: 4px 6px; border-radius: 6px; text-decoration: none; color: var(--text); font-size: 12px; border-bottom: 1px solid var(--border2); }
.news-item:hover { background: rgba(77,107,254,.06); color: var(--primary); }
.news-sig { flex-shrink: 0; font-size: 10px; font-weight: 700; padding: 1px 6px; border-radius: 4px; min-width: 32px; text-align: center; }
.news-sig.buy { background: rgba(239,68,68,.12); color: var(--rise); }
.news-sig.sell { background: rgba(34,197,94,.12); color: var(--fall); }
.news-sig.neutral { background: var(--bg); color: var(--text3); }
.news-title { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 500; }
.news-signal { flex-shrink: 0; font-size: 10px; font-weight: 700; white-space: nowrap; }
.news-signal.buy { color: var(--rise); }
.news-signal.sell { color: var(--fall); }
.news-time { flex-shrink: 0; font-size: 10px; color: var(--text3); font-family: Consolas,monospace; width: 82px; }
.news-src { flex-shrink: 0; font-size: 10px; color: var(--text3); background: var(--bg); padding: 1px 5px; border-radius: 6px; }

.context-menu { position: fixed; z-index: 9999; background: var(--glass-strong); backdrop-filter: blur(16px); border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 8px 24px rgba(0,0,0,.1); padding: 4px 0; min-width: 170px; }
.ctx-item { padding: 6px 14px; font-size: 12px; cursor: pointer; display: flex; align-items: center; gap: 8px; color: var(--text); }
.ctx-item:hover { background: rgba(77,107,254,.08); color: var(--primary); }
.ctx-item.active { color: var(--primary); font-weight: 600; }
.ctx-item.active::after { content: '✓'; margin-left: auto; }
.ctx-item.danger { color: #dc2626; }
.ctx-item.danger:hover { background: rgba(220,38,38,.08); color: #dc2626; }
.ctx-item i { width: 16px; text-align: center; color: var(--text2); }
.ctx-divider { height: 1px; background: var(--border); margin: 4px 0; }

@media (max-width: 1400px) {
  /* 基础已是 2 列网格（卡片加宽内容完整），此断点仅保留内部网格密度 */
  .range-grid, .range-grid.range6 { grid-template-columns: repeat(6, 1fr); }
  .flow-break { grid-template-columns: repeat(4, 1fr); }
}
@media (max-width: 1200px) {
  /* M73：窄屏纵向裁剪——.favorites-layout 在此转 column 且 height:auto，但其全局基线
     (style.css `.favorites-layout{flex:1;min-height:0;overflow:hidden}`) 的 `flex:1` 会把它当作
     .tab-content 的 flex 项钉在固定高度；叠加 `.favorites-right{min-height:50vh}` 后内容比容器高
     ⇒ 底缘被 overflow:hidden 裁掉、无滚动兜底。改为**内容自适应高度**（flex:0 0 auto + overflow:visible），
     由 .tab-content(overflow-y:auto) 承担滚动 ⇒ 底部内容可达（可逆）。 */
  .favorites-layout { flex-direction: column; height: auto; flex: 0 0 auto; overflow: visible; }
  .favorites-left { width: 100% !important; max-height: 45vh; }
  .favorites-right { min-height: 50vh; }
  .info-board { grid-template-columns: 1fr; }
  /* T276：单列断点下 `span 2` 会创建一条**隐式第二列**（实测 375 视口算出 `48px 277px`，
     价格主卡被压到 46px、残值价文案逐字竖排）⇒ 显式改成整行跨列。 */
  .board-card.span2 { grid-column: 1 / -1; }
  .range-grid, .range-grid.range6 { grid-template-columns: repeat(3, 1fr); }
  .flow-break { grid-template-columns: repeat(2, 1fr); }
}
/* 1024px laptop: tighter spacing, compact cards */
@media (max-width: 1024px) {
  .favorites-layout { padding: 6px; gap: 8px; }
  .board-card { padding: 7px 10px; }
  .price-big { font-size: 24px; }
  .price-name { font-size: 14px; }
  .kv-grid { gap: 1px 8px; }
  .kv { padding: 2px 0; font-size: 11px; }
  .indices-strip { gap: 10px; padding: 6px 10px; }
  .index-item { font-size: 11px; }
  .flow-num { font-size: 16px; }
  .range-grid, .range-grid.range6 { grid-template-columns: repeat(3, 1fr); }
  .card-hd { font-size: 11px; }
}
/* T276：窄屏下价格主卡改为纵向堆叠 —— 残值价文案（「停牌/退市前最后成交价，涨跌幅不适用」）
   比原「尚无成交」长得多；375 视口实测 `.price-card` clientWidth 仅 71px、文案逐字竖排。
   纵向堆叠后 price-main 拿满宽度，文案整行换行（桌面布局零改动：仅在 ≤640px 生效）。 */
@media (max-width: 640px) {
  .price-card { flex-direction: column; align-items: stretch; }
  .price-main { flex-wrap: wrap; row-gap: 6px; }
  .price-chg { flex: 1 1 100%; white-space: normal; line-height: 1.5; overflow-wrap: anywhere; }
  .price-name { flex: 1 1 100%; }
  .price-meta { align-items: flex-start; width: 100%; }
}
</style>

<!-- 行业悬浮提示全局样式（Teleport 到 body，不继承 scoped 属性 → 必须放非 scoped 块） -->
<style>
/* 固定在列表容器右上角内侧：right 定位精确右对齐、位置恒定、不跟鼠标、不被鼠标遮挡、内容完整可读 */
.fav-ind-tip {
  position: fixed; z-index: 9999;
  display: inline-flex; align-items: center; gap: 6px;
  padding: 6px 13px; border-radius: 8px;
  font-size: 13px; font-weight: 600; color: var(--primary);
  background: var(--glass-strong);
  border: 1px solid rgba(77,107,254,.35);
  backdrop-filter: blur(12px); -webkit-backdrop-filter: blur(12px);
  box-shadow: 0 6px 18px rgba(77,107,254,.22);
  pointer-events: none; white-space: nowrap;
  max-width: 340px;
  animation: favIndTipIn .15s ease;
}
.fav-ind-tip i { font-size: 12px; color: var(--primary); }
.fav-ind-tip::after {  /* 小三角指向容器右缘（指示来源方向） */
  content: ''; position: absolute; left: -6px; top: 50%; margin-top: -5px;
  width: 0; height: 0;
  border-top: 5px solid transparent; border-bottom: 5px solid transparent;
  border-right: 6px solid rgba(77,107,254,.35);
}
@keyframes favIndTipIn { from { opacity: 0 } to { opacity: 1 } }

/* T302 异动雷达：信号徽章 + 悬浮球 + 面板 */
.fav-sigs { display: flex; flex-wrap: wrap; gap: 3px; margin-top: 2px; }
.fav-sig { padding: 1px 6px; border-radius: 4px; font-size: 10px; white-space: nowrap; font-weight: 600; }
.fav-sig.risk { background: var(--fall-bg); color: var(--fall); }   /* 跌=绿 */
.fav-sig.opp { background: var(--rise-bg); color: var(--rise); }   /* 涨=红 */
.fav-sig.info { background: var(--bg-tertiary); color: var(--text3); }
.fav-sig-more { font-size: 10px; color: var(--text3); }

.sig-ball { position: fixed; right: 20px; bottom: 84px; width: 48px; height: 48px; border-radius: 50%; background: var(--primary-grad); color: #fff; display: flex; align-items: center; justify-content: center; cursor: grab; box-shadow: 0 4px 14px rgba(77,107,254,.4); z-index: 200; user-select: none; touch-action: none; }
.sig-ball:hover { transform: scale(1.08); }
.sig-ball i { font-size: 16px; }
.sig-ball-n { position: absolute; top: -4px; right: -4px; min-width: 18px; height: 18px; border-radius: 9px; background: #e11d48; color: #fff; font-size: 11px; font-weight: 700; display: flex; align-items: center; justify-content: center; padding: 0 4px; }

.sig-panel { position: fixed; right: 20px; bottom: 140px; width: 320px; max-height: 60vh; background: var(--card); border: 1px solid var(--border); border-radius: 12px; box-shadow: 0 10px 30px rgba(30,41,59,.15); z-index: 200; display: flex; flex-direction: column; overflow: hidden; }
.sig-panel-hd { padding: 10px 14px; border-bottom: 1px solid var(--border2); font-size: 13px; font-weight: 650; display: flex; justify-content: space-between; align-items: center; }
.sig-panel-hd span { font-size: 11px; color: var(--text3); font-weight: 400; }
.sig-panel-body { overflow-y: auto; padding: 6px 0; }
.sig-panel-item { display: flex; align-items: center; gap: 6px; padding: 7px 14px; border-bottom: 1px solid var(--border2); flex-wrap: wrap; }
.sig-panel-item:last-child { border-bottom: none; }
.sp-name { font-size: 12px; font-weight: 600; }
.sp-code { font-size: 10px; color: var(--text3); }
.sigpanel-enter-active, .sigpanel-leave-active { transition: opacity .15s, transform .15s; }
.sigpanel-enter-from, .sigpanel-leave-to { opacity: 0; transform: translateY(8px); }




</style>

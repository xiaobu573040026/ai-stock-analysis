<template>
  <ErrorBoundary>
  <div class="sel-layout">
    <aside class="sel-sidebar">
      <div class="sel-sidebar-fixed">
      <div class="sel-sidebar-header">
        <div class="sel-logo"><i class="fas fa-filter"></i> 智能选股</div>
        <!-- DM-111：缓存摘要（模式/开始按钮已搬到选股结果行右侧） -->
        <span class="sel-cache-mini" :class="{on: toolsOpen}" @click="toolsOpen=!toolsOpen" title="缓存文件：{{ cacheFiles }}/{{ cacheStatus.total }}（今日成功更新 {{ cacheStatus.cached }} 只），点击展开/收起">
          <i class="fas fa-hdd"></i>{{ cacheFiles }}/{{ cacheStatus.total }}
        </span>
      </div>

      <!-- M35：缓存状态加载失败可见 + 重试（原实现 catch 空吞 → 缓存摘要静默误显 0/0，与"真无缓存"不可区分） -->
      <div class="sel-cache-err" v-if="cacheStatusErr" @click.stop="loadCacheStatus()" title="点击重试加载缓存状态">
        <i class="fas fa-triangle-exclamation"></i> 缓存状态加载失败：{{ cacheStatusErr }}
        <i class="fas fa-rotate-right"></i> 重试
      </div>

      <!-- 2026-08-25：问财已合并进 AI 悬浮智能体（左下角 🤖 ），工具箱改为"数据缓存" -->
      <div class="sel-tools">
        <div class="sel-tools-head" @click="toolsOpen=!toolsOpen">
          <i class="fas fa-hdd"></i> <span>数据缓存</span>
          <span class="sel-tools-hint">
            <span v-if="cacheStatus.auto"><i class="fas fa-robot" style="color:var(--primary)"></i> 自动缓存中 </span>
            {{ cacheFiles }}/{{ cacheStatus.total }} 可用 · 今日更新 {{ cacheStatus.cached }} · 24h 过期
          </span>
          <i class="fas sel-tools-arrow" :class="toolsOpen?'fa-chevron-up':'fa-chevron-down'" style="margin-left:auto;font-size:9px;color:var(--text3);"></i>
        </div>
        <div class="sel-tools-body" v-if="toolsOpen">
          <div class="sel-cache-section">
            <div class="sel-cache-header">
              <span class="sel-cache-title"><i class="fas fa-hdd"></i> 缓存管理</span>
              <span class="sel-cache-num">{{ cacheFiles }}/{{ cacheStatus.total }}</span>
            </div>
            <div class="sel-cache-bar"><div class="sel-cache-fill" :style="{width: cachePct+'%'}"></div></div>
            <div class="sel-cache-actions">
              <button v-if="!cacheRunning" class="sel-cache-btn start" @click="startCache" title="开始缓存全市场K线数据（首次必做）" :disabled="!cacheStatus.total">
                <i class="fas fa-download"></i> 全量缓存
              </button>
              <button v-if="!cacheRunning && cacheFiles > 0" class="sel-cache-btn incr" @click="incrementalUpdate" title="增量更新缓存（只更新新数据）">
                <i class="fas fa-sync-alt"></i> 增量缓存
              </button>
              <button v-if="cacheRunning" class="sel-cache-btn stop" @click="stopCache" title="停止缓存任务">
                <i class="fas fa-stop"></i> 停止缓存 ({{ cacheProgress.done }}/{{ cacheProgress.total }})
              </button>
            </div>
            <div class="sel-cache-tip" v-if="cacheFiles === 0 && !cacheRunning">首次使用：后端空闲时自动开始缓存，无需手动操作</div>
            <div class="sel-cache-tip" v-if="cacheRunning">
              <template v-if="cacheStatus.auto"><i class="fas fa-robot"></i> 后端自动缓存中（空闲自动，可随时手动停止）</template>
              <template v-else>正在缓存: {{ cacheProgress.success }} 成功 / {{ cacheProgress.done }} 已处理</template>
            </div>
            <!-- M75：进度轮询失败可见（原实现 `catch(e){}` 全空 → 失败零提示/假「缓存完成」） -->
            <div class="sel-cache-pollerr" v-if="cachePollErr">
              <i class="fas fa-triangle-exclamation"></i> {{ cachePollErr }}
            </div>
          </div>
        </div>
      </div>

      <div class="sel-stock-bar">
        <span><i class="fas fa-database"></i> {{ selectionStore.stockCount }} 只A股</span>
        <div class="sel-stock-actions">
          <button class="sel-refresh-btn" @click="updateStockList" :disabled="updating" title="刷新列表">
            <i class="fas" :class="updating?'fa-spinner fa-spin':'fa-sync-alt'"></i>
          </button>
        </div>
      </div>

      <!-- 实时缓存选股状态 -->
      <div class="sel-realtime-status" v-if="selectionStore.loading">
        <div class="realtime-header">
          <span class="realtime-title"><i class="fas fa-bolt"></i> 选股进度</span>
          <button class="sel-cache-btn stop-sm" @click="stopSelection" title="停止当前选股任务">
            <i class="fas fa-stop"></i> 停止
          </button>
        </div>
        <div class="realtime-progress">
          <div class="realtime-bar"><div class="realtime-fill" :style="{width: selectionStore.progress + '%'}"></div></div>
          <div class="realtime-info">
            <span class="realtime-pct">{{ Math.round(selectionStore.progress) }}%</span>
            <span class="realtime-text">{{ selectionStore.progressText }}</span>
          </div>
        </div>
        <div class="realtime-stats">
          <span class="stat-item"><i class="fas fa-search"></i> {{ selectionStore.analyzed }}</span>
          <span class="stat-item stat-hit"><i class="fas fa-bullseye"></i> {{ selectionStore.found }}</span>
          <span class="stat-item" v-if="selectionStore.results.length"><i class="fas fa-chart-bar"></i> {{ selectionStore.results.length }}只入选</span>
        </div>
      </div>

      <div class="sel-plan-bar" v-if="plans.length || planSaving || planErr">
        <div class="sel-plan-list">
          <span class="sel-plan-item" v-for="p in plans" :key="p.id" :title="`${p.strategies.length}策略`" @click="loadPlan(p)">
            <i class="fas fa-bookmark"></i> {{ p.name }}
            <i class="fas fa-times sel-plan-del" @click.stop="deletePlan(p)"></i>
          </span>
          <span v-if="planErr" class="sel-plan-err" @click="loadPlans()" title="点击重试加载方案">
            <i class="fas fa-triangle-exclamation"></i> 方案加载失败：{{ planErr }}
            <i class="fas fa-rotate-right"></i> 重试
          </span>
        </div>
        <div class="sel-plan-save" v-if="planSaving">
          <input v-model="planName" class="sel-plan-input" placeholder="方案名称" @keyup.enter="savePlan" />
          <button class="sel-plan-ok" @click="savePlan">保存</button>
          <button class="sel-plan-cancel" @click="planSaving=false">×</button>
        </div>
      </div>

      </div>
      <div class="sel-sidebar-scroll">
      <!-- DM-115：选股选项改为左栏固定面板（左右布局，不再悬浮） -->
      <div class="sel-float-panel sel-inline">
        <div class="sel-float-head">
          <!-- DM-115: 头部 = 模式下拉（进阶）+ 开始按钮 一体；不再叫"选股选项" -->
          <select class="sel-mode-select" v-model="selMode" title="选择选股模式">
            <option value="novice">⚡ 新手</option>
            <option value="advanced">🎯 进阶</option>
            <option value="expert">🧠 专家</option>
          </select>
          <button class="sel-run-btn" :title="enabledStrategies.length?'开始/停止运行全市场选股':'请先选择至少一个策略'" :class="selectionStore.loading?'running':''" @click="selectionStore.loading?stopSelection():runSelection()" :disabled="!selectionStore.loading && !enabledStrategies.length">
            <i class="fas" :class="selectionStore.loading?'fa-stop fa-beat':'fa-play'"></i>
            <span>{{ selectionStore.loading?'停止':'开始' }}</span>
          </button>
        </div>
        <div class="sel-float-body">
          <!-- 周期 + 策略工具栏 -->
          <div class="sel-strat-toolbar">
            <select class="sel-period-select" v-model="selKtype" title="选股周期">
              <option value="day">日线</option>
              <option value="week">周线</option>
              <option value="month">月线</option>
            </select>
            <button class="sel-tool-btn" @click="selectAll" title="全选所有策略">全选</button>
            <button class="sel-tool-btn" @click="selectNone" title="清空所有策略选择">清空</button>
            <button class="sel-tool-btn active" @click="selectRecommended" title="只选推荐策略">推荐</button>
            <button class="sel-tool-btn" @click="openPlanSave" title="把当前策略组合保存为方案" :disabled="!enabledStrategies.length"><i class="fas fa-save"></i></button>
            <label class="sel-riskmode" :class="{on: excludeSt}" title="剔除 ST/*ST/退市风险股（默认开启）">
              <input type="checkbox" v-model="excludeSt" hidden />
              <i class="fas" :class="excludeSt ? 'fa-shield-halved' : 'fa-shield-halved off'"></i>
              <span>排雷</span>
            </label>
          </div>
          <!-- M35：策略列表加载失败可见 + 重试（原实现 catch 空吞 + 不查 error →
               整个策略面板/场景卡片/模式选项静默变空，与"真无策略"不可区分） -->
          <div class="sel-strat-err" v-if="strategiesErr" @click="loadStrategies()" title="点击重试加载策略列表">
            <i class="fas fa-triangle-exclamation"></i> 策略列表加载失败：{{ strategiesErr }}
            <i class="fas fa-rotate-right"></i> 重试
          </div>
          <!-- 新手：场景胶囊 -->
          <div class="sel-scenes" v-if="selMode==='novice'">
            <div class="sel-scene-card" v-for="(sc, sid) in scenes" :key="sid" @click="applyScene(sid)" :class="{sel: enabledStrategies.length && enabledStrategies.every(s=>sc.strategies.includes(s)) && enabledStrategies.length===sc.strategies.length}" :title="sc.desc">
              <i class="fas sel-scene-icon" :class="'fa-'+sc.icon"></i>
              <span class="sel-scene-name">{{ sc.name }}</span>
              <span class="sel-scene-count">{{ sc.strategies.length }}</span>
              <!-- DM-876：场景的历史实证汇总。43 个策略里 27 个负向，「强势进攻/超跌抄底/
                   趋势跟随」三个场景实测全部跑输市场 —— 不显示就是误导用户点进去追涨。 -->
              <span v-if="sc.eval && sc.eval.median_pct !== null"
                    class="sel-scene-ev" :class="'ev-' + (sc.eval.median_pct >= 0 ? 'positive' : 'negative')"
                    :title="sceneEvTitle(sc)">{{ sceneEvText(sc) }}</span>
            </div>
          </div>
          <!-- 进阶：场景 tab + 策略勾选 + 按此场景选股 -->
          <div class="sel-adv" v-if="selMode==='advanced'">
            <div class="sel-adv-tabs">
              <button class="sel-adv-tab" v-for="(sc, sid) in scenes" :key="sid" :class="{on: activeScene===sid}" @click="switchScene(sid)" :title="sceneEvTitle(sc)">
                <i class="fas" :class="'fa-'+sc.icon"></i> {{ sc.name }}
                <span v-if="sc.eval && sc.eval.median_pct !== null"
                      class="sel-adv-tab-ev" :class="'ev-' + (sc.eval.median_pct >= 0 ? 'positive' : 'negative')">{{ sceneEvText(sc) }}</span>
              </button>
            </div>
            <div class="sel-adv-body">
              <div class="sel-adv-strats">
                <label class="sel-adv-strat" v-for="sid in (scenes[activeScene]?.strategies||[])" :key="sid">
                  <input type="checkbox" v-model="enabledStrategies" :value="sid">
                  <span class="sel-adv-dot"></span>
                  <span class="sel-adv-name">{{ allStrategies[sid]?.name }}</span>
                  <span v-if="allStrategies[sid]?.ev" class="sel-strat-ev" :class="'ev-' + allStrategies[sid].ev.tier" :title="evTitle(allStrategies[sid].ev)">{{ evText(allStrategies[sid].ev) }}</span>
                  <span class="sel-adv-desc" :title="allStrategies[sid]?.desc">{{ allStrategies[sid]?.desc }}</span>
                </label>
              </div>
              <button class="sel-adv-run" @click="runSceneSelection" :disabled="!enabledStrategies.length">
                <i class="fas fa-play"></i> 按此场景选股 ({{ enabledStrategies.length }} 策略)
              </button>
            </div>
          </div>
          <!-- 专家：全量分类策略列表 -->
          <div class="sel-ev-hint" v-if="selMode==='expert'">
            <i class="fas fa-flask-vial"></i>
            <span>标签是<b>历史实证</b>（100 只 × 1200 根 × 持有 20 日的超额中位）。
              红色「偏弱」= 历史上跑输同期市场，别单独用。</span>
          </div>
          <div class="sel-strat-list" v-if="selMode==='expert'">
            <div class="sel-cat" v-for="(items, cat) in strategyCategories" :key="cat">
              <div class="sel-cat-head" @click="toggleCat(cat)">
                <i class="fas" :class="isCatAllSelected(cat)?'fa-check-square':'fa-square'"></i>
                <span class="sel-cat-name">{{ cat }}</span>
                <span class="sel-cat-num">{{ catEnabledCount(cat) }}/{{ items.length }}</span>
              </div>
              <label class="sel-strat" v-for="s in items" :key="s.id" :class="{on: enabledStrategies.includes(s.id)}">
                <input type="checkbox" :value="s.id" v-model="enabledStrategies" hidden />
                <i class="fas" :class="enabledStrategies.includes(s.id)?'fa-check-circle':'fa-circle'"></i>
                <span class="sel-strat-name">{{ s.name }}</span>
                <!-- DM-872：历史有效性角标。用户按下「开始」之前就该知道这个策略历史上跑不跑赢市场 -->
                <span v-if="s.ev" class="sel-strat-ev" :class="'ev-' + s.ev.tier"
                      :title="evTitle(s.ev)">{{ evText(s.ev) }}</span>
              </label>
            </div>
          </div>
          <div class="sel-expert-hint" v-if="selMode!=='expert'">
            <i class="fas fa-arrow-up"></i> 切到「专家」模式可全量勾选 40+ 策略
          </div>
        </div>
      </div>

      <div class="sel-history" v-if="selectionStore.history.length && !selectionStore.loading">
        <div class="sel-history-head"><i class="fas fa-history"></i> 历史</div>
        <div class="sel-history-item" v-for="(h, idx) in selectionStore.history" :key="idx" @click="loadHistory(h)">
          <span class="sel-h-time">{{ h.time }}</span>
          <span class="sel-h-count">{{ h.count }}只</span>
          <span class="sel-h-top">{{ h.topStock }}</span>
        </div>
      </div>
      </div>
    </aside>

    <main class="sel-main">
      <!-- DM-115: 选股选项已改为左栏固定面板（左右布局），不再悬浮 -->

      <header class="sel-main-header">
        <div class="sel-main-title">
          <i class="fas fa-chart-bar"></i>
          <span>选股结果</span>
          <span class="sel-result-badge" v-if="selectionStore.results.length">{{ selectionStore.results.length }}只</span>
          <!-- 问题5：选股结果数据生成时间标注（每次扫描完成刷新） -->
          <span class="sel-run-time" v-if="selRunTime"><i class="fas fa-clock"></i> 数据时间 {{ selRunTime }}</span>
        </div>
        <div class="sel-main-actions">
          <!-- DM-115：模式下拉+开始按钮已合并进左栏"选股选项"面板头部，结果行只保留结果操作 -->
          <!-- M43：整框可点 —— 点容器任意处（含左侧图标条带 / 纵向 padding）聚焦输入框；
               纯行为（同步 focus），无视觉/盒模型变更，桌面 + 触屏一并受益 -->
          <div class="sel-search" @click="e => { const i = e.currentTarget.querySelector('input'); if (i) i.focus() }"><AppIcon name="search" :size="13" /><input v-model="searchQuery" placeholder="搜索代码或名称" /></div>
          <!-- DM-111：过滤条件收纳进"筛选"悬浮面板（与选股结果同一行，不占行） -->
          <button class="sel-action-btn" :class="{ 'sel-filter-on': activeFilterCount > 0 }" @click="filterPanelOpen=!filterPanelOpen" :disabled="!selectionStore.results.length" title="排序/过滤/行情/行业/爆火 条件筛选">
            <i class="fas fa-sliders-h"></i> 筛选<span v-if="activeFilterCount" class="sel-filter-badge">{{ activeFilterCount }}</span>
          </button>
          <!-- P1-5 策略有效性回测 -->
          <button class="sel-action-btn sel-bt-validate" @click="openStrategyBT" title="对策略逻辑做全历史有效性回测（触发→持有N日胜率）"><i class="fas fa-vial"></i> 策略回测</button>
          <button class="sel-action-btn sel-ai-btn" @click="runAIRanking" :disabled="aiRanking.loading || !selectionStore.results.length">
            <i class="fas" :class="aiRanking.loading ? 'fa-spinner fa-spin' : 'fa-robot'"></i> {{ aiRanking.loading ? 'AI精排中...' : 'AI精排' }}
          </button>
          <button class="sel-action-btn" @click="exportResults" :disabled="!selectionStore.results.length"><i class="fas fa-download"></i> CSV</button>
          <button class="sel-action-btn" @click="exportDetailed" :disabled="!selectionStore.results.length"><i class="fas fa-file-alt"></i> 详情</button>
          <button class="sel-action-btn" @click="exportMarkdown" :disabled="!sortedResults.length" title="导出 markdown 选股报告（可分享）"><i class="fas fa-share-nodes"></i></button>
          <button class="sel-action-btn" @click="addAllToFav" :disabled="!sortedResults.length"><i class="fas fa-star"></i> 加自选</button>
        </div>
      </header>

      <div class="sel-filter-bar" v-if="filterPanelOpen && selectionStore.results.length">
        <div class="sel-filter-bar-close" @click="filterPanelOpen=false"><i class="fas fa-times"></i></div>
        <div class="sel-filter-group">
          <span class="sel-filter-label">排序</span>
          <button class="sel-chip" :class="{active:sortBy==='score'}" @click="sortBy='score'">得分</button>
          <button class="sel-chip" :class="{active:sortBy==='change'}" @click="sortBy='change'">涨幅</button>
          <button class="sel-chip" :class="{active:sortBy==='price'}" @click="sortBy='price'">价格</button>
        </div>
        <div class="sel-filter-group">
          <span class="sel-filter-label">过滤</span>
          <button class="sel-chip" :class="{active:filterMin===0}" @click="filterMin=0">全部</button>
          <button class="sel-chip" :class="{active:filterMin===50}" @click="filterMin=50">50+</button>
          <button class="sel-chip" :class="{active:filterMin===70}" @click="filterMin=70">70+</button>
          <button class="sel-chip" :class="{active:filterMin===80}" @click="filterMin=80">80+</button>
        </div>
        <!-- P0-3 行情条件即时筛选 -->
        <div class="sel-filter-group sel-cond-group">
          <span class="sel-filter-label">行情</span>
          <input class="sel-cond-input" v-model="chgMin" type="number" placeholder="涨幅≥%" />
          <span class="sel-cond-sep">~</span>
          <input class="sel-cond-input" v-model="chgMax" type="number" placeholder="涨幅≤%" />
          <span class="sel-cond-sep">|</span>
          <input class="sel-cond-input" v-model="priceMin" type="number" placeholder="价≥" />
          <span class="sel-cond-sep">~</span>
          <input class="sel-cond-input" v-model="priceMax" type="number" placeholder="价≤" />
          <button class="sel-chip" v-if="chgMin!==''||chgMax!==''||priceMin!==''||priceMax!==''" @click="clearCond">清除</button>
        </div>
        <!-- DM-111：行业/爆火多选（面板内直接显示） -->
        <div class="sel-filter-group">
          <span class="sel-filter-label">行业</span>
          <div class="sel-pop-tags sel-inline-tags">
            <button v-for="ind in industryOptions" :key="ind" class="sel-pop-tag" :class="{on: selectedIndustries.includes(ind)}" @click="toggleIndustry(ind)">{{ ind }}</button>
            <span v-if="!industryOptions.length" class="sel-pop-empty">--</span>
          </div>
        </div>
        <div class="sel-filter-group">
          <span class="sel-filter-label">爆火</span>
          <button class="sel-chip" :class="{active: hotFilter==='all'}" @click="hotFilter='all'">全部</button>
          <button class="sel-chip" :class="{active: hotFilter==='3'}" @click="hotFilter='3'">≥3%</button>
          <button class="sel-chip" :class="{active: hotFilter==='5'}" @click="hotFilter='5'">≥5%</button>
          <button class="sel-chip" :class="{active: hotFilter==='7'}" @click="hotFilter='7'">≥7%</button>
          <button class="sel-chip" v-if="selectedIndustries.length || hotFilter!=='all'" @click="clearFilterPop">清空</button>
        </div>
        <!-- P2 盘中自动刷新 -->
        <label class="sel-auto-refresh" :class="{on: autoRefresh}" title="每 5 分钟自动重跑当前条件">
          <input type="checkbox" v-model="autoRefresh" hidden />
          <i class="fas" :class="autoRefresh ? 'fa-sync-alt fa-spin' : 'fa-sync-alt'"></i>
          <span>自动</span>
        </label>
        <span class="sel-filter-info">{{ sortedResults.length }}/{{ selectionStore.results.length }}</span>
      </div>

      <!-- P0-3 策略命中概览卡片（TSP 风格：形态分布一眼可见） -->
      <div class="sel-overview" v-if="strategyOverview.length">
        <div class="sel-ov-card" v-for="s in strategyOverview" :key="s.id" :title="s.name">
          <span class="sel-ov-cat" :class="'ct-' + s.category">{{ s.category }}</span>
          <span class="sel-ov-name">{{ s.name }}</span>
          <span class="sel-ov-count">{{ s.count }}只</span>
          <span class="sel-ov-score" :class="s.avg>=70?'ov-high':s.avg>=50?'ov-mid':'ov-low'">{{ s.avg }}分</span>
          <span class="sel-ov-dir" :class="s.dir>=0?'up':'dn'">{{ s.dir>=0?'▲':'▼' }} {{ Math.abs(s.dir) }}</span>
        </div>
      </div>

      <!-- P1-1 AI 精排结果区（候选池 + AI 榜单） -->
      <div class="sel-ai-panel" v-if="aiRanking.show">
        <div class="sel-ai-head">
          <span class="sel-ai-title"><i class="fas fa-robot"></i> AI 精排榜单</span>
          <span class="sel-ai-cand" v-if="aiRanking.candidates.length">{{ aiRanking.candidates.length }}只候选</span>
          <span class="sel-ai-status" v-if="aiRanking.loading"><i class="fas fa-spinner fa-spin"></i> AI 正在分析...（思考中，约需 10-30 秒）</span>
          <button class="sel-ai-close" @click="closeAIRanking"><i class="fas fa-times"></i></button>
        </div>
        <div class="sel-ai-cand-row" v-if="aiRanking.candidates.length">
          <span class="sel-ai-cand-item" v-for="c in aiRanking.candidates" :key="c.code" :title="`${c.name} ${c.change>=0?'+':''}${c.change}%`">
            {{ c.name }} <em class="up" v-if="c.change>=0">{{ c.change>=0?'+':'' }}{{ c.change }}%</em><em class="dn" v-else>{{ c.change }}%</em>
          </span>
        </div>
        <div class="sel-ai-thinking" v-if="aiRanking.thinking">
          <span class="sel-ai-think-label">AI 思考</span>{{ aiRanking.thinking }}
        </div>
        <div class="sel-ai-content markdown-body" v-html="aiRanking.html"></div>
      </div>

      <div class="sel-table-wrap" v-if="sortedResults.length" ref="tableWrapRef">
        <table class="sel-table">
          <thead><tr>
            <th class="col-check"><input type="checkbox" :checked="allChecked" @change="toggleAll" title="全选" /></th>
            <th class="col-rank">#</th><th class="col-code">代码</th><th class="col-name">名称</th>
            <th class="col-industry">行业</th><th class="col-num">现价</th><th class="col-num">涨幅</th><th class="col-num">得分</th>
            <th class="col-signal">信号</th><th class="col-date">数据截止</th><th class="col-strat">触发策略</th><th class="col-act">操作</th>
          </tr></thead>
          <tbody>
            <tr v-for="(r, idx) in sortedResults" :key="r.code" class="sel-row" :class="{selrowhit: idx<3, selrowsel: checkedSet.has(r.code)}" data-ctx-touch
              @contextmenu.prevent="showCtx($event, r)" @pointerdown.right="showCtx($event, r)" title="右键：跳转K线/AI分析/加自选">
              <td class="col-check" @click.stop><input type="checkbox" :checked="checkedSet.has(r.code)" @change="toggleCheck(r)" /></td>
              <td class="col-rank"><span class="sel-rank" :class="'rk'+idx" v-if="idx<3">{{ idx+1 }}</span><span class="sel-rank-n" v-else>{{ idx+1 }}</span></td>
              <td class="col-code">{{ r.code }}</td>
              <td class="col-name">{{ r.name }}</td>
              <td class="col-industry"><span class="sel-industry" :title="r.industry || ''">{{ r.industry || '--' }}</span></td>
              <td class="col-num" :class="r.change>=0?'up':'dn'">{{ formatPrice(r.price) }}</td>
              <td class="col-num" :class="r.change>=0?'up':'dn'">{{ r.change>=0?'+':'' }}{{ r.change }}%</td>
              <td class="col-num"><span class="sel-score" :class="scoreClass(r.score)">{{ r.score }}</span></td>
              <td class="col-signal"><span class="sel-signal">{{ r.signal }}</span></td>
              <td class="col-date"><span class="sel-date-badge" :class="dateClass(r.data_date)">{{ r.data_date || '--' }}</span></td>
              <td class="col-strat">
                <span class="sel-strat-pill" v-for="s in (r.strategies||[]).slice(0,2)" :key="s.id">{{ s.name }}</span>
                <span class="sel-strat-more" v-if="(r.strategies||[]).length>2">+{{ r.strategies.length-2 }}</span>
              </td>
              <td class="col-act">
                <button class="sel-icon-btn" @click.stop="addToFav(r)"><i class="fas fa-star"></i></button>
                <button class="sel-icon-btn" @click.stop="openProfile(r)"><i class="fas fa-info-circle"></i></button>
                <button class="sel-icon-btn" @click.stop="jumpKline(r)"><i class="fas fa-chart-line"></i></button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- P2 回测对比操作条 -->
      <div class="sel-bt-bar" v-if="checkedList.length">
        <span class="sel-bt-count">已选 <b>{{ checkedList.length }}</b> 只：{{ checkedList.map(x=>x.name).join('、') }}</span>
        <button class="sel-action-btn sel-bt-btn" @click="runBacktestCompare" :disabled="btCompare.loading">
          <i class="fas" :class="btCompare.loading ? 'fa-spinner fa-spin' : 'fa-chart-column'"></i> {{ btCompare.loading ? '回测中...' : '回测对比' }}
        </button>
        <button class="sel-action-btn" @click="clearChecked"><i class="fas fa-times"></i> 取消选择</button>
      </div>

      <!-- P1-5 策略有效性回测面板 -->
      <Teleport to="body">
        <div class="sel-sbt-mask" v-if="sbt.show" @click.self="sbt.show=false">
          <div class="sel-sbt-panel">
            <div class="sel-sbt-head">
              <span class="sel-sbt-title"><i class="fas fa-vial"></i> 策略有效性回测</span>
              <button class="sel-sbt-close" @click="sbt.show=false"><i class="fas fa-times"></i></button>
            </div>
            <div class="sel-sbt-form">
              <select v-model="sbt.strategyId" class="sel-sbt-select">
                <option v-for="(s, sid) in allStrategies" :key="sid" :value="sid">{{ s.name }}（{{ s.category }}）</option>
              </select>
              <select v-model="sbt.holdDays" class="sel-sbt-select">
                <option :value="5">持有 5 日</option><option :value="10">持有 10 日</option>
                <option :value="20">持有 20 日</option><option :value="30">持有 30 日</option>
              </select>
              <button class="sel-sbt-run" @click="runStrategyBT" :disabled="sbt.loading"><i class="fas" :class="sbt.loading?'fa-spinner fa-spin':'fa-play'"></i> {{ sbt.loading ? '回测中...' : '开始回测' }}</button>
            </div>
            <div class="sel-sbt-result" v-if="sbt.result && !sbt.loading">
              <div class="sel-sbt-note">{{ sbt.result.note }}</div>
              <div class="sel-sbt-grid">
                <div class="sel-sbt-cell"><span>触发次数</span><b>{{ sbt.result.triggers }}</b></div>
                <div class="sel-sbt-cell"><span>胜率</span><b :class="sbt.result.win_rate>=50?'up':'dn'">{{ sbt.result.win_rate }}%</b></div>
                <div class="sel-sbt-cell"><span>平均收益</span><b :class="(sbt.result.avg_return||0)>=0?'up':'dn'">{{ sbt.result.avg_return }}%</b></div>
                <div class="sel-sbt-cell"><span>中位收益</span><b :class="(sbt.result.median_return||0)>=0?'up':'dn'">{{ sbt.result.median_return }}%</b></div>
                <div class="sel-sbt-cell"><span>最好</span><b class="up">{{ sbt.result.best }}%</b></div>
                <div class="sel-sbt-cell"><span>最差</span><b class="dn">{{ sbt.result.worst }}%</b></div>
              </div>
              <div class="sel-sbt-dist">
                <div class="sel-sbt-dist-title">收益分布</div>
                <div class="sel-sbt-bar" v-for="(cnt, label) in sbt.result.distribution" :key="label">
                  <span class="sel-sbt-bar-label">{{ label }}</span>
                  <div class="sel-sbt-bar-track"><div class="sel-sbt-bar-fill" :style="{width: (cnt / sbt.result.triggers * 100) + '%'}"></div></div>
                  <span class="sel-sbt-bar-cnt">{{ cnt }}</span>
                </div>
              </div>
              <div class="sel-sbt-tip"><i class="fas fa-info-circle"></i> 回测是策略的历史体检，胜率/收益低不代表无效（可能当前市场风格不适配），请结合市场环境判断</div>
            </div>
            <div class="sel-sbt-err" v-if="sbt.error">{{ sbt.error }}</div>
          </div>
        </div>
      </Teleport>

      <!-- P1-2 单股资料抽屉 -->
      <Teleport to="body">
        <div class="sel-drawer-mask" v-if="profileDrawer.show" @click.self="closeProfile">
          <div class="sel-drawer">
            <div class="sel-drawer-head">
              <div class="sel-drawer-title">
                <i class="fas fa-file-alt"></i>
                <span>{{ profileDrawer.name || profileDrawer.code }}</span>
                <span class="sel-drawer-code">{{ profileDrawer.code }}</span>
                <span class="sel-drawer-price" v-if="profileDrawer.quote.price" :class="(profileDrawer.quote.changePercent||0)>=0?'up':'dn'">
                  {{ formatPrice(profileDrawer.quote.price) }} {{ (profileDrawer.quote.changePercent||0)>=0?'+':'' }}{{ profileDrawer.quote.changePercent }}%
                </span>
              </div>
              <button class="sel-drawer-close" @click="closeProfile"><i class="fas fa-times"></i></button>
            </div>
            <div class="sel-drawer-body">
              <div class="sel-drawer-loading" v-if="profileDrawer.loading"><i class="fas fa-spinner fa-spin"></i> 加载中...</div>
              <template v-else>
                <!-- 实时行情 -->
                <div class="sel-drawer-section">
                  <div class="sel-drawer-section-title"><i class="fas fa-chart-line"></i> 实时行情</div>
                  <div class="sel-drawer-quote" v-if="profileDrawer.quote.price">
                    <div class="sel-dq-item"><span>今开</span><b>{{ formatPrice(profileDrawer.quote.open) }}</b></div>
                    <div class="sel-dq-item"><span>最高</span><b class="up">{{ formatPrice(profileDrawer.quote.high) }}</b></div>
                    <div class="sel-dq-item"><span>最低</span><b class="dn">{{ formatPrice(profileDrawer.quote.low) }}</b></div>
                    <div class="sel-dq-item"><span>昨收</span><b>{{ formatPrice(profileDrawer.quote.prevClose) }}</b></div>
                    <div class="sel-dq-item"><span>成交量</span><b>{{ fmtVol(profileDrawer.quote.volume) }}</b></div>
                    <div class="sel-dq-item"><span>成交额</span><b>{{ fmtAmount(profileDrawer.quote.amount) }}</b></div>
                  </div>
                  <div class="sel-drawer-na" v-else>行情暂不可用</div>
                </div>
                <!-- 基本面 -->
                <div class="sel-drawer-section">
                  <div class="sel-drawer-section-title"><i class="fas fa-balance-scale"></i> 基本面 <span class="sel-drawer-sub" v-if="profileDrawer.fundamental">（{{ profileDrawer.fundamental.report_date }}）</span></div>
                  <div class="sel-drawer-quote" v-if="profileDrawer.fundamental">
                    <div class="sel-dq-item"><span>EPS</span><b>{{ profileDrawer.fundamental.eps ?? '--' }}</b></div>
                    <div class="sel-dq-item"><span>ROE</span><b>{{ profileDrawer.fundamental.roe ?? '--' }}%</b></div>
                    <div class="sel-dq-item"><span>营收</span><b>{{ fmtAmount(profileDrawer.fundamental.revenue) }}</b></div>
                    <div class="sel-dq-item"><span>净利润</span><b>{{ fmtAmount(profileDrawer.fundamental.net_profit) }}</b></div>
                    <div class="sel-dq-item"><span>营收增速</span><b :class="(profileDrawer.fundamental.rev_growth||0)>=0?'up':'dn'">{{ profileDrawer.fundamental.rev_growth ?? '--' }}%</b></div>
                    <div class="sel-dq-item"><span>利润增速</span><b :class="(profileDrawer.fundamental.profit_growth||0)>=0?'up':'dn'">{{ profileDrawer.fundamental.profit_growth ?? '--' }}%</b></div>
                  </div>
                  <div class="sel-drawer-na" v-else>基本面暂不可用</div>
                </div>
                <!-- 资金流 -->
                <div class="sel-drawer-section">
                  <div class="sel-drawer-section-title"><i class="fas fa-money-bill-wave"></i> 资金流向</div>
                  <div v-if="profileDrawer.capital_flow">
                    <div class="sel-drawer-cf-main" :class="(profileDrawer.capital_flow.main_net||0)>=0?'up':'dn'">
                      <span class="sel-cf-label">主力净流入</span>
                      <span class="sel-cf-val">{{ fmtMoney(profileDrawer.capital_flow.main_net) }}</span>
                      <span class="sel-cf-pct">{{ profileDrawer.capital_flow.main_pct ?? '--' }}%</span>
                    </div>
                    <div class="sel-cf-grid">
                      <div class="sel-cf-item"><span>超大单</span><b :class="(profileDrawer.capital_flow.super_net||0)>=0?'up':'dn'">{{ fmtMoney(profileDrawer.capital_flow.super_net) }}</b></div>
                      <div class="sel-cf-item"><span>大单</span><b :class="(profileDrawer.capital_flow.big_net||0)>=0?'up':'dn'">{{ fmtMoney(profileDrawer.capital_flow.big_net) }}</b></div>
                      <div class="sel-cf-item"><span>中单</span><b :class="(profileDrawer.capital_flow.mid_net||0)>=0?'up':'dn'">{{ fmtMoney(profileDrawer.capital_flow.mid_net) }}</b></div>
                      <div class="sel-cf-item"><span>小单</span><b :class="(profileDrawer.capital_flow.small_net||0)>=0?'up':'dn'">{{ fmtMoney(profileDrawer.capital_flow.small_net) }}</b></div>
                    </div>
                    <div class="sel-drawer-cf-5d" v-if="profileDrawer.capital_flow.main_5d">5日主力：<b :class="(profileDrawer.capital_flow.main_5d||0)>=0?'up':'dn'">{{ fmtMoney(profileDrawer.capital_flow.main_5d) }}</b></div>
                  </div>
                  <div class="sel-drawer-na" v-else>资金流暂不可用</div>
                </div>
                <!-- 新闻 -->
                <div class="sel-drawer-section">
                  <div class="sel-drawer-section-title"><i class="fas fa-newspaper"></i> 最新资讯</div>
                  <div class="sel-drawer-news" v-if="profileDrawer.news.length">
                    <a class="sel-drawer-news-item" v-for="(n, i) in profileDrawer.news" :key="i" :href="n.url" target="_blank" rel="noopener">
                      <span class="sel-news-time">{{ n.time || n.date || '' }}</span>
                      <span class="sel-news-title">{{ n.title }}</span>
                    </a>
                  </div>
                  <div class="sel-drawer-na" v-else>暂无新闻</div>
                </div>
              </template>
            </div>
          </div>
        </div>
      </Teleport>

      <!-- P2 回测对比面板 -->
      <Teleport to="body">
        <div class="sel-bt-mask" v-if="btCompare.show" @click.self="btCompare.show=false">
          <div class="sel-bt-panel">
            <div class="sel-bt-head">
              <span class="sel-bt-title"><i class="fas fa-chart-column"></i> 回测对比（全历史日线，止损8%/止盈20%）</span>
              <button class="sel-bt-close" @click="btCompare.show=false"><i class="fas fa-times"></i></button>
            </div>
            <div class="sel-bt-loading" v-if="btCompare.loading"><i class="fas fa-spinner fa-spin"></i> 回测中，请稍候（每只约 2-5 秒）...</div>
            <!-- T272：请求失败独立成块 —— 原实现把失败塞成一行伪结果（`{code:'--',name:'请求失败'}`），
                 面板照渲表格、scope 显 `--`、note 仍写「本次对比的 -- 个策略」，用户分不清
                 「跑完没结果」与「请求没成功」。失败态不渲表格/scope/note，只给原因 + 可重试时给重试。 -->
            <div class="sel-bt-fail" v-else-if="btCompare.error">
              <i class="fas fa-triangle-exclamation"></i>
              <div class="sel-bt-fail-msg">{{ btCompare.error }}</div>
              <button v-if="btCompare.errorRetryable" class="sel-bt-fail-retry" @click="runBacktestCompare()">
                <i class="fas fa-rotate-right"></i> 重试
              </button>
            </div>
            <div class="sel-bt-table-wrap" v-else-if="btCompare.results.length">
              <table class="sel-bt-table">
                <thead><tr>
                  <th>股票</th><th>最佳策略</th><th>总收益</th><th>年化</th><th>胜率</th><th>盈亏比</th><th>最大回撤</th><th>夏普</th>
                </tr></thead>
                <tbody>
                  <tr v-for="r in btCompare.results" :key="r.code">
                    <td class="sel-bt-stock">{{ r.name }}<span class="sel-bt-code">{{ r.code }}</span></td>
                    <td v-if="r.error" class="sel-bt-err" :colspan="7">{{ r.error }}</td>
                    <template v-else>
                      <td class="sel-bt-best">{{ r.best ? r.best.name : '--' }}<span v-if="r.best && r.best.recommended_disabled" class="sel-bt-dep" :title="r.best.disabled_reason || '独立回测为负·建议停用'">建议停用</span></td>
                      <td :class="(r.best&&r.best.total_return_pct||0)>=0?'up':'dn'"><b>{{ r.best ? (r.best.total_return_pct??'--')+'%' : '--' }}</b></td>
                      <td :class="(r.best&&r.best.annualized_return||0)>=0?'up':'dn'">{{ r.best ? (r.best.annualized_return??'--')+'%' : '--' }}</td>
                      <td>{{ r.best ? (r.best.win_rate??'--')+'%' : '--' }}</td>
                      <td>{{ r.best ? (r.best.profit_loss_ratio === Infinity ? '∞' : (r.best.profit_loss_ratio ?? '--')) : '--' }}</td>
                      <td class="dn">{{ r.best ? (r.best.max_drawdown??'--')+'%' : '--' }}</td>
                      <td :class="(r.best&&r.best.sharpe_ratio||0)>=0?'up':'dn'">{{ r.best ? (r.best.sharpe_ratio??'--') : '--' }}</td>
                    </template>
                  </tr>
                </tbody>
              </table>
              <div class="sel-bt-scope">
                <span class="sel-bt-scope-k">对比策略</span>
                <span class="sel-bt-scope-v">{{ (btCompare.candidates || []).map(c => c.name).join(' · ') || '候选范围未知' }}</span>
                <span v-if="btCompare.excluded && btCompare.excluded.length"
                      class="sel-bt-scope-ex"
                      :title="btCompare.excluded.map(e => e.name + '：' + (e.reason || '建议停用')).join('\n')">已排除建议停用 {{ btCompare.excluded.length }} 个</span>
              </div>
              <div class="sel-bt-note">最佳策略 = {{ (btCompare.candidates || []).length ? '在本次对比的 ' + btCompare.candidates.length + ' 个策略中' : '在候选范围未知的策略中' }}总收益最高者；负收益/深回撤不代表策略无效，需结合市场环境判断（详见方案文档）。</div>
            </div>
            <div class="sel-bt-empty" v-else>无数据</div>
          </div>
        </div>
      </Teleport>

      <!-- M69：选股 SSE 流未完整结束（缺 [DONE] / 后端 error 事件）→ 结果区顶部失败条 + 重试；
           与「真·无结果」空态互斥（失败条接管，避免与"选择策略，点击开始"同屏矛盾）。 -->
      <div class="sel-flow-err" v-if="flowErr" @click="runSelection()" title="点击重新运行选股">
        <i class="fas fa-triangle-exclamation"></i> 选股未完成：{{ flowErr }}
        <i class="fas fa-rotate-right"></i> 重试
      </div>

      <div class="sel-empty" v-if="!sortedResults.length && !selectionStore.loading && !flowErr">
        <div class="sel-empty-icon"><i class="fas fa-bullseye"></i></div>
        <p class="sel-empty-title" v-if="cacheRunning">正在缓存数据，请稍候...</p>
        <p class="sel-empty-title" v-else-if="cacheFiles===0">请先缓存数据</p>
        <p class="sel-empty-title" v-else>选择策略，点击开始</p>
        <p class="sel-empty-sub" v-if="!cacheRunning">支持14种技术面/量价/趋势/形态策略</p>
        <button v-if="!cacheRunning && cacheFiles !== 0" class="sel-empty-quick" @click="quickRunRecommended">
          <i class="fas fa-bolt"></i> 一键推荐选股
        </button>
      </div>
    </main>
  </div>
  </ErrorBoundary>

  <!-- 选股结果行右键菜单（跳转K线/AI分析/加自选） -->
  <Teleport to="body">
    <div v-if="ctxMenu.show" class="sel-ctx-menu" :style="{left: ctxMenu.x + 'px', top: ctxMenu.y + 'px'}" @click="ctxMenu.show = false">
      <div class="ctx-item" @click="copyCode(ctxMenu.stock && (ctxMenu.stock.code || ctxMenu.stock.stockCode || ctxMenu.stock.full_code))"><i class="fas fa-layer-group"></i> 复制代码</div>
      <div class="ctx-item" @click="jumpKline(ctxMenu.stock)"><i class="fas fa-chart-line"></i> K线图表</div>
      <div class="ctx-item" @click="jumpAnalysis(ctxMenu.stock)"><i class="fas fa-robot"></i> AI 分析</div>
      <div class="ctx-item" @click="jumpSimilar(ctxMenu.stock)"><i class="fas fa-search"></i> 找同类股</div>
      <div class="ctx-item" @click="jumpProbe(ctxMenu.stock)"><i class="fas fa-clock-rotate-left"></i> 历史回测</div>
      <div class="ctx-item" @click="jumpEvolve(ctxMenu.stock)"><i class="fas fa-dna"></i> 策略进化</div>
      <div class="ctx-divider"></div>
      <div class="ctx-item" @click="addToFav(ctxMenu.stock)"><i class="fas fa-star"></i> 添加自选</div>
    </div>
  </Teleport>
</template>

<script setup>
import { ref, computed, onMounted, onUnmounted, onActivated, onDeactivated, watch, nextTick } from 'vue'
import ErrorBoundary from '../components/common/ErrorBoundary.vue'
import { useRouter } from 'vue-router'
import { useSelectionStore } from '../stores/selection'
import AppIcon from '../components/AppIcon.vue'
import { usePersist } from '../utils/persist'
import { useFavoritesStore } from '../stores/favorites'
import { showToast } from '../api'
// T174：本地 formatPrice（无 isNaN 守卫 ⇒ NaN 会渲染成 'NaN'）收敛到 utils/format 单一真相源
import { fmtShort, nowStr, fmtVol, fmtVolSigned, formatPrice } from '../utils/format'
import { friendlyErr, apiErrHint, isRetryableStatus, attachHttpStatus } from '../utils/errmsg'
import { fitMenuSoon } from '../utils/ctxAnchor'

// 带超时/重试包装的 fetch：挂起不再永久 loading（AbortController 20s 兜底）
async function apiFetch(url, opts = {}, timeout = 20000) {
  const ctrl = new AbortController()
  const t = setTimeout(() => ctrl.abort(), timeout)
  try {
    const r = await fetch(url, { ...opts, signal: ctrl.signal })
    // M82：HTTP 状态码语义不再被丢弃（对齐 api() / M68·DM-440）——
    // 原实现直接取 `r.json()` 而不看 `r.ok` ⇒ 4xx「业务拒绝」与 5xx「服务故障」逐字同形。
    let data = null
    try {
      data = await r.json()
    } catch (parseErr) {
      if (!r.ok) return attachHttpStatus(null, r.status)  // 非 JSON 错误体 → 中文兜底
      throw parseErr
    }
    if (!r.ok) return attachHttpStatus(data, r.status)
    return data
  } finally {
    clearTimeout(t)
  }
}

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
const selectionStore = useSelectionStore()
const favoritesStore = useFavoritesStore()

const selRunTime = ref('')  // 问题5：选股结果数据生成时间

const strategyCategories = ref({})
const allStrategies = ref({})

/* DM-872：策略历史有效性角标。
   数据来自后端 `/api/selection/strategies` 每项的 `ev`（由 _audit/eval_selection_strategies.py
   的实证结果生成 backend/services/selection_eval.py）。口径：100 只股票 × 1200 根日K ×
   持有 20 日，相对「同一交易日、同一批样本股票」等权市场的超额中位数（pp）。
   意义：让用户在选择之前就知道「这个策略历史上是跑赢还是跑输」，而不是只看到名字好看。 */
const EV_TIER_LABEL = { positive: '偏强', negative: '偏弱', neutral: '中性', no_signal: '无信号' }
function evText(ev) {
  if (!ev) return ''
  if (ev.tier === 'no_signal') return '无信号'
  const v = ev.med
  if (v === null || v === undefined || !isFinite(v)) return EV_TIER_LABEL[ev.tier] || ''
  return (v >= 0 ? '+' : '') + v.toFixed(1) + 'pp'
}
function evTitle(ev) {
  if (!ev) return ''
  const p = ['历史实证：' + (EV_TIER_LABEL[ev.tier] || ev.tier)]
  if (ev.med !== null && ev.med !== undefined && isFinite(ev.med)) {
    p.push('20 日超额中位 ' + ev.med.toFixed(2) + 'pp')
  }
  if (ev.n) p.push('样本 ' + ev.n + ' 个股票日')
  if (ev.t !== null && ev.t !== undefined) p.push('t=' + ev.t)
  if (ev.z !== null && ev.z !== undefined) p.push('安慰剂 z=' + ev.z)
  p.push('口径：100 只 × 1200 根 × 持有 20 日（DM-872）')
  return p.join(' · ')
}
/* DM-876：场景级实证（该场景策略集的中位超额）。场景是「打包推荐」，
   所以要说的是这一整包的历史成绩，而不是单个策略的成绩。 */
function sceneEvText(sc) {
  const e = sc && sc.eval
  if (!e || e.median_pct === null || e.median_pct === undefined) return ''
  return (e.median_pct >= 0 ? '+' : '') + e.median_pct.toFixed(2) + 'pp'
}
function sceneEvTitle(sc) {
  const e = (sc && sc.eval) || {}
  if (e.median_pct === null || e.median_pct === undefined) {
    return (sc && sc.desc) ? String(sc.desc) : ''
  }
  const p = ['本场景策略集的历史实证：20 日超额中位 ' + e.median_pct.toFixed(2) + 'pp',
             '共 ' + e.total + ' 个策略，实测 ' + e.tested + ' 个（正向 ' + e.positive
             + ' / 负向 ' + e.negative + '）']
  if (e.median_pct < 0) p.push('这个场景整体跑输同期市场，别把「点它就赚钱」当默认预期')
  p.push('口径：100 只 × 1200 根 × 持有 20 日（DM-872）')
  return p.join(' · ')
}
// ── 2026-08-25 重构：新手/进阶/专家 三模式 + 场景化选股 ──
// DM-115 遗留：localStorage 裸读保护——隐私模式/存储损坏时 getItem 抛异常，不崩选股页
let _savedSelMode = 'novice'
try { _savedSelMode = localStorage.getItem('selection_mode') || 'novice' } catch (e) {}
const selMode = ref(_savedSelMode)  // novice/advanced/expert
const scenes = ref({})       // 后端 /api/selection/strategies 返回的场景组
const activeScene = ref('stable')  // 进阶模式当前场景
watch(selMode, (v) => { try { localStorage.setItem('selection_mode', v) } catch (e) {} })
// 一键场景选股：勾选场景策略并开始（新手模式点卡片）
function applyScene(sceneId, autoStart = true) {
  const sc = scenes.value[sceneId]
  if (!sc || !sc.strategies.length) { showToast('场景无策略', 'warning'); return }
  enabledStrategies.value = [...sc.strategies]
  if (autoStart) {
    selectionStore.clearResults()
    runSelection()
  }
}
// 进阶模式：切换场景 → 联动勾选该场景策略（不自动开始，用户确认后点"按此场景选股"）
function switchScene(sceneId) {
  activeScene.value = sceneId
  const sc = scenes.value[sceneId]
  if (sc) enabledStrategies.value = [...sc.strategies]
}
function runSceneSelection() { selectionStore.clearResults(); runSelection() }
// 2026-10-09（待办 T-3）：原默认值里 golden_cross / macd_above_zero / volume_surge
// 这三个 ID 在 /api/selection/strategies 返回的 43 个策略里不存在（提交上去被静默忽略），
// 用户以为在跑 9 个策略，实际只有 6 个生效。已替换为语义最接近的真实策略：
//   golden_cross     → low_golden_cross（低位金叉）
//   macd_above_zero  → macd_reversal_select（MACD柱转正，胜率95.7%）
//   volume_surge     → bottom_volume（底部放量长阳）
const DEFAULT_SELECT_IDS = ['low_golden_cross','macd_reversal_select','kdj_oversold','breakout_high','bottom_volume','rsi_bounce','rsi_divergence_select','ma_bull_align','multi_confirm']
const enabledStrategies = ref([...DEFAULT_SELECT_IDS])
// 持久化：选股策略勾选（刷新后恢复上次选择）
usePersist(enabledStrategies, 'selection_enabled_strategies', [...DEFAULT_SELECT_IDS])
const sortBy = ref('score')
const filterMin = ref(0)
const excludeSt = ref(true)  // P0-1 排雷过滤（默认开启，剔除 ST/退市风险）
const chgMin = ref('')   // P0-3 行情条件筛选：最小涨幅
const chgMax = ref('')   // 最大涨幅
const priceMin = ref('') // 最低价
const priceMax = ref('') // 最高价
const searchQuery = ref('')
const industryQuery = ref('')  // P1-4 行业过滤（旧输入框，已由多选悬浮框替代）
// DM-111：行业/爆火多选悬浮筛选
const filterPanelOpen = ref(false)
const selectedIndustries = ref([])
const hotFilter = ref('all')
const industryOptions = computed(() => [...new Set((selectionStore.results || []).map(r => r.industry).filter(Boolean))].sort())
const activeFilterCount = computed(() => selectedIndustries.value.length + (hotFilter.value !== 'all' ? 1 : 0))
function toggleIndustry(ind) {
  const i = selectedIndustries.value.indexOf(ind)
  if (i >= 0) selectedIndustries.value.splice(i, 1)
  else selectedIndustries.value.push(ind)
}
function clearFilterPop() { selectedIndustries.value = []; hotFilter.value = 'all' }
const autoRefresh = ref(false)  // P2 盘中自动刷新
let autoTimer = null
const updating = ref(false)
const tableWrapRef = ref(null)
let savedScrollTop = 0  // DM-105：选股结果滚动位置保持
const caching = ref(false)
const cacheStatus = ref({ total: 0, cached: 0, running: false })
const cacheProgress = ref({ done: 0, success: 0, total: 0 })
const cacheRunning = ref(false)
let cacheTimer = null
// M75：缓存进度轮询失败可见性（原实现 `catch (e) {}` 全空 → 失败零提示且把 `{error}` 体谎报成「缓存完成」）
const cachePollErr = ref('')
let cachePollFail = 0
const CACHE_POLL_FAIL_SHOW = 3  // 连续失败到该阈值才提示（防单次抖动刷屏）；成功即清零

// DM-844：主数字用「有缓存文件的只数」files —— 后端 cached 改为「真新鲜（今日成功更新）」后
//   直接显示 cached 会出现「0/5386」的误导（5386 个缓存文件其实都在，只是这两天没更新成功）。
//   files 缺失时（旧后端）回退 cached，保持向后兼容。
const cacheFiles = computed(() => {
  const f = cacheStatus.value.files
  return typeof f === 'number' ? f : (cacheStatus.value.cached || 0)
})

const cachePct = computed(() => Math.round(cacheFiles.value / Math.max(cacheStatus.value.total, 1) * 100))

const sortedResults = computed(() => {
  let arr = [...(selectionStore.results || [])]
  if (filterMin.value > 0) arr = arr.filter(r => r.score >= filterMin.value)
  // P0-3 行情条件即时过滤（涨幅/价格区间，不重扫）
  if (chgMin.value !== '') arr = arr.filter(r => (r.change || 0) >= Number(chgMin.value))
  if (chgMax.value !== '') arr = arr.filter(r => (r.change || 0) <= Number(chgMax.value))
  if (priceMin.value !== '') arr = arr.filter(r => (r.price || 0) >= Number(priceMin.value))
  if (priceMax.value !== '') arr = arr.filter(r => (r.price || 0) <= Number(priceMax.value))
  if (searchQuery.value.trim()) {
    const q = searchQuery.value.trim().toLowerCase()
    arr = arr.filter(r => r.code.includes(q) || r.name.toLowerCase().includes(q))
  }
  if (industryQuery.value.trim()) {
    const q = industryQuery.value.trim().toLowerCase()
    arr = arr.filter(r => (r.industry || '').toLowerCase().includes(q))
  }
  // DM-111：行业多选 + 爆火（涨幅阈值）
  if (selectedIndustries.value.length) arr = arr.filter(r => selectedIndustries.value.includes(r.industry))
  if (hotFilter.value !== 'all') arr = arr.filter(r => (r.change || 0) >= Number(hotFilter.value))
  if (sortBy.value === 'score') arr.sort((a, b) => b.score - a.score)
  else if (sortBy.value === 'change') arr.sort((a, b) => b.change - a.change)
  else if (sortBy.value === 'price') arr.sort((a, b) => b.price - a.price)
  return arr
})

// P0-3 策略命中概览（TSP 卡片式）：按策略聚合命中数/平均分，一眼看形态分布
const strategyOverview = computed(() => {
  const map = {}
  for (const r of (selectionStore.results || [])) {
    for (const s of (r.strategies || [])) {
      if (!map[s.id]) map[s.id] = { id: s.id, name: s.name, category: s.category, count: 0, total: 0, dir: 0 }
      map[s.id].count += 1
      map[s.id].total += s.score || 0
      map[s.id].dir += (r.change || 0) >= 0 ? 1 : -1
    }
  }
  return Object.values(map)
    .map(x => ({ ...x, avg: x.count ? Math.round(x.total / x.count) : 0 }))
    .sort((a, b) => b.count - a.count)
})

// ═══════════ P1-1 AI 精排选股 ═══════════
const aiRanking = ref({ show: false, loading: false, candidates: [], thinking: '', content: '', html: '' })

// 轻量 markdown 渲染（AI 榜单输出：有序列表 + 加粗 + 标题）
function inlineMd(t) {
  return t.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
          .replace(/\*(.+?)\*/g, '<em>$1</em>')
          .replace(/`(.+?)`/g, '<code>$1</code>')
}
function mdToHtml(md) {
  const esc = (md || '').replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
  const lines = esc.split('\n')
  let html = '', listTag = null
  for (const raw of lines) {
    const line = raw.trim()
    if (!line) { if (listTag) { html += `</${listTag}>`; listTag = null } continue }
    const ol = line.match(/^(\d+)[.、]\s+(.*)/)
    if (ol) {
      if (listTag !== 'ol') { if (listTag) html += `</${listTag}>`; html += '<ol>'; listTag = 'ol' }
      html += `<li>${inlineMd(ol[2])}</li>`; continue
    }
    const ul = line.match(/^[-*]\s+(.*)/)
    if (ul) {
      if (listTag !== 'ul') { if (listTag) html += `</${listTag}>`; html += '<ul>'; listTag = 'ul' }
      html += `<li>${inlineMd(ul[1])}</li>`; continue
    }
    if (listTag) { html += `</${listTag}>`; listTag = null }
    const h = line.match(/^(#{1,4})\s+(.*)/)
    if (h) { const lv = Math.min(h[1].length + 1, 5); html += `<h${lv}>${inlineMd(h[2])}</h${lv}>`; continue }
    if (line.startsWith('---') || line.startsWith('===')) continue
    html += `<p>${inlineMd(line)}</p>`
  }
  if (listTag) html += `</${listTag}>`
  return html
}

async function runAIRanking() {
  if (!selectionStore.results.length) return
  if (aiRanking.value.loading) return
  const candidates = [...selectionStore.results].sort((a, b) => b.score - a.score).slice(0, 12)
  aiRanking.value.show = true
  aiRanking.value.loading = true
  aiRanking.value.thinking = ''
  aiRanking.value.content = ''
  aiRanking.value.html = '<div class="sel-ai-wait"><i class="fas fa-spinner fa-spin"></i> AI 正在精排...</div>'
  // DM-111：aiRenderTimer 声明在 try 外——finally 块引用 try 内 let 会 ReferenceError
  // M71：aiDone / aiErrored 同样提到 try 外——finally 需据它们判定「流是否正常结束」，
  //   并据此决定是否用半截 content 覆盖错误态（原实现 catch 设的错误 html 会被 finally 覆盖）。
  let aiRenderTimer = null
  let aiDone = false
  let aiErrored = false
  try {
    // DM-111：AI 精排加 120s 超时兜底——原裸 fetch 无 AbortController，provider 挂起会永久 loading
    const _ac = new AbortController()
    const _at = setTimeout(() => _ac.abort(), 120000)
    const res = await fetch('/api/selection/ai', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Accept': 'text/event-stream' },
      body: JSON.stringify({ candidates, top_n: 12 }),
      signal: _ac.signal
    })
    clearTimeout(_at)
    // DM-122：读 body 的 error 字段——后端此端点错误已带 4xx，原写法只抛 `HTTP 400`，
    // 用户看不到「无候选股票，请先运行选股扫描」这类真实原因。与 stores/selection.js、
    // stores/analysis.js 的同类判断对齐。
    if (!res.ok) {
      const d = await res.json().catch(() => ({}))
      throw new Error(d.error || `HTTP ${res.status}`)
    }
    const reader = res.body.getReader()
    const dec = new TextDecoder()
    let buf = ''
    // DM-082：渲染节流——AI 精排每 chunk 全量 mdToHtml + v-html 替换实测 22.7ms/chunk，
    // 长报告 100+ chunk 主线程被占满 → 页面无响应。合并为 150ms 一次（复用 AnalysisView 模式）。
    const aiScheduleRender = () => {
      if (aiRenderTimer) return
      aiRenderTimer = setTimeout(() => {
        aiRenderTimer = null
        aiRanking.value.html = mdToHtml(aiRanking.value.content)
      }, 150)
    }
    // M71：aiDone 已提到 try 外（finally 需读）；语义同 DM-111——[DONE] 两层循环都要退出
    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buf += dec.decode(value, { stream: true })
      let i
      while ((i = buf.indexOf('\n\n')) >= 0) {
        const ev = buf.slice(0, i); buf = buf.slice(i + 2)
        const line = ev.split('\n').find(l => l.startsWith('data: '))
        if (!line) continue
        const payload = line.slice(6)
        if (payload === '[DONE]') { aiDone = true; break }
        if (payload.startsWith('__CANDIDATES__:')) {
          try { aiRanking.value.candidates = JSON.parse(payload.slice(15)) } catch (e) {}
        } else if (payload.startsWith('__THINKING__:')) {
          // DM-117：三态解码（与 analysis 链路统一）——`\\n`字面→`\n`、`\\`孤立→`\`、`\n`→换行
          aiRanking.value.thinking = payload.slice(13).replace(/\\\\n|\\\\|\\n/g, m => m === '\\\\n' ? '\\n' : m === '\\\\' ? '\\' : '\n')
        } else if (payload.startsWith('__ERROR__')) {
          // M71：置错误态（finally 据此保留错误 html、不用半截 content 覆盖）+ 主动 cancel
          //   流（DM-111 口径：读完错误事件即断开，防连接残留）
          aiErrored = true
          aiRanking.value.html = `<div class="sel-ai-err">${payload.slice(10)}</div>`
          showToast('AI 精排失败', 'error')
          try { await reader.cancel() } catch (e) {}
          break
        } else {
          aiRanking.value.content += payload.replace(/\\\\n|\\\\|\\n/g, m => m === '\\\\n' ? '\\n' : m === '\\\\' ? '\\' : '\n')
          aiScheduleRender()  // DM-082：节流渲染，不再每 chunk 全量重绘
        }
      }
      if (aiDone || aiErrored) break
    }
    // M71：流干净关闭（reader done）但从未收到 [DONE] ⇒ 上游断流 / 半截——旧实现不校验、
    //   直接落半截 content 当成功（与 M69 在 stores/selection.js 修的同类缺陷同源）。
    if (!aiDone && !aiErrored) {
      aiErrored = true
      aiRanking.value.html = '<div class="sel-ai-err">AI 精排连接中断，结果可能不完整，请重试</div>'
      showToast('AI 精排中断', 'error')
    }
  } catch (e) {
    aiErrored = true
    aiRanking.value.html = `<div class="sel-ai-err">AI 精排${e.name === 'AbortError' ? '超时（120秒）' : '请求失败'}：${e.message}</div>`
  } finally {
    if (aiRenderTimer) { clearTimeout(aiRenderTimer); aiRenderTimer = null }
    aiRanking.value.loading = false
    // M71：仅「正常完成（收到 [DONE]）」才用流式正文渲染；错误 / 断流保留错误条
    //   （原实现 `if(content)` 会把 catch / 断流设的错误 html 覆盖成半截正文）
    if (!aiErrored && aiDone && aiRanking.value.content) {
      aiRanking.value.html = mdToHtml(aiRanking.value.content)
    }
  }
}

// ═══════════ P2 回测对比 ═══════════
const checkedSet = ref(new Set())
const btCompare = ref({ show: false, loading: false, results: [], candidates: [], excluded: [], error: '', errorRetryable: true })
const checkedList = computed(() => (selectionStore.results || []).filter(r => checkedSet.value.has(r.code)))
const allChecked = computed(() => sortedResults.value.length > 0 && sortedResults.value.every(r => checkedSet.value.has(r.code)))
function toggleCheck(r) {
  const s = new Set(checkedSet.value)
  if (s.has(r.code)) s.delete(r.code); else s.add(r.code)
  checkedSet.value = s
}
function toggleAll(e) {
  const s = new Set(checkedSet.value)
  if (e.target.checked) sortedResults.value.forEach(r => s.add(r.code))
  else sortedResults.value.forEach(r => s.delete(r.code))
  checkedSet.value = s
}
function clearChecked() { checkedSet.value = new Set() }
function clearCond() { chgMin.value = ''; chgMax.value = ''; priceMin.value = ''; priceMax.value = '' }

// ═══════════ P1-3 多周期选股 ═══════════
const selKtype = ref('day')
watch(selKtype, () => { if (selKtype.value !== 'day') showToast(`切换到${selKtype.value === 'week' ? '周线' : '月线'}选股（现拉现算，速度较慢）`, 'info') })

// ═══════════ P2 盘中自动刷新（每 5 分钟重跑当前条件） ═══════════
watch(autoRefresh, (on) => {
  if (autoTimer) { clearInterval(autoTimer); autoTimer = null }
  if (on) {
    autoTimer = setInterval(() => {
      if (selectionStore.loading || !enabledStrategies.value.length) return
      showToast('自动刷新选股结果...', 'info')
      runSelection()
    }, 5 * 60 * 1000)
  }
})

// ═══════════ P1-1 方案保存/加载 ═══════════
const plans = ref([])
const planSaving = ref(false)
const planName = ref('')
// M29：方案链静默失败治理——区分「真无方案」与「加载失败」，并给出重试入口。
// 原实现 `catch(e){}` 吞掉网络错误/超时，且 apiFetch 不抛 HTTP 错误 →
// `{error}` 响应体也被当成功（`d.plans` 为 undefined → 空下拉），用户与"一条方案都没有"不可区分。
const planErr = ref('')
const planLoading = ref(false)
async function loadPlans() {
  planLoading.value = true
  planErr.value = ''
  try {
    const d = await apiFetch('/api/selection/plan')
    if (d && d.error) {
      // 后端显式错误（apiFetch 只在网络层抛异常，HTTP 500 也会走到这里）
      // M82：apiFetch 现按 HTTP 状态码附加 retryable ⇒ 5xx 走 apiErrHint 得「可稍后重试」指引
      planErr.value = apiErrHint(d, '方案加载失败')
      plans.value = []
    } else {
      plans.value = (d && d.plans) || []
    }
  } catch (e) {
    // 网络错误 / 20s 超时（AbortError）→ 中文提示，不再静默
    planErr.value = friendlyErr(e, '方案加载失败')
    plans.value = []
  } finally {
    planLoading.value = false
  }
}
function openPlanSave() { planSaving.value = true; planName.value = '' }
async function savePlan() {
  const name = planName.value.trim()
  if (!name) { showToast('请输入方案名称', 'warning'); return }
  const cond = {}
  if (chgMin.value !== '') cond.change_min = Number(chgMin.value)
  if (chgMax.value !== '') cond.change_max = Number(chgMax.value)
  if (priceMin.value !== '') cond.price_min = Number(priceMin.value)
  if (priceMax.value !== '') cond.price_max = Number(priceMax.value)
  try {
    // M83：由裸 fetch 改走 apiFetch（同一超时 + 状态码口径）——原实现 `res.json()` 后只看
    //   `d.error`，**不看 `res.ok`** ⇒ 5xx 且响应体无 `error` 键（如 `{}` / 空体）时落到
    //   下面两行、弹「方案「X」已保存」= **谎报成功**（DM-418/M4「兜底成功文案」家族）。
    const d = await apiFetch('/api/selection/plan', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, strategies: enabledStrategies.value, cond })
    })
    if (d.error) { planSaving.value = false; showToast(apiErrHint(d, '保存失败'), 'error'); return }
    plans.value = d.plans || []
    planSaving.value = false
    showToast(`方案「${name}」已保存`, 'success')
  } catch (e) { planSaving.value = false; showToast('保存失败：' + friendlyErr(e), 'error') }
}
function loadPlan(p) {
  const validIds = (p.strategies || []).filter(sid => allStrategies.value[sid])
  if (validIds.length) enabledStrategies.value = validIds
  const c = p.cond || {}
  chgMin.value = c.change_min != null ? String(c.change_min) : ''
  chgMax.value = c.change_max != null ? String(c.change_max) : ''
  priceMin.value = c.price_min != null ? String(c.price_min) : ''
  priceMax.value = c.price_max != null ? String(c.price_max) : ''
  showToast(`已加载方案「${p.name}」（${validIds.length}策略）`, 'info')
}
async function deletePlan(p) {
  // M29：原实现「无条件从列表移除 + 空 catch」——HTTP 500/404 时 fetch 不抛异常，
  // 结果列表里消失了、服务端仍在（刷新后"复活"），且失败零提示。改为以响应为准。
  try {
    const res = await fetch(`/api/selection/plan/${p.id}`, { method: 'DELETE' })
    const d = await res.json().catch(() => ({}))
    if (!res.ok || d.error) {
      showToast(`删除方案失败：${d.error || ('HTTP ' + res.status)}`, 'error')
      return
    }
    plans.value = d.plans || plans.value.filter(x => x.id !== p.id)
    showToast('方案已删除', 'info')
  } catch (e) {
    showToast('删除方案失败：' + friendlyErr(e), 'error')
  }
}

// ═══════════ P1-5 策略有效性回测 ═══════════
const sbt = ref({ show: false, loading: false, strategyId: 'turtle_break', holdDays: 10, result: null, error: '' })
function openStrategyBT() {
  sbt.value.show = true
  sbt.value.result = null
  sbt.value.error = ''
  if (!sbt.value.strategyId || !allStrategies.value[sbt.value.strategyId]) {
    const first = Object.keys(allStrategies.value)[0]
    if (first) sbt.value.strategyId = first
  }
}
async function runStrategyBT() {
  if (!sbt.value.strategyId || sbt.value.loading) return
  sbt.value.loading = true
  sbt.value.error = ''
  sbt.value.result = null
  try {
    const res = await apiFetch('/api/selection/strategy_backtest', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ strategy_id: sbt.value.strategyId, hold_days: sbt.value.holdDays, sample_size: 30 })
    })
    const d = res
    // M82：apiFetch 按 HTTP 状态码附加 status/retryable ⇒ 5xx 服务故障带「可稍后重试」指引、4xx 不带
    if (d.error) { sbt.value.error = apiErrHint(d, '策略回测失败'); return }
    sbt.value.result = d
  } catch (e) {
    sbt.value.error = '回测失败：' + friendlyErr(e)
  } finally {
    sbt.value.loading = false
  }
}
function closeAIRanking() {
  aiRanking.value.show = false
  aiRanking.value.content = ''
  aiRanking.value.thinking = ''
  aiRanking.value.candidates = []
}
async function runBacktestCompare() {
  if (!checkedList.value.length || btCompare.value.loading) return
  btCompare.value.show = true
  btCompare.value.loading = true
  btCompare.value.results = []
  btCompare.value.candidates = []
  btCompare.value.excluded = []
  btCompare.value.error = ''
  btCompare.value.errorRetryable = true
  try {
    const codes = checkedList.value.map(x => x.code)
    // M83：改走 apiFetch —— 原裸 fetch 不看 `res.ok`，5xx（非 JSON 体时 `res.json()` 抛英文）
    //   与 4xx 业务拒绝同形。现 5xx 得「可稍后重试」指引、4xx 直接给出可执行原因。
    // T170：候选集不再在前端硬编码（原三元候选含「建议停用」策略 'rsi_obos'）
    //   —— 改为不下发，由后端单一真相源 `registry.BACKTEST_COMPARE_STRATEGIES` 决定默认候选。
    const d = await apiFetch('/api/selection/backtest', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ codes })
    })
    // T272：失败不再伪装成一行结果（原 `results=[{code:'--',name:'请求失败'}]`）。
    //   4xx 业务拒绝（如未知策略）重试无用 ⇒ 不给重试按钮（假希望）；
    //   5xx / 408 / 429 与网络类失败（无 status）⇒ 可重试。
    if (d && d.error) {
      btCompare.value.error = apiErrHint(d, '回测对比失败')
      btCompare.value.errorRetryable = d.retryable !== false
      return
    }
    const nameMap = Object.fromEntries((selectionStore.results || []).map(x => [x.code, x.name]))
    btCompare.value.results = (d.results || []).map(r => ({ ...r, name: nameMap[r.code] || r.code }))
    // T266：候选范围披露 —— 后端把「本次真跑了哪些策略 / 排除了哪些、为什么」一起下发，
    //   面板必须显示，否则「最佳策略」会被读成「全部策略里的最优」。
    btCompare.value.candidates = d.candidates || []
    btCompare.value.excluded = d.excluded_strategies || []
  } catch (e) {
    btCompare.value.results = []
    btCompare.value.candidates = []
    btCompare.value.excluded = []
    btCompare.value.error = friendlyErr(e, '回测对比失败')
    // 网络断开 / 超时（AbortError）/ 非 JSON 体等无 HTTP 语义的失败 ⇒ 重试有意义
    btCompare.value.errorRetryable = true
  } finally {
    btCompare.value.loading = false
  }
}

// ═══════════ P1-2 单股资料抽屉 ═══════════
const profileDrawer = ref({ show: false, loading: false, code: '', name: '', quote: {}, fundamental: null, news: [], capital_flow: null })
let profileSeq = 0            // 请求序号：防快速切换股票时慢响应覆盖后选股
let profileCtrl = null        // 进行中请求的 AbortController
async function openProfile(r) {
  const seq = ++profileSeq
  if (profileCtrl) profileCtrl.abort()  // 中止上一个进行中请求
  profileCtrl = new AbortController()
  profileDrawer.value = { show: true, loading: true, code: r.code, name: r.name, quote: {}, fundamental: null, news: [], capital_flow: null }
  try {
    const res = await fetch(`/api/stock/profile?code=${r.code}`, { signal: profileCtrl.signal })
    // M83：本处保留裸 fetch（apiFetch 会自带 AbortController、覆盖 profileCtrl.signal ⇒ 破坏
    //   「快速切股中止上一个请求」的 seq/abort 语义）→ 就地补 `res.ok` + 非 JSON 错误体兜底。
    let d = null
    try { d = await res.json() } catch (parseErr) { if (res.ok) throw parseErr }
    if (seq !== profileSeq) return   // 已被更新的请求取代，丢弃
    if (!res.ok) throw new Error(apiErrHint(attachHttpStatus(d, res.status), '资料加载失败'))
    if (d && d.error) throw new Error(d.error)
    profileDrawer.value.quote = d.quote || {}
    profileDrawer.value.fundamental = d.fundamental
    profileDrawer.value.news = d.news || []
    profileDrawer.value.capital_flow = d.capital_flow
  } catch (e) {
    if (seq !== profileSeq) return
    if (e.name !== 'AbortError') showToast('资料加载失败：' + e.message, 'error')
  } finally {
    if (seq === profileSeq) profileDrawer.value.loading = false
  }
}
function closeProfile() {
  profileDrawer.value.show = false
  if (profileCtrl) { profileCtrl.abort(); profileCtrl = null }
}
// T158：大数短格式收敛到 utils/format.js 单一真相源（原本地 fmtVol/fmtAmount 万档 0 位且缺「万亿」、
//   fmtMoney 万档 1 位；三处与自选/详情/K线打架）
function fmtAmount(v) { return fmtVol(v) }
function fmtMoney(v) { return fmtVolSigned(v) }


onMounted(async () => {
  await selectionStore.loadStocks()
  await loadStrategies()
  await loadCacheStatus()
  loadPlans()  // P1-1 加载已保存方案
  // DM-094：AI 选股悬浮智能体携带条件跳转过来 → 自动勾选并运行
  try {
    const pendingRaw = sessionStorage.getItem('selection_pending')
    if (pendingRaw) {
      sessionStorage.removeItem('selection_pending')
      const p = JSON.parse(pendingRaw)
      if (p.strategies?.length) {
        const validIds = p.strategies.filter(sid => allStrategies.value[sid])
        if (validIds.length) enabledStrategies.value = validIds
        const cond = p.cond || {}
        chgMin.value = cond.change_min != null ? String(cond.change_min) : ''
        chgMax.value = cond.change_max != null ? String(cond.change_max) : ''
        priceMin.value = cond.price_min != null ? String(cond.price_min) : ''
        priceMax.value = cond.price_max != null ? String(cond.price_max) : ''
        showToast(`已按「${p.note || '智能体条件'}」自动开始选股`, 'info')
        await nextTick()
        runSelection()
      }
    }
  } catch (e) { console.error('[Selection] pending 执行失败:', e) }
})

onUnmounted(() => { if (profileCtrl) { profileCtrl.abort(); profileCtrl = null } })
// keep-alive 适配：切走暂停轮询/缓存检查，切回恢复
onDeactivated(() => {
  // DM-105：保存选股结果列表滚动位置（用 DOM 查询兜底，避免 v-if 导致 ref 为 null）
  const wrap = tableWrapRef.value || document.querySelector('.sel-table-wrap')
  if (wrap) savedScrollTop = wrap.scrollTop
  if (cacheTimer) { clearInterval(cacheTimer); cacheTimer = null }
  if (autoTimer) { clearInterval(autoTimer); autoTimer = null }
  // DM-097：切走页面 → 中止选股 SSE + 通知后端停止。
  // 否则 keep-alive 缓存组件不销毁 → 旧 SSE 连接挂着 → 后端任务残留 flag=False
  // → 返回页面点"按此场景选股"被 409"选股任务正在进行中"
  if (selAbortCtrl) { selAbortCtrl.abort(); selAbortCtrl = null }
  if (selectionStore.loading) {
    fetch('/api/selection/stop', { method: 'POST' }).catch(() => {})
  }
})
onActivated(() => {
  // DM-105：恢复选股结果列表滚动位置
  if (savedScrollTop) {
    nextTick(() => {
      const wrap = tableWrapRef.value || document.querySelector('.sel-table-wrap')
      if (wrap) wrap.scrollTop = savedScrollTop
    })
  }
  // DM-099：恢复缓存状态轮询——onDeactivated 清 cacheTimer 后，若缓存任务仍在后端跑，
  // 切回页面需重新拉起轮询（原实现漏掉 → 缓存进度冻结、cacheRunning 恒 true、停止按钮卡死）
  loadCacheStatus()
  if (autoRefresh.value && !autoTimer) {
    autoTimer = setInterval(() => {
      if (selectionStore.loading || !enabledStrategies.value.length) return
      showToast('自动刷新选股结果...', 'info')
      runSelection()
    }, 5 * 60 * 1000)
  }
  // DM-094：keep-alive 二次进入不走 onMounted → pending 检查放 onActivated（每次进入都消费）
  try {
    const pendingRaw = sessionStorage.getItem('selection_pending')
    if (pendingRaw) {
      sessionStorage.removeItem('selection_pending')
      const p = JSON.parse(pendingRaw)
      if (p.strategies?.length) {
        const validIds = p.strategies.filter(sid => allStrategies.value[sid])
        if (validIds.length) enabledStrategies.value = validIds
        const cond = p.cond || {}
        chgMin.value = cond.change_min != null ? String(cond.change_min) : ''
        chgMax.value = cond.change_max != null ? String(cond.change_max) : ''
        priceMin.value = cond.price_min != null ? String(cond.price_min) : ''
        priceMax.value = cond.price_max != null ? String(cond.price_max) : ''
        showToast(`已按「${p.note || '智能体条件'}」自动开始选股`, 'info')
        setTimeout(() => runSelection(), 300)
      }
    }
  } catch (e) { console.error('[Selection] pending 执行失败:', e) }
})

// M35：策略列表「静默失败」治理（同 M29 方案链 / M34 假空态家族）
// 原实现裸 fetch + `catch(e){}` 吞网络异常，且不查响应体 `{error}`（HTTP 500 的
// `{error}` 体被 `res.json()` 当成功）→ 策略面板 / 场景卡片 / 模式选项静默变空、零提示，
// 与「真·无策略」逐字不可区分。改为消费 `error` / 异常 + **保留旧值** + 错误态 + 重试入口。
const strategiesErr = ref('')
async function loadStrategies() {
  try {
    const res = await fetch('/api/selection/strategies')
    // M83：补 `res.ok`（M35 只收口到 `data.error`）——5xx 无 `error` 键（如 `{}` / 非 JSON）
    //   时原实现会落到"格式异常"或空值分支，与真·无策略不可区分、也无「可重试」指引。
    let data = null
    try { data = await res.json() } catch (parseErr) { if (res.ok) throw parseErr }
    if (!res.ok) { strategiesErr.value = apiErrHint(attachHttpStatus(data, res.status), '策略列表加载失败'); return }
    if (data && data.error) { strategiesErr.value = String(data.error); return }  // 失败 → 不清空旧值
    if (!data || (!data.categories && !data.strategies && !data.scenes)) {
      strategiesErr.value = '策略数据格式异常（非预期响应）'; return
    }
    strategiesErr.value = ''
    if (data.categories) strategyCategories.value = data.categories
    if (data.strategies) allStrategies.value = data.strategies
    if (data.scenes) scenes.value = data.scenes
    // 2026-10-09（待办 T-3）：过滤掉「已持久化但后端已不存在」的策略 ID。
    // 用户 localStorage 里可能残留旧 ID（如 golden_cross），不过滤会一直提交无效策略，
    // 界面上勾着但后端静默忽略，用户以为在跑 N 个策略实际只跑 M 个。
    const valid = Object.keys(allStrategies.value)
    if (valid.length) {
      const kept = enabledStrategies.value.filter(id => valid.includes(id))
      if (kept.length !== enabledStrategies.value.length) {
        const dropped = enabledStrategies.value.filter(id => !valid.includes(id))
        enabledStrategies.value = kept
        showToast(`已自动移除 ${dropped.length} 个失效策略：${dropped.join('、')}`, 'warning')
      }
    }
  } catch (e) {
    strategiesErr.value = friendlyErr(e, '策略列表加载失败')
  }
}

// M35：缓存状态「静默失败」治理——原实现 `if (!data.error) {...}` 失败静默 + catch 空吞，
// 缓存摘要误显 0/0（与"真·无缓存"不可区分）。改为消费 error / 异常 + 错误态 + 重试入口。
const cacheStatusErr = ref('')
async function loadCacheStatus() {
  try {
    const res = await fetch('/api/selection/cache_status')
    let data = null
    try { data = await res.json() } catch (e) { data = null }
    // M75：与同组端点同族收口——除 `data.error` 外还消费 `res.ok`（5xx 带 JSON 但无 error 键时
    //   原实现会把残缺体当状态渲染 → 摘要显示 undefined；失败一律**保留旧值** + 错误 chip 重试）
    if (!res.ok || !data || data.error) {
      cacheStatusErr.value = (data && data.error) || (res.ok ? '缓存状态响应异常' : ('HTTP ' + res.status))
      return
    }
    cacheStatusErr.value = ''
    cacheStatus.value = data
    cacheRunning.value = data.running || false
    if (cacheRunning.value) startCachePolling()
  } catch (e) {
    cacheStatusErr.value = friendlyErr(e, '缓存状态加载失败')
  }
}

// M75：轮询失败「计数 + 自愈」治理 —— 原实现 `catch (e) {}` **全空**且不消费 `res.ok`/`data.error`：
//   ① fetch reject → 静默 → 进度条冻结、`cacheRunning` 恒 true、用户零提示；
//   ② HTTP 5xx 返 JSON（无 `running` 键）→ `!data.running` 恒真 → **谎报「缓存完成」**（DM-418 同族）。
//   现：仅当响应为「HTTP 2xx + 无 error + running 为真布尔值」才采信；失败则**保留旧进度**、
//   不清 timer（轮询继续 = 自愈），连续失败到 CACHE_POLL_FAIL_SHOW 时给出可见失败条。
function startCachePolling() {
  if (cacheTimer) clearInterval(cacheTimer)
  cachePollFail = 0
  cachePollErr.value = ''
  cacheTimer = setInterval(async () => {
    let data = null
    try {
      const res = await fetch('/api/selection/cache_progress')
      let body = null
      try { body = await res.json() } catch (e) { body = null }  // 5xx 可能是 HTML 错误页
      if (res.ok && body && !body.error && typeof body.running === 'boolean') data = body
    } catch (e) { data = null }
    if (!data) {
      // 探测失败：冻结但**不假完成**；轮询继续，后端恢复后自动清除提示（自愈）
      cachePollFail++
      if (cachePollFail >= CACHE_POLL_FAIL_SHOW) {
        cachePollErr.value = `缓存进度获取失败（连续 ${cachePollFail} 次），显示为上次进度`
      }
      return
    }
    if (cachePollFail) { cachePollFail = 0; cachePollErr.value = '' }
    cacheProgress.value = data
    cacheRunning.value = data.running
    if (!data.running) {
      clearInterval(cacheTimer)
      cacheTimer = null
      await loadCacheStatus()
      // DM-111：如实反馈——success=0 时是数据源异常（腾讯WAF/新浪限流），不能报"缓存完成"
      const _ok = data.success || 0
      const _fail = (data.done || 0) - _ok
      if (_ok === 0 && _fail > 0) showToast(`缓存失败：${_fail} 只（数据源连接异常，请稍后重试）`, 'error')
      else if (_fail > 0) showToast(`缓存完成：${_ok} 成功，${_fail} 失败`, 'warning')
      else showToast('缓存完成', 'success')
    }
  }, 2000)
}

async function startCache() {
  try {
    const res = await fetch('/api/selection/cache_start', { method: 'POST' })
    let data = {}
    try { data = await res.json() } catch (e) { data = {} }  // 5xx 时可能是 HTML 错误页
    // M75：原实现只消费 `data.error`、**不消费 `res.ok`** ⇒ 5xx 带 JSON 但无 `error` 键时仍渲
    //   「开始缓存数据」= 谎报成功（DM-418「兜底成功文案」同族）。改为消费 `res.ok` + `data.success`。
    if (!res.ok || data.error || !data.success) {
      const why = data.error || (res.ok ? '后端未确认启动' : ('HTTP ' + res.status))
      showToast('启动缓存失败：' + why, 'error')
      return
    }
    cacheRunning.value = true
    cacheProgress.value = { done: 0, success: 0, total: data.total || 0 }
    showToast('开始缓存数据', 'info')
    startCachePolling()
  } catch (e) { showToast('启动缓存失败：' + friendlyErr(e), 'error') }
}

async function stopCache() {
  try {
    const res = await fetch('/api/selection/cache_stop', { method: 'POST' })
    let data = {}
    try { data = await res.json() } catch (e) { data = {} }  // 5xx 时可能是 HTML 错误页
    // M75：原实现只判 `data.success` ⇒ 停止缓存请求 **5xx（服务故障）/ 200 业务拒绝（`{error}`）**
    //   时整段跳过、**零提示** —— 用户以为缓存已停（DM-445/M72 同形 · DM-418 谎报成功同族）。
    //   改为显式消费 `res.ok` / `data.error`；失败**不**误复位（缓存可能仍在跑，轮询继续兜底）。
    if (!res.ok || data.error || !data.success) {
      const why = data.error || (res.ok ? '后端未确认停止' : ('HTTP ' + res.status))
      showToast('停止缓存失败：' + why, 'error')
      return
    }
    showToast('正在停止缓存...', 'info')
    // 等待后端确认停止
    let retries = 0
    const checkStopped = async () => {
      retries++
      let stopped = false
      try {
        const progressRes = await fetch('/api/selection/cache_progress')
        let progressData = {}
        try { progressData = await progressRes.json() } catch (e) { progressData = {} }
        // M75：探测失败/`{error}` 体**不得**当「已停止」（原 `!progressData.running` 对 error 体恒真
        //   ⇒ 谎报「缓存已停止」）——只在拿到真布尔 `running` 时才采信。
        if (progressRes.ok && !progressData.error && typeof progressData.running === 'boolean') {
          stopped = !progressData.running
        }
      } catch (e) { /* 探测失败 → 视为未知，走重试 */ }
      if (stopped) {
        cacheRunning.value = false
        if (cacheTimer) { clearInterval(cacheTimer); cacheTimer = null }
        await loadCacheStatus()
        showToast('缓存已停止', 'info')
        return
      }
      if (retries < 10) {
        setTimeout(checkStopped, 500)
      } else {
        // 超时/探测持续失败 → 强制复位前端状态（停止信号后端已收到）
        cacheRunning.value = false
        if (cacheTimer) { clearInterval(cacheTimer); cacheTimer = null }
        await loadCacheStatus()
      }
    }
    setTimeout(checkStopped, 500)
  } catch (e) {
    showToast('停止缓存失败：' + friendlyErr(e), 'error')
  }
}

async function incrementalUpdate() {
  try {
    const res = await fetch('/api/selection/incremental_update', { method: 'POST' })
    let data = {}
    try { data = await res.json() } catch (e) { data = {} }  // 5xx 时可能是 HTML 错误页
    // M75：与 startCache 同族——原实现只消费 `data.error`、不消费 `res.ok`（5xx 无 error 键 → 谎报成功）
    if (!res.ok || data.error || !data.success) {
      const why = data.error || (res.ok ? '后端未确认启动' : ('HTTP ' + res.status))
      showToast('增量更新失败：' + why, 'error')
      return
    }
    if (data.message) { showToast(data.message, 'info'); return }
    cacheRunning.value = true
    cacheProgress.value = { done: 0, success: 0, total: data.need_update || 0 }
    showToast(`增量更新 ${data.need_update} 只`, 'info')
    startCachePolling()
  } catch (e) { showToast('增量更新失败：' + friendlyErr(e), 'error') }
}

let selAbortCtrl = null  // DM-094：当前选股 SSE 的 AbortController（停止时立即断流，防旧流不中断）
// M69：选股 SSE 流「未完整结束」的失败文案（缺 [DONE] / 后端 error 事件）——
//   非空时在结果区顶部渲失败条 + 重试入口，避免半截名单被当成功。
const flowErr = ref('')
async function runSelection() {
  // DM-097：防重复触发（连点场景按钮/自动刷新撞车 → 第二次被后端 409）
  if (selectionStore.loading) { showToast('选股进行中，请先停止当前任务', 'warning'); return }
  if (selAbortCtrl) { selAbortCtrl.abort(); selAbortCtrl = null }
  selAbortCtrl = new AbortController()
  flowErr.value = ''
  const r = await selectionStore.runSelection(selAbortCtrl.signal, enabledStrategies.value, excludeSt.value, selKtype.value)
  if (r.cancelled) { showToast('已停止', 'info'); return }
  if (r.error) { flowErr.value = r.error; showToast(r.error, 'error'); return }
  if (r.success) {
    selRunTime.value = fmtShort(nowStr())  // 问题5：选股结果数据时间标注
    showToast(`选股完成，${selectionStore.results.length} 只入选`, 'success'); return
  }
}

// ═══════════ 侧边栏折叠状态（2026-08-25：问财已合并进 AI 悬浮智能体，原问财代码移除） ═══════════
const toolsOpen = ref(false)  // 数据缓存折叠
const cacheOpen = ref(false)  // 数据缓存默认折叠（腾出侧边栏空间）

async function stopSelection() {
  // DM-098：先立即中止 SSE 流 → 后端生成器收到 GeneratorExit → finally 立即清标志收尾，
  // 不等 flag 轮询检查点（原实现只调 stop 接口，SSE 连接还挂着，后端线程仍会多跑几秒）
  if (selAbortCtrl) { selAbortCtrl.abort(); selAbortCtrl = null }
  try {
    const res = await fetch('/api/selection/stop', { method: 'POST' })
    let data = {}
    try { data = await res.json() } catch (e) { data = {} }  // 5xx 时可能是 HTML 错误页
    // M72：原实现只判 `data.success` ⇒ 停止请求 **5xx（服务故障）/ 200 业务拒绝（`{error}`）**
    //   时整段 `if` 跳过、零提示；用户只看到 abort 路径给出的「已停止」，与真·停成功
    //   **逐字不可区分**（谎报成功 · DM-418/M4「兜底成功文案」同族）。改为显式消费
    //   `res.ok` / `data.error`，把「停没停成」如实告知用户。
    if (!res.ok || data.error || !data.success) {
      const why = data.error || (res.ok ? '后端未确认停止' : ('HTTP ' + res.status))
      showToast('停止选股失败：' + why, 'error')
    } else {
      showToast('正在停止选股...', 'info')
      // 等待后端确认停止
      let retries = 0
      const checkStopped = () => {
        retries++
        // 检查是否还在加载
        if (!selectionStore.loading) {
          showToast('选股已停止', 'info')
          return
        }
        if (retries < 10) {
          setTimeout(checkStopped, 500)
        } else {
          // 超时后强制停止前端状态
          selectionStore.loading = false
          selectionStore.progressText = '已停止'
        }
      }
      setTimeout(checkStopped, 500)
    }
  } catch (e) {
    showToast('停止选股失败', 'error')
  }
  // M72：**无论成败**都复位前端状态（原实现只在成功分支复位；失败路径靠 abort 兜底，
  //   若 `selAbortCtrl` 已为空则按钮会卡在「停止」= DM-403「点了毫无反应」）
  selectionStore.loading = false
  selectionStore.progressText = '已停止'
  // DM-094：立即 abort 前端 SSE 流（旧流不中断是"停止后无法再选"根因之一）
  if (selAbortCtrl) { selAbortCtrl.abort(); selAbortCtrl = null }
}

function isCatAllSelected(cat) { const items = strategyCategories.value[cat]||[]; return items.length>0 && items.every(s => enabledStrategies.value.includes(s.id)) }
function toggleCat(cat) { const items = strategyCategories.value[cat]||[]; if (isCatAllSelected(cat)) enabledStrategies.value = enabledStrategies.value.filter(id => !items.some(s => s.id===id)); else for (const s of items) { if (!enabledStrategies.value.includes(s.id)) enabledStrategies.value.push(s.id) } }
function catEnabledCount(cat) { return (strategyCategories.value[cat]||[]).filter(s => enabledStrategies.value.includes(s.id)).length }
function selectAll() { enabledStrategies.value = Object.keys(allStrategies.value) }
function selectNone() { enabledStrategies.value = [] }
function selectRecommended() { enabledStrategies.value = [...DEFAULT_SELECT_IDS] }
function quickRunRecommended() { selectRecommended(); runSelection() }   // T303 空态快捷入口
function loadHistory(h) { selectionStore.results = h.results||[]; showToast(`已加载 ${h.time} 的结果`, 'info') }

async function updateStockList() {
  updating.value = true
  try {
    const res = await fetch('/api/selection/update_stocks', { method: 'POST' })
    const data = await res.json().catch(() => ({}))
    // M68：裸 fetch 同样要消费状态码——后端该接口只有两种终态：200(count) / 502(上游源超时，
    // **可重试**且已保留原列表)。原实现只判 data.error、丢掉 502 语义 → 用户看不出"能不能重试"。
    if (!res.ok || data.error) {
      showToast('更新失败: ' + apiErrHint(
        { ...data, status: res.status, retryable: isRetryableStatus(res.status) },
        '未知错误'), 'error')
    } else {
      showToast(`更新完成: ${data.count} 只`, 'success')
      await selectionStore.loadStocks(); await loadCacheStatus()
    }
  } catch (e) { showToast('更新失败: ' + friendlyErr(e), 'error') }
  updating.value = false
}

async function addToFav(r) { const res = await favoritesStore.add(r.code,r.name,''); if (res.error) showToast(res.error,'error'); else showToast(`已添加 ${r.name}`,'success') }
function jumpKline(r) { router.push({path:'/kline', query:{code:r.code}}) }
function jumpAnalysis(r) { if (r) router.push({ path: '/analysis', query: { code: r.code } }) }
function jumpSimilar(st) { const c = st && (st.code || st.stockCode || st.full_code); if (c) router.push({ path: '/similar', query: { code: c } }) }   // U245
function jumpProbe(st) { const c = st && (st.code || st.stockCode || st.full_code); if (c) router.push({ path: '/similar', query: { code: c, mode: 'probe' } }) }   // U246
function jumpEvolve(st) { const c = st && (st.code || st.stockCode || st.full_code); if (c) router.push({ path: '/evolve', query: { code: c } }) }   // T320

// ── 选股结果行右键菜单 ──
const ctxMenu = ref({ show: false, x: 0, y: 0, stock: null })
function showCtx(e, r) {
  const MENU_W = 150, MENU_H = 110, pad = 6
  let x = e.clientX, y = e.clientY
  if (x + MENU_W > window.innerWidth - pad) x = window.innerWidth - MENU_W - pad
  if (y + MENU_H > window.innerHeight - pad) y = window.innerHeight - MENU_H - pad
  ctxMenu.value = { show: true, x: Math.max(pad, x), y: Math.max(pad, y), stock: r }
  fitMenuSoon(() => document.querySelector('.sel-ctx-menu'))
}
// 点击任意处/右键其他处关闭菜单（防双菜单叠放：捕获阶段先关）
function _ctxClose() { ctxMenu.value.show = false }
function _ctxDocCtxMenu() { ctxMenu.value.show = false }
// DM-117：具名化外点关闭监听——原匿名函数无引用，onUnmounted 无法移除，keep-alive 重建每次累积一个 document 监听
function _onDocClickOuter(e) {
  if (!e.target.closest('.sel-filter-bar') && !e.target.closest('.sel-main-actions')) filterPanelOpen.value = false
  // M75：`.sel-cache-mini` 是侧栏头部的缓存面板开合入口（在 `.sel-tools` **之外**）——
  //   原守卫只看 `.sel-tools` ⇒ 点它先由自身 @click 置 toolsOpen=true、随即被本处冒泡置回 false
  //   ⇒ 面板永远展不开（DM-403「按钮点了毫无反应」家族）。把该入口并入白名单。
  if (!e.target.closest('.sel-tools') && !e.target.closest('.sel-cache-mini')) toolsOpen.value = false
}
onMounted(() => { document.addEventListener('click', _ctxClose); document.addEventListener('contextmenu', _ctxDocCtxMenu, true); document.addEventListener('click', _onDocClickOuter) })
onUnmounted(() => { document.removeEventListener('click', _ctxClose); document.removeEventListener('contextmenu', _ctxDocCtxMenu, true); document.removeEventListener('click', _onDocClickOuter) })

async function addAllToFav() { let c=0; for (const r of sortedResults.value) { if (!(await favoritesStore.add(r.code,r.name,'')).error) c++ }; showToast(`已添加 ${c} 只`,'success') }

function exportResults() {
  if (!selectionStore.results.length) return
  const h = '代码,名称,现价,涨幅%,得分,信号,数据截止,触发策略\n'
  const rows = selectionStore.results.map(r => `${r.code},${r.name},${r.price},${r.change},${r.score},${r.signal},${r.data_date||''},"${(r.strategies||[]).map(s=>s.name).join('+')}"`).join('\n')
  download('\ufeff'+h+rows, '选股结果.csv')
}
function exportDetailed() {
  if (!selectionStore.results.length) return
  let csv = '代码,名称,现价,涨幅%,得分,信号,数据截止,策略数,策略详情,分类评分\n'
  for (const r of selectionStore.results) csv += `${r.code},${r.name},${r.price},${r.change},${r.score},${r.signal},${r.data_date||''},${(r.strategies||[]).length},"${(r.strategies||[]).map(s=>s.name+'('+s.detail+')').join(' | ')}","${Object.entries(r.category_scores||{}).map(([k,v])=>k+':'+v).join(' | ')}"\n`
  download('\ufeff'+csv, '选股详情.csv')
}
function download(content, name) { const b=new Blob([content],{type:'text/csv;charset=utf-8;'}); const a=document.createElement('a'); a.href=URL.createObjectURL(b); a.download=name; a.click(); URL.revokeObjectURL(a.href) }
// P2 分享：导出 markdown 选股报告
function exportMarkdown() {
  if (!sortedResults.value.length) return
  const lines = []
  lines.push(`# 智能选股报告`)
  lines.push(`> 生成时间：${new Date().toLocaleString('zh-CN')} ｜ 入选 ${sortedResults.value.length} 只 ｜ 周期：${selKtype.value === 'week' ? '周线' : selKtype.value === 'month' ? '月线' : '日线'} ｜ 排雷：${excludeSt.value ? '开启' : '关闭'}`)
  lines.push('')
  const top = sortedResults.value.slice(0, 10)
  top.forEach((r, i) => {
    const strats = (r.strategies || []).map(s => `${s.name}(${s.score})`).join('、')
    lines.push(`${i + 1}. **${r.name}（${r.code}）** ${r.industry || ''}｜现价 ${formatPrice(r.price)}｜${r.change >= 0 ? '+' : ''}${r.change}%｜得分 **${r.score}**`)
    if (r.fund) lines.push(`   - 财务：ROE ${r.fund.roe ?? '--'}% ｜ 营收增 ${r.fund.rev_growth ?? '--'}% ｜ 净利增 ${r.fund.profit_growth ?? '--'}%`)
    lines.push(`   - 信号：${strats}`)
  })
  if (sortedResults.value.length > 10) lines.push(`\n... 共 ${sortedResults.value.length} 只入选，详见 CSV/详情导出`)
  const md = lines.join('\n')
  const blob = new Blob([md], { type: 'text/markdown;charset=utf-8' })
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = '选股报告.md'; a.click(); URL.revokeObjectURL(a.href)
  showToast(`已导出 ${sortedResults.value.length} 只的选股报告`, 'success')
}
// T174：本地 formatPrice 已删 → SSOT（含 isNaN 守卫，NaN 不再渲染成 'NaN'）
function scoreClass(s) { return s>=80?'sc-hi':s>=60?'sc-md':'sc-lo' }
function dateClass(dateStr) {
  if (!dateStr) return 'date-old'
  const today = new Date()
  const d = new Date(dateStr)
  const diffDays = Math.floor((today - d) / (1000 * 60 * 60 * 24))
  if (diffDays <= 1) return 'date-fresh'
  if (diffDays <= 3) return 'date-recent'
  return 'date-old'
}
</script>

<style scoped>
.sel-layout{display:flex;height:100%;overflow:hidden;background:var(--border2);font-family:-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif}
.sel-sidebar{width:340px;flex-shrink:0;display:flex;flex-direction:column;background:rgba(255,255,255,.62);backdrop-filter:blur(14px) saturate(140%);-webkit-backdrop-filter:blur(14px) saturate(140%);border-right:1px solid var(--glass-border);overflow:hidden}
.sel-sidebar-fixed{flex-shrink:0;overflow:visible}
.sel-sidebar-scroll{flex:1;min-height:0;overflow-y:auto;overflow-x:hidden}
/* 320→400 加宽（问题3）：右侧空间充裕，左面板向右扩展完整展示全部内容（策略名/问财提示/缓存区不裁切），避免左右滚动条 */
/* 移动端：400px 固定侧栏超 375 视口 → 改上下布局（侧栏全宽限高） */
@media (max-width: 768px) {
  .sel-layout { flex-direction: column; }
  .sel-sidebar { width: 100%; max-width: 100%; max-height: 46%; border-right: none; border-bottom: 1px solid var(--glass-border); }
  .sel-main { flex: 1; min-height: 0; }
}
/* 1024px laptop: narrower sidebar, tighter padding */
@media (max-width: 1024px) {
  .sel-sidebar { width: 320px; }
  .sel-sidebar-header { padding: 8px 10px; gap: 6px; }
  .sel-main-header { padding: 10px 14px; }
  .sel-tools-head { padding: 7px 10px; }
}
@media (max-width: 860px) {
  .sel-layout { flex-direction: column; }
  .sel-sidebar { width: 100%; max-width: 100%; max-height: 40%; border-right: none; border-bottom: 1px solid var(--glass-border); }
  .sel-main { flex: 1; min-height: 0; }
}
.sel-sidebar-header{display:flex;align-items:center;gap:8px;padding:10px 12px;border-bottom:1px solid var(--border2);position:sticky;top:0;background:rgba(255,255,255,.75);backdrop-filter:blur(10px);-webkit-backdrop-filter:blur(10px);z-index:5}
.sel-logo{font-size:13px;font-weight:700;color:var(--text);display:flex;align-items:center;gap:4px;flex-shrink:0}
.sel-logo i{color:var(--primary)}
.sel-logo{font-size:16px;font-weight:700;color:var(--text)}.sel-logo i{color:var(--primary);margin-right:6px}
.sel-run-btn{display:flex;align-items:center;gap:5px;padding:4px 11px;border:none;border-radius:14px;font-size:11.5px;font-weight:600;cursor:pointer;transition:all .2s;background:linear-gradient(135deg,var(--primary),var(--primary));color:#fff;box-shadow:0 2px 8px rgba(79,110,247,.3)}
.sel-run-btn:hover{transform:translateY(-1px);box-shadow:0 4px 12px rgba(79,110,247,.4)}
.sel-run-btn:disabled{opacity:.5;cursor:not-allowed;transform:none;box-shadow:none}
.sel-run-btn.running{background:linear-gradient(135deg,#ef4444,#f97316);box-shadow:0 2px 8px rgba(239,68,68,.3)}
.sel-run-btn i{font-size:10px}
.sel-progress{padding:12px 16px;background:#f8f9fc;border-bottom:1px solid var(--border2)}
.sel-progress-bar{height:6px;background:var(--border);border-radius:3px;overflow:hidden;margin-bottom:8px}
.sel-progress-fill{height:100%;background:linear-gradient(90deg,var(--primary),var(--fall));border-radius:3px;transition:width .3s}
.sel-progress-info{display:flex;align-items:baseline;gap:8px;margin-bottom:6px}
.sel-progress-pct{font-size:20px;font-weight:800;color:var(--primary);font-variant-numeric:tabular-nums}
.sel-progress-text{font-size:12px;color:var(--text2);flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sel-progress-stats{display:flex;gap:16px}.stat-item{font-size:12px;color:var(--text2)}.stat-item i{margin-right:3px}.stat-hit{color:var(--fall);font-weight:600}
.sel-stock-bar{display:flex;align-items:center;justify-content:space-between;padding:10px 16px;font-size:12px;color:var(--text2);border-bottom:1px solid var(--border2)}
.sel-stock-actions{display:flex;align-items:center;gap:6px}
.sel-refresh-btn{width:28px;height:28px;border:1px solid var(--border);border-radius:6px;background:rgba(255,255,255,.72);cursor:pointer;color:var(--text2);display:flex;align-items:center;justify-content:center;transition:all .15s}
.sel-refresh-btn:hover{border-color:var(--primary);color:var(--primary)}
.sel-cache-section{padding:12px 16px;border-bottom:1px solid var(--border2);background:#fafbfe}
.sel-cache-header{display:flex;align-items:center;justify-content:space-between;margin-bottom:6px}
.sel-cache-title{font-size:12px;font-weight:600;color:var(--text)}.sel-cache-title i{color:var(--primary);margin-right:4px}
.sel-cache-num{font-size:11px;color:var(--text2);font-variant-numeric:tabular-nums}
.sel-cache-bar{height:4px;background:var(--border);border-radius:2px;overflow:hidden;margin-bottom:8px}
.sel-cache-fill{height:100%;background:linear-gradient(90deg,var(--primary),var(--fall));border-radius:2px;transition:width .3s}
.sel-cache-actions{display:flex;gap:6px}
.sel-cache-btn{display:flex;align-items:center;gap:5px;padding:5px 12px;border-radius:6px;font-size:11px;font-weight:600;cursor:pointer;transition:all .15s;border:1px solid}
.sel-cache-btn.start{background:var(--primary);color:#fff;border-color:var(--primary)}
.sel-cache-btn.start:hover{background:#3d5bd9}
.sel-cache-btn.incr{background:rgba(255,255,255,.72);color:var(--fall);border-color:var(--fall)}
.sel-cache-btn.incr:hover{background:#f0fdf4}
.sel-cache-btn.stop{background:rgba(255,255,255,.72);color:#ef4444;border-color:#ef4444}
.sel-cache-btn.stop:hover{background:#fef2f2}
.sel-cache-btn:disabled{opacity:.5;cursor:not-allowed}
.sel-cache-tip{font-size:11px;color:var(--text2);margin-top:6px}
.sel-realtime-status{background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:10px;margin-top:10px}
.realtime-header{display:flex;align-items:center;justify-content:space-between;margin-bottom:8px}
.realtime-title{font-size:12px;font-weight:600;color:var(--primary)}
.realtime-title i{margin-right:4px}
.stop-sm{padding:3px 8px;font-size:10px}
.realtime-progress{margin-bottom:8px}
.realtime-bar{height:6px;background:#e2e8f0;border-radius:3px;overflow:hidden}
.realtime-fill{height:100%;background:linear-gradient(90deg,var(--primary),#7d9bff);border-radius:3px;transition:width 0.3s}
.realtime-info{display:flex;justify-content:space-between;margin-top:4px;font-size:10px;color: #1e293b}
.realtime-pct{font-weight:600;color:var(--primary)}
.realtime-text{flex:1;text-align:right;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.realtime-stats{display:flex;gap:12px;font-size:11px;color: #1e293b}
.stat-item{display:flex;align-items:center;gap:3px}
.stat-item i{font-size:10px}
.stat-hit{color:#22c55e}
.sel-strat-toolbar{display:flex;align-items:center;gap:3px;padding:7px 12px;border-bottom:1px solid var(--border2);flex-wrap:nowrap;margin-bottom:4px}
.sel-tool-btn{padding:4px 8px;font-size:10.5px}
.sel-tool-count{font-size:10.5px;margin:0 2px}
.sel-riskmode{font-size:10.5px;padding:0 4px}
.sel-tool-btn{padding:4px 10px;border:1px solid var(--border);border-radius:12px;background:rgba(255,255,255,.72);font-size:11px;color:var(--text);cursor:pointer;transition:all .15s}
.sel-tool-btn:hover{border-color:var(--primary);color:var(--primary)}
.sel-tool-btn.active{background:var(--primary);color:#fff;border-color:var(--primary)}
.sel-tool-count{font-size:11px;color:var(--text3);margin-left:auto}
.sel-strat-list{flex:1;overflow-y:auto;padding:8px 0}
.sel-cat{margin-bottom:2px}
.sel-cat-head{display:flex;align-items:center;gap:8px;padding:8px 16px;cursor:pointer;font-size:13px;font-weight:600;color:var(--text);transition:background .1s}
.sel-cat-head:hover{background:#f8f9fc}
.sel-cat-head i{font-size:14px;color:var(--primary)}
.sel-cat-name{flex:1}.sel-cat-num{font-size:11px;color:var(--text3);font-weight:400}
.sel-strat{display:flex;align-items:center;gap:8px;padding:5px 16px 5px 36px;cursor:pointer;font-size:12px;color:var(--text);transition:all .1s}
.sel-strat:hover{background:#f0f4ff}.sel-strat.on{color:var(--primary)}.sel-strat i{font-size:12px}.sel-strat.on i{color:var(--primary)}
.sel-strat-name{font-weight:500;white-space:nowrap}
/* DM-872：历史有效性角标（偏强=绿/偏弱=红/中性=灰）。用 score-high/score-low 同一套语义，
   与 A 股「红涨绿跌」不冲突——它描述的是「策略相对基准的超额」，不是当日涨跌。 */
.sel-strat-ev{margin-left:6px;font-size:10px;line-height:1.5;padding:0 4px;border-radius:3px;
  font-variant-numeric:tabular-nums;cursor:help;white-space:nowrap}
.sel-strat-ev.ev-positive{color:var(--success);background:var(--fall-bg)}
.sel-strat-ev.ev-negative{color:var(--danger);background:var(--rise-bg)}
.sel-strat-ev.ev-neutral,.sel-strat-ev.ev-no_signal{color:var(--text3);background:var(--bg-tertiary)}
/* DM-876：场景级实证徽标（与策略角标同一套配色，尺寸更小，避免撑爆场景卡） */
.sel-scene-ev{margin-left:4px;font-size:9.5px;line-height:1.5;padding:0 3px;border-radius:3px;
  font-variant-numeric:tabular-nums;white-space:nowrap}
.sel-scene-ev.ev-positive{color:var(--success);background:var(--fall-bg)}
.sel-scene-ev.ev-negative{color:var(--danger);background:var(--rise-bg)}
.sel-adv-tab-ev{margin-left:4px;font-size:9.5px;padding:0 3px;border-radius:3px;
  font-variant-numeric:tabular-nums}
.sel-adv-tab-ev.ev-positive{color:var(--success)}
.sel-adv-tab-ev.ev-negative{color:var(--danger)}
/* DM-872：专家模式顶部口径说明（避免用户把红色角标误解成「当日跌」） */
.sel-ev-hint{display:flex;gap:6px;align-items:flex-start;margin:0 0 8px;padding:7px 9px;
  border-radius:6px;background:var(--bg-tertiary);color:var(--text2);font-size:11.5px;line-height:1.6}
.sel-ev-hint i{margin-top:2px;color:var(--primary)}
.sel-ev-hint b{color:var(--text)}
.sel-history{border-top:1px solid var(--border2);padding:10px 0}
.sel-history-head{padding:4px 16px 6px;font-size:12px;font-weight:600;color:var(--text2)}
.sel-history-item{display:flex;align-items:center;gap:8px;padding:5px 16px;cursor:pointer;font-size:11px;color:var(--text);transition:background .1s}
.sel-history-item:hover{background:#f0f4ff}
.sel-h-time{color:var(--text3);min-width:52px}.sel-h-count{color:var(--primary);font-weight:600;min-width:30px}
.sel-h-top{flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sel-main{flex:1;display:flex;flex-direction:column;overflow:hidden}
.sel-main-header{display:flex;align-items:center;justify-content:space-between;padding:12px 20px;background:rgba(255,255,255,.72);border-bottom:1px solid var(--border);flex-shrink:0;position:relative;flex-wrap:wrap}
.sel-main-title{display:flex;align-items:center;gap:8px;font-size:15px;font-weight:700;color:var(--text)}
.sel-main-title i{color:var(--primary)}
.sel-result-badge{padding:2px 10px;border-radius:10px;background:#e8f5e9;color:#00c853;font-size:12px;font-weight:700}
/* 问题5：选股结果数据时间标注 */
.sel-run-time{display:inline-flex;align-items:center;gap:4px;font-size:11px;color:var(--text2);background:rgba(77,107,254,.08);border:1px solid rgba(77,107,254,.18);border-radius:8px;padding:2px 8px;white-space:nowrap}
.sel-run-time i{font-size:10px;color:var(--primary)}
.sel-main-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap}  /* DM-115: 按钮组允许换行避免挤压 */
.sel-search{display:flex;align-items:center;gap:6px;padding:5px 10px;border:1px solid var(--border);border-radius:8px;background:#f8f9fc;transition:all .15s}
.sel-search:focus-within{border-color:var(--primary);background:rgba(255,255,255,.72);box-shadow:0 0 0 3px rgba(79,110,247,.1)}
.sel-search i{color:var(--text3);font-size:12px}
.sel-search input{border:none;outline:none;background:transparent;font-size:12px;width:140px;color:var(--text)}
.sel-action-btn{display:flex;align-items:center;gap:4px;padding:5px 12px;border:1px solid var(--border);border-radius:8px;background:rgba(255,255,255,.72);font-size:12px;color:var(--text);cursor:pointer;transition:all .15s}
.sel-action-btn:hover{border-color:var(--primary);color:var(--primary)}
.sel-action-btn:disabled{opacity:.4;cursor:not-allowed}
.sel-action-btn i{font-size:11px}
.sel-filter-bar{position:absolute;top:48px;right:14px;left:14px;z-index:55;display:flex;align-items:center;flex-wrap:wrap;gap:12px;padding:12px 14px;background:#fff;border:1px solid var(--border);border-radius:12px;box-shadow:0 12px 32px rgba(0,0,0,.16);flex-shrink:0}
.sel-filter-bar-close{position:absolute;top:6px;right:8px;font-size:11px;color:var(--text3);cursor:pointer;padding:2px 4px}
.sel-filter-bar-close:hover{color:var(--danger)}
.sel-inline-tags{max-height:90px;flex:1}
.sel-filter-on{background:rgba(220,38,38,.08)!important;border-color:#dc2626!important;color:#dc2626!important}
.sel-filter-group{display:flex;align-items:center;gap:4px}
.sel-filter-label{font-size:11px;color:var(--text3);margin-right:4px}
.sel-chip{padding:3px 10px;border:1px solid var(--border);border-radius:10px;background:rgba(255,255,255,.72);font-size:11px;color:var(--text);cursor:pointer;transition:all .15s}
.sel-chip:hover{border-color:var(--primary)}.sel-chip.active{background:var(--primary);color:#fff;border-color:var(--primary)}
/* P0-1 排雷开关 */
.sel-riskmode{display:flex;align-items:center;gap:4px;margin-left:6px;padding:3px 9px;border-radius:10px;cursor:pointer;font-size:11px;color:var(--text3);border:1px solid var(--border);background:rgba(255,255,255,.72);user-select:none}
.sel-riskmode.on{color:#16a34a;border-color:#16a34a;background:rgba(22,163,74,.1)}
.sel-riskmode .fa-shield-halved{color:#16a34a}
.sel-riskmode .fa-shield-halved.off{color:var(--text3)}
/* P0-3 行情条件筛选 */
.sel-cond-group{display:flex;align-items:center;gap:3px}
.sel-cond-input{width:64px;padding:2px 6px;border:1px solid var(--border);border-radius:8px;font-size:11px;color:var(--text);background:rgba(255,255,255,.8)}
.sel-cond-input:focus{outline:none;border-color:var(--primary)}
.sel-cond-sep{color:var(--text3);font-size:11px}
.sel-filter-info{font-size:11px;color:var(--text3);margin-left:auto}
/* P1-4 行业列与过滤 */
.col-industry{max-width:110px}
.sel-industry{font-size:10.5px;color:var(--text2);background:rgba(14,165,233,.08);padding:1px 6px;border-radius:6px;white-space:nowrap}
.sel-industry-input{width:84px}
/* P2 自动刷新开关 */
.sel-auto-refresh{display:flex;align-items:center;gap:4px;margin-left:4px;padding:3px 8px;border-radius:10px;cursor:pointer;font-size:11px;color:var(--text3);border:1px solid var(--border);background:rgba(255,255,255,.72);user-select:none}
.sel-auto-refresh.on{color:#0ea5e9;border-color:#0ea5e9;background:rgba(14,165,233,.1)}
.sel-auto-refresh .fa-sync-alt{font-size:10px}
.sel-table-wrap{flex:1;overflow:auto;min-height:0;padding:0 8px}

/* P1-3 多周期切换 */
.sel-period-group{display:flex;gap:2px;margin-right:4px}
.sel-period-btn{padding:3px 8px;border:1px solid var(--border);border-radius:8px 0 0 8px;background:rgba(255,255,255,.72);font-size:11px;color:var(--text);cursor:pointer}
.sel-period-btn + .sel-period-btn{border-radius:0;border-left:none}
.sel-period-btn:last-child{border-radius:0 8px 8px 0}
.sel-period-btn.active{background:linear-gradient(135deg,#0ea5e9,#6366f1);color:#fff;border-color:transparent}

/* P1-1 方案条 */
.sel-plan-bar{display:flex;align-items:center;flex-wrap:wrap;gap:6px;padding:6px 12px}
.sel-plan-list{display:flex;flex-wrap:wrap;gap:5px;flex:1;min-width:0}
.sel-plan-item{display:flex;align-items:center;gap:4px;font-size:10.5px;color:#0e7490;background:rgba(14,165,233,.1);border:1px solid rgba(14,165,233,.25);padding:2px 8px;border-radius:8px;cursor:pointer}
.sel-plan-item:hover{border-color:#0ea5e9}
.sel-plan-item i.fa-bookmark{font-size:9px}
.sel-plan-del{font-size:9px;color:var(--text3);cursor:pointer}
.sel-plan-del:hover{color:#dc2626}
.sel-plan-err,.sel-strat-err,.sel-cache-err,.sel-flow-err{display:inline-flex;align-items:center;gap:5px;font-size:10.5px;color:#b45309;background:rgba(245,158,11,.12);border:1px solid rgba(245,158,11,.35);padding:2px 8px;border-radius:8px;cursor:pointer}
.sel-plan-err:hover,.sel-strat-err:hover,.sel-cache-err:hover,.sel-flow-err:hover{border-color:#f59e0b;background:rgba(245,158,11,.2)}
/* M35：策略列表错误 chip 在浮层 body 内左对齐；缓存状态错误 chip 在侧栏标题下 */
.sel-strat-err{margin:6px 12px 0;align-self:flex-start}
.sel-cache-err{margin:6px 12px 0;align-self:flex-start}
/* M75：缓存进度轮询失败 chip（`.sel-cache-section` 块内，非点击项） */
.sel-cache-pollerr{display:inline-flex;align-items:center;gap:5px;font-size:10.5px;color:#b45309;background:rgba(245,158,11,.12);border:1px solid rgba(245,158,11,.35);padding:2px 8px;border-radius:8px;margin-top:6px}
/* M69：结果区「选股未完整结束」失败条（流缺 [DONE] / 后端 error）——flex 列内左对齐、不被压缩 */
.sel-flow-err{margin:10px 16px 0;align-self:flex-start;flex-shrink:0}
.sel-plan-save{display:flex;gap:4px;align-items:center}
.sel-plan-input{width:110px;padding:3px 8px;border:1px solid var(--border);border-radius:8px;font-size:11px}
.sel-plan-ok{padding:3px 10px;border:none;border-radius:8px;background:#0ea5e9;color:#fff;font-size:11px;cursor:pointer}
.sel-plan-cancel{padding:3px 8px;border:none;background:none;color:var(--text3);cursor:pointer}

/* P1-5 策略回测按钮与面板 */
.sel-bt-validate{background:linear-gradient(135deg,#0d9488,#0ea5e9);color:#fff;border:none}
.sel-bt-validate:hover:not(:disabled){box-shadow:0 4px 10px rgba(13,148,136,.4);transform:translateY(-1px)}
.sel-sbt-mask{position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:3000;display:flex;align-items:center;justify-content:center}
.sel-sbt-panel{width:min(560px,92vw);max-height:86vh;background:var(--bg,#fff);border-radius:14px;box-shadow:0 20px 60px rgba(0,0,0,.3);display:flex;flex-direction:column;overflow:hidden;animation:selDrawerIn .2s ease}
.sel-sbt-head{display:flex;align-items:center;justify-content:space-between;padding:14px 18px;border-bottom:1px solid var(--border);background:linear-gradient(135deg,rgba(13,148,136,.1),rgba(14,165,233,.08))}
.sel-sbt-title{font-size:13.5px;font-weight:600;color:var(--text);display:flex;align-items:center;gap:7px}
.sel-sbt-title i{color:#0d9488}
.sel-sbt-close{background:none;border:none;color:var(--text3);font-size:15px;cursor:pointer}
.sel-sbt-form{display:flex;gap:8px;padding:14px 18px;flex-wrap:wrap}
.sel-sbt-select{padding:7px 10px;border:1px solid var(--border);border-radius:10px;font-size:12px;color:var(--text);background:rgba(255,255,255,.85);flex:1;min-width:140px}
.sel-sbt-run{padding:7px 16px;border:none;border-radius:10px;background:linear-gradient(135deg,#0d9488,#0ea5e9);color:#fff;font-size:12px;cursor:pointer;font-weight:500}
.sel-sbt-run:disabled{opacity:.5}
.sel-sbt-result{padding:4px 18px 18px;overflow:auto}
.sel-sbt-note{font-size:10.5px;color:var(--text3);margin-bottom:10px;line-height:1.5}
.sel-sbt-grid{display:grid;grid-template-columns:repeat(3,1fr);gap:8px;margin-bottom:12px}
.sel-sbt-cell{background:rgba(0,0,0,.03);border:1px solid var(--border);border-radius:10px;padding:9px;text-align:center;display:flex;flex-direction:column;gap:3px}
.sel-sbt-cell span{font-size:10px;color:var(--text3)}
.sel-sbt-cell b{font-size:15px;color:var(--text)}
.sel-sbt-dist{background:rgba(0,0,0,.02);border-radius:10px;padding:10px 12px}
.sel-sbt-dist-title{font-size:11px;color:var(--text2);margin-bottom:8px;font-weight:500}
.sel-sbt-bar{display:flex;align-items:center;gap:8px;margin-bottom:5px}
.sel-sbt-bar-label{font-size:10px;color:var(--text3);width:52px;text-align:right}
.sel-sbt-bar-track{flex:1;height:8px;background:rgba(0,0,0,.06);border-radius:4px;overflow:hidden}
.sel-sbt-bar-fill{height:100%;background:linear-gradient(90deg,#0ea5e9,#6366f1);border-radius:4px}
.sel-sbt-bar-cnt{font-size:10px;color:var(--text2);width:28px}
.sel-sbt-tip{font-size:10.5px;color:var(--text3);margin-top:10px;line-height:1.6}
.sel-sbt-tip i{color:#0d9488}
.sel-sbt-err{color:#dc2626;font-size:12px;padding:10px 18px}

.sel-nl-box{margin:8px 12px;border:1px solid rgba(99,102,241,.3);border-radius:12px;background:linear-gradient(135deg,rgba(99,102,241,.08),rgba(236,72,153,.04));overflow:hidden}
.sel-nl-head{display:flex;align-items:center;gap:7px;padding:9px 12px;cursor:pointer;font-size:12.5px;font-weight:600;color:var(--text)}
.sel-nl-head i.fa-comment-dots{color:#8b5cf6}
.sel-nl-hint{font-size:10px;font-weight:400;color:var(--text3);margin-left:auto}
.sel-nl-arrow{color:var(--text3);font-size:10px}
.sel-nl-body{padding:0 12px 12px}
.sel-nl-input-row{display:flex;gap:6px}
.sel-nl-input{flex:1;padding:7px 10px;border:1px solid var(--border);border-radius:10px;font-size:12px;color:var(--text);background:rgba(255,255,255,.85)}
.sel-nl-input:focus{outline:none;border-color:#8b5cf6}
.sel-nl-btn{width:34px;border:none;border-radius:10px;background:linear-gradient(135deg,#8b5cf6,#6366f1);color:#fff;cursor:pointer}
.sel-nl-btn:hover:not(:disabled){box-shadow:0 2px 8px rgba(139,92,246,.4)}
.sel-nl-btn:disabled{opacity:.5}
.sel-nl-examples{display:flex;flex-wrap:wrap;gap:5px;margin-top:7px}
.sel-nl-example{font-size:10px;color:var(--text3);border:1px dashed var(--border);padding:2px 7px;border-radius:8px;cursor:pointer}
.sel-nl-example:hover{color:#8b5cf6;border-color:#8b5cf6}
.sel-nl-result{margin-top:9px;padding:9px 11px;border-radius:10px;background:rgba(255,255,255,.75);border:1px solid var(--border)}
.sel-nl-note{font-size:11px;color:var(--text2);line-height:1.5;margin-bottom:6px}
.sel-nl-note i{color:#8b5cf6}
.sel-nl-strats{display:flex;flex-wrap:wrap;gap:5px;margin-bottom:6px}
.sel-nl-strat{font-size:10.5px;color:#6d28d9;background:rgba(139,92,246,.12);padding:2px 8px;border-radius:8px;font-weight:500}
.sel-nl-cond{font-size:10.5px;color:var(--text3);margin-bottom:7px}
.sel-nl-cond i{color:#8b5cf6}
.sel-nl-exec{width:100%;padding:7px;border:none;border-radius:9px;background:linear-gradient(135deg,#8b5cf6,#6366f1);color:#fff;font-size:12px;cursor:pointer;font-weight:500}
.sel-nl-exec:hover:not(:disabled){box-shadow:0 3px 10px rgba(139,92,246,.4)}
.sel-nl-exec:disabled{opacity:.5}
.sel-nl-err{font-size:11px;color:#dc2626;margin-top:7px}

.sel-ai-btn{background:linear-gradient(135deg,#6366f1,#8b5cf6);color:#fff;border:none}
.sel-ai-btn:hover:not(:disabled){background:linear-gradient(135deg,#4f46e5,#7c3aed);transform:translateY(-1px);box-shadow:0 4px 10px rgba(99,102,241,.4)}
.sel-ai-panel{margin:8px 12px;padding:12px 14px;border:1px solid rgba(99,102,241,.35);border-radius:12px;background:linear-gradient(135deg,rgba(99,102,241,.07),rgba(139,92,246,.05))}
.sel-ai-head{display:flex;align-items:center;gap:10px;margin-bottom:8px}
.sel-ai-title{font-size:13px;font-weight:600;color:var(--text);display:flex;align-items:center;gap:6px}
.sel-ai-title i{color:#6366f1}
.sel-ai-cand{font-size:11px;color:var(--text3);background:rgba(99,102,241,.12);padding:2px 8px;border-radius:8px}
.sel-ai-status{font-size:11px;color:#6366f1;margin-left:auto;display:flex;align-items:center;gap:5px}
.sel-ai-close{margin-left:auto;background:none;border:none;color:var(--text3);cursor:pointer;font-size:13px;padding:2px 6px}
.sel-ai-close:hover{color:var(--text)}
.sel-ai-cand-row{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}
.sel-ai-cand-item{font-size:11px;color:var(--text2);background:rgba(255,255,255,.7);border:1px solid var(--border);padding:2px 8px;border-radius:8px}
.sel-ai-cand-item em{font-style:normal;font-weight:600;margin-left:3px}
.sel-ai-thinking{font-size:11px;color:var(--text3);background:rgba(0,0,0,.04);border-left:3px solid #a5b4fc;padding:6px 10px;border-radius:0 8px 8px 0;margin-bottom:8px;line-height:1.6;max-height:70px;overflow:auto}
.sel-ai-think-label{color:#6366f1;font-weight:600;margin-right:6px}
.sel-ai-content{font-size:12.5px;line-height:1.75;color:var(--text);max-height:380px;overflow:auto}
.sel-ai-content ol{padding-left:20px;margin:6px 0}
.sel-ai-content ol li{margin:5px 0}
.sel-ai-content p{margin:6px 0}
.sel-ai-content h3,.sel-ai-content h4{font-size:13px;margin:10px 0 4px;color:var(--text)}
.sel-ai-content strong{color:#4f46e5}
.sel-ai-wait{color:#6366f1;font-size:12.5px;display:flex;align-items:center;gap:8px;padding:12px 0}
.sel-ai-err{color:#dc2626;font-size:12.5px;padding:8px 0}

/* P2 勾选与回测操作条 */
.col-check{width:30px;text-align:center}
.sel-row input[type=checkbox],.sel-table thead input[type=checkbox]{accent-color:var(--primary);cursor:pointer;width:13px;height:13px}
.selrowsel{background:rgba(99,102,241,.08) !important}
.sel-bt-bar{display:flex;align-items:center;gap:10px;padding:8px 16px;border-top:1px solid var(--border);background:rgba(255,255,255,.6)}
.sel-bt-count{font-size:12px;color:var(--text2)}
.sel-bt-count b{color:#6366f1}
.sel-bt-btn{background:linear-gradient(135deg,#0ea5e9,#6366f1);color:#fff;border:none}
.sel-bt-btn:hover:not(:disabled){box-shadow:0 4px 10px rgba(14,165,233,.4);transform:translateY(-1px)}

/* P1-2 资料抽屉 */
.sel-drawer-mask{position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:3000;display:flex;justify-content:flex-end}
.sel-drawer{width:min(430px,92vw);height:100%;background:var(--bg,#fff);box-shadow:-8px 0 30px rgba(0,0,0,.2);display:flex;flex-direction:column;animation:selDrawerIn .22s ease}
@keyframes selDrawerIn{from{transform:translateX(40px);opacity:0}to{transform:none;opacity:1}}
.sel-drawer-head{display:flex;align-items:center;justify-content:space-between;padding:14px 16px;border-bottom:1px solid var(--border);background:linear-gradient(135deg,rgba(99,102,241,.08),transparent)}
.sel-drawer-title{display:flex;align-items:center;gap:8px;font-size:14px;font-weight:600;color:var(--text)}
.sel-drawer-title i{color:#6366f1}
.sel-drawer-code{font-size:11px;color:var(--text3)}
.sel-drawer-price{font-size:12px;font-weight:600;margin-left:4px}
.sel-drawer-close{background:none;border:none;color:var(--text3);font-size:15px;cursor:pointer;padding:4px 8px}
.sel-drawer-close:hover{color:var(--text)}
.sel-drawer-body{flex:1;overflow:auto;padding:12px 16px 24px}
.sel-drawer-loading{display:flex;align-items:center;gap:8px;color:var(--text3);font-size:12.5px;padding:30px 0;justify-content:center}
.sel-drawer-section{margin-bottom:16px}
.sel-drawer-section-title{font-size:12.5px;font-weight:600;color:var(--text);display:flex;align-items:center;gap:6px;margin-bottom:8px}
.sel-drawer-section-title i{color:#6366f1;font-size:11px}
.sel-drawer-sub{font-size:10.5px;color:var(--text3);font-weight:400}
.sel-drawer-quote{display:grid;grid-template-columns:1fr 1fr 1fr;gap:6px}
.sel-dq-item{background:rgba(0,0,0,.03);border:1px solid var(--border);border-radius:8px;padding:6px 8px;display:flex;flex-direction:column;gap:2px}
.sel-dq-item span{font-size:10px;color:var(--text3)}
.sel-dq-item b{font-size:12.5px;color:var(--text)}
.sel-drawer-na{font-size:11.5px;color:var(--text3);padding:6px 0}
.sel-drawer-cf-main{display:flex;align-items:center;gap:8px;padding:8px 10px;border-radius:8px;background:rgba(0,0,0,.03);margin-bottom:8px;font-size:12.5px}
.sel-cf-label{color:var(--text2)}
.sel-cf-val{font-weight:700;font-size:14px}
.sel-cf-pct{color:var(--text3);font-size:11px}
.sel-cf-grid{display:grid;grid-template-columns:1fr 1fr;gap:6px}
.sel-cf-item{background:rgba(0,0,0,.03);border-radius:8px;padding:6px 10px;display:flex;justify-content:space-between;font-size:11.5px}
.sel-cf-item span{color:var(--text3)}
.sel-cf-item b{color:var(--text)}
.sel-drawer-cf-5d{font-size:11.5px;color:var(--text2);margin-top:8px}
.sel-drawer-news{display:flex;flex-direction:column;gap:6px}
.sel-drawer-news-item{display:flex;flex-direction:column;gap:2px;padding:7px 10px;border-radius:8px;background:rgba(0,0,0,.03);border:1px solid var(--border);text-decoration:none;transition:all .15s}
.sel-drawer-news-item:hover{border-color:#6366f1;background:rgba(99,102,241,.06)}
.sel-news-time{font-size:10px;color:var(--text3)}
.sel-news-title{font-size:12px;color:var(--text);line-height:1.5;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}

/* P2 回测对比面板 */
.sel-bt-mask{position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:3000;display:flex;align-items:center;justify-content:center}
.sel-bt-panel{width:min(760px,94vw);max-height:86vh;background:var(--bg,#fff);border-radius:14px;box-shadow:0 20px 60px rgba(0,0,0,.3);display:flex;flex-direction:column;overflow:hidden;animation:selDrawerIn .2s ease}
.sel-bt-head{display:flex;align-items:center;justify-content:space-between;padding:14px 18px;border-bottom:1px solid var(--border);background:linear-gradient(135deg,rgba(14,165,233,.1),rgba(99,102,241,.08))}
.sel-bt-title{font-size:13.5px;font-weight:600;color:var(--text);display:flex;align-items:center;gap:7px}
.sel-bt-title i{color:#0ea5e9}
.sel-bt-close{background:none;border:none;color:var(--text3);font-size:15px;cursor:pointer}
.sel-bt-close:hover{color:var(--text)}
.sel-bt-loading{display:flex;align-items:center;gap:8px;justify-content:center;padding:40px 0;color:#0ea5e9;font-size:13px}
/* T272：请求失败块（替代「伪结果行」）—— 失败不渲表格/scope/note，只给原因与（可重试时）重试 */
.sel-bt-fail{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;gap:10px;padding:34px 22px;color:#dc2626}
.sel-bt-fail>i{font-size:22px}
.sel-bt-fail-msg{font-size:12.5px;line-height:1.7;text-align:center;color:var(--text2);word-break:break-word}
.sel-bt-fail-retry{display:inline-flex;align-items:center;gap:6px;background:linear-gradient(135deg,#0ea5e9,#6366f1);color:#fff;border:none;border-radius:8px;padding:7px 14px;font-size:12px;cursor:pointer}
.sel-bt-fail-retry:hover{box-shadow:0 4px 10px rgba(14,165,233,.35)}
.sel-bt-table-wrap{flex:1;overflow:auto;padding:12px 16px}
.sel-bt-table{width:100%;border-collapse:collapse;font-size:12px}
.sel-bt-table th{font-size:11px;color:var(--text3);font-weight:500;text-align:right;padding:7px 8px;border-bottom:1px solid var(--border);white-space:nowrap}
.sel-bt-table th:first-child,.sel-bt-table td:first-child{text-align:left}
.sel-bt-table td{padding:9px 8px;text-align:right;border-bottom:1px solid rgba(0,0,0,.05);color:var(--text);white-space:nowrap}
.sel-bt-stock{font-weight:600;display:flex;align-items:center;gap:6px}
.sel-bt-code{font-size:10px;color:var(--text3);font-weight:400}
.sel-bt-best{color:#4f46e5;font-weight:500}
/* T152：建议停用角标（后端 registry.RECOMMENDED_DISABLED 单一真相源；纯前端条件渲染，可逆） */
.sel-bt-dep{font-size:9px;font-weight:700;color:#b45309;background:rgba(217,119,6,.14);border:1px solid rgba(217,119,6,.35);border-radius:5px;padding:0 4px;margin-left:5px;cursor:help;white-space:nowrap}
.sel-bt-err{color:#dc2626;text-align:left !important}
/* T266：候选范围披露行（窄屏必须换行，防 nowrap 溢出） */
.sel-bt-scope{display:flex;flex-wrap:wrap;align-items:center;gap:6px;font-size:11px;color:var(--text2);padding:8px 2px 0;border-top:1px solid var(--border);margin-top:8px}
.sel-bt-scope-k{color:var(--text3);flex:0 0 auto}
.sel-bt-scope-v{color:var(--text);word-break:break-word}
.sel-bt-scope-ex{flex:0 0 auto;font-size:10px;padding:1px 6px;border-radius:3px;background:rgba(240,160,60,.14);color:#e0a04a;cursor:help;white-space:normal}
.sel-bt-note{font-size:10.5px;color:var(--text3);padding:8px 2px 2px;line-height:1.6}
.sel-bt-empty{text-align:center;color:var(--text3);padding:40px 0}


/* P0-3 策略命中概览卡片 */
.sel-overview {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  padding: 8px 12px 2px;
}
.sel-ov-card {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  background: rgba(255,255,255,.8);
  border: 1px solid var(--border);
  border-radius: 8px;
  box-shadow: 0 1px 4px rgba(0,0,0,.05);
  font-size: 11px;
  transition: all .15s;
}
.sel-ov-card:hover { transform: translateY(-1px); box-shadow: 0 3px 8px rgba(0,0,0,.1); border-color: var(--primary); }
.sel-ov-cat {
  font-size: 9px;
  padding: 1px 5px;
  border-radius: 3px;
  background: var(--bg);
  color: var(--text3);
  white-space: nowrap;
}
.sel-ov-name { font-weight: 600; color: var(--text); white-space: nowrap; }
.sel-ov-count { color: var(--text2); }
.sel-ov-score { font-weight: 700; font-family: Consolas, monospace; }
.sel-ov-score.ov-high { color: #ef4444; }
.sel-ov-score.ov-mid { color: #f59e0b; }
.sel-ov-score.ov-low { color: #22c55e; }
.sel-ov-dir { font-size: 10px; font-weight: 600; }
.sel-ov-dir.up { color: #ef4444; }
.sel-ov-dir.dn { color: #22c55e; }
.sel-table{width:100%;border-collapse:collapse;font-size:13px;table-layout:auto;min-width:1000px}
.sel-table thead{position:sticky;top:0;z-index:2}
.sel-table th{padding:10px 12px;background:#f4f6fa;font-weight:600;color:var(--text);text-align:center;border-bottom:2px solid var(--border);white-space:nowrap;font-size:12px}
.sel-table td{padding:9px 12px;border-bottom:1px solid #f4f6fa;text-align:center}
.sel-row{cursor:pointer;transition:background .1s}.sel-row:hover{background:#f0f4ff}.selrowhit{background:#fafbfe}
.col-rank{width:36px;text-align:center}
.col-code{font-family:'SF Mono',Consolas,monospace;font-weight:600;color:#2d5be3;white-space:nowrap;text-align:center}
.col-name{font-weight:500;white-space:nowrap;max-width:120px;overflow:hidden;text-overflow:ellipsis;text-align:center}
.col-num{text-align:center;font-variant-numeric:tabular-nums;white-space:nowrap}
.col-signal{text-align:center;white-space:nowrap}
.col-date{text-align:center;white-space:nowrap}
.col-strat{min-width:120px;max-width:240px;text-align:center}
.col-act{text-align:center;white-space:nowrap}
.up{color:#ef4444;font-weight:600}.dn{color:#10b981;font-weight:600}
.sel-rank{display:inline-flex;align-items:center;justify-content:center;width:22px;height:22px;border-radius:6px;font-size:11px;font-weight:800}
.rk0{background:linear-gradient(135deg,#ffd700,#ffb300);color:#fff}
.rk1{background:linear-gradient(135deg,#c0c0c0,#a0a0a0);color:#fff}
.rk2{background:linear-gradient(135deg,#cd7f32,#b8690e);color:#fff}
.sel-rank-n{font-size:11px;color:var(--text3)}
.sel-score{display:inline-block;padding:2px 10px;border-radius:10px;font-weight:700;font-size:12px}
.sc-hi{background:#e8f5e9;color:#00c853}.sc-md{background:#fff8e1;color:#ff8f00}.sc-lo{background:#ffebee;color:#ef4444}
.sel-signal{display:inline-block;padding:2px 10px;border-radius:10px;font-size:11px;font-weight:600;background:#e8f5e9;color:#00c853}
.col-date{text-align:center;white-space:nowrap}
.sel-date-badge{display:inline-block;padding:2px 8px;border-radius:4px;font-size:11px;font-weight:500;font-family:'SF Mono',Consolas,monospace}
.date-fresh{background:#dcfce7;color:#16a34a}
.date-recent{background:#fef3c7;color:#d97706}
.date-old{background:#fee2e2;color:#dc2626}
.sel-strat-pill{display:inline-block;padding:1px 7px;border-radius:4px;font-size:11px;background:#eef2ff;color:var(--primary);margin-right:3px}
.sel-strat-more{font-size:11px;color:var(--text3)}
.sel-icon-btn{width:28px;height:28px;border:1px solid var(--border);border-radius:6px;background:rgba(255,255,255,.72);cursor:pointer;color:var(--text3);display:inline-flex;align-items:center;justify-content:center;transition:all .15s;margin:0 2px}
.sel-icon-btn:hover{border-color:var(--primary);color:var(--primary)}
.sel-empty{flex:1;display:flex;flex-direction:column;align-items:center;justify-content:center;color:var(--text3)}
.sel-empty-icon{width:72px;height:72px;border-radius:50%;background:#f4f6fa;display:flex;align-items:center;justify-content:center;margin-bottom:16px}
.sel-empty-icon i{font-size:28px;color:#d0d0da}
.sel-empty-title{font-size:15px;font-weight:600;color:var(--text);margin-bottom:4px}
.sel-empty-sub{font-size:12px;color:var(--text3)}

/* DM-115：选股选项左栏固定面板（左右布局；替换原悬浮卡片） */
.sel-float-panel.sel-inline { position: static; width: auto; max-width: none; max-height: none; margin: 8px 10px; background: #fff; border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 2px 8px rgba(15,23,42,.06); display: flex; flex-direction: column; overflow: hidden; }
.sel-float-head { display: flex; align-items: center; gap: 8px; padding: 9px 12px; border-bottom: 1px solid var(--border2); background: linear-gradient(135deg, #f8f9ff, #eef2ff); }
.sel-float-head .sel-mode-select { flex: 1; min-width: 0; }
.sel-float-head .sel-run-btn { flex-shrink: 0; }
.sel-float-title { font-size: 13px; font-weight: 700; color: var(--text); flex: 1; display: flex; align-items: center; gap: 6px; }
.sel-float-title i { color: var(--primary); }
.sel-float-count { background: rgba(79,110,247,.15); color: var(--primary); border-radius: 999px; padding: 0 7px; font-size: 10px; font-weight: 700; }
.sel-float-body { padding: 10px 12px; overflow-y: auto; flex: 1; display: flex; flex-direction: column; gap: 10px; }
/* 面板内工具栏换行适配（窄宽度下不挤爆） */
.sel-float-body .sel-strat-toolbar { flex-wrap: wrap; padding: 0; border-bottom: none; margin-bottom: 0; gap: 5px; }
/* ── 2026-08-25 重构：新手/进阶/专家 模式 + 场景卡片（已移入悬浮面板 DM-100） ── */
/* 侧边栏模式/周期下拉（2026-08-25 收纳为选项） */
.sel-mode-select, .sel-period-select {
  padding: 4px 8px; border-radius: 6px; border: 1px solid var(--border);
  background: #fff; color: var(--text); font-size: 11px; font-weight: 600; cursor: pointer; outline: none;
  max-width: 100%;
}
.sel-mode-select { min-width: 105px; flex-shrink: 0; }  /* DM-115: header 行右侧不再 flex:1，避免被按钮组挤成竖条 */
.sel-period-select { width: 64px; flex-shrink: 0; padding: 3px 4px; font-size: 10.5px; }
.sel-mode-select:focus, .sel-period-select:focus { border-color: rgba(79,110,247,.5); }
.sel-mode-bar { display: flex; gap: 6px; }
.sel-mode-btn { flex: 1; padding: 7px 4px; border-radius: 8px; border: 1px solid var(--border); background: #fff; color: var(--text2); font-size: 12px; font-weight: 600; cursor: pointer; transition: all .15s; }
.sel-mode-btn:hover { border-color: rgba(79,110,247,.4); color: var(--primary); }
.sel-mode-btn.on { background: linear-gradient(135deg, rgba(79,110,247,.14), rgba(124,58,237,.1)); color: var(--primary); border-color: rgba(79,110,247,.3); font-weight: 700; }
.sel-scenes { display: flex; flex-wrap: wrap; gap: 6px; }
.sel-scene-card { display: inline-flex; align-items: center; gap: 6px; padding: 6px 12px; background: #fff; border: 1px solid var(--border); border-radius: 999px; cursor: pointer; transition: all .15s; font-size: 12px; }
.sel-scene-card:hover { border-color: rgba(79,110,247,.45); box-shadow: 0 2px 8px rgba(79,110,247,.1); transform: translateY(-1px); }
.sel-scene-card.sel { border-color: rgba(79,110,247,.6); background: linear-gradient(135deg, rgba(79,110,247,.14), rgba(124,58,237,.1)); font-weight: 700; }
.sel-scene-icon { font-size: 12px; width: 14px; text-align: center; color: var(--primary); }
.sel-scene-card:nth-child(1) .sel-scene-icon { color: #16a34a; }
.sel-scene-card:nth-child(2) .sel-scene-icon { color: #dc2626; }
.sel-scene-card:nth-child(3) .sel-scene-icon { color: #d97706; }
.sel-scene-card:nth-child(4) .sel-scene-icon { color: #4f6ef7; }
.sel-scene-card:nth-child(5) .sel-scene-icon { color: #7c3aed; }
.sel-scene-name { font-weight: 600; color: var(--text); }
.sel-scene-count { font-size: 10px; font-weight: 700; color: var(--text3); background: #eef0f4; border-radius: 999px; padding: 0 6px; }
.sel-scene-card.sel .sel-scene-count { background: rgba(79,110,247,.15); color: var(--primary); }
/* 工具箱（问财+缓存合并折叠） */
.sel-tools { border-bottom: 1px solid var(--border); }
.sel-tools-head { display: flex; align-items: center; gap: 6px; padding: 9px 14px; cursor: pointer; font-size: 12px; font-weight: 600; color: var(--text); }
.sel-tools-head:hover { background: rgba(79,110,247,.04); }
.sel-tools-head i:first-child { color: var(--primary); font-size: 12px; }
.sel-tools-hint { font-size: 10px; color: var(--text3); font-weight: 400; }
.sel-tools-body { padding: 0 12px 10px; display: flex; flex-direction: column; gap: 8px; }
.sel-adv { display: flex; flex-direction: column; gap: 8px; }
.sel-adv-tabs { display: flex; flex-wrap: wrap; gap: 4px; }
.sel-adv-tab { padding: 5px 10px; border-radius: 999px; border: 1px solid var(--border); background: #fff; color: var(--text2); font-size: 11px; font-weight: 600; cursor: pointer; transition: all .15s; }
.sel-adv-tab.on { background: var(--primary); color: #fff; border-color: var(--primary); }
.sel-adv-body { display: flex; flex-direction: column; gap: 8px; }
.sel-adv-strats { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 5px; }
.sel-adv-strat { display: flex; align-items: center; gap: 6px; padding: 5px 8px; background: #fff; border: 1px solid var(--border); border-radius: 8px; font-size: 11px; cursor: pointer; }
.sel-adv-strat:hover { border-color: rgba(79,110,247,.4); }
.sel-adv-strat input { width: 13px; height: 13px; }
.sel-adv-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--primary); flex-shrink: 0; }
.sel-adv-name { font-weight: 600; color: var(--text); flex-shrink: 0; }
.sel-adv-desc { font-size: 9.5px; color: var(--text3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.sel-adv-run { padding: 5px 12px; border-radius: 8px; border: none; background: linear-gradient(135deg, #4f6ef7, #7c3aed); color: #fff; font-size: 11.5px; font-weight: 600; cursor: pointer; width: fit-content; }
.sel-adv-run:disabled { opacity: .5; cursor: not-allowed; }
.sel-expert-hint { font-size: 10px; color: var(--text3); text-align: center; padding: 8px; }
</style>

<!-- 选股结果右键菜单全局样式（Teleport 到 body，不继承 scoped → 必须放非 scoped 块） -->
<style>
.sel-ctx-menu { position: fixed; z-index: 9999; background: #fff; backdrop-filter: blur(16px); border: 1px solid #e6e9f2; border-radius: 10px; box-shadow: 0 8px 24px rgba(0,0,0,.12); padding: 4px 0; min-width: 150px; }
.sel-ctx-menu .ctx-item { padding: 6px 14px; font-size: 12px; cursor: pointer; display: flex; align-items: center; gap: 8px; color: #1e293b; }
.sel-ctx-menu .ctx-item:hover { background: rgba(77,107,254,.08); color: #4d6bfe; }
.sel-ctx-menu .ctx-item i { width: 16px; text-align: center; color: #1e293b; }
.sel-ctx-menu .ctx-divider { height: 1px; background: #e6e9f2; margin: 4px 0; }

/* DM-111：缓存摘要并入标题行 */
.sel-cache-mini { display: inline-flex; align-items: center; gap: 4px; font-size: 10.5px; color: var(--text3); background: rgba(77,107,254,.08); border: 1px solid rgba(77,107,254,.15); border-radius: 999px; padding: 2px 9px; cursor: pointer; white-space: nowrap; font-variant-numeric: tabular-nums; transition: all .15s; }
.sel-cache-mini:hover { color: var(--primary); border-color: var(--primary); }
.sel-cache-mini.on { background: rgba(77,107,254,.15); color: var(--primary); }
/* DM-111：行业/爆火多选悬浮筛选 */
.sel-pop-wrap { position: relative; }
.sel-filter-badge { display: inline-flex; align-items: center; justify-content: center; min-width: 15px; height: 15px; background: #dc2626; color: #fff; border-radius: 999px; font-size: 9.5px; padding: 0 4px; margin-left: 3px; font-weight: 700; }
.sel-filter-pop { position: absolute; top: calc(100% + 6px); left: 0; z-index: 60; background: #fff; border: 1px solid var(--border); border-radius: 10px; box-shadow: 0 10px 30px rgba(0,0,0,.14); padding: 10px; min-width: 260px; max-width: 360px; }
.sel-pop-sec { margin-bottom: 10px; }
.sel-pop-title { font-size: 10.5px; font-weight: 600; color: var(--text2); margin-bottom: 6px; }
.sel-pop-tags { display: flex; flex-wrap: wrap; gap: 5px; max-height: 120px; overflow-y: auto; }
.sel-pop-tag { font-size: 10.5px; padding: 3px 9px; border-radius: 999px; border: 1px solid var(--border); background: #fff; color: var(--text2); cursor: pointer; transition: all .12s; }
.sel-pop-tag:hover { border-color: var(--primary); color: var(--primary); }
.sel-pop-tag.on { background: rgba(77,107,254,.12); border-color: var(--primary); color: var(--primary); font-weight: 600; }
.sel-pop-empty { font-size: 11px; color: var(--text3); padding: 6px 0; }
.sel-pop-foot { display: flex; justify-content: flex-end; border-top: 1px solid var(--border); padding-top: 8px; }
</style>
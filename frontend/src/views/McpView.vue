<template>
  <div class="mcp-page">
    <!-- ═══ 上：页头 ═══ -->
    <header class="top">
      <div class="top-l">
        <div class="badge"><AppIcon name="mcp" :size="26" /></div>
        <div class="top-txt">
          <h1>MCP 服务</h1>
          <p>让 AI 直接调用本系统的行情、策略、选股与分析能力</p>
        </div>
      </div>
      <div class="top-r">
        <span v-if="barNote" class="pill" :class="ready ? 'ok' : 'warn'">
          <i class="dot"></i>{{ barNote }}
        </span>
        <button class="ib" @click="load" :disabled="loading">
          <i class="fas fa-rotate" :class="{ spin: loading }"></i> 刷新
        </button>
      </div>
    </header>

    <div v-if="loading && !status" class="box"><i class="fas fa-circle-notch spin"></i> 读取中…</div>
    <div v-else-if="err" class="box bad">
      <i class="fas fa-exclamation-triangle"></i> {{ err }}
      <button class="lnk" @click="load">重试</button>
    </div>

    <!-- ═══ 中：左栏 + 右栏 ═══ -->
    <div v-else-if="status" class="cols">
      <!-- ─── 左栏 300px ─── -->
      <aside class="side">
        <div class="st">
          <div class="st-t">连接状态</div>
          <div class="st-i" :class="cur.defined ? 'ok' : 'bad'">
            <i class="fas" :class="cur.defined ? 'fa-circle-check' : 'fa-circle-xmark'"></i>
            <div><b>服务注册</b><em>{{ cur.defined ? 'mcp.json 已配置' : '未找到配置' }}</em></div>
          </div>
          <div class="st-i" :class="cur.approved ? 'ok' : 'warn'">
            <i class="fas" :class="cur.approved ? 'fa-circle-check' : 'fa-circle-exclamation'"></i>
            <div><b>客户端信任</b><em>{{ cur.approved ? approvedAt : '连接器页点信任' }}</em></div>
          </div>
          <div class="st-i" :class="cur.tools_cached ? 'ok' : 'warn'">
            <i class="fas" :class="cur.tools_cached ? 'fa-circle-check' : 'fa-circle-exclamation'"></i>
            <div><b>工具清单</b><em>{{ cur.tools_cached ? cur.tool_count + ' 个已缓存' : '重启客户端生成' }}</em></div>
          </div>
          <div class="st-i" :class="procCls">
            <i class="fas" :class="procIcon"></i>
            <div><b>服务进程</b><em>{{ procText }}</em></div>
          </div>
        </div>

        <details class="fold">
          <summary><i class="fas fa-stethoscope"></i> 诊断信息</summary>
          <div class="fold-bd">
            <div class="kv"><span class="k">配置文件</span><span class="v mono">{{ status.config_path }}</span></div>
            <div class="kv"><span class="k">修改时间</span><span class="v">{{ status.config_updated || '—' }}</span></div>
            <div class="kv"><span class="k">启动命令</span><span class="v mono">{{ curServer.command || '—' }}</span></div>
            <div class="kv"><span class="k">脚本</span><span class="v mono">{{ (curServer.args || []).join(' ') || '—' }}</span></div>
            <div class="kv"><span class="k">环境变量</span><span class="v">
              <span v-if="!(curServer.env_keys || []).length">—</span>
              <span v-for="e in (curServer.env_keys || [])" :key="e" class="tag">{{ e }}</span>
            </span></div>
            <div class="kv"><span class="k">客户端目录</span><span class="v mono">{{ status.wb_dir }}</span></div>
            <div v-if="status.server_count > 1" class="kv">
              <span class="k">其他 MCP</span>
              <span class="v">
                <span v-for="s in status.servers" :key="s.name" v-show="!s.is_current" class="tag">
                  {{ s.name }}{{ s.approved ? '' : '（未信任）' }}
                </span>
              </span>
            </div>
          </div>
        </details>

        <details class="fold">
          <summary><i class="fas fa-book"></i> 怎么用</summary>
          <div class="fold-bd">
            <ol class="steps">
              <li>启动后端（双击 <code>启动.bat</code>）</li>
              <li>连接器页给 <code>stock-analysis</code> 点信任</li>
              <li>直接提问；配置在会话启动时加载，改完要重开会话</li>
            </ol>
            <div class="eg"><code>600036 现在什么情况</code><span>行情 + 指标</span></div>
            <div class="eg"><code>对比这几只的 PE 和 ROE</code><span>批量财务</span></div>
            <div class="eg"><code>今天有什么放量金叉的票</code><span>选股 + 信号</span></div>
            <div class="eg"><code>macd_cross 表现如何</code><span>策略回测</span></div>
          </div>
        </details>
      </aside>

      <!-- ─── 右栏：工具清单 ─── -->
      <main class="main">
        <div class="main-hd">
          <div class="mh-l">
            <h2>工具清单</h2>
            <span class="mh-n">{{ tools.length }} 个 · 点击复制</span>
          </div>
          <div class="mh-r">
            <input v-model="kw" class="search" placeholder="搜索工具名或说明…" />
            <button class="ib" @click="toggleAll">
              <i class="fas" :class="allOpen ? 'fa-compress' : 'fa-expand'"></i>
              {{ allOpen ? '全收起' : '全展开' }}
            </button>
          </div>
        </div>

        <div class="main-bd">
          <div v-if="toolsErr" class="box warn"><i class="fas fa-info-circle"></i> {{ toolsErr }}</div>

          <template v-else-if="tools.length">
            <section v-for="(g, gname) in groupedTools" :key="gname" class="grp">
              <div class="grp-hd" @click="toggle(gname)">
                <i class="fas" :class="open[gname] ? 'fa-chevron-down' : 'fa-chevron-right'"></i>
                <span class="grp-name">{{ gname }}</span>
                <span class="grp-n">{{ g.length }}</span>
              </div>
              <div v-show="open[gname]" class="grp-bd">
                <div v-for="t in g" :key="t.name" class="trow" @click="copyName(t.name)" title="点击复制工具名">
                  <span class="tname">{{ t.name }}</span>
                  <span class="tdesc">{{ t.description }}</span>
                </div>
              </div>
            </section>
          </template>

          <div v-else-if="!loading" class="box">{{ kw ? '没有匹配的工具' : '暂无工具数据' }}</div>
        </div>
      </main>
    </div>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import api, { showToast } from '../api'
import AppIcon from '../components/AppIcon.vue'

const loading = ref(false)
const status = ref(null)
const tools = ref([])
const err = ref('')
const toolsErr = ref('')
const kw = ref('')
const open = ref({})

const load = async () => {
  loading.value = true
  err.value = ''
  const r = await api('/api/mcp/status')
  loading.value = false
  if (r.error) { err.value = r.error; return }
  status.value = r

  const t = await api('/api/mcp/tools')
  if (t.error) { toolsErr.value = t.error; tools.value = []; return }
  toolsErr.value = ''
  tools.value = t.tools || []
  const gs = [...new Set(tools.value.map(x => x.group))]
  const init = {}
  gs.forEach((g, i) => { init[g] = i === 0 })
  open.value = init
}

const cur = computed(() => status.value?.current || {})
const curServer = computed(() =>
  (status.value?.servers || []).find(s => s.is_current) || {})

const ready = computed(() =>
  cur.value.defined && cur.value.approved && cur.value.tools_cached)
const barNote = computed(() => {
  // M2 修复（2026-10-12）：status 未加载（后端不可用 / 冷启加载中）时 cur={} →
  //   tool_count 为 undefined → 直接拼接会渲染出「undefined 个工具 · 有待处理项」
  //   （用户看到原始 undefined 会以为页面坏了）。无数据时不显示计数胶囊，
  //   由下方 body 的「读取中…」/错误态 + 重试承载（与 McpView 既有错误处理口径一致）。
  const n = cur.value.tool_count
  if (n == null) return ''
  return ready.value ? '已就绪 · ' + n + ' 个工具'
                     : n + ' 个工具 · 有待处理项'
})
const approvedAt = computed(() =>
  curServer.value.approved_at ? curServer.value.approved_at : '')
const procCls = computed(() => {
  const v = cur.value.process_running
  return v === true ? 'ok' : v === false ? 'warn' : ''
})
const procIcon = computed(() => {
  const v = cur.value.process_running
  return v === true ? 'fa-circle-check' : v === false ? 'fa-circle-minus' : 'fa-circle-question'
})
const procText = computed(() => {
  const v = cur.value.process_running
  return v === true ? '运行中' : v === false ? '未运行（按需拉起）' : '状态未知'
})

const groupedTools = computed(() => {
  const out = {}
  const q = kw.value.trim().toLowerCase()
  for (const t of tools.value) {
    if (q && !(t.name.toLowerCase().includes(q) ||
               (t.description || '').toLowerCase().includes(q))) continue
    ;(out[t.group] ||= []).push(t)
  }
  return out
})

const allOpen = computed(() => {
  const gs = Object.keys(groupedTools.value)
  return gs.length > 0 && gs.every(g => open.value[g])
})

const toggle = (g) => { open.value = { ...open.value, [g]: !open.value[g] } }
const toggleAll = () => {
  const v = !allOpen.value
  const o = {}
  for (const g of Object.keys(groupedTools.value)) o[g] = v
  open.value = o
}

const copyName = async (n) => {
  try { await navigator.clipboard.writeText(n); showToast('已复制 ' + n, 'success') }
  catch { showToast('复制失败', 'warning') }
}

onMounted(load)
</script>

<style scoped>
.mcp-page {
  height: calc(100vh - 100px);
  display: flex; flex-direction: column;
  background: linear-gradient(180deg, #fdfdff, #f6f8fc);
}

/* ═══ 上：页头 ═══ */
.top { flex-shrink: 0; display: flex; align-items: center; gap: 14px;
  padding: 14px 22px; border-bottom: 1px solid var(--border); flex-wrap: wrap; }
.top-l { display: flex; align-items: center; gap: 12px; flex: 1; min-width: 200px; }
.badge { width: 46px; height: 46px; border-radius: 13px; display: flex;
  align-items: center; justify-content: center; color: #2563eb; flex-shrink: 0;
  background: linear-gradient(140deg, #eff6ff, #dbeafe);
  border: 1px solid #bfdbfe;
  box-shadow: 0 3px 12px rgba(37,99,235,.14); }
.top-txt h1 { margin: 0; font-size: 17px; font-weight: 700; color: var(--text); letter-spacing: .2px; }
.top-txt p { margin: 2px 0 0; font-size: 11.5px; color: var(--text); opacity: .58; }

.top-r { display: flex; align-items: center; gap: 8px; }
.pill { display: flex; align-items: center; gap: 6px; padding: 5px 12px;
  border-radius: 20px; font-size: 11.5px; font-weight: 600; }
.pill .dot { width: 7px; height: 7px; border-radius: 50%; }
.pill.ok { background: #dcfce7; color: #15803d; }
.pill.ok .dot { background: #16a34a; }
.pill.warn { background: #fef3c7; color: #b45309; }
.pill.warn .dot { background: #f59e0b; }

.ib { padding: 5px 11px; font-size: 11.5px; border: 1px solid var(--border);
  background: #fff; border-radius: 6px; cursor: pointer; color: var(--text2);
  display: flex; align-items: center; gap: 5px; white-space: nowrap; }
.ib:hover:not(:disabled) { background: #eff6ff; border-color: #bfdbfe; color: #1d4ed8; }
.ib:disabled { opacity: .5; cursor: not-allowed; }

/* ═══ 中：左右 ═══ */
.cols { flex: 1; min-height: 0; display: flex; gap: 12px; padding: 12px 22px 16px; }

.side { width: 300px; flex-shrink: 0; display: flex; flex-direction: column;
  gap: 9px; overflow-y: auto; padding-right: 2px; }

.st { background: #fff; border: 1px solid var(--border); border-radius: 9px;
  padding: 10px 12px; flex-shrink: 0; }
.st-t { font-size: 11px; font-weight: 700; color: var(--text); opacity: .5;
  letter-spacing: .4px; margin-bottom: 6px; }
.st-i { display: flex; gap: 9px; align-items: flex-start; padding: 6px 0;
  border-bottom: 1px dashed #f1f3f8; }
.st-i:last-child { border-bottom: 0; padding-bottom: 0; }
.st-i i { font-size: 12px; margin-top: 2px; }
.st-i.ok i { color: #16a34a; } .st-i.warn i { color: #f59e0b; } .st-i.bad i { color: #dc2626; }
.st-i b { display: block; font-size: 12px; font-weight: 600; color: var(--text); }
.st-i em { display: block; font-style: normal; font-size: 10.5px;
  color: var(--text); opacity: .55; margin-top: 1px; }

.fold { background: #fff; border: 1px solid var(--border); border-radius: 9px;
  overflow: hidden; flex-shrink: 0; }
.fold summary { padding: 9px 12px; font-size: 12px; font-weight: 600;
  color: var(--text2); cursor: pointer; list-style: none;
  display: flex; align-items: center; gap: 7px; user-select: none; }
.fold summary::-webkit-details-marker { display: none; }
.fold summary:hover { background: #fafbff; }
.fold summary i { color: #2563eb; font-size: 11px; }
.fold[open] summary { border-bottom: 1px solid #f1f3f8; }
.fold-bd { padding: 9px 12px; }

.kv { display: flex; gap: 9px; font-size: 11px; padding: 2.5px 0; align-items: baseline; }
.kv .k { color: #2563eb; flex-shrink: 0; width: 60px; font-weight: 600; }
.kv .v { color: var(--text); word-break: break-all; }
.mono { font-family: ui-monospace, Consolas, monospace; font-size: 10px; }
.tag { display: inline-block; background: #f1f3f8; color: var(--text);
  padding: 0 5px; border-radius: 4px; font-size: 10px; margin: 0 3px 2px 0; }

.steps { margin: 0 0 8px; padding-left: 16px; font-size: 11.5px;
  color: var(--text); line-height: 1.8; }
.steps code { background: #eff6ff; color: #1d4ed8; padding: 0 4px;
  border-radius: 3px; font-family: ui-monospace, monospace; font-size: 10px; }
.eg { padding: 4px 8px; background: #fafbff; border-radius: 5px; margin-bottom: 4px; }
.eg code { font-size: 11px; color: #1d4ed8; font-family: inherit; font-weight: 600; }
.eg span { display: block; font-size: 10.5px; color: var(--text); opacity: .55; margin-top: 1px; }

/* 右栏 */
.main { flex: 1; min-width: 0; display: flex; flex-direction: column;
  background: #fff; border: 1px solid var(--border); border-radius: 10px; overflow: hidden; }
.main-hd { flex-shrink: 0; display: flex; align-items: center; gap: 12px;
  padding: 10px 14px; border-bottom: 1px solid var(--border); background: #fafbff; flex-wrap: wrap; }
.mh-l { flex: 1; min-width: 120px; display: flex; align-items: baseline; gap: 9px; }
.main-hd h2 { margin: 0; font-size: 14px; font-weight: 700; color: var(--text); }
.mh-n { font-size: 11px; color: var(--text); opacity: .55; }
.mh-r { display: flex; gap: 6px; align-items: center; }

.search { padding: 5px 11px; font-size: 12px; border: 1px solid var(--border);
  border-radius: 6px; width: 190px; outline: none; background: #fff; }
.search:focus { border-color: #93c5fd; box-shadow: 0 0 0 3px rgba(37,99,235,.08); }

.main-bd { flex: 1; min-height: 0; overflow-y: auto; padding: 8px 12px 20px; }

.grp { margin-bottom: 5px; }
.grp-hd { display: flex; align-items: center; gap: 8px; padding: 6px 10px;
  background: #fafbff; border: 1px solid var(--border); border-radius: 7px;
  cursor: pointer; user-select: none; }
.grp-hd:hover { border-color: #bfdbfe; background: #eff6ff; }
.grp-hd i { font-size: 9.5px; color: #94a3b8; width: 10px; }
.grp-name { font-size: 12px; font-weight: 700; color: #2563eb; }
.grp-n { font-size: 10px; background: #dbeafe; color: #1d4ed8;
  padding: 0 6px; border-radius: 8px; font-weight: 600; }
.grp-bd { padding: 2px 0 4px; }

.trow { display: flex; align-items: baseline; gap: 12px; padding: 4px 10px;
  border-radius: 6px; cursor: pointer; transition: background .1s; }
.trow:hover { background: #eff6ff; }
.tname { font-size: 11.5px; font-family: ui-monospace, Consolas, monospace;
  color: #1d4ed8; font-weight: 600; flex-shrink: 0; min-width: 176px; }
.tdesc { font-size: 11px; color: var(--text); opacity: .6; line-height: 1.45;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }

.box { padding: 40px 20px; text-align: center; color: var(--text); opacity: .6; font-size: 13px; }
.box.bad { color: #dc2626; opacity: 1; }
.box.warn { color: #b45309; opacity: 1; background: #fffbeb; border: 1px solid #fde68a;
  padding: 12px; border-radius: 7px; text-align: left; margin-bottom: 8px; }
.lnk { background: none; border: 0; color: #2563eb; cursor: pointer;
  font-size: 12px; text-decoration: underline; padding: 0 5px; }
.spin { animation: sp 1s linear infinite; }
@keyframes sp { to { transform: rotate(360deg); } }

@media (max-width: 900px) {
  .mcp-page { height: auto; }
  .cols { flex-direction: column; }
  .side { width: 100%; overflow: visible; }
  .main { min-height: 420px; }
  .trow { flex-direction: column; gap: 2px; }
  .tname { min-width: 0; }
  .tdesc { white-space: normal; }
}
</style>
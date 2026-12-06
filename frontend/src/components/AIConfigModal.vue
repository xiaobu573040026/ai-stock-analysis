<template>
  <Teleport to="body">
    <Transition name="modal">
      <div v-if="visible" class="modal-overlay" @click.self="close">
        <div class="modal" style="max-width:1100px;height:80vh">
          <div class="modal-header"><h3>⚙️ AI 配置管理</h3><button class="modal-close" @click="close">&times;</button></div>
          <div class="modal-body" style="display:flex;gap:12px;padding:12px">
            <!-- 左侧: 提供商列表 -->
            <div style="width:220px;flex-shrink:0;display:flex;flex-direction:column">
              <div class="group-box" style="flex:1;display:flex;flex-direction:column">
                <div class="group-title">API 提供商</div>
                <div class="group-body" style="flex:1;overflow:auto;padding:0">
                  <div v-for="(p,i) in providers" :key="p.id" class="provider-item" :class="{active:selectedIdx===i}" @click="selectProvider(i)">
                    <span class="provider-name">{{ p.name }}</span>
                    <span class="provider-models">{{ p.models?.length||0 }} 个模型</span>
                  </div>
                </div>
                <div style="padding:8px;display:flex;flex-direction:column;gap:6px">
                  <div class="preset-row">
                    <select v-model="presetKey" class="preset-select">
                      <option value="">📋 平台预设一键填入</option>
                      <option v-for="(pre,k) in presets" :key="k" :value="k">{{ pre.name }}</option>
                    </select>
                    <button class="btn btn-primary btn-sm" :disabled="!presetKey" @click="applyPreset" title="用预设覆盖当前配置"><i class="fas fa-magic"></i></button>
                  </div>
                  <div v-if="presetErr" class="cfg-warn-sm" @click="loadPresets" title="点击重试加载平台预设">预设加载失败：{{ presetErr }}（点击重试）</div>
                  <div style="display:flex;gap:6px">
                    <button class="btn btn-outline btn-sm" style="flex:1" @click="addProvider"><i class="fas fa-plus"></i> 新增</button>
                    <button class="btn btn-outline btn-sm" style="flex:1" @click="deleteProvider"><i class="fas fa-trash"></i> 删除</button>
                  </div>
                  <button class="btn btn-danger btn-sm" style="width:100%" @click="resetProvider" title="清空全部提供商配置，重置为默认（DeepSeek）"><i class="fas fa-eraser"></i> 清空配置（重置默认）</button>
                </div>
              </div>
            </div>
            <!-- 右侧: 配置详情 -->
            <div style="flex:1;display:flex;flex-direction:column;min-width:0">
              <!-- M4：配置加载失败 → 明确警告（当前显示的是默认值，保存会覆盖真实配置），点击重试 -->
              <div v-if="cfgLoadErr" class="cfg-warn" @click="loadConfig" title="点击重试加载配置">
                <i class="fas fa-triangle-exclamation"></i> AI 配置加载失败：{{ cfgLoadErr }}（当前为默认值，请勿保存；点击重试）
              </div>
              <div class="config-tabs">
                <button v-for="t in tabs" :key="t.id" class="tab-item" :class="{active:activeTab===t.id}" @click="activeTab=t.id">{{ t.label }}</button>
              </div>
              <!-- 基本信息 -->
              <div v-show="activeTab==='basic'" class="tab-content">
                <div class="form-grid">
                  <div class="form-field"><label>提供商ID:</label><Tip text="平台的唯一标识，如 deepseek、qwen。仅供内部识别使用，不会参与请求发送。" /><input v-model="editForm.id" placeholder="如 deepseek"></div>
                  <div class="form-field"><label>名称:</label><Tip text="显示名称，方便你区分多个平台，如 DeepSeek、通义千问。" /><input v-model="editForm.name" placeholder="如 DeepSeek"></div>
                  <div class="form-field"><label>API类型:</label><Tip text="接口协议：openai-compatible 适用于绝大多数平台（DeepSeek、通义、智谱等）；anthropic 选 Claude；google-gemini 选 Gemini；ollama 选本地模型。拿不准就选第一个。" /><select v-model="editForm.api_type"><option>openai-compatible</option><option>anthropic</option><option>google-gemini</option><option>ollama</option></select></div>
                  <div class="form-field"><label>Base URL:</label><Tip text="平台的接口地址（通常以 /v1 结尾）。平台预设已自动填好，一般不用修改。" /><input v-model="editForm.base_url" placeholder="https://api.deepseek.com"></div>
                  <div class="form-field"><label>API Key:</label><Tip text="平台的密钥（在对应官网申请）。也可以留空，改用 .env 文件里的环境变量。" /><div style="display:flex;gap:6px;align-items:center"><input :type="showKey?'text':'password'" v-model="editForm.api_key" placeholder="输入 API Key" style="flex:1;min-width:0"><button type="button" @click="showKey=!showKey" style="flex:0 0 auto;padding:5px 12px;border:1px solid currentColor;border-radius:6px;background:transparent;color:inherit;cursor:pointer;font-size:12px;opacity:.65">{{ showKey ? '隐藏' : '显示' }}</button></div></div>
                  <div class="form-field"><label>代理地址:</label><Tip text="网络代理地址，如 http://127.0.0.1:7890。能直连时留空即可。" /><input v-model="editForm.proxy" placeholder="http://127.0.0.1:7890"></div>
                  <div class="form-field"><label>超时时间:</label><Tip text="请求发出后多久没响应就判定失败（单位：秒）。网络不稳定可调大，一般 60 秒够用。" /><input type="number" v-model.number="editForm.timeout" min="10" max="300"> 秒</div>
                  <div class="form-field"><label>最大重试:</label><Tip text="请求失败后自动重试的次数。网络不稳定可调大，但注意免费接口可能被限流。" /><input type="number" v-model.number="editForm.max_retries" min="0" max="5"></div>
                  <div class="form-field"><label>Temperature:</label><Tip text="回答的随机性/创造性：0 最严谨保守，1 较灵活，2 放飞自我。做股票分析建议 0.3~0.7，求稳。" /><input type="number" v-model.number="editForm.temperature" min="0" max="2" step="0.1"></div>
                  <div class="form-field"><label>Top P:</label><Tip text="采样候选范围（0~1），越小越保守。与 Temperature 二选一调节即可，默认 0.9 已经很好用。" /><input type="number" v-model.number="editForm.top_p" min="0" max="1" step="0.1"></div>
                  <div class="form-field"><label>最大Token:</label><Tip text="单次回答最多输出的 token 数。写完整分析报告建议 4000 以上，太小会被截断。" /><input type="number" v-model.number="editForm.max_tokens" min="100" max="8000" step="100"></div>
                  <div class="form-field" style="grid-column:span 2"><label class="checkbox-label"><input type="checkbox" v-model="editForm.streaming"> 启用流式输出</label><Tip text="开启后 AI 边生成边显示（打字机效果），不用干等。建议开启。" /></div>
                  <div class="form-field" style="grid-column:span 2"><label class="checkbox-label"><input type="checkbox" v-model="editForm.enable_thinking"> 启用思考模式</label><Tip text="开启后 AI 会先深度思考再回答，结果更严谨，但速度变慢、更耗 token。复杂分析建议开启。" /></div>
                  <div class="form-field" style="grid-column:span 2"><label>系统提示词:</label><Tip text="给 AI 设定的角色人设，例如“你是一位资深的A股分析师”。留空则使用系统默认。" /><textarea v-model="editForm.system_prompt" placeholder="自定义系统提示词" rows="3"></textarea></div>
                </div>
              </div>
              <!-- 模型管理 -->
              <div v-show="activeTab==='models'" class="tab-content">
                <div style="display:flex;gap:6px;margin-bottom:8px">
                  <button class="btn btn-outline btn-sm" @click="fetchModels" title="从平台自动拉取可用模型列表"><i class="fas fa-sync"></i> 获取模型列表</button>
                  <button class="btn btn-outline btn-sm" @click="addModel"><i class="fas fa-plus"></i> 添加模型</button>
                  <button class="btn btn-outline btn-sm" @click="deleteSelectedModels"><i class="fas fa-trash"></i> 删除选中</button>
                </div>
                <div class="table-container" style="flex:1;overflow:auto">
                  <table>
                    <thead><tr><th style="width:40px"><input type="checkbox" v-model="selectAllModels" @change="toggleAllModels"></th><th>启用</th><th>模型ID<Tip text="模型的唯一标识，如 deepseek-chat、qwen-plus。填错会报“模型不存在”，可从平台文档或“获取模型列表”按钮获得。" /></th><th>名称<Tip text="模型显示名称，方便识别，不参与请求。" /></th><th>上下文长度<Tip text="模型能记住的上下文窗口大小（token 数），一般填平台文档中的值。" /></th><th>最大Token<Tip text="该模型单次输出的上限（token 数）。" /></th></tr></thead>
                    <tbody>
                      <tr v-for="(m,i) in editForm.models" :key="i" :class="{selected:m._selected}">
                        <td><input type="checkbox" v-model="m._selected"></td>
                        <td><input type="checkbox" v-model="m.enabled"></td>
                        <td><input v-model="m.id" placeholder="模型ID"></td>
                        <td><input v-model="m.name" placeholder="模型名称"></td>
                        <td><input type="number" v-model.number="m.context_length" min="1024" step="1024"></td>
                        <td><input type="number" v-model.number="m.max_tokens" min="100" step="100"></td>
                      </tr>
                    </tbody>
                  </table>
                </div>
              </div>
              <!-- 高级参数 -->
              <div v-show="activeTab==='advanced'" class="tab-content">
                <div class="form-grid">
                  <div class="form-field"><label>响应格式:</label><Tip text="text 返回普通文本；json 强制返回 JSON 结构（供程序解析）。普通用户选 text 即可。" /><select v-model="editForm.response_format"><option>text</option><option>json</option></select></div>
                  <div class="form-field"><label>Presence Penalty:</label><Tip text="话题新颖度惩罚（-2~2）：越大越不容易重复说已经说过的内容。默认 0 即可。" /><input type="number" v-model.number="editForm.presence_penalty" min="-2" max="2" step="0.1"></div>
                  <div class="form-field"><label>Frequency Penalty:</label><Tip text="重复频率惩罚（-2~2）：越大越避免反复使用相同词汇。默认 0 即可。" /><input type="number" v-model.number="editForm.frequency_penalty" min="-2" max="2" step="0.1"></div>
                  <div class="form-field"><label>思考预算:</label><Tip text="思考模式下最多花费多少 token 用于思考。太小 AI 想不透，太大会拖慢速度。默认 32768 够用。" /><input type="number" v-model.number="editForm.thinking_budget" min="0" max="1000000" :disabled="!editForm.enable_thinking"> tokens</div>
                </div>
              </div>
              <!-- 底部按钮 -->
              <div style="display:flex;gap:8px;margin-top:12px;justify-content:flex-end">
                <button class="btn btn-outline" @click="testConnection"><i class="fas fa-plug"></i> 测试连接</button>
                <button class="btn btn-outline" @click="importConfig"><i class="fas fa-file-import"></i> 导入配置</button>
                <button class="btn btn-outline" @click="exportConfig"><i class="fas fa-file-export"></i> 导出配置</button>
                <button class="btn btn-primary" :disabled="!!cfgLoadErr" @click="saveProvider" :title="cfgLoadErr ? '配置未成功加载，请先重试加载再保存，避免覆盖已有配置' : ''"><i class="fas fa-save"></i> 保存</button>
                <button class="btn btn-outline" @click="close">取消</button>
              </div>
            </div>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<script setup>
import { ref, reactive } from 'vue'
import api, { showToast } from '../api'
import Tip from './Tip.vue'

const emit = defineEmits(['saved'])
const visible = ref(false)
const providers = ref([])
const selectedIdx = ref(0)
const activeTab = ref('basic')
// API Key 显示/隐藏：后端返回明文 key（本地单机应用），输入框默认遮挡，用户点"显示"才可见
const showKey = ref(false)
const selectAllModels = ref(false)
const presets = ref({})
const presetKey = ref('')
// M4：区分"接口故障"与"真的没配置/没预设"——api() 恒 resolve `{error}`（不 reject，故 try/catch 是死的），
//   原实现把失败静默当成"空"，用户会看到默认值（甚至保存时用默认覆盖真实配置 = 数据丢失）。
const cfgLoadErr = ref('')
const presetErr = ref('')
const tabs = [{id:'basic',label:'基本信息'},{id:'models',label:'模型管理'},{id:'advanced',label:'高级参数'}]

const defaultProvider = () => ({
  id: 'deepseek', name: 'DeepSeek', api_type: 'openai-compatible', base_url: 'https://api.deepseek.com',
  api_key: '', proxy: '', timeout: 60, max_retries: 3, streaming: false, system_prompt: '',
  temperature: 0.7, top_p: 0.9, max_tokens: 4000, presence_penalty: 0, frequency_penalty: 0,
  enable_thinking: false, thinking_budget: 32768, response_format: 'text',
  models: [{id:'deepseek-chat',name:'DeepSeek Chat',enabled:true,context_length:8192,max_tokens:4000,_selected:false}]
})

const editForm = reactive(defaultProvider())

async function loadPresets() {
  try {
    const data = await api('/api/ai/config/presets')
    // M4：显式消费 error（api() 不 reject → catch 不可达）；失败时置错误提示，不再静默空下拉
    if (!data || data.error) { presetErr.value = (data && data.error) || '接口未返回数据'; return }
    presetErr.value = ''
    if (data.presets) presets.value = data.presets
  } catch(e) { presetErr.value = '预设加载失败（网络错误）' }
}

function applyPreset() {
  const pre = presets.value[presetKey.value]
  if (!pre) return
  const clean = JSON.parse(JSON.stringify(pre))
  clean.models = (clean.models||[]).map(m => ({...m, _selected:false}))
  providers.value[selectedIdx.value] = clean
  selectProvider(selectedIdx.value)
  showToast(`已填入 ${pre.name} 预设，请填写 API Key 后保存`, 'success')
}

function open() { visible.value = true; loadConfig(); loadPresets() }

async function loadConfig() {
  try {
    const data = await api('/api/ai/config')
    // M4：先消费 error——原实现失败时静默回落到默认 DeepSeek，用户看不出自己配置"消失"，
    //   且点"保存"会用默认值覆盖真实配置（数据丢失）。现在置 cfgLoadErr（顶部警告 + 禁用保存）。
    if (!data || data.error) {
      cfgLoadErr.value = (data && data.error) || '接口未返回数据'
      providers.value = [defaultProvider()]; selectProvider(0)
      return
    }
    cfgLoadErr.value = ''
    if (data.providers?.length) {
      providers.value = data.providers.map(p => ({...p, models: (p.models||[]).map(m=>({...m,_selected:false}))}))
      selectProvider(0)
    } else { providers.value = [defaultProvider()]; selectProvider(0) }
  } catch(e) { cfgLoadErr.value = '加载失败（网络错误）'; providers.value = [defaultProvider()]; selectProvider(0) }
}

function selectProvider(i) {
  selectedIdx.value = i
  const p = providers.value[i]
  Object.assign(editForm, JSON.parse(JSON.stringify(p)))
}

function addProvider() {
  providers.value.push(defaultProvider())
  selectProvider(providers.value.length - 1)
}

function deleteProvider() {
  if (providers.value.length <= 1) { showToast('至少保留一个提供商','warning'); return }
  providers.value.splice(selectedIdx.value, 1)
  selectProvider(Math.min(selectedIdx.value, providers.value.length - 1))
}

// 清空全部配置，重置为默认（仅保留 DeepSeek）
async function resetProvider() {
  if (!confirm('清空全部 AI 配置并重置为默认（仅保留 DeepSeek）？此操作不可恢复。')) return
  try {
    const d = await api('/api/ai/config/reset', { method: 'POST', body: JSON.stringify({ confirm: true }) })
    // M4：原实现 `showToast(d.msg || '配置已清空重置', 'success')` —— 失败时 d={error} ⇒ d.msg 为 undefined
    //   ⇒ **谎报"配置已清空重置"成功**（实际什么都没重置，用户被误导）。先判 error。
    if (!d || d.error) { showToast('重置失败：' + ((d && d.error) || '接口未返回数据'), 'error'); return }
    showToast(d.msg || '配置已清空重置', 'success')
    await loadConfig()
  } catch (e) {
    showToast('重置失败: ' + (e.message || e), 'error')
  }
}

function addModel() {
  editForm.models.push({id:'',name:'',enabled:true,context_length:8192,max_tokens:4000,_selected:false})
}

function deleteSelectedModels() {
  editForm.models = editForm.models.filter(m => !m._selected)
}

function toggleAllModels() { editForm.models.forEach(m => m._selected = selectAllModels.value) }

function fetchModels() {
  showToast('正在拉取模型列表...', 'info')
  api('/api/ai/config/models', { method: 'POST', timeout: 60000, body: JSON.stringify(editForm) })
    .then(r => {
      if (r.error) { showToast('获取失败: ' + r.error, 'error'); return }
      const list = r.models || []
      if (!list.length) { showToast('服务器未返回模型', 'warning'); return }
      // 保留已启用的模型，新增的默认不启用
      const existing = new Set(editForm.models.map(m => m.id))
      const added = list.filter(m => !existing.has(m.id)).map(m => ({ ...m, _selected: false }))
      editForm.models = editForm.models.map(m => ({ ...m, _selected: false })).concat(added)
      showToast(`获取到 ${list.length} 个模型，新模型已加入`, 'success')
    })
    .catch(e => showToast('获取失败: ' + e.message, 'error'))
}

function saveProvider() {
  const idx = selectedIdx.value
  const data = JSON.parse(JSON.stringify(editForm))
  // DM-121：保存前校验——原空 id/base_url/空模型均可保存，后续 AI 请求必然失败
  if (!data.id || !String(data.id).trim()) { showToast('提供商 ID 不能为空', 'warning'); return }
  if (!data.base_url || !String(data.base_url).trim()) { showToast('Base URL 不能为空', 'warning'); return }
  if (!(data.models || []).some(m => m.id && String(m.id).trim())) { showToast('至少需要一个有效模型（填写模型 ID）', 'warning'); return }
  data.models = data.models.map(m => { const {_selected,...rest} = m; return rest })
  providers.value[idx] = data
  api('/api/ai/config', { method: 'POST', body: JSON.stringify({providers: providers.value}) })
    .then(r => { if (r.error) showToast(r.error,'error'); else { showToast('配置已保存','success'); emit('saved'); close() } })
}

async function testConnection() {
  showToast('正在测试连接...','info')
  const r = await api('/api/ai/config/test', { method: 'POST', timeout: 60000, body: JSON.stringify(editForm) })
  if (r.success) showToast('连接成功','success'); else showToast('连接失败: '+(r.error||r.message||'未知'),'error')
}

function importConfig() {
  const input = document.createElement('input')
  input.type = 'file'; input.accept = '.json'
  input.onchange = async (e) => {
    const file = e.target.files[0]; if (!file) return
    const text = await file.text()
    try {
      const data = JSON.parse(text)
      const list = data.providers || []
      // DM-121：空 providers 直接提示——原 selectProvider(0) 对 undefined JSON.parse 抛 SyntaxError 被误报"无效JSON"
      if (!list.length) { showToast('导入失败: 配置中没有提供商', 'error'); return }
      providers.value = list.map(p => ({ ...p, models: (p.models || []).map(m => ({ ...m, _selected: false })) }))
      selectProvider(0); showToast('导入成功', 'success')
    } catch { showToast('导入失败: 无效的JSON文件', 'error') }
  }
  input.click()
}

function exportConfig() {
  const blob = new Blob([JSON.stringify({providers: providers.value}, null, 2)], {type:'application/json'})
  const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'ai_config.json'; a.click()
}

function close() { visible.value = false }

defineExpose({ open })
</script>

<style scoped>
.provider-item{padding:8px 10px;cursor:pointer;border-bottom:1px solid var(--border2);display:flex;flex-direction:column;gap:2px}
.provider-item:hover{background:rgba(77,107,254,.08)}
.provider-item.active{background:var(--primary-light);border-left:3px solid var(--primary)}
.provider-name{font-size:13px;font-weight:600;color:var(--text)}
.provider-models{font-size:11px;color:var(--text3)}
.config-tabs{display:flex;gap:2px;border-bottom:1px solid var(--border);margin-bottom:12px}
.tab-item{padding:8px 16px;border:none;background:none;font-size:13px;font-weight:600;color:var(--text2);cursor:pointer;border-bottom:2px solid transparent}
.tab-item.active{color:var(--primary);border-bottom-color:var(--primary)}
.tab-item:hover{background:rgba(77,107,254,.08)}
.tab-content{flex:1;overflow:auto}
.form-grid{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.form-field{display:flex;flex-direction:column;gap:4px}
.form-field label{font-size:12px;font-weight:600;color:var(--text2)}
.form-field input,.form-field select,.form-field textarea{width:100%;padding:6px 10px;border:1px solid var(--border);border-radius:4px;font-size:12px}
.form-field input:focus,.form-field select:focus,.form-field textarea:focus{outline:none;border-color:var(--primary)}
.form-field textarea{resize:vertical;font-family:inherit}
.checkbox-label{display:inline-flex;align-items:center;gap:6px;font-size:12px;cursor:pointer}
.checkbox-label input{width:auto;accent-color:var(--primary)}
.preset-row{display:flex;gap:4px;align-items:center}
.preset-select{flex:1;min-width:0;padding:5px 8px;border:1px solid var(--border);border-radius:4px;font-size:12px}
.preset-select:focus{outline:none;border-color:var(--primary)}
/* M4：配置/预设加载失败提示（区别于"真的没配置"） */
.cfg-warn{margin-bottom:10px;padding:7px 12px;border:1px solid #fcd34d;background:#fffbeb;color:#92400e;border-radius:8px;font-size:12px;cursor:pointer}
.cfg-warn-sm{margin-top:4px;font-size:11px;color:#92400e;cursor:pointer;text-decoration:underline}
</style>

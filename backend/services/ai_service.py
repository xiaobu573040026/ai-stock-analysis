import os
import sys
import json
import time
import logging
import traceback

log = logging.getLogger('stock-app')

PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

# AI配置文件路径: web_version/ai_config.json
WEB_VERSION_DIR = os.path.abspath(os.path.join(PARENT_DIR))
AI_CONFIG_FILE = os.path.join(WEB_VERSION_DIR, 'ai_config.json')
log.info(f"[AIService] 配置文件路径: {AI_CONFIG_FILE}")

from .stock_service import get_history_kline, get_fundamental_snapshot
from .ai_client import AIUnavailableError, AIFailure   # T198 上游不可用异常 / T210 失败结构化信号（档位归类用）
from backend.ai.prompts.loader import render_template


def load_json(path, default=None):
    try:
        if os.path.exists(path):
            with open(path, 'r', encoding='utf-8') as f:
                return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        pass
    return default if default is not None else {}


def save_json(path, data):
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _mask_key(k):
    """把 API key 打成部分掩码，保留可辨识的头尾。

    2026-10-09（待办 T-1）：原实现原样返回明文 key，导致任何能打开 devtools 的
    进程都能读到完整密钥。改为部分掩码：`sk-csuyzp…  →  sk-csu****ry08kv`。
    含 `*` 是关键——`_is_masked_key()` 靠 `*` 识别占位符，前端原样回存时
    会自动回填磁盘真 key（见 save_ai_config）。

    与 DM-111 的区别：那次用的是 `'***'`，用户看不出是自己的 key、以为丢了；
    这次保留头 6 尾 6，能自证「还是我原来那把」。
    `env:XXX` 是环境变量引用不是密钥本身，原样返回。
    """
    s = str(k or '')
    if not s or s.startswith('env:'):
        return s
    if len(s) <= 12:
        return '****'
    return f"{s[:6]}****{s[-6:]}"


def _resolve_real_key(provider_dict):
    """把提交上来的 provider 里的掩码 api_key 还原成磁盘真 key（原地修改 dict）。

    test_ai_connection / fetch_ai_models 直接用前端传来的 dict，而 GET 已改成
    返回掩码——若不回填，前端点"测试连接"会拿掩码去请求，必然 401。
    按 id 精确匹配；id 缺失或匹配不上时按位置兜底。
    """
    if not isinstance(provider_dict, dict):
        return provider_dict
    if not _is_masked_key(provider_dict.get('api_key')):
        return provider_dict
    orig = load_json(AI_CONFIG_FILE, {'providers': []}).get('providers', [])
    pid = provider_dict.get('id')
    restored = None
    if pid:
        restored = next((op.get('api_key') for op in orig
                         if op.get('id') == pid and op.get('api_key')), None)
    if restored is None:
        base = str(provider_dict.get('base_url') or '')
        restored = next((op.get('api_key') for op in orig
                         if base and op.get('base_url') == base and op.get('api_key')), None)
    if restored:
        provider_dict['api_key'] = restored
        log.info(f"[AIService]   ↳ 检测到掩码 key，已回填磁盘真值 (provider={pid or base or '?'})")
    return provider_dict


def get_ai_config():
    """读取 AI 配置（api_key 已脱敏）。

    历史沿革：
    - 最初：明文返回 → 密钥可被浏览器 devtools 直接读到（待办 T-1 记录的安全问题）
    - DM-111：曾改成 `'***'` → 用户以为 key 丢了，且原样回存会冲掉真 key，遂退回明文
    - 2026-10-09：改为**部分掩码** `sk-csu****ry08kv`。这一版同时满足三点：
        ① 浏览器看不到完整密钥；② 用户能辨认是自己的 key（非 '***' 那种无信息占位）；
        ③ 含 `*` 会被 `_is_masked_key()` 识别 → 保存时自动回填真值，不会冲掉。
      env: 引用不含密钥本身，原样返回。
    """
    config = load_json(AI_CONFIG_FILE, {'providers': []})
    providers = config.get('providers', [])
    log.info(f"[AIService] ── 获取AI配置 ── {len(providers)} 个提供商")
    for p in providers:
        p['api_key'] = _mask_key(p.get('api_key'))
        models = p.get('models', [])
        enabled_models = [m['id'] for m in models if m.get('enabled')]
        log.info(f"[AIService]   ↳ {p.get('name', '?')}: base_url={p.get('base_url', '?')}, 模型={enabled_models}")
    return config


def _is_masked_key(v):
    """判断提交上来的 api_key 是否为脱敏占位符（而非用户新输入的真实 key）。

    真实 API key 由字母/数字/-/_ 组成，不含 '*'；'env:XXX' 是环境变量引用，也不是掩码。
    """
    s = str(v or '')
    if not s or s.startswith('env:'):
        return False
    return '*' in s


def save_ai_config(config):
    providers = config.get('providers', [])
    log.info(f"[AIService] ── 保存AI配置 ── {len(providers)} 个提供商")
    # DM-111：脱敏占位符（'***' 或部分掩码 'sk-abc***xyz'）不覆盖磁盘上的真实 key——
    # 前端从脱敏接口回存时会带回占位符，直接落盘会把真实 key 冲掉。
    # 匹配顺序：先按 id 精确匹配，id 缺失/不匹配时按位置兜底。
    orig_providers = load_json(AI_CONFIG_FILE, {'providers': []}).get('providers', [])
    for i, p in enumerate(providers):
        if not _is_masked_key(p.get('api_key')):
            continue
        restored = None
        pid = p.get('id')
        if pid:
            restored = next((op.get('api_key') for op in orig_providers
                             if op.get('id') == pid and op.get('api_key')), None)
        if restored is None and i < len(orig_providers):
            restored = orig_providers[i].get('api_key')
        if restored:
            p['api_key'] = restored
            log.info(f"[AIService]   ↳ provider[{i}] 提交值为占位符，已回填原 api_key")
    save_json(AI_CONFIG_FILE, config)
    log.info(f"[AIService]   ↳ ✓ 配置已保存到 {AI_CONFIG_FILE}")


def _is_rag_enabled():
    """检查 RAG 是否在配置中启用（默认启用）。"""
    try:
        config = load_json(AI_CONFIG_FILE, {})
        return config.get('rag', {}).get('enabled', True)
    except Exception:
        return True


# T106：RAG 块独立字符上限（DM-119 引入，保护实时快照的 4000 预算）。
# T106 把「按字符腰斩」改为「按明细行整条累加、超预算丢整条不腰斩」。
RAG_BLOCK_MAX_CHARS = 800
RAG_BLOCK_TRIM_MARK = '（历史上下文较多已精简）'

# T88：retriever 的 token 预算「占位/无效」的显式登记 —— RAG 块真正生效的上限是上面的
# RAG_BLOCK_MAX_CHARS(800 字符) 硬截；本 token 预算配「每面最多 5 条上下文」的取数上限恒不触发
# （实测 canonical 集 est≈10~200 token，均远低于 3000），故它**不构成任何实际约束**。
# 保留数值仅为「上下文来源变更时」留一道兜底上限；**勿据此推断 RAG 实际长度**（那是 800 字符口径）。
_RAG_RETRIEVER_MAX_TOKENS = 3000

# T151（DM-373 家族）：RAG「召回为空 / 检索失败」此前与「无历史」逐字同形（都返回空块）⇒
# 用户端零提示，会把「AI 没检索到你的上下文」误当成「AI 看过了」。把**成因**经 out_flags
# 上报为 `rag_state`（ok / empty / failed / disabled），供 `stream_ai_query` 分档下发中性
# `__NOTICE__`。语义分档（对齐 DM-373「失败 vs 无数据」）：
#   ok       —— 召回到历史分析/研判，正常参与 prompt；
#   empty    —— 检索成功但本地暂无该股历史（**无数据**，非故障）；
#   failed   —— 检索过程抛异常（**故障**，已降级为空块）；
#   disabled —— 配置中关闭了 RAG（用户选择，不对用户复述）。
# 只有 empty/failed 上 UI（disabled/ok 静默）。
RAG_STATE_OK = 'ok'
RAG_STATE_EMPTY = 'empty'
RAG_STATE_FAILED = 'failed'
RAG_STATE_DISABLED = 'disabled'


def _set_rag_state(out_flags, state):
    """T151：把 RAG 召回成因写入可选 out_flags（不传/None 时零副作用）。"""
    if isinstance(out_flags, dict):
        out_flags['rag_state'] = state


def _set_rag_clipped(out_flags):
    """T251：把「RAG 召回有数据但超 800 字符被精简」写入可选 out_flags（零副作用）。

    与 T151 的 rag_state（ok/empty/failed/disabled）正交：rag_state 描述**召回成因**，
    本信号描述**召回成功后的精简**——此时 rag_state 为 ok，但内容被 `_clip_rag_block` 截过，
    若不单独上报，上层会误以为 RAG 完整随附（用户无感知）。
    """
    if isinstance(out_flags, dict):
        out_flags['rag_clipped'] = True


def _clip_rag_block(block, limit=RAG_BLOCK_MAX_CHARS):
    """按行累加截断 RAG 上下文块：超预算时丢弃**整条明细行**，绝不腰斩半条。

    T106：旧实现 `block[:limit]` 按字符硬截 → 打满上下文时末条明细（历史分析/记忆研判）
    被切成半句话（半条记忆，读者看到残缺内容）。新实现逐行累加：整行放得下才收、
    放不下即停（丢整条不腰斩）。末尾若只剩「有标题、无明细」的空节，则去掉该标题。
    未超限时**原样返回**（零改动，行为与旧实现一致）。

    Args:
        block: build_context_block() 的产物（多行文本，明细行以 '- ' 起始）
        limit: 字符上限（默认 800，见 RAG_BLOCK_MAX_CHARS）

    Returns:
        str: ≤ limit 的完整行拼接；触发截断时追加 RAG_BLOCK_TRIM_MARK。
    """
    if len(block) <= limit:
        return block
    lines = block.split('\n')
    kept = []
    used = 0
    for ln in lines:
        add = len(ln) + (1 if kept else 0)  # 行间换行符
        if used + add > limit:
            break
        kept.append(ln)
        used += add
    if not kept:                        # 极端：首行即超限（理论不可达，header 仅数十字）
        return RAG_BLOCK_TRIM_MARK
    while kept and kept[-1] == '':      # 去掉尾部空行
        kept.pop()
    while kept and kept[-1].startswith('## '):  # 去掉「有标题无明细」的空节
        kept.pop()
    return '\n'.join(kept).rstrip() + '\n' + RAG_BLOCK_TRIM_MARK


def _get_rag_block(code, out_flags=None):
    """获取 RAG 上下文块（检索增强生成）。禁用或失败时返回空串。

    T151：可选 `out_flags` 出参记录**成因**（`rag_state` ∈ ok/empty/failed/disabled），
    供上层分档下发中性提示（对齐 DM-373「失败 vs 无数据」）。不传时行为与旧版逐字节一致。
    """
    if not _is_rag_enabled():
        _set_rag_state(out_flags, RAG_STATE_DISABLED)
        return ''
    try:
        from backend.ai.rag.retriever import ContextRetriever
        from backend.ai.rag.context_builder import build_context_block
        # T88：max_tokens 为**显式登记的占位/无效**上限（见 `_RAG_RETRIEVER_MAX_TOKENS`）；
        # 真正生效的是上方 RAG_BLOCK_MAX_CHARS 字符硬截。
        retriever = ContextRetriever(max_tokens=_RAG_RETRIEVER_MAX_TOKENS)
        context = retriever.retrieve(code)
        block = build_context_block(context)
        if block:
            # DM-119：RAG 独立限长（≤800 字符）——原 RAG 与实时快照共抢 4000 预算且 RAG 前缀优先，
            # 历史记忆/新闻一多就把快照（基本面/资金流/缠论）挤到 0~500 字，AI 被迫按"数据源未提供"编造。
            # T106：改为按明细行整条累加（放不下丢整条），不再按字符腰斩出半条记忆。
            if len(block) > RAG_BLOCK_MAX_CHARS:
                block = _clip_rag_block(block)
                _set_rag_clipped(out_flags)
            log.info(f"[AIService]   ↳ RAG 上下文已注入 ({len(block)} 字符)")
            _set_rag_state(out_flags, RAG_STATE_OK)
        else:
            # 检索跑通但两面都为空（本地暂无该股历史）——**无数据**，非故障（DM-373）。
            _set_rag_state(out_flags, RAG_STATE_EMPTY)
        return block
    except Exception as e:
        log.warning(f"[AIService]   ↳ RAG 检索失败（已降级）: {e}")
        _set_rag_state(out_flags, RAG_STATE_FAILED)
        return ''


# T168：AI 分析「上下文可见性」通道的**多入口一致性** —— agent 入口（`/api/analysis/ai/agent`）
# **不走 RAG**（无 `_get_rag_block`），其唯一「历史上下文」来源是 `stock_memory.build_memory_prompt`
# （历史分析记忆块）。与 T151 同族：为空/失败时零提示 ⇒ 用户把「AI 没带历史」误当「AI 看过」。
# 本处把成因分档为 `mem_state`（ok/empty/failed），并给出与 T151 **同口径**的中性文案
# （`历史分析上下文` 措辞跨入口一致），供 agent 链路在**流首**下发 `__NOTICE__`。
MEM_STATE_OK = 'ok'
MEM_STATE_EMPTY = 'empty'
MEM_STATE_FAILED = 'failed'


def _memory_notice(state):
    """T168：历史上下文不可用的**中性**文案（调用方仅在 empty/failed 时下发；不宣称错误）。"""
    if state == MEM_STATE_FAILED:
        return '本次回答未包含该股票的历史分析上下文（历史记忆读取失败）'
    return '本次回答未包含该股票的历史分析上下文（本地暂无历史记录）'


def get_memory_context(code, out_flags=None):
    """T168：构建历史记忆上下文块并上报成因（agent 链路的历史上下文来源）。

    返回 (block, state)：block 为 `build_memory_prompt(code)` 产物（无记忆时为空串）；
    state ∈ {ok, empty, failed}（`out_flags` 为可选出参，不传时零副作用）。
    """
    try:
        from .stock_memory import build_memory_prompt
        block = build_memory_prompt(code) or ''
    except Exception as e:
        log.warning(f"[AIService]   ↳ 历史记忆上下文构建失败（已降级）: {e}")
        block, state = '', MEM_STATE_FAILED
    else:
        state = MEM_STATE_OK if block else MEM_STATE_EMPTY
    if isinstance(out_flags, dict):
        out_flags['mem_state'] = state
    return block, state


# T183：AI 分析页两个入口（`/ai/stream` 与 `/ai/agent`）**共用同一组历史上下文来源**后，
# 需要把「RAG 检索」与「记忆块」两条来源的档位**合并为一条**可见性提示 ——
# 前端 `notice` 是**单值**字段（多条 `__NOTICE__` 互相覆盖，只留最后一条，见 T155）⇒
# agent 链路绝不能为两个来源各 yield 一条。
def history_context_availability(mem_state, rag_state):
    """T183/T240：合并两条历史上下文来源的档位为**单一**可见性档位（供 agent 流首下发一条 `__NOTICE__`）。

    语义（对齐 T151/T168 与 DM-373「失败 vs 无数据」；T240 修正合并口径）：
      - 任一来源 ok → None（**有历史上下文，静默**）——旧语义「任一 empty 就报 empty」在
        「一边有数据一边无」时假报「本地暂无历史记录」（如 `stock_memory` 有 93 行、
        `analysis_results` 运行期恒空 ⇒ mem=ok / rag=empty 本不该提示，见 T240）
      - 否则（两来源都无 ok）任一来源 failed → MEM_STATE_FAILED（**故障**）
      - 否则（全是 empty / RAG disabled＝用户配置）→ MEM_STATE_EMPTY（**无数据**）

    Args:
        mem_state: `get_memory_context` 上报的档位（ok/empty/failed）
        rag_state: `_get_rag_block` 上报的档位（ok/empty/failed/disabled）

    Returns:
        MEM_STATE_FAILED / MEM_STATE_EMPTY / None（None＝无需提示）
    """
    states = (mem_state, rag_state)
    if MEM_STATE_OK in states:
        return None
    if MEM_STATE_FAILED in states:
        return MEM_STATE_FAILED
    return MEM_STATE_EMPTY


def get_active_model_config(model_id=None):
    """获取活跃模型配置；model_id 指定时优先匹配对应模型。

    兼容两种标识：
      - 'deepseek-v4-pro'            仅按模型 id 匹配（旧格式，向后兼容）
      - 'deepseek|deepseek-v4-pro'   按 provider_id + 模型 id 精确匹配（不同平台同 id 不混淆）
    """
    log.info(f"[AIService] ── 获取活跃模型配置" + (f" (指定: {model_id})" if model_id else ""))
    from backend.services.ai_config_manager import AIConfigManager
    mgr = AIConfigManager(AI_CONFIG_FILE)
    configs = mgr.get_active_model_configs()
    if not configs:
        log.warning(f"[AIService]   ↳ ✗ 未配置AI模型")
        # T210：本地未就绪用结构化 kind 显式声明（路由按 kind 映射 503，不再靠中文文案猜）
        return None, AIFailure('未配置AI模型，请先在AI配置中添加并启用模型',
                               AIFailure.NOT_CONFIGURED)
    if model_id:
        provider_id = None
        want_model = model_id
        if '|' in model_id:
            provider_id, want_model = model_id.split('|', 1)
        for cfg in configs:
            if cfg.get('model') != want_model:
                continue
            if provider_id and cfg.get('provider_id') != provider_id:
                continue
            log.info(f"[AIService]   ↳ ✓ 使用指定模型: {cfg.get('provider_name', '')}/{cfg['model']}")
            return cfg, None
        log.warning(f"[AIService]   ↳ ✗ 指定模型 {model_id} 未启用，回退默认")
    cfg = configs[0]
    model_name = cfg.get('model', 'unknown')
    base_url = cfg.get('base_url', 'unknown')
    log.info(f"[AIService]   ↳ ✓ 使用模型: {model_name} ({base_url})")
    return cfg, None


def run_ai_analysis(code, name, instruction, model_id=None):
    """运行AI分析"""
    log.info(f"[AIService] ── 开始AI分析 ── code={code} name={name} instruction={instruction}" + (f" model={model_id}" if model_id else ""))

    config, err = get_active_model_config(model_id)
    if err:
        log.warning(f"[AIService]   ↳ ✗ {err}")
        return None, err

    pure_code = code.replace('sh', '').replace('sz', '').replace('bj', '').replace('.', '')
    log.info(f"[AIService]   ↳ 获取历史数据...")
    t0 = time.time()
    df = get_history_kline(code)
    elapsed = (time.time() - t0) * 1000

    if df.empty:
        log.warning(f"[AIService]   ↳ ✗ 历史数据为空 [{elapsed:.0f}ms]")
        # T210：数据源不可用属依赖故障（kind=dependency）→ 502
        return None, AIFailure(f'获取{code}历史数据失败', AIFailure.DEPENDENCY)

    log.info(f"[AIService]   ↳ 获取到 {len(df)} 条历史数据 [{elapsed:.0f}ms]")

    log.info(f"[AIService]   ↳ 调用 perform_comprehensive_analysis...")
    rag_block = _get_rag_block(code)
    t0 = time.time()
    try:
        from backend.services.ai_analysis_core import perform_comprehensive_analysis
        from backend.utils.analysis_utils import get_last_usage
        # T181：instruction 透传（此前只打日志、从未传入 ⇒ 调用方选策略 preset 也只会拿到综合档）
        result = perform_comprehensive_analysis(df, name, pure_code, config, frequency='日线',
                                                rag_block=rag_block, instruction=instruction)
        elapsed = (time.time() - t0) * 1000
        _record_usage(get_last_usage(), 'analysis', round(elapsed), True)
        log.info(f"[AIService]   ↳ ✓ AI分析完成, 结果长度={len(result) if result else 0} [{elapsed:.0f}ms]")
        return result, None
    except Exception as e:
        elapsed = (time.time() - t0) * 1000
        _record_usage(get_last_usage(), 'analysis', round(elapsed), False)
        if isinstance(e, AIUnavailableError):
            # T198：上游 LLM 不可用 ⇒ 归类为**返回值**（路由映射 502/503），
            # 不再 `raise` 成 500 —— 同一失败的档位不再随「走 err 还是走 raise」漂移。
            # T210：用 AIFailure(kind=dependency) 携带类别 —— 即便上游文案含「未配置/请先」，
            # 也不会被路由的中文子串判据误判成「本地未就绪」。
            log.warning(f"[AIService]   ↳ ✗ AI 上游不可用: {e} [{elapsed:.0f}ms]")
            return None, AIFailure(str(e), AIFailure.DEPENDENCY)
        log.error(f"[AIService]   ↳ ✗ AI分析异常: {e} [{elapsed:.0f}ms]")
        traceback.print_exc()
        raise


def run_ai_query(code, name, query, use_data=True, model_id=None, strategy=None, market=None):
    """运行AI提问"""
    log.info(f"[AIService] ── 开始AI提问 ── code={code} name={name} query={query[:80]}{'...' if len(query)>80 else ''}" + (f" model={model_id}" if model_id else ""))

    config, err = get_active_model_config(model_id)
    if err:
        log.warning(f"[AIService]   ↳ ✗ {err}")
        return None, err

    prompt = _build_query_prompt(code, name, query, use_data, strategy, market=market)

    log.info(f"[AIService]   ↳ 调用AI API...")
    t0 = time.time()
    try:
        from backend.utils.analysis_utils import call_ai_api, get_last_usage
        if model_id:
            result = call_ai_api(prompt, config)
        else:
            # 未显式指定模型 → 跨模型自动兜底（某模型不可用自动切下一个启用模型）
            from backend.utils.analysis_utils import call_with_failover
            result = call_with_failover(prompt)
        elapsed = (time.time() - t0) * 1000
        _record_usage(get_last_usage(), 'query', round(elapsed), True)
        log.info(f"[AIService]   ↳ ✓ AI回答完成, 结果长度={len(result) if result else 0} [{elapsed:.0f}ms]")
        return result, None
    except Exception as e:
        elapsed = (time.time() - t0) * 1000
        _record_usage(get_last_usage(), 'query', round(elapsed), False)
        if isinstance(e, AIUnavailableError):
            # T198：同 run_ai_analysis —— 上游不可用归类返回（502/503），不冒用 500。
            # T210：同 run_ai_analysis —— 用结构化 kind 携带类别（不靠文案）。
            log.warning(f"[AIService]   ↳ ✗ AI 上游不可用: {e} [{elapsed:.0f}ms]")
            return None, AIFailure(str(e), AIFailure.DEPENDENCY)
        log.error(f"[AIService]   ↳ ✗ AI调用异常: {e} [{elapsed:.0f}ms]")
        traceback.print_exc()
        raise


# ── 专业策略口令预设（完整分析师思路，命中时替换默认提问框架） ──
# ══════════════════════════════════════════════════════════════
# 热门 AI 投资 Skill 统一排版规范（2026-08-15 重构）
# 参考来源（GitHub 高星 + 热门 prompt 调研）：
#   - ZhuLinsen/daily_stock_analysis（61K⭐）：决策仪表盘（买入/观望/卖出）+ 舆情情绪/业绩预期/风险警报/利好催化 + 理想买入价/止损价/目标价
#   - virattt/ai-hedge-fund（49.6K⭐）：多角色对抗（多头/空头/基本面/技术/风控）+ 结构化推理 + 置信度评分
#   - 年度 AI 提示词榜首《5 Phase 深度分析》：信号灯评级 + 关键财务表 + 估值仪表盘 + 未来监控清单（证伪条件触发退出）
#   - 小红书/中文平台热门 prompt 共识：结论先行、具体数字、禁止空话套话、风险分档
# 落地方式：每个策略保留自身核心分析侧重，报告排版统一按此规范输出。
# 模板存储：backend/ai/prompts/*.txt，通过 loader.render_template() 加载。
# ══════════════════════════════════════════════════════════════

STRATEGY_PRESETS = {
    'comprehensive': {
        'name': '综合深度分析',
        'desc': '五维深度研报：核心结论+综合评分、趋势研判、技术信号、基本面、资金流向、风险提示与操作策略',
        'prompt': render_template('comprehensive', name='{name}', code='{code}')
    },
    'trend': {
        'name': '趋势跟踪策略',
        'desc': '趋势跟踪：均线排列判断趋势方向、ADX 强度确认、顺势买入条件与趋势反转离场信号',
        'prompt': render_template('trend', name='{name}', code='{code}')
    },
    'swing': {
        'name': '波段操作策略',
        'desc': '波段操作：超买超卖位置、量价配合、明确买入区间/目标价/止损价与盈亏比评估',
        'prompt': render_template('swing', name='{name}', code='{code}')
    },
    'value': {
        'name': '价值投资策略',
        'desc': '价值投资：PE/PB 估值分位、ROE 盈利质量、财务健康、安全边际与分批买入价位',
        'prompt': render_template('value', name='{name}', code='{code}')
    },
    'sentiment': {
        'name': '短线情绪策略',
        'desc': '短线情绪：量价关系、资金动向、情绪温度、触发式买卖条件与快进快出纪律',
        'prompt': render_template('sentiment', name='{name}', code='{code}')
    },
    'risk': {
        'name': '风险控制策略',
        'desc': '风险控制：风险清单+严重程度、三档止损位、仓位上限、回撤警戒线与应急预案',
        'prompt': render_template('risk', name='{name}', code='{code}')
    },
    'financial': {
        'name': '财报深度解读',
        'desc': '财报深度解读：盈利质量杜邦拆解、财务结构、成长性真实性、财务风险信号与健康评级',
        'prompt': render_template('financial', name='{name}', code='{code}')
    },
    'bull_bear': {
        'name': '多空辩论分析',
        'desc': '多空辩论：多头与空头针锋相对的论据交锋、关键分歧点与最终裁决',
        'prompt': render_template('debate', name='{name}', code='{code}')
    },
}

# T88：策略模式「输出结构要求」二选一 —— 策略 preset 框架（backend/ai/prompts/*.txt）本身已完整
# 给出输出结构与排版规范；原实现在策略模式下**再叠加**整套「分类输出指引」（`_GUIDES`）＝同一类
# 要求写两遍，白占 head 预算（实测策略=comprehensive 叠加 ~370 字，head 增量 818 → ~498）。
# 策略模式改用下面这一句「结构跟随」提示；整套分类指引只在**非策略模式**下附加。
_STRATEGY_OUTPUT_TAIL = (
    '请严格按上述策略框架的结构与维度输出：结论先行、数据驱动、禁止空话；'
    '数据缺失项注明"本地数据源未提供"。'
)




# ══════════════════════════════════════════════════════════════
# 标准完整数据包：本地处理好的全部真实数据（紧凑格式，省 token）
# AI 分析/普通提问共用，避免"数据不足"且不重复喂原始数据
# ══════════════════════════════════════════════════════════════
def _build_market_flow_blocks(code):
    """T255：资金流向 / 新闻舆情 / 龙虎榜 三个「催化因素」相关块（供两处复用）。

    `_build_data_snapshot`（/ai/stream、/ai/agent 提问）与综合分析 `_build_analysis_prompt`
    （/api/analysis/ai）共用同一份块构造 —— 综合分析默认档要求第 6 节「催化因素
    （业绩/行业/政策/资金面）」，此前只喂 K线/技术指标/基本面 ⇒ 无资金面/新闻数据却要求分析，
    AI 被迫编造。失败模块自动降级（返回空列表），与 _build_data_snapshot 原口径一致。
    """
    blocks = []
    # 资金流向
    try:
        from .stock_service import get_capital_flow
        cf = get_capital_flow(code)
        if cf:
            def _f(v):
                return f'{v:,.0f}' if v is not None else '--'
            detail = (f"超大单 {_f(cf.get('super_net'))}  大单 {_f(cf.get('big_net'))}  "
                      f"中单 {_f(cf.get('mid_net'))}  小单 {_f(cf.get('small_net'))}")
            blocks.append(
                '【资金流向】(来源:' + str(cf.get('source', '?')) + ' ' + str(cf.get('date', '--')) + ')'
                + f"主力净流入 {_f(cf.get('main_net'))} 元(占比{cf.get('main_pct', 0)}%)  近5日主力 {_f(cf.get('main_5d'))}" + chr(10)
                + detail
            )
    except Exception:
        pass
    # 新闻舆情
    try:
        from .stock_service import get_stock_news
        news = get_stock_news(code, limit=3)
        if news:
            lines = [f"- {n['time']} {n['title']}" for n in news]
            blocks.append('【新闻舆情】' + chr(10) + chr(10).join(lines))
    except Exception:
        pass
    # 龙虎榜
    try:
        from .stock_service import get_lhb_record
        lhb = get_lhb_record(code)
        if lhb and lhb.get('count', 0) > 0:
            blocks.append('【龙虎榜】' + f"历史上榜 {lhb['count']} 次，最近 {lhb.get('latest', '--')}（{', '.join(lhb.get('records', []))}）")
    except Exception:
        pass
    return blocks


def _build_data_snapshot(code, name, df=None, is_commodity=False):
    """组装标准数据快照：技术指标+基本面+实时行情+资金流+新闻+缠论。失败模块自动降级。"""
    from backend.utils.analysis_utils import prepare_analysis_params, irregular_note
    if df is None:
        df = get_history_kline(code)
    pure = code.replace('sh', '').replace('sz', '').replace('bj', '').replace('.', '')
    blocks = []
    # 1) 技术指标（含补全字段：涨跌幅/52周高低/振幅/MACD柱）
    if df is not None and len(df):
        try:
            p = prepare_analysis_params(df, name, pure)
            # M99：窗口含「无涨跌幅交易日」时，52周高低 / 区间涨跌幅 / 最大单日涨跌 等
            #   派生值会显得离谱（次新股 601091 52周高 82.59 距现价 -73.5%）——
            #   给模型一句**中性口径注记**（同 M97 前端判据与措辞），避免其把派生值当常态解读。
            _irr_note = irregular_note(p.get('irregular_days') or 0)
            blocks.append(
                '【技术指标】'
                # DM-119：0 值（横盘振幅/涨跌幅恰为 0）不再被 or '--' 吞掉——0 是有效数据不是缺失
                + f"现价 {p['cur']:.2f}  成交量 {p['volume']:.0f}  量比 {p['vol_ratio']:.2f}  振幅 {p.get('amplitude') if p.get('amplitude') not in (None, '') else '--'}%"
                 + chr(10)
                + f"涨跌幅: 近5日 {p.get('chg_5d') if p.get('chg_5d') not in (None, '') else '--'}%  近20日 {p.get('chg_20d') if p.get('chg_20d') not in (None, '') else '--'}%  52周高 {p.get('high_52w') if p.get('high_52w') not in (None, '') else '--'} / 低 {p.get('low_52w') if p.get('low_52w') not in (None, '') else '--'}"
                 + (chr(10) + '口径注记: ' + _irr_note if _irr_note else '') + chr(10)
                + f"均线 MA5 {p['ma5']}  MA20 {p['ma20']}  MA60 {p['ma60']}" + chr(10)
                + f"MACD DIF {p['macd']:.3f}  DEA {p['dea']:.3f}  柱 {p['macd_hist']:.3f}" + chr(10)
                + f"RSI(14) {p['rsi']:.1f}  CCI {p['cci']:.1f}  KDJ K {p['kdj_k']:.1f} D {p['kdj_d']:.1f} J {p['kdj_j']:.1f}" + chr(10)
                + f"ADX {p['adx']:.1f}  +DI {p['plus_di']:.1f}  -DI {p['minus_di']:.1f}" + chr(10)
                + f"支撑 {p['support']}  阻力 {p['resistance']}  止损 {p['stop_loss']}" + chr(10)
                + f"多空信号: 看涨{p['bull_count']} 看跌{p['bear_count']} 净{p['net']}"
            )
        except Exception as e:
            log.warning(f"[Snapshot] 技术指标失败: {e}")
    # 2) 基本面
    try:
        # 商品无基本面（无 ROE/营收/资产负债）—— 直接跳过，不白等 datacenter+akshare 双源失败
        fund = None if is_commodity else get_fundamental_snapshot(code)
        if fund:
            blocks.append(
                '【基本面】(报告期 ' + str(fund.get('report_date', '--')) + ')'
                + f"EPS {fund.get('eps', '--')}  每股净资产 {fund.get('bvps', '--')}  总市值 {fund.get('market_cap', '--')}" + chr(10)
                + f"ROE {fund.get('roe', '--')}%  毛利率 {fund.get('gross_margin', '--')}%  净利率 {fund.get('net_margin', '--')}%  负债率 {fund.get('debt_ratio', '--')}%" + chr(10)
                + f"营收同比 {fund.get('rev_growth', '--')}%  净利润同比 {fund.get('profit_growth', '--')}%"
            )
    except Exception:
        pass
    # 3) 实时行情（含振幅/涨跌/成交额）
    try:
        from .stock_service import get_realtime_data
        if is_commodity:
            # 商品：用自己数据源的实时价（含涨跌幅口径与单位，和页面完全一致）
            from .commodity_service import get_realtime as _cmd_rt
            from .commodity_service import scale_of as _sc2, meta_of as _mo2
            _q = (_cmd_rt([code]) or {}).get(code) or {}
            _s2 = _sc2(_mo2(code) or {})
            _px = _q.get('price')
            _px = round(_px * _s2, 6) if isinstance(_px, (int, float)) else _px
            if _px:
                # 注意：这里**不给 change/changePercent** —— 商品的涨跌幅口径由
                # 【标的类型】块统一给出（国内较昨结、外盘较前收）。若此处再按 prev_settle 算一遍，
                # 外盘会出现第二个数字（-4.07% vs -0.09%）让模型无所适从。
                rt = {'price': _px, 'amount': '--'}
            else:
                rt = None
        else:
            rt = get_realtime_data(code)
        if rt and rt.get('price'):
            blocks.append(
                '【实时行情】'
                + f"现价 {rt.get('price')}  涨跌 {rt.get('change', '--')} ({rt.get('changePercent', '--')}%)"
                + f"  成交额 {rt.get('amount', '--')}"
            )
    except Exception:
        pass
    # 4) 资金流向 / 5) 新闻舆情 / 5.5) 龙虎榜 —— T255 提取为 _build_market_flow_blocks 供综合分析复用
    # 商品跳过：资金流/龙虎榜是 A 股专有，新闻对商品意义不同
    if not is_commodity:
        blocks.extend(_build_market_flow_blocks(code))
    # 5.6) 融资融券
    try:
        from .stock_service import get_margin_flow
        m = None if is_commodity else get_margin_flow(code)
        if m:
            zbz = m.get('rzyezb')
            zb = f"{zbz:.2f}" if zbz is not None else '--'
            blocks.append(
                '【融资融券】'
                + f"融资余额 {m.get('rzye', 0):,.0f}  融券余额 {m.get('rqye', 0):,.0f}  融资占比 {zb}%"
            )
    except Exception:
        pass
    # 5.7) 股东户数
    try:
        from .stock_service import get_shareholder_count
        h = None if is_commodity else get_shareholder_count(code)
        if h:
            blocks.append(
                '【股东户数】'
                + f"{h.get('holder_num', 0):,.0f} 户（环比 {h.get('holder_num_ratio', 0):+.1f}%，筹码{'集中' if h.get('change', 0) < 0 else '分散'}）"
            )
    except Exception:
        pass
    # 6) 缠论结构（完整版：笔/线段/中枢/线段中枢/买卖点/线段买卖点/背驰，紧凑格式省 token）
    try:
        from .chan_service import analyze_chan
        ch = {'error': 'commodity'} if is_commodity else analyze_chan(df, code)
        if 'error' not in ch:
            sub = []
            sub.append(f"笔{len(ch.get('bi',[]))} 线段{len(ch.get('segments',[]))} 中枢{len(ch.get('zs',[]))} 线段中枢{len(ch.get('seg_zs',[]))}")
            sub.append(f"买卖点{len(ch.get('bsp',[]))} 线段买卖点{len(ch.get('seg_bsp',[]))} 背驰{len(ch.get('beichi',[]))}")
            zs = ch.get('zs', []) or []
            if zs:
                sub.append('笔中枢: ' + '；'.join(f"{z['begin_time']}~{z['end_time']} {z['low']}-{z['high']}" for z in zs[-3:]))
            seg_zs = ch.get('seg_zs', []) or []
            if seg_zs:
                sub.append('线段中枢: ' + '；'.join(f"{z['begin_time']}~{z['end_time']} {z['low']}-{z['high']}" for z in seg_zs[-2:]))
            bsp = ch.get('bsp', []) or []
            if bsp:
                sub.append('笔买点: ' + '；'.join(f"{b['time']}{b['label']}@{b['price']}" for b in bsp[-4:]))
            seg_bsp = ch.get('seg_bsp', []) or []
            if seg_bsp:
                sub.append('线段买卖点: ' + '；'.join(f"{b['time']}线段{b['label']}@{b['price']}" for b in seg_bsp[-3:]))
            beichi = ch.get('beichi', []) or []
            if beichi:
                sub.append('背驰: ' + '；'.join(f"{b['time']}{'线段' if b['level']=='seg' else '笔'}{'顶' if b['type']=='top' else '底'}" for b in beichi[-4:]))
            blocks.append('【缠论结构】' + ' | '.join(sub))
    except Exception:
        pass
    if not blocks:
        return '（本地数据获取失败，请谨慎分析并注明数据缺失）'
    return chr(10) + chr(10).join(blocks)


def _build_fundamental_partial_block(fund):
    """T254：无行情 fallback 下的「部分可用数据·基本面」块（缺失维度显式 '--' 即「未提供」）。

    新上市股 K线三源皆空但基本面可用（get_fundamental_snapshot 实有 rev_growth/profit_growth），
    fallback 分支不再整体丢弃。datacenter 源 B 只回 report_date/eps/roe/rev_growth/profit_growth
    字段子集，缺失维度用 '--' 标注，与 _build_data_snapshot 的基本面块口径一致。
    """
    return (
        '【部分可用数据·基本面】(报告期 ' + str(fund.get('report_date', '--')) + ')'
        + chr(10)
        + f"EPS {fund.get('eps', '--')}  每股净资产 {fund.get('bvps', '--')}  ROE {fund.get('roe', '--')}%" + chr(10)
        + f"毛利率 {fund.get('gross_margin', '--')}%  净利率 {fund.get('net_margin', '--')}%  负债率 {fund.get('debt_ratio', '--')}%" + chr(10)
        + f"营收同比 {fund.get('rev_growth', '--')}%  净利润同比 {fund.get('profit_growth', '--')}%"
    )


def _classify_question(query):
    """问题类型识别（智能化适配）：把提问分成 技术/基本面/资金/风险/综合/闲聊 六类。

    返回 (type, output_guide)：
      type: 'tech' | 'fund' | 'money' | 'risk' | 'comprehensive' | 'chat'
      output_guide: 针对该类型的中文输出指引（动态调整 AI 的深度/结构/表述）

    两种入参：
      - 传入类型代号（'tech'/'fund'/...）：直接返回对应指引（策略模式使用，策略约定优先于提问关键词）
      - 传入自然语言提问：按关键词匹配（技术 > 基本面 > 资金 > 风险 > 综合 > 闲聊，
        同一关键词出现在多类时先匹配到的类生效，如"止损"属技术也属风险，按优先级取技术）
    """
    _GUIDES = {
        'chat': (
            '用户只是简单问候或闲聊，并非要分析具体股票。'
            '请用 1-2 句简短友好的中文回应即可，不要展开长篇分析；'
            '可顺带提示用户：输入股票代码（如 000001）后可进行专业分析。'
        ),
        'tech': (
            '用户关注【技术分析】。请输出（对齐热门AI投资skill风格，结论先行、具体数字、禁止空话）：'
            '开头第一行给出决策仪表盘：`> 🔴 卖出 / 🟡 观望 / 🟢 买入 ｜ 综合评分 XX/100 ｜ 置信度 XX%`'
            '1) 趋势阶段判断（上升/下降/震荡，依据均线排列与 ADX）'
            '2) 关键价位三件套（表格）：支撑位 / 阻力位 / 止损位（引用真实数据数值）'
            '3) 技术信号解读（MACD/RSI/KDJ 金叉死叉、超买超卖、量价配合）'
            '4) 多头逻辑 vs 空头逻辑各一条（引用具体数据）'
            '5) 监控清单：什么信号出现则判断失效（证伪条件）。数据缺失的维度明确注明，不编造。'
        ),
        'fund': (
            '用户关注【基本面】。请输出（对齐热门AI投资skill风格）：'
            '开头第一行给出信号灯评级：`> 🔴 回避 / 🟡 观望 / 🟢 关注 ｜ 综合评分 XX/100`'
            '1) 盈利质量（ROE/毛利率/净利率，用表格：指标/数值/评价）'
            '2) 成长性（营收同比/净利润同比）'
            '3) 财务健康（资产负债率/现金流/每股净资产）'
            '4) 估值仪表盘（当前估值相对自身历史的贵贱判断）'
            '5) 风险警报（表格：风险项/级别/依据）+ 监控清单（财务数据出现什么变化则判断失效）。'
            '全部用真实数据说话，数据缺失明确注明"本地数据源未提供"。'
        ),
        'money': (
            '用户关注【资金面】。请输出（对齐热门AI投资skill风格）：'
            '开头第一行给出资金态度评级：`> 🔴 资金撤离 / 🟡 分歧观望 / 🟢 资金流入 ｜ 评分 XX/100`'
            '1) 主力资金当日与近5日动向（净流入/流出金额）'
            '2) 大单/超大单结构（超大单、大单、中单、小单）'
            '3) 融资融券变化与杠杆资金态度'
            '4) 筹码集中度（股东户数变化）与游资动向（龙虎榜）'
            '5) 资金意图结论（吸筹/派发/观望）+ 监控清单（什么资金信号出现则判断失效）。'
        ),
        'risk': (
            '用户关注【风险与风控】。请输出（对齐热门AI投资skill风格）：'
            '开头第一行给出风险等级：`> 🔴 高风险 / 🟡 中风险 / 🟢 低风险 ｜ 综合评分 XX/100`'
            '1) 风险清单（表格：风险项/严重级别/依据，按严重程度排序；含财务风险/退市/流动性/减持/解禁）'
            '2) 财务风险（亏损/高负债/持续经营能力，特别关注 ST/退市风险）'
            '3) 关键止损位与仓位上限（给出具体数值）'
            '4) 应急预案：出现什么信号立即离场（明确触发条件）。风险提示要具体可操作，不空喊。'
        ),
        'strategy': (
            # DM-119：操作策略类型——原"给出具体的操作策略和仓位建议"含"仓位"被误分到 risk，
            # 输出风险清单而非操作动作；独立类型确保输出 买卖动作/仓位/目标价
            '用户需要【操作策略建议】。请输出（对齐热门AI投资skill风格）：'
            '开头第一行给出决策仪表盘：`> 🔴 卖出 / 🟡 观望 / 🟢 买入 ｜ 综合评分 XX/100 ｜ 置信度 XX%`'
            '1) 核心观点：看多/看空/观望 + 一句话理由'
            '2) 操作策略：短线（1-2周）与中线（1-3月）的分步操作建议（买入/持有/卖出/回避）'
            '3) 仓位建议：总仓位比例 + 分批建仓/减仓节奏（给出具体数字）'
            '4) 关键价位：买入区间 / 止损价 / 目标价（引用真实数据）'
            '5) 监控清单：出现什么信号则策略失效（证伪条件）。'
        ),
        'comprehensive': (
            '用户需要【完整专业分析】。请输出结构完整的研报（markdown），严格对齐热门AI投资skill排版规范：'
            '① 决策仪表盘（第一行）：`> 🔴 卖出 / 🟡 观望 / 🟢 买入 ｜ 综合评分 XX/100 ｜ 置信度 XX%`'
            '② ## 核心结论与评级：一句话定性 + 分项评分（技术面/基本面/资金面/情绪面）'
            '③ ## 舆情情绪与业绩预期：情绪温度 + 业绩预期方向'
            '④ ## 趋势研判与技术信号（均线/MACD/RSI/KDJ，关键价位三件套表格）'
            '⑤ ## 基本面分析（ROE/盈利/成长/负债，指标表格）'
            '⑥ ## 资金面与市场情绪（主力资金/融资融券/筹码）'
            '⑦ ## 风险警报（表格：风险项/级别/依据）+ 利好催化'
            '⑧ ## 多空双视角：多头逻辑 vs 空头逻辑各一条（引用具体数据）'
            '⑨ ## 决策建议：操作策略 + 仓位 + 关键价位（买入区间/止损价/目标价）+ 触发条件'
            '⑩ ## 监控清单：【证伪条件】——出现什么数据则本结论不成立，立即退出。'
            '结论先行，每个结论必须带具体数字支撑，禁止空话套话。'
        ),
    }
    # 入参为类型代号 → 直接返回对应指引（策略模式）
    if query in _GUIDES:
        return query, _GUIDES[query]
    q = query or ''
    # 关键词匹配（按优先级）
    if any(k in q for k in ['你好', '您好', '谢谢', '感谢', '在吗', '哈喽', 'hi ', 'hello', '你是谁', '你能做什么']):
        return 'chat', _GUIDES['chat']
    if any(k in q for k in ['技术', '均线', 'MA', 'MACD', 'RSI', 'KDJ', '支撑', '阻力', 'K线', '走势',
                            '形态', '买卖点', '缠论', '趋势', '金叉', '死叉', '超买', '超卖', '量能', '量价', '止盈']):
        return 'tech', _GUIDES['tech']
    if any(k in q for k in ['基本面', '财务', '财报', 'ROE', '业绩', '盈利', '营收', '利润', '估值',
                            'PE', 'PB', '市盈率', '市净率', '负债', '毛利率', '净利率', '每股收益', 'EPS', '现金流', '分红']):
        return 'fund', _GUIDES['fund']
    if any(k in q for k in ['资金', '主力', '大单', '净流入', '净流出', '龙虎榜', '游资', '北向',
                            '融资', '融券', '筹码', '股东户数', '换手']):
        return 'money', _GUIDES['money']
    # DM-119：操作策略类独立判断（放 risk 前）——"操作策略/仓位建议"原含"仓位"被误分到 risk，输出风险清单而非操作动作
    if any(k in q for k in ['操作策略', '仓位建议', '怎么操作', '如何操作', '买卖建议', '策略建议', '买入建议', '卖出建议']):
        return 'strategy', _GUIDES['strategy']
    if any(k in q for k in ['风险', '退市', 'ST', '仓位', '止损', '危险', '暴雷', '崩盘', '安全']):
        return 'risk', _GUIDES['risk']
    return 'comprehensive', _GUIDES['comprehensive']


# M62（DM-435）：数据区最低保障——提问过长时 head 会吃光 4000 预算，原实现 remaining 落 200 保底后
# 数据块只剩 ~120 字 RAG 头、连「【真实数据】/不要编造」引导语都被切走 ⇒ AI 无真实数据却零提示。
# 让数据区（引导语 + 真实快照）至少保有 _DATA_MIN_BUDGET 字，不足时先截**模板化 output_guide**（人人相同）。
_DATA_MIN_BUDGET = 1200


def _commodity_df(code):
    """商品日线 → DataFrame（供 _build_data_snapshot 复用同一套技术指标摘要）。

    T709（2026-11-21 修）：原实现有三个硬伤 ——
      ① `c.replace('hf_', '')` 会把 `hf_GC` 变成 `GC`，而 `_BY_CODE` 的 key 是完整 code
         ⇒ **外盘商品的 AI 数据恒为空**（国内 nf_ 恰好不受影响，所以一直没暴露）；
      ② 没有做单位换算 ⇒ 沪银给 AI 的是 9687（元/千克），而页面显示 9.687（元/克），
         AI 与用户看到的数字对不上；
      ③ `df['volume'] = 0.0` 把成交量清零，量比/量能类指标全失真。
    """
    try:
        import pandas as _pd
        from .commodity_service import fetch_daily, resolve_code, scale_of, meta_of
        c = resolve_code(code)
        if not c:
            return _pd.DataFrame()
        meta = meta_of(c)
        if not meta:
            return _pd.DataFrame()
        rows = fetch_daily(meta)          # ← 传 meta，绝不靠字符串替换猜 code
        if not rows:
            return _pd.DataFrame()
        df = _pd.DataFrame(rows)
        df['date'] = _pd.to_datetime(df['date'], errors='coerce')
        # 与页面/接口保持同一展示单位（元/千克→元/克、美分/磅→美元/吨）
        s = scale_of(meta)
        if s != 1.0:
            for _c in ('open', 'high', 'low', 'close'):
                if _c in df.columns:
                    df[_c] = df[_c] * s
        if 'volume' not in df.columns:
            df['volume'] = 0.0
        return df.dropna(subset=['date']).sort_values('date').reset_index(drop=True)
    except Exception as e:
        log.warning(f"[AIService] 商品数据获取失败 {code}: {type(e).__name__}: {e}")
        return __import__('pandas').DataFrame()


def _build_query_prompt(code, name, query, use_data=True, strategy=None, out_flags=None, market=None):
    """构建提问 prompt（非流式/流式共用）。

    关键设计（防提问丢失 + 智能化适配）：
    - 用户提问【永远完整保留】：放在 prompt 最前面，不参与截断；
      保证提问不因长度/格式被截断（历史教训：策略模式下用户提问曾被整体丢弃、simplify 尾部截断吞提问）。
    - 按问题类型动态调整输出指引：_classify_question 识别技术/基本面/资金/风险/综合/闲聊，
      附加对应的深度/结构/表述要求。
    - 策略框架附加在提问之后（策略是对分析方式的约束，不替代用户提问）。
    - 数据区优先级（M62）：**引导语 > 真实快照 > RAG**；提问过长时先截模板化 output_guide，
      再截数据区尾部（RAG 先丢、快照次之），**引导语与提问永不截断**。
    - 截断可观测（M63）：`out_flags` 为可选 dict 出参，数据被截断时写入
      `data_truncated` / `snapshot_truncated` / `snapshot_kept`（真实快照保留字数）/ `rag_dropped`
      四个键，供上层（`stream_ai_query`）以 `__NOTICE__:` 事件把「数据未完整随附」透传前端。
      不传（None）时行为与旧版完全一致——**不破坏 3 个既有调用点**。
    - RAG 召回可观测（T151）：数据区组装时并入 `rag_state`（ok/empty/failed/disabled），
      供上层把「本次回答未包含历史分析上下文」（召回为空/检索失败）也透传前端（DM-373 家族）。
      **仅在取到行情数据的路径上报**——无数据路径已由 prompt 内 fallback 说明，避免双重降级文案。
    """
    data = None
    if use_data and code:
        log.info(f"[AIService]   ↳ 获取历史数据用于上下文...")
        # T681：商品/外盘走 commodity_service（24h 品种），股票仍走原链路
        data = _commodity_df(code) if market == 'commodity' else get_history_kline(code)
        if data.empty:
            data = None
            log.info(f"[AIService]   ↳ 历史数据为空, 使用无上下文模式")
        else:
            log.info(f"[AIService]   ↳ 获取到 {len(data)} 条历史数据")

    pure_code = code.replace('sh', '').replace('sz', '').replace('bj', '').replace('.', '')

    # 智能化适配：策略模式的输出结构由策略 preset 框架承载；无策略时按提问内容识别类型
    # （技术/基本面/资金/风险/综合/闲聊）
    # T88：策略模式「输出结构要求」二选一 —— preset 框架已含完整结构，**不再叠加**分类输出
    # 指引，仅留一句结构跟随提示（消除同一请求内两套输出规范的语义重复 + head 冗余）。
    if isinstance(strategy, str) and strategy and strategy in STRATEGY_PRESETS:
        output_guide = _STRATEGY_OUTPUT_TAIL
    else:
        output_guide = _classify_question(query)[1]

    # ── 组装 prompt（永远保留 query；数据块优先级见下） ──
    # 头部 = 提问 + 策略框架 + 智能输出指引。提问与策略框架**任何情况下不截断**
    # （历史教训：整段字符截断会顺手把后置的「输出指引 / 数据快照引导」切掉）；
    # 但 output_guide 是**模板化常量**，当它与「真实数据」抢预算时按 M62 让路（见下）。
    query_part = f"用户提问：{query}"
    strategy_part = None
    # 策略框架（有则附加——策略是对分析方式的约束，不替代用户提问）
    if isinstance(strategy, str) and strategy and strategy in STRATEGY_PRESETS:
        preset = STRATEGY_PRESETS[strategy]
        strategy_part = f"用户执行策略：{preset['name']}\n{preset['prompt'].format(name=name, code=pure_code)}"

    def _assemble_head(guide_text):
        parts = [query_part]
        if strategy_part:
            parts.append(strategy_part)
        if guide_text:
            parts.append(guide_text)
        return '\n\n'.join(parts)

    head = _assemble_head(output_guide)

    if data is not None and pure_code:
        log.info(f"[AIService]   ↳ 组装标准数据快照...")
        snapshot = _build_data_snapshot(code, name, data, is_commodity=(market == 'commodity'))
        # T709：商品必须在 prompt 里声明「标的类型 + 计价单位 + 涨跌幅口径」。
        #   否则模型会拿股票的框架硬套：编造市盈率/市净率/股本，把「758.28」当成元/股，
        #   也会把「较昨结 -2.61%」误读成相对昨收。这段只在 market=='commodity' 时注入，不影响股票链路。
        if market == 'commodity':
            try:
                from .commodity_service import meta_of, get_realtime
                _m = meta_of(code) or {}
                _q = (get_realtime([code]) or {}).get(code) or {}
                # ★ 单位换算是横切关注点：get_realtime 返回的是**原始价**（元/千克、美分/磅），
                #   所有对外出口都必须过 scale_of，否则同一品种在不同地方出现两个量级
                #   （本轮实测踩到：AI 上下文里沪银写成 9687 元/克，页面是 9.687）。
                from .commodity_service import scale_of as _sc
                _s = _sc(_m)

                def _scv(v):
                    return round(v * _s, 6) if isinstance(v, (int, float)) else v

                _is_cn = _m.get('market') == 'cn'
                _settle = _scv(_q.get('prev_settle'))
                _vol = _q.get('volume')
                _oi = _q.get('oi')
                _px = _scv(_q.get('price'))
                # ── 涨跌幅口径必须与页面/接口完全一致 ──
                #   国内期货：较**昨结算**（行情源自带，行业口径）
                #   外盘：较**日K前收** —— 外盘 hq 的 [7] 字段不能当昨收用
                #   （实测纽约黄金 [7]=3685.5，而日K前收=3538.5；拿 [7] 算会得到 -4.07%，
                #     与页面显示的 -0.09% 冲突，用户会以为两处数据有一个坏了）
                if _is_cn and _settle:
                    _base, _basev = '较昨结算', _settle
                else:
                    try:
                        from .commodity_service import get_prev_close as _gpc
                        _basev = _scv(_gpc(code))
                    except Exception:
                        _basev = None
                    _base = '较上一交易日收盘'
                _pct = round((_px - _basev) / _basev * 100, 2) if (_px and _basev) else None
                snapshot = (
                    '【标的类型】大宗商品（期货/现货合约，不是股票）\n'
                    f"名称 {_m.get('name', name)}  代码 {code}  交易所 {_m.get('exchange', '--')}  "
                    f"计价单位 {_m.get('unit', '--')}\n"
                    # 实时价必须显式给：快照里的「现价」是**日K末根收盘**（上一交易日），
                    # 与用户页面上看到的实时价可能差 1~2%，不写清楚模型会拿昨收当现价回答。
                    + (f"实时价 {_px} {_m.get('unit', '')}　" if _px else '')
                    + (f"涨跌幅 {_pct:+.2f}%（{_base}" + (f" {_basev}" if _basev else '') + '）　' if _pct is not None else '')
                    + (f"成交量 {_vol:.0f}　" if isinstance(_vol, (int, float)) and _vol else '')
                    + (f"持仓量 {_oi:.0f}" if isinstance(_oi, (int, float)) and _oi else '')
                    + '\n'
                    '分析要点：商品没有市盈率/市净率/总市值/股本/涨跌停限制，请勿编造这些字段；'
                    '应围绕供需、库存、基差与跨市价差、季节性、成本与运费、美元与利率等宏观因素分析。\n\n'
                ) + snapshot
            except Exception as _e:
                log.warning(f"[AIService] 商品上下文注入失败 {code}: {type(_e).__name__}: {_e}")
        # M62：数据区**优先级 = 引导语 > 真实快照 > RAG**。
        # 原实现把 RAG 前置（`rag + '\n\n' + 引导语+快照`）再按 `[:remaining-80]` **保头截尾** ⇒
        # 预算不足时先丢的是「后置的真实快照」、RAG 恒存活 ⇒ 优先级与重要性**倒挂**
        # （快照是「不要编造」的事实源，RAG 只是历史/记忆辅助）。改为 RAG 后置 ⇒ 截尾先丢 RAG。
        data_guide = (
            f"以下为系统从本地数据源抓取的【真实数据】，请基于它们分析，不要编造；"
            f"数据确实缺失的项才注明'本地数据源未提供'："
        )
        core = f"{data_guide}\n\n{snapshot}"
        # RAG 检索增强：注入历史分析、记忆、新闻等上下文（**后置**，让位优先级最低）
        # T151：传入 out_flags 记录 `rag_state`（ok/empty/failed/disabled）——召回为空/失败时上层下发中性提示。
        rag_block = _get_rag_block(code, out_flags)
        data_block = core if not rag_block else core + '\n\n' + rag_block

        remaining = 4000 - len(head)
        # M62：数据区最低保障——提问过长（head 挤占预算）时，先让**模板化的 output_guide** 让位，
        # 而不是让「真实数据」整段消失（原实现 remaining 落 200 保底后数据块只剩 ~120 字 RAG 头、
        # 连「【真实数据】/不要编造」引导语都被切走）。
        if remaining < _DATA_MIN_BUDGET:
            _borrow = _DATA_MIN_BUDGET - remaining
            head = _assemble_head(output_guide[:max(len(output_guide) - _borrow, 0)])
            remaining = max(4000 - len(head), _DATA_MIN_BUDGET)  # 借不满（提问自身已超预算）则兜底保底
        if len(data_block) > remaining:
            _note = '\n\n（本地数据较长，已按预算截断以完整保留提问与输出指引）'
            _kept = max(remaining - len(_note), 0)
            data_block = data_block[:_kept] + _note
            # M63：把「截断是否发生 / 截到哪里 / RAG 是否完整随附」回传（供前端可见性提示）。
            # _core_len = 引导语 + 真实快照（不含后置 RAG）；截断点 `_kept` 落进 core ⇒ 真实快照被裁。
            _core_len = len(core)
            if isinstance(out_flags, dict):
                out_flags['data_truncated'] = True
                out_flags['snapshot_kept'] = min(_kept, _core_len)
                out_flags['snapshot_truncated'] = _kept < _core_len
                # rag_dropped=True 表示 RAG **未完整随附**（整个或部分被截）——语义为「历史上下文不全」。
                out_flags['rag_dropped'] = bool(rag_block) and _kept < _core_len + 2 + len(rag_block)
        elif isinstance(out_flags, dict):
            out_flags['snapshot_kept'] = len(core)
        return head + '\n\n' + data_block

    log.info(f"[AIService]   ↳ 使用无上下文模式（数据未获取到，降低深度承诺并注明）")
    # RAG 检索增强：即使无实时数据，仍注入历史上下文
    rag_block = _get_rag_block(code)
    fallback = (
        "注意：本次未能获取到本地行情数据（数据源暂不可用），"
        "请基于你已有的行业知识给出方向性判断，但必须明确标注'本地数据暂不可用'，"
        "并建议用户稍后重试以获取精确数据。"
    )
    if rag_block:
        fallback = rag_block + '\n\n' + fallback
    # T254：无行情 fallback 分支补查基本面——新上市股 K线三源皆空但基本面（营收/净利同比）可用，
    # 有则前置「部分可用数据·基本面」块（缺失维度 '--' 即「未提供」）；无则保持纯 fallback
    # （与旧版逐字一致）。基本面块置于最前：真实数据优先于历史 RAG 上下文（对齐 M62 优先级）。
    if pure_code:
        try:
            fund = get_fundamental_snapshot(code)
        except Exception:
            fund = None
        if fund:
            fallback = _build_fundamental_partial_block(fund) + '\n\n' + fallback
    return head + '\n\n' + fallback


# ── T105（T98-F1）：多轮历史单条「保头+保尾」截断 ──
# 原实现 `content[:2000]` 保头丢尾；AI 综合报告结构里「操作建议/结论」在**最后**，
# 于是多轮追问时 AI 上下文里自己上一轮的建议被整段切掉 → AI「忘记」刚给过的方案
# （T98 量化：一条 3407 字报告被 `[:2000]` 丢尾部 1407 字，含尾=False）。
# 改为超限时保留「头 1200 + 尾 700」（含省略标记），≤2000 字原样返回（与旧版行为一致）。
# ⚠️ 与 `frontend/src/views/AnalysisView.vue` 的 history 截断**同值双写**（1200 / 700 + 标记串），
#    改一处即漂移（防漂移护栏见 T95）。
_HISTORY_MSG_LIMIT = 2000
_HISTORY_HEAD_KEEP = 1200
_HISTORY_TAIL_KEEP = 700
_HISTORY_ELLIPSIS = '\n…（中间省略）…\n'

# T107（T98-F2）：多轮历史「首轮锚点」保留 —— 长会话早期确认的「用户偏好/已排除项/持仓」
# 不再整体消失。超 _HISTORY_TURN_LIMIT 条时，窗口 =「首条 user 提问」+「最近 _HISTORY_RECENT_KEEP 条」。
# ⚠️ 与 frontend/src/utils/chatHistory.js 同值双写（10 / 9），改一处即漂移。
_HISTORY_TURN_LIMIT = 10
_HISTORY_RECENT_KEEP = 9


def _select_history_window(history):
    """T107：多轮历史窗口选择。

    ≤ _HISTORY_TURN_LIMIT 条 → 原样返回；超出 → 保留「首条 user 提问」+「最近
    _HISTORY_RECENT_KEEP 条」（合计 10）。锚点已在最近窗口内时不重复补。
    route 层与 service 层共用本函数（后端单一真相源）。
    """
    hist = list(history or [])
    n = len(hist)
    if n <= _HISTORY_TURN_LIMIT:
        return hist
    recent = hist[-_HISTORY_RECENT_KEEP:]
    for idx, h in enumerate(hist):
        if isinstance(h, dict) and h.get('role') == 'user':
            if idx < n - _HISTORY_RECENT_KEEP:
                return [h] + recent
            break
    return recent


def _clip_history_content(content):
    """多轮历史单条内容截断（T105 / T98-F1）：≤2000 原样；超限保头 1200 + 尾 700。"""
    if len(content) <= _HISTORY_MSG_LIMIT:
        return content
    return content[:_HISTORY_HEAD_KEEP] + _HISTORY_ELLIPSIS + content[-_HISTORY_TAIL_KEEP:]


# T155：多轮历史「窗口截断」的用户可见性 —— T107 只决定「保留哪 10 条」（首条锚点 + 最近 9），
# 但**中间被丢弃的 N 轮**对用户零提示 ⇒ 用户会把「AI 没看到中间几轮」误当成「AI 忘了 / 没懂」。
# 对齐 M62/M63 已落地的「截断可见」口径：**真发生截断**（原始条数 > _HISTORY_TURN_LIMIT）时，
# 由 `stream_ai_query` 在**流首**下发一条**中性** `__NOTICE__`（只陈述随附范围，**不宣称错误**）；
# `n ≤ _HISTORY_TURN_LIMIT`（未截断）时**不出现**，避免无故打扰。
def _history_drop_notice(dropped, anchor_kept=True):
    """T155：窗口截断的中性文案（调用方仅在 dropped > 0 时下发）。

    anchor_kept=True 表示窗口内保留了「会话首轮」（`_select_history_window` 锚点命中）。
    """
    if anchor_kept:
        return (f"本次追问仅随附会话首轮 + 最近 {_HISTORY_RECENT_KEEP} 轮上下文"
                f"（中间 {dropped} 轮已省略）")
    return f"本次追问仅随附最近 {_HISTORY_RECENT_KEEP} 轮上下文（更早 {dropped} 轮已省略）"


def stream_ai_query(code, name, query, use_data=True, model_id=None, strategy=None, history=None,
                    history_total=None, market=None):
    """流式AI提问，yield 文本片段（SSE）。

    history: 多轮对话历史 [{role, content}, ...]，传入后 AI 记住前面问答，
    连续提问无需重新上传/重复说明（超 10 条时保留「首条 user 提问 + 最近 9 条」，
    单条超 2000 字保头+保尾截断）。
    history_total: T155 —— 窗口**截断前**的原始条数（route 层传入 `cleaned` 的长度；
        缺省（None）时按 `history` 自身长度）。用于判定「窗口是否真发生截断」并在流首
        下发中性 `__NOTICE__`；route 层传入时 `history` 已是窗口后的 ≤10 条，故必须显式带上原始条数。
    """
    log.info(f"[AIService] ── 流式AI提问 ── code={code} query={query[:60]} history={len(history or [])}轮")

    _prompt_flags = {}
    prompt = _build_query_prompt(code, name, query, use_data, strategy, out_flags=_prompt_flags, market=market)
    # 可见性提示**合并为一枚胶囊**（T155）：前端 `streamMsg.notice` 是**单值**字段
    # （`AnalysisView.vue`：`streamMsg.notice = noticeText`）⇒ 多条 `__NOTICE__` 各自 yield 会
    # **互相覆盖、只留最后一条**。同一次回答可能**既截历史又截数据**（26 轮追问 + 超长提问），
    # 故本处把所有可见性事实拼进**一条** `__NOTICE__`（` ｜ ` 连接），前端零改动即完整呈现。
    _notices = []
    # T155：多轮历史窗口截断（原始条数 > _HISTORY_TURN_LIMIT 且窗口确实丢了轮次）。
    _hist_window = _select_history_window(history)
    _hist_total = history_total if isinstance(history_total, int) else len(history or [])
    _hist_dropped = max(_hist_total - len(_hist_window), 0)
    if _hist_dropped > 0:
        _notices.append(_history_drop_notice(
            _hist_dropped, anchor_kept=len(_hist_window) > _HISTORY_RECENT_KEEP))
    # T251：单条历史内容截断（>2000 字保头+保尾）—— 与 T155 窗口截断同族，但这是「单条超长」；
    # 前端（AnalysisView.vue）已做同值截断，用户却零感知 ⇒ 补一条中性提示（对齐 T155/M63「截断可见」口径）。
    _hist_content_clipped = any(
        len((h.get('content') or '').strip()) > _HISTORY_MSG_LIMIT
        for h in (_hist_window or []) if isinstance(h, dict)
    )
    if _hist_content_clipped:
        _notices.append("本次追问中历史消息较长，已精简随附（保留每条开头与结尾，中间部分已省略）")
    # M63：长提问挤爆 4000 预算时「真实数据未完整随附」对用户可见（分两级：快照被裁（更重）> 仅 RAG 被丢（较轻））。
    if _prompt_flags.get('snapshot_truncated'):
        _notices.append(f"本次提问较长，真实行情数据仅随附前约 "
                        f"{_prompt_flags.get('snapshot_kept', 0)} 字（超预算部分已省略，AI 可能看不到完整数据）")
    elif _prompt_flags.get('rag_dropped'):
        _notices.append("本次提问较长，历史分析上下文未完整随附（部分已按预算省略）")
    # T251：RAG 召回有数据但超 800 字符被精简（_clip_rag_block）—— 与 T151 召回为空/失败同族，
    # 但这是「召回成功后的精简」，此前零提示 ⇒ 用户误以为 AI 看过全部历史。
    elif _prompt_flags.get('rag_clipped'):
        _notices.append("本次回答的历史分析上下文较多，已精简随附（较早记录可能已省略）")
    # T151：RAG 召回为空/失败对用户可见（原实现两条路径都静默返回空块 ⇒ 用户误以为 AI 看过上下文）。
    # 分档中性文案（对齐 DM-373「失败 vs 无数据」）：失败=故障；为空=本地暂无历史。二者都**不宣称**错误。
    elif _prompt_flags.get('rag_state') == RAG_STATE_FAILED:
        _notices.append("本次回答未包含该股票的历史分析上下文（检索失败，仅基于实时行情数据）")
    elif _prompt_flags.get('rag_state') == RAG_STATE_EMPTY:
        _notices.append("本次回答未包含该股票的历史分析上下文（本地暂无历史记录，仅基于实时行情数据）")
    if _notices:
        yield '__NOTICE__:' + ' ｜ '.join(_notices)
    # 记忆注入：该股票历史分析结论 + 用户反馈（越用越准）
    try:
        from .stock_memory import build_memory_prompt, record_analysis, extract_verdict_from_report
        memory_block = build_memory_prompt(code)
        if memory_block:
            prompt = prompt + '\n\n' + memory_block
    except Exception:
        memory_block = None
    from backend.utils.analysis_utils import stream_with_failover, get_last_usage
    t0 = time.time()
    full_out = ''
    ok = True
    try:
        # DM-099：改用 stream_with_failover 跨模型兜底——原实现 get_active_model_config 只取
        # 单模型 config，首模型故障（渠道挂/模型下架）直接失败，无备用模型可切；
        # failover 语义：未产出任何内容前失败 → 自动切换下一个启用模型；已产出则不切（防半截拼接）
        messages = None
        if history:
            messages = [{'role': 'system', 'content': '你是一位专业的股票分析师。'}]
            for h in _select_history_window(history):
                role = 'assistant' if h.get('role') == 'assistant' else 'user'
                content = (h.get('content') or '').strip()
                if not content:
                    continue
                messages.append({'role': role, 'content': _clip_history_content(content)})
            # 当前问题 + 最新数据上下文放最后
            messages.append({'role': 'user', 'content': prompt})
        # T665：普通提问链路**默认关思考**（实测 A/B：同问句带数据，关思考 27.5s/1252 字，
        #   开思考 103.3s/870 字 —— 快 3.8 倍且正文更长）。深度分析链路（4 步/智能体）不传，
        #   仍按 provider 配置走默认，保留推理质量。
        for kind, piece in stream_with_failover(model_id=model_id, prompt=prompt, messages=messages,
                                                with_reasoning=True, thinking='disabled'):
            if kind == 'R':
                yield f"__THINKING__:{piece}"
            else:
                full_out += piece
                yield piece
        # 正常完成：记录用量 + 沉淀本次结论到记忆（越用越准）
        _record_usage(get_last_usage(), 'stream', round((time.time() - t0) * 1000), True)
    except Exception as e:
        ok = False
        log.error(f"[AIService]   ↳ ✗ 流式异常: {e}")
        _record_usage(get_last_usage(), 'stream', round((time.time() - t0) * 1000), False)
        yield f"__ERROR__:{str(e)[:200]}"
    finally:
        if ok and full_out.strip():
            try:
                v, s, summ = extract_verdict_from_report(full_out)
                record_analysis(code, name, v, s, summ)
            except Exception:
                pass


def _rag_notice_lines(flags):
    """T252：RAG 召回相关的可见性提示（auto 链路复用 stream 链路的同族文案）。

    与 `stream_ai_query` 的 RAG notice 同口径（T151/T251）：rag_clipped 优先于
    rag_state（clipped 时 state 恒为 ok）；只陈述随附范围，不宣称错误。
    """
    lines = []
    if flags.get('rag_clipped'):
        lines.append("本次分析的历史分析上下文较多，已精简随附（较早记录可能已省略）")
    elif flags.get('rag_state') == RAG_STATE_FAILED:
        lines.append("本次分析未包含该股票的历史分析上下文（检索失败，仅基于实时行情数据）")
    elif flags.get('rag_state') == RAG_STATE_EMPTY:
        lines.append("本次分析未包含该股票的历史分析上下文（本地暂无历史记录，仅基于实时行情数据）")
    return lines


def stream_auto_analysis(code, name, model_id=None, strategy=None):
    """智能分析：单请求串行 4 步，yield (step_name, text_chunk)。

    每步开始时 yield ('__STEP__', step_name)，随后逐块 yield (None, piece)。
    前端只发一个 fetch、只用一个 AbortController，彻底消除连续请求的时序/连接竞态。
    strategy: 专业策略口令 key，命中时每步沿用该策略的分析框架。
    """
    tasks = [
        ('趋势研判', '请综合全面分析这只股票：趋势研判、技术信号、关键价位'),
        ('基本面分析', '分析这只股票的基本面和财务数据，评估盈利质量和成长性'),
        ('风险提示', '列出这只股票的主要风险，包括财务风险和退市风险'),
        ('操作策略', '给出具体的操作策略和仓位建议'),
    ]
    log.info(f"[AIService] ── 智能分析(单请求4步) ── code={code} name={name} strategy={strategy or '综合'}")

    from backend.utils.analysis_utils import stream_ai_api, get_last_usage
    if model_id:
        config, err = get_active_model_config(model_id)
        if err:
            yield ('__ERROR__', err)
            return
    else:
        # 默认模型 → 走跨模型自动兜底（流式：仅未产出内容前切换模型）
        config = None
        from backend.utils.analysis_utils import get_enabled_model_configs
        if not get_enabled_model_configs():
            yield ('__ERROR__', '未配置AI模型，请先在AI配置中添加并启用模型')
            return

    any_step_ok = False   # T198：四步中是否有「未抛异常」的步骤（零成功 ⇒ 下发机读错误事件）
    last_step_err = ''
    # T252：auto 链路 RAG 截断/召回空/失败的可见性——此前 `_build_query_prompt` 不传 out_flags ⇒
    # RAG 800 截断（rag_clipped）/召回空（rag_state）零提示（与 stream 链路 T151/T251 同族）。
    # 四步 query 相同、RAG 检索确定 ⇒ 仅首步收集 flag 并下发一次 __NOTICE__（后续步骤结果一致）。
    _prompt_flags = {}
    _first_prompt = True
    for step_name, q in tasks:
        t0 = time.time()
        yield ('__STEP__', step_name)
        ok = False  # 先初始化，防止 prompt 构建阶段抛异常时 finally 里引用未定义变量
        try:
            prompt = _build_query_prompt(code, name, q, True, strategy,
                                         out_flags=_prompt_flags if _first_prompt else None)
            if _first_prompt:
                _first_prompt = False
                _notice = ' ｜ '.join(_rag_notice_lines(_prompt_flags))
                if _notice:
                    yield ('__NOTICE__', _notice)
            ok = True
            if model_id:
                gen = stream_ai_api(prompt, config, with_reasoning=True)
            else:
                from backend.utils.analysis_utils import stream_with_failover
                gen = stream_with_failover(model_id=None, prompt=prompt, with_reasoning=True)
            for kind, piece in gen:
                if kind == 'R':
                    yield ('__THINKING__', piece)
                else:
                    yield (None, piece)
            any_step_ok = True
        except Exception as e:
            ok = False
            last_step_err = str(e)
            log.error(f"[AIService]   ↳ ✗ 步骤[{step_name}]异常: {e}")
            yield (None, f"\n> ⚠️ 该步骤执行失败：{str(e)[:100]}，已跳过。")
        finally:
            _record_usage(get_last_usage(), 'auto', round((time.time() - t0) * 1000), ok)
        yield ('__STEP_END__', step_name)

    if not any_step_ok:
        # T198：四步**全部**失败（零真实产出）⇒ 必须下发**机读**错误事件。原实现只把每步失败
        # 渲成一行 `> ⚠️ …，已跳过。` 的普通正文、随后照常 `[DONE]` ⇒ 前端与 MCP 聚合
        # （`stock_api.aggregate_analysis_sse` 的 `ok = error is None and bool(body)`）
        # 会把这份「全是失败提示」当成一份**成功的报告**（`ok=True`）。
        yield ('__ERROR__', last_step_err or '智能分析失败：所有步骤均未产出内容')


def _record_usage(usage, call_type, ms, ok):
    """记录一次 AI 调用用量（尽力而为，失败不影响主流程）"""
    try:
        from .usage_service import record_usage
        record_usage({
            'ts': time.time(),
            'model': usage.get('model', ''),
            'prompt_tokens': usage.get('prompt_tokens', 0),
            'completion_tokens': usage.get('completion_tokens', 0),
            'total_tokens': usage.get('total_tokens', 0),
            'ms': ms,
            'type': call_type,
            'ok': ok,
        })
    except Exception:
        pass



def test_ai_connection(provider_dict):
    log.info(f"[AIService] ── 测试AI连接 ── {provider_dict.get('name', '?')}")
    from backend.services.ai_config_manager import AIConfigManager, Provider
    # GET /api/ai/config 已返回掩码，前端原样传回时需回填真 key 才能真实连线测试
    provider_dict = _resolve_real_key(dict(provider_dict or {}))
    provider = Provider.from_dict(provider_dict)
    mgr = AIConfigManager(AI_CONFIG_FILE)
    return mgr.test_connection(provider)


def fetch_ai_models(provider_dict):
    """从 provider 拉取真实模型列表"""
    log.info(f"[AIService] ── 获取模型列表 ── {provider_dict.get('name', '?')}")
    from backend.services.ai_config_manager import AIConfigManager, Provider
    # 同上：掩码回填，否则拉模型会 401
    provider_dict = _resolve_real_key(dict(provider_dict or {}))
    provider = Provider.from_dict(provider_dict)
    mgr = AIConfigManager(AI_CONFIG_FILE)
    models, err = mgr.fetch_models(provider)
    if err:
        log.warning(f"[AIService]   ↳ ✗ {err}")
    else:
        log.info(f"[AIService]   ↳ ✓ 获取到 {len(models)} 个模型")
    return models, err

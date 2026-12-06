"""
AI API 调用与跨模型自动兜底（failover）。
支持 OpenAI-compatible / Anthropic / Gemini / Ollama 四种协议。
从 backend.utils.analysis_utils 拆分而来。
"""
import os
import logging
import time
import json
import threading

from backend.services.ai_config_manager import _redact_secret

log = logging.getLogger('stock-app')


class AIUnavailableError(RuntimeError):
    """T198：**上游 LLM 不可用**（鉴权失败/限流/5xx/网络中断/超时）的统一异常类型。

    为什么需要独立类型：`/api/analysis/ai`（非流式）此前把两类失败混成同一档——
      · `err` 分支（未配置模型 / 历史数据为空）→ **502**
      · `except Exception`（上游调用抛错）→ **500**
    「同一次分析失败，档位取决于失败走哪条分支」；而 500 在用户/调用方眼里 = 本程序崩溃。
    有了本类型，服务层能把「上游不可用」**归类返回**（→ 502/503），把 500 留给真正的
    未预期异常（编程错误），档位不再随分支漂移。
    """
    pass


class AIFailure(str):
    """T210：AI 链路失败的**结构化信号**（`str` 子类，携带 `kind` 供路由映射失败档位）。

    为什么需要它：路由层的档位映射（`routes/analysis._ai_failure_status`）此前只能拿到
    service 返回的**字符串** `err`，于是用「中文子串匹配」（`'未配置' in s or '请先' in s`）
    去猜「本地未就绪 vs 上游不可用」。但 `_friendly_api_error` 的兜底文案会把**上游 error body
    原样**拼进 err（`f'AI 服务调用失败（HTTP {code}）：{上游原文}'`）⇒ 上游文案里只要出现
    「未配置 / 请先」，502 类依赖故障就被误判成 503「本地未就绪」，把用户引向改配置而真凶是上游挂了。

    本类型让**产生失败的一方**（service 层）显式声明类别；路由只按 `kind` 映射，**不再读文案**。
    是 `str` 子类 ⇒ 既有消费方（日志、`str()`、`jsonify`、`return None, err`）零破坏。
    """
    NOT_CONFIGURED = 'not_configured'   # 本地未就绪（未配置/未启用模型）→ 503
    DEPENDENCY = 'dependency'           # 依赖不可用（上游 LLM / 数据源）→ 502

    def __new__(cls, message, kind=DEPENDENCY):
        obj = super().__new__(cls, message)
        obj.kind = kind
        return obj


def _as_unavailable(e):
    """T198：把「连接类/网络类」异常归一为 `AIUnavailableError`；其它异常原样返回（交给 500）。"""
    if isinstance(e, AIUnavailableError):
        return e
    if _is_retryable_net_error(e):
        return AIUnavailableError(str(e))
    return e


# T200：`_redact_secret` 的**单一实现**在 `ai_config_manager`（更底层，本模块单向依赖它）。
# 认证类提示要把上游原文片段带给用户（见下方 `_friendly_api_error`），拼进去前必须掩码 ——
# 否则「帮用户看原文」反而把密钥二次泄露到页面 / 日志 / 历史消息里。
def _friendly_api_error(status_code, text):
    """把常见 API 错误转成中文提示，方便前端展示"""
    t = (text or '')[:300]
    low = t.lower()
    if 'arrearage' in low or 'overdue' in low or 'balance' in low:
        return 'AI 服务账户欠费或余额不足，请到平台充值后重试（阿里云百炼 Model Studio）'
    if 'invalid_api_key' in low or 'authentication' in low or 'unauthorized' in low or 'access denied' in low:
        # T200：认证类失败曾只回一句固定文案（「API Key 无效或未授权，请检查 .env 中的密钥配置」），
        # 把**上游原文**——唯一能区分「key 失效 / 被停用 / 无该模型权限 / 该 key 不属于该平台」的证据
        # ——整段吞掉，用户对着它无法自查（与兜底分支「带上游原文」的行为也不一致）。
        # 现：保留「API Key 无效或未授权」前缀（既有文案判据兼容），补 ① 脱敏后的上游原文片段
        # ② 下一步动作（指向「AI 配置」面板，那里有 provider 列表 / API Key 输入 / 测试连接）。
        detail = _redact_secret(t).strip()
        guide = ('。请在「AI 配置」中把该 provider 的 API Key 换成有效密钥，'
                 '或新增一个凭据有效的 provider（如「通义千问」可直接复用 .env 里的 DASHSCOPE_API_KEY）；'
                 '用该面板的「测试连接」确认后再重试')
        head = f'API Key 无效或未授权（上游 HTTP {status_code}）'
        return f'{head}：{detail}{guide}' if detail else f'{head}{guide}'
    if 'rate limit' in low or 'too many requests' in low or '429' in t:
        return '请求被限流（429）：若使用免费模型（如 OpenCode Zen 的 *-free 系列），可能已达免费额度；请稍后重试，或改用付费模型（如 deepseek-v4-flash）。'
    if 'model not found' in low or 'does not exist' in low:
        return '配置的模型 ID 不存在，请在 AI 配置中检查模型名称'
    if status_code == 401:
        detail = _redact_secret(t).strip()
        head = 'API Key 无效（401）'
        guide = ('。请在「AI 配置」中改用有效密钥或另选凭据有效的 provider（面板内「测试连接」可先验证）'
                 if not detail else
                 f'：{detail}。请在「AI 配置」中改用有效密钥或另选凭据有效的 provider（面板内「测试连接」可先验证）')
        return f'{head}{guide}'
    if status_code == 429:
        return '请求被限流（429）：免费模型可能已达额度，请稍后重试或改用付费模型。'
    return f'AI 服务调用失败（HTTP {status_code}）：{t}'


# 单次调用 usage 的线程隔离存储（消除多线程并发互相覆盖导致记错模型/token）
_thread_local = threading.local()


def _usage():
    """取当前线程的一次调用用量 dict（无则初始化）"""
    u = getattr(_thread_local, 'usage', None)
    if u is None:
        u = {'model': '', 'prompt_tokens': 0, 'completion_tokens': 0, 'total_tokens': 0, 'reasoning': ''}
        _thread_local.usage = u
    return u


def get_last_usage():
    """读取当前线程最近一次 API 调用的 token 用量（供用量统计记录，线程隔离）"""
    return dict(_usage())


def _collect_usage(chunk):
    """从响应 chunk 提取 usage/model 并记录到当前线程的用量存储"""
    u = _usage()
    usage = chunk.get('usage')
    model = chunk.get('model') or ''
    if usage:
        if model:
            u['model'] = model
        pt = usage.get('prompt_tokens')
        ct = usage.get('completion_tokens')
        tt = usage.get('total_tokens')
        if pt is not None:
            u['prompt_tokens'] = int(pt)
        if ct is not None:
            u['completion_tokens'] = int(ct)
        if tt is not None:
            u['total_tokens'] = int(tt)
        elif pt is not None or ct is not None:
            u['total_tokens'] = u['prompt_tokens'] + u['completion_tokens']
    elif model:
        u['model'] = model


# ── AI 调用容错：连接类错误自动重试（SSL EOF / 连接重置 / 网络中断等） ──
_RETRY_ERROR_KEYS = ('ssl', 'unexpected_eof', 'eof occurred', 'connection', 'remote disconnected',
                     'reset', 'broken pipe', 'network is unreachable', 'name or service not known',
                     'connection aborted', 'timed out', 'read timeout', 'proxyerror', 'socket')


def _is_retryable_net_error(e):
    s = str(e).lower()
    return any(k in s for k in _RETRY_ERROR_KEYS)


def _sleep_retry(attempt, delay):
    import time
    log.warning(f"[AI-API] 连接类错误(第{attempt}次)，{delay:.0f}s 后自动重试...")
    time.sleep(delay)


def call_ai_api(prompt, config, system_prompt=None, retries=3, retry_delay=2.0):
    """调用 OpenAI 兼容 API（带连接类错误自动重试）。"""
    last_err = None
    for attempt in range(retries + 1):
        try:
            return _call_ai_api_impl(prompt, config, system_prompt)
        except Exception as e:
            last_err = e
            if attempt < retries and _is_retryable_net_error(e):
                _sleep_retry(attempt + 1, retry_delay)
                continue
            raise _as_unavailable(e)   # T198：网络类失败归「上游不可用」
    raise last_err


def stream_ai_api(prompt, config, system_prompt=None, with_reasoning=False, retries=3, retry_delay=2.0, thinking=None):
    """流式调用 AI（带连接类错误自动重试；已产出内容后出错不重试，避免半截重复）。"""
    produced = False
    last_err = None
    for attempt in range(retries + 1):
        try:
            for piece in _stream_ai_api_impl(prompt, config, system_prompt, with_reasoning, thinking):
                produced = True
                yield piece
            return
        except Exception as e:
            last_err = e
            if attempt < retries and not produced and _is_retryable_net_error(e):
                _sleep_retry(attempt + 1, retry_delay)
                produced = False
                continue
            raise _as_unavailable(e)   # T198：网络类失败归「上游不可用」
    raise last_err


def stream_ai_messages(messages, config, with_reasoning=False, thinking=None, retries=3, retry_delay=2.0):
    """多轮消息版流式调用（带连接类错误自动重试）。"""
    produced = False
    last_err = None
    for attempt in range(retries + 1):
        try:
            for piece in _stream_ai_messages_impl(messages, config, with_reasoning, thinking):
                produced = True
                yield piece
            return
        except Exception as e:
            last_err = e
            if attempt < retries and not produced and _is_retryable_net_error(e):
                _sleep_retry(attempt + 1, retry_delay)
                produced = False
                continue
            raise _as_unavailable(e)   # T198：网络类失败归「上游不可用」
    raise last_err


# ══════════════════════════════════════════════════════════════
# 跨模型自动兜底（failover）：遍历启用模型逐个尝试，成功即返回，全失败抛错。
# 仅用于「非流式」或「未产出任何内容前」的流式场景，避免半截内容切换模型拼接。
# ══════════════════════════════════════════════════════════════
_AI_CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'ai_config.json')


def get_enabled_model_configs(model_id=None):
    """获取启用模型配置列表；model_id 指定时仅返回匹配的那个（兼容 provider|model 格式）。
    未配置任何启用模型时返回空列表。"""
    from backend.services.ai_config_manager import AIConfigManager
    mgr = AIConfigManager(_AI_CONFIG_FILE)
    configs = mgr.get_active_model_configs() or []
    if not model_id:
        return configs
    provider_id = None
    want_model = model_id
    if '|' in model_id:
        provider_id, want_model = model_id.split('|', 1)
    for cfg in configs:
        if cfg.get('model') != want_model:
            continue
        if provider_id and cfg.get('provider_id') != provider_id:
            continue
        return [cfg]
    return []


def call_with_failover(prompt, model_id=None, system_prompt=None, **kw):
    """跨模型兜底调用（非流式）：遍历启用模型逐个 call_ai_api，首个成功立即返回；
    全部失败抛出最后一个异常。model_id 指定时仅用该模型（否则遍历全部启用模型）。"""
    configs = get_enabled_model_configs(model_id)
    if not configs:
        raise RuntimeError('未配置AI模型，请先在AI配置中添加并启用模型')
    last_err = RuntimeError('AI 调用失败')
    for cfg in configs:
        try:
            r = call_ai_api(prompt, cfg, system_prompt=system_prompt)
            if r and r.strip():
                return r
            last_err = RuntimeError(f"模型 {cfg.get('model')} 未返回有效内容")
        except Exception as e:
            last_err = e
            log.warning(f"[AI-API] 模型 {cfg.get('model')} 失败: {str(e)[:120]}，尝试下一个启用模型")
    raise last_err


def stream_with_failover(model_id=None, prompt=None, system_prompt=None, with_reasoning=False,
                         messages=None, thinking=None, **kw):
    """跨模型兜底流式：仅当某模型在产出任何内容之前失败时才切换下一个启用模型；
    一旦已产出内容则不再切模型（直接抛错，避免半截拼接）。model_id 指定时仅用该模型。
    支持 prompt 单轮（stream_ai_api）或 messages 多轮（stream_ai_messages）。"""
    configs = get_enabled_model_configs(model_id)
    if not configs:
        raise RuntimeError('未配置AI模型，请先在AI配置中添加并启用模型')
    last_err = None
    for cfg in configs:
        produced = False
        try:
            if messages is not None:
                gen = stream_ai_messages(messages, cfg, with_reasoning=with_reasoning, thinking=thinking)
            else:
                gen = stream_ai_api(prompt, cfg, system_prompt=system_prompt, with_reasoning=with_reasoning, thinking=thinking)
            for piece in gen:
                produced = True
                yield piece
            return
        except Exception as e:
            last_err = e
            if produced:
                raise
            log.warning(f"[AI-API] 模型 {cfg.get('model')} 未产出即失败: {str(e)[:120]}，切换下一个启用模型")
    if last_err is not None:
        raise last_err
    raise RuntimeError('AI 调用失败')


def _call_ai_api_impl(prompt, config, system_prompt=None):
    """调用 OpenAI 兼容 API，返回文本结果。支持流式与普通模式。

    流式模式下同时收集思考链（reasoning_content），存到 _usage()['reasoning']
    供用量统计/调试查看；返回内容仍为正文 content。
    """
    import httpx

    base_url = (config.get('base_url') or '').rstrip('/')
    api_key = config.get('api_key') or ''
    model = config.get('model') or config.get('model_name') or ''

    # 2026-10-09（MCP 深度审查）：请求发出前就把模型名记进 usage。
    # 原实现只在响应 chunk 带 usage 时才记录 model（见 _collect_usage），
    # 导致「请求失败（超时/网络/解析异常）」的调用 model 为空 →
    # usage_service 按 '未知' 归档。实测 ai_usage 表 32 条 model 为空的记录
    # 全部 success=0，占总失败 81 次的 40%，把总成功率从 89% 拉到 83%，
    # 且无法定位「是哪个模型在失败」。
    _usage()['model'] = model

    if not base_url:
        raise ValueError('未配置 base_url')
    if not model:
        raise ValueError('未配置模型 ID')

    timeout = float(config.get('timeout') or 60)
    temperature = float(config.get('temperature') or 0.7)
    top_p = float(config.get('top_p') or 0.9)
    max_tokens = int(config.get('max_tokens') or 4096)
    streaming = bool(config.get('streaming', True))

    headers = {
        'Content-Type': 'application/json',
    }
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'

    body = {
        'model': model,
        'messages': [
            {'role': 'system', 'content': system_prompt or config.get('system_prompt') or '你是一位专业的股票分析师。'},
            {'role': 'user', 'content': prompt},
        ],
        'temperature': temperature,
        'top_p': top_p,
        'max_tokens': max_tokens,
        'stream': streaming,
    }
    if streaming:
        body['stream_options'] = {'include_usage': True}

    url = f"{base_url}/chat/completions"
    log.info(f"[AI-API] POST {url} model={model} stream={streaming}")

    with httpx.Client(timeout=timeout) as client:
        if streaming:
            collected = []
            reasoning_parts = []
            with client.stream('POST', url, headers=headers, json=body) as resp:
                if resp.status_code != 200:
                    resp.read()
                    raise AIUnavailableError(_friendly_api_error(resp.status_code, resp.text))
                for line in resp.iter_lines():
                    if not line:
                        continue
                    line = line.strip()
                    if not line.startswith('data:'):
                        continue
                    payload = line[5:].strip()
                    if payload == '[DONE]':
                        break
                    try:
                        chunk = json.loads(payload)
                        _collect_usage(chunk)
                        choices = chunk.get('choices') or []
                        delta = choices[0].get('delta', {}) if choices else {}
                        piece = delta.get('content') or ''
                        if piece:
                            collected.append(piece)
                        r_piece = delta.get('reasoning_content') or ''
                        if r_piece:
                            reasoning_parts.append(r_piece)
                    except json.JSONDecodeError:
                        continue
            if reasoning_parts:
                _usage()['reasoning'] = ''.join(reasoning_parts)
            return ''.join(collected)
        else:
            resp = client.post(url, headers=headers, json=body)
            if resp.status_code != 200:
                raise AIUnavailableError(_friendly_api_error(resp.status_code, resp.text))
            data = resp.json()
            _collect_usage(data)
            return data['choices'][0]['message']['content'] or ''


def _stream_ai_api_impl(prompt, config, system_prompt=None, with_reasoning=False, thinking=None):
    """流式调用 AI，yield 文本片段。按 api_type 支持多协议（openai-compatible/anthropic/gemini/ollama）。

    with_reasoning=True 时 yield ('R', 思考片段) / ('C', 正文片段) 元组，
    便于调用方把思考链（reasoning_content）单独透出给前端（SSE __THINKING__ 事件）。
    """
    # 非 OpenAI 兼容协议：走统一多协议分发
    if _api_type_of(config) != 'openai-compatible':
        messages = []
        if system_prompt or config.get('system_prompt'):
            messages.append({'role': 'system', 'content': system_prompt or config.get('system_prompt') or ''})
        messages.append({'role': 'user', 'content': prompt})
        if with_reasoning:
            # 非 openai 协议的思考链字段不同，暂不解析，正文原样透出
            for piece in stream_chat(messages, config):
                yield ('C', piece)
        else:
            yield from stream_chat(messages, config)
        return

    import httpx

    base_url = (config.get('base_url') or '').rstrip('/')
    api_key = config.get('api_key') or ''
    model = config.get('model') or config.get('model_name') or ''

    # 2026-10-09（MCP 深度审查）：请求发出前就把模型名记进 usage。
    # 原实现只在响应 chunk 带 usage 时才记录 model（见 _collect_usage），
    # 导致「请求失败（超时/网络/解析异常）」的调用 model 为空 →
    # usage_service 按 '未知' 归档。实测 ai_usage 表 32 条 model 为空的记录
    # 全部 success=0，占总失败 81 次的 40%，把总成功率从 89% 拉到 83%，
    # 且无法定位「是哪个模型在失败」。
    _usage()['model'] = model

    if not base_url:
        raise ValueError('未配置 base_url')
    if not model:
        raise ValueError('未配置模型 ID')

    timeout = float(config.get('timeout') or 60)
    temperature = float(config.get('temperature') or 0.7)
    top_p = float(config.get('top_p') or 0.9)
    max_tokens = int(config.get('max_tokens') or 4096)

    headers = {'Content-Type': 'application/json'}
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'

    body = {
        'model': model,
        'messages': [
            {'role': 'system', 'content': system_prompt or config.get('system_prompt') or '你是一位专业的股票分析师。'},
            {'role': 'user', 'content': prompt},
        ],
        'temperature': temperature,
        'top_p': top_p,
        'max_tokens': max_tokens,
        'stream': True,
        'stream_options': {'include_usage': True},
    }

    # T665：让 provider 配置的 `enable_thinking` 对**本路径**也生效。
    # 实测（2026-11-05）聊天主链路走的就是这里（日志 `[AI-API] STREAM ... model=cn:glm-5.3`，
    # 而 `STREAM(multi)` 一次都没出现），此前本路径**完全不发 thinking 字段** ⇒
    # 即使配置写 `enable_thinking=false`，模型照样思考（实测 3864 个思考帧 / 110s 未结束）。
    # 显式传入优先（调用方可按链路要求关思考）；否则按 provider 配置派生。
    _thinking = thinking if thinking is not None else ('disabled' if config.get('enable_thinking') is False else None)
    if _thinking is not None:
        body['thinking'] = {'type': _thinking}

    url = f"{base_url}/chat/completions"
    log.info(f"[AI-API] STREAM {url} model={model} thinking={_thinking}")

    try:
        with httpx.Client(timeout=timeout) as client:
            with client.stream('POST', url, headers=headers, json=body) as resp:
                if resp.status_code != 200:
                    resp.read()
                    raise AIUnavailableError(_friendly_api_error(resp.status_code, resp.text))
                for line in resp.iter_lines():
                    if not line:
                        continue
                    line = line.strip()
                    if not line.startswith('data:'):
                        continue
                    payload = line[5:].strip()
                    if payload == '[DONE]':
                        break
                    try:
                        chunk = json.loads(payload)
                        _collect_usage(chunk)
                        # 兼容 include_usage 结尾会发送 choices 为空的 usage-only chunk，避免 IndexError
                        choices = chunk.get('choices') or []
                        delta = choices[0].get('delta', {}) if choices else {}
                        piece = delta.get('content') or ''
                        if piece:
                            yield ('C', piece) if with_reasoning else piece
                        r_piece = delta.get('reasoning_content') or ''
                        if r_piece:
                            if with_reasoning:
                                yield ('R', r_piece)
                            else:
                                # 不要求思考流时也累计到 _usage()，便于用量面板/调试看到思考量
                                _usage().setdefault('reasoning', '')
                                _usage()['reasoning'] += r_piece
                    except json.JSONDecodeError:
                        continue
    except AIUnavailableError as e:
        # 服务端不认 thinking 字段（HTTP 400）→ 去掉该字段重试一次（与 multi 路径同口径）
        if _thinking is not None and '400' in str(e):
            log.warning(f"[AI-API] thinking 参数不被支持，去掉后重试: {str(e)[:100]}")
            _fallback = {**config, 'enable_thinking': True}
            yield from _stream_ai_api_impl(prompt, _fallback,
                                           system_prompt=system_prompt,
                                           with_reasoning=with_reasoning)
            return
        raise


def _stream_ai_messages_impl(messages, config, with_reasoning=False, thinking=None):
    """流式调用 OpenAI 兼容 API（多轮 messages 版，支持任意对话历史）。

    供 AI 智能体动态补查使用：系统执行工具后追加 assistant + user 消息继续生成。
    逐块 yield 文本。
    with_reasoning=True 时 yield ('R', 思考片段) / ('C', 正文片段) 元组。

    thinking: None=不传（按模型默认） / 'disabled'=禁思考（超长多轮下推理模型
    content 可能为空，禁用思考可稳定产出正文） / dict 如 {'type':'enabled','budget_tokens':N}。
    若服务端不支持 thinking 字段报 400，自动去掉该字段重试一次。
    """
    import httpx

    base_url = (config.get('base_url') or '').rstrip('/')
    api_key = config.get('api_key') or ''
    model = config.get('model') or config.get('model_name') or ''

    # 2026-10-09（MCP 深度审查）：请求发出前就把模型名记进 usage。
    # 原实现只在响应 chunk 带 usage 时才记录 model（见 _collect_usage），
    # 导致「请求失败（超时/网络/解析异常）」的调用 model 为空 →
    # usage_service 按 '未知' 归档。实测 ai_usage 表 32 条 model 为空的记录
    # 全部 success=0，占总失败 81 次的 40%，把总成功率从 89% 拉到 83%，
    # 且无法定位「是哪个模型在失败」。
    _usage()['model'] = model

    if not base_url:
        raise ValueError('未配置 base_url')
    if not model:
        raise ValueError('未配置模型 ID')

    timeout = float(config.get('timeout') or 60)
    temperature = float(config.get('temperature') or 0.7)
    top_p = float(config.get('top_p') or 0.9)
    max_tokens = int(config.get('max_tokens') or 4096)

    headers = {'Content-Type': 'application/json'}
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'

    # T665：让 provider 配置里的 `enable_thinking` 真正生效。
    # 病灶（2026-11-05 代码核实）：该字段只存在于 `ai_config_manager` 的预设定义里，
    #   全后端**没有任何请求路径读它** —— 请求体只在调用方显式传 `thinking` 时才带该字段，
    #   而没有任何调用方传 ⇒ UI 上的「思考」开关是空转的，模型永远按默认（思考开启）跑。
    #   实测代价：问「只回复两个字：收到」也要 26.6s / 492 个思考帧。
    # 修法（最小且保守）：只处理「显式关闭」—— True/缺省保持 None（按模型默认，行为与旧版一致）；
    #   False 时下发 {'type':'disabled'}。服务端若不认该字段会 400，下方已有去字段重试兜底。
    if thinking is None and config.get('enable_thinking') is False:
        thinking = 'disabled'

    url = f"{base_url}/chat/completions"
    log.info(f"[AI-API] STREAM(multi) {url} model={model} msgs={len(messages)} thinking={thinking}")

    for attempt in range(2):
        body = {
            'model': model,
            'messages': messages,
            'temperature': temperature,
            'top_p': top_p,
            'max_tokens': max_tokens,
            'stream': True,
            'stream_options': {'include_usage': True},
        }
        if thinking is not None:
            body['thinking'] = thinking if isinstance(thinking, dict) else {'type': thinking}
        try:
            with httpx.Client(timeout=timeout) as client:
                with client.stream('POST', url, headers=headers, json=body) as resp:
                    if resp.status_code != 200:
                        resp.read()
                        raise AIUnavailableError(_friendly_api_error(resp.status_code, resp.text))
                    for line in resp.iter_lines():
                        if not line:
                            continue
                        line = line.strip()
                        if not line.startswith('data:'):
                            continue
                        payload = line[5:].strip()
                        if payload == '[DONE]':
                            break
                        try:
                            chunk = json.loads(payload)
                            _collect_usage(chunk)
                            # 兼容 include_usage 结尾会发送 choices 为空的 usage-only chunk，避免 IndexError
                            choices = chunk.get('choices') or []
                            delta = choices[0].get('delta', {}) if choices else {}
                            piece = delta.get('content') or ''
                            if piece:
                                yield ('C', piece) if with_reasoning else piece
                            r_piece = delta.get('reasoning_content') or ''
                            if r_piece:
                                if with_reasoning:
                                    yield ('R', r_piece)
                                else:
                                    _usage().setdefault('reasoning', '')
                                    _usage()['reasoning'] += r_piece
                        except json.JSONDecodeError:
                            continue
                    return  # 正常完成（含 [DONE] 或流自然结束）
        except RuntimeError as e:
            # 服务端不支持 thinking 字段（HTTP 400 等）时，去掉 thinking 重试一次
            msg = str(e)
            if attempt == 0 and thinking is not None and '400' in msg:
                log.warning(f"[AI-API] thinking 参数不被支持，去掉后重试: {msg[:100]}")
                thinking = None
                continue
            raise


# ══════════════════════════════════════════════════════════════
# 多协议支持：OpenAI兼容 / Anthropic(Claude) / Gemini / Ollama
# ══════════════════════════════════════════════════════════════
def _api_type_of(config):
    return (config.get('api_type') or 'openai-compatible').lower()


def _stream_anthropic(messages, config, system_prompt=None):
    """Anthropic Claude 流式（/v1/messages）"""
    import httpx
    base = (config.get('base_url') or '').rstrip('/')
    api_key = config.get('api_key') or ''
    model = config.get('model') or config.get('model_name') or ''
    if not base or not model:
        raise ValueError('未配置 base_url / model')
    timeout = float(config.get('timeout') or 60)
    temperature = float(config.get('temperature') or 0.7)
    max_tokens = int(config.get('max_tokens') or 4096)
    url = f"{base}/v1/messages"
    headers = {'Content-Type': 'application/json', 'x-api-key': api_key, 'anthropic-version': '2023-06-01'}
    sys_texts = [m['content'] for m in messages if m.get('role') == 'system' and m.get('content')]
    chat_msgs = [{'role': 'assistant' if m.get('role') == 'assistant' else 'user', 'content': m.get('content', '')}
                 for m in messages if m.get('role') != 'system']
    if not chat_msgs:
        raise ValueError('无有效对话消息')
    system_text = chr(10).join(sys_texts) if sys_texts else (system_prompt or config.get('system_prompt') or '')
    body = {'model': model, 'system': system_text, 'messages': chat_msgs,
            'max_tokens': max_tokens, 'temperature': temperature, 'stream': True}
    log.info(f"[AI-API] ANTHROPIC STREAM {url} model={model}")
    with httpx.Client(timeout=timeout) as client:
        with client.stream('POST', url, headers=headers, json=body) as resp:
            if resp.status_code != 200:
                resp.read()
                raise AIUnavailableError(_friendly_api_error(resp.status_code, resp.text))
            for line in resp.iter_lines():
                if not line or not line.strip():
                    continue
                line = line.strip()
                if not line.startswith('data:'):
                    continue
                payload = line[5:].strip()
                if payload == '[DONE]':
                    break
                try:
                    chunk = json.loads(payload)
                    _collect_usage(chunk)
                    if chunk.get('type') == 'content_block_delta':
                        delta = chunk.get('delta', {})
                        piece = delta.get('text') or ''
                        if piece:
                            yield piece
                except json.JSONDecodeError:
                    continue


def _stream_gemini(messages, config, system_prompt=None):
    """Google Gemini 流式（v1beta streamGenerateContent）"""
    import httpx
    base = (config.get('base_url') or '').rstrip('/')
    api_key = config.get('api_key') or ''
    model = config.get('model') or config.get('model_name') or ''
    if not base or not model:
        raise ValueError('未配置 base_url / model')
    timeout = float(config.get('timeout') or 60)
    temperature = float(config.get('temperature') or 0.7)
    max_tokens = int(config.get('max_tokens') or 4096)
    sys_texts = [m['content'] for m in messages if m.get('role') == 'system' and m.get('content')]
    contents = []
    for m in messages:
        if m.get('role') == 'system':
            continue
        role = 'model' if m.get('role') == 'assistant' else 'user'
        contents.append({'role': role, 'parts': [{'text': m.get('content', '')}]})
    if not contents:
        raise ValueError('无有效对话消息')
    body = {'contents': contents, 'generationConfig': {'temperature': temperature, 'maxOutputTokens': max_tokens}}
    system_text = chr(10).join(sys_texts) if sys_texts else (system_prompt or config.get('system_prompt') or '')
    if system_text:
        body['systemInstruction'] = {'parts': [{'text': system_text}]}
    url = f"{base}/v1beta/models/{model}:streamGenerateContent?alt=sse"
    headers = {'Content-Type': 'application/json', 'x-goog-api-key': api_key}
    log.info(f"[AI-API] GEMINI STREAM {url} model={model}")
    with httpx.Client(timeout=timeout) as client:
        with client.stream('POST', url, headers=headers, json=body) as resp:
            if resp.status_code != 200:
                resp.read()
                raise AIUnavailableError(_friendly_api_error(resp.status_code, resp.text))
            for line in resp.iter_lines():
                if not line or not line.strip():
                    continue
                line = line.strip()
                if not line.startswith('data:'):
                    continue
                payload = line[5:].strip()
                if payload == '[DONE]':
                    break
                try:
                    chunk = json.loads(payload)
                    _collect_usage(chunk)
                    cands = chunk.get('candidates') or []
                    if cands:
                        parts = cands[0].get('content', {}).get('parts') or []
                        piece = ''.join(p.get('text', '') for p in parts)
                        if piece:
                            yield piece
                except json.JSONDecodeError:
                    continue


def _stream_ollama(messages, config, system_prompt=None):
    """Ollama 本地模型（/api/chat）"""
    import httpx
    base = (config.get('base_url') or '').rstrip('/')
    model = config.get('model') or config.get('model_name') or ''
    if not base or not model:
        raise ValueError('未配置 base_url / model')
    timeout = float(config.get('timeout') or 120)
    chat_msgs = [{'role': 'assistant' if m.get('role') == 'assistant' else 'user', 'content': m.get('content', '')}
                 for m in messages if m.get('role') != 'system']
    sys_texts = [m['content'] for m in messages if m.get('role') == 'system' and m.get('content')]
    if sys_texts:
        chat_msgs.insert(0, {'role': 'system', 'content': chr(10).join(sys_texts)})
    elif system_prompt or config.get('system_prompt'):
        chat_msgs.insert(0, {'role': 'system', 'content': system_prompt or config.get('system_prompt') or ''})
    if not chat_msgs:
        raise ValueError('无有效对话消息')
    url = f"{base}/api/chat"
    body = {'model': model, 'messages': chat_msgs, 'stream': True}
    log.info(f"[AI-API] OLLAMA STREAM {url} model={model}")
    with httpx.Client(timeout=timeout) as client:
        with client.stream('POST', url, headers={'Content-Type': 'application/json'}, json=body) as resp:
            if resp.status_code != 200:
                resp.read()
                raise AIUnavailableError(_friendly_api_error(resp.status_code, resp.text))
            for line in resp.iter_lines():
                if not line or not line.strip():
                    continue
                try:
                    chunk = json.loads(line)
                    _collect_usage(chunk)
                    msg = chunk.get('message') or {}
                    piece = msg.get('content') or ''
                    if piece:
                        yield piece
                    if chunk.get('done'):
                        break
                except json.JSONDecodeError:
                    continue


def stream_chat(messages, config, system_prompt=None):
    """统一多协议流式：按 api_type 分发。
    openai-compatible → 复用 stream_ai_messages 逻辑；否则走各协议实现。"""
    at = _api_type_of(config)
    if at == 'anthropic':
        yield from _stream_anthropic(messages, config, system_prompt)
    elif at in ('gemini', 'google-gemini'):
        yield from _stream_gemini(messages, config, system_prompt)
    elif at == 'ollama':
        yield from _stream_ollama(messages, config, system_prompt)
    else:
        yield from stream_ai_messages(messages, config)

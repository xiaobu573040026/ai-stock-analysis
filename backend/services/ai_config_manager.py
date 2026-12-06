"""
AI 配置管理器
负责多 provider 的加载、活跃模型选择、连接测试。
支持 API key 从环境变量读取（避免明文落盘）。
"""
import os
import json
import logging
import re
import tempfile
import threading

log = logging.getLogger('stock-app')

# DM-099：配置读写锁——save 原子写（临时文件 + os.replace），防并发保存写坏 JSON
_config_lock = threading.RLock()


# T200：上游报文可能回显密钥（部分平台回显完整 key、部分只回显尾 4 位）。本模块有若干处把
# **上游原文 / 异常串**拼进面向用户的提示（「测试连接」「获取模型列表」的结果气泡，会被渲染到
# 页面并可能被用户截图外发），拼进去之前必须先掩码。放这里（而非 ai_client）是因为本模块是
# 更底层的一方 —— `ai_client` 从本模块 import，方向单向、无循环。
_SECRET_IN_TEXT = re.compile(r'(sk-[A-Za-z0-9_\-]{6,}|[A-Fa-f0-9]{24,})')


def _redact_secret(s):
    """把文本里疑似密钥的片段掩码（`sk-xxxx…` / 长 hex 串只保留前 6 位）。

    只做「明显密钥形态」的掩码，不动其它内容 —— 目的是保留上游原文的诊断价值
    （用户要靠它区分「key 失效 / 被停用 / 无该模型权限」），同时不把密钥二次散播。
    """
    if not s:
        return ''
    return _SECRET_IN_TEXT.sub(lambda m: m.group(0)[:6] + '***', s)


def _load_dotenv():
    """从项目根目录 .env 加载环境变量（不覆盖已存在的环境变量）"""
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
    env_path = os.path.join(base, '.env')
    if not os.path.exists(env_path):
        return
    try:
        with open(env_path, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith('#') or '=' not in line:
                    continue
                k, v = line.split('=', 1)
                k = k.strip()
                v = v.strip().strip('"').strip("'")
                if k and k not in os.environ:
                    os.environ[k] = v
    except OSError as e:
        log.warning(f"[AIConfig] 读取 .env 失败: {e}")


_load_dotenv()

# provider_id -> 环境变量名映射（key 未在配置中填写时自动回退）
_ENV_KEY_MAP = {
    'qwen': 'DASHSCOPE_API_KEY',
    'openai': 'OPENAI_API_KEY',
    'deepseek': 'DEEPSEEK_API_KEY',
    'anthropic': 'ANTHROPIC_API_KEY',
    'zhipu': 'ZHIPU_API_KEY',
    'moonshot': 'MOONSHOT_API_KEY',
    'kimi': 'MOONSHOT_API_KEY',
    'glm': 'ZHIPU_API_KEY',
    'minimax': 'MINIMAX_API_KEY',
    'siliconflow': 'SILICONFLOW_API_KEY',
    'ollama': None,
    'custom': None,
}


# 国内主流平台一键预设模板
PROVIDER_PRESETS = {
    'deepseek': {
        'id': 'deepseek', 'name': 'DeepSeek', 'api_type': 'openai-compatible',
        'base_url': 'https://api.deepseek.com',
        'api_key': 'env:DEEPSEEK_API_KEY', 'timeout': 60, 'max_retries': 3,
        'streaming': True, 'temperature': 0.7, 'top_p': 0.9, 'max_tokens': 4096,
        'enable_thinking': False, 'thinking_budget': 32768,
        'models': [
            {'id': 'deepseek-v4-flash', 'name': 'DeepSeek-V4-Flash', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
            {'id': 'deepseek-v4-pro', 'name': 'DeepSeek-V4-Pro', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
        ],
    },
    'qwen': {
        'id': 'qwen', 'name': '通义千问', 'api_type': 'openai-compatible',
        'base_url': 'https://dashscope.aliyuncs.com/compatible-mode/v1',
        'api_key': 'env:DASHSCOPE_API_KEY', 'timeout': 60, 'max_retries': 3,
        'streaming': True, 'temperature': 0.7, 'top_p': 0.9, 'max_tokens': 4096,
        'enable_thinking': True, 'thinking_budget': 65536,
        'models': [
            {'id': 'qwen-plus', 'name': 'Qwen-Plus', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
            {'id': 'qwen-max', 'name': 'Qwen-Max', 'enabled': True, 'context_length': 32768, 'max_tokens': 8192},
        ],
    },
    'zhipu': {
        'id': 'zhipu', 'name': '智谱GLM', 'api_type': 'openai-compatible',
        'base_url': 'https://open.bigmodel.cn/api/paas/v4',
        'api_key': 'env:ZHIPU_API_KEY', 'timeout': 60, 'max_retries': 3,
        'streaming': True, 'temperature': 0.7, 'top_p': 0.9, 'max_tokens': 4096,
        'enable_thinking': False, 'thinking_budget': 32768,
        'models': [
            {'id': 'glm-4-plus', 'name': 'GLM-4-Plus', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
            {'id': 'glm-4-flash', 'name': 'GLM-4-Flash(免费)', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
        ],
    },
    'moonshot': {
        'id': 'moonshot', 'name': 'Kimi月之暗面', 'api_type': 'openai-compatible',
        'base_url': 'https://api.moonshot.cn/v1',
        'api_key': 'env:MOONSHOT_API_KEY', 'timeout': 60, 'max_retries': 3,
        'streaming': True, 'temperature': 0.7, 'top_p': 0.9, 'max_tokens': 4096,
        'enable_thinking': False, 'thinking_budget': 32768,
        'models': [
            {'id': 'moonshot-v1-32k', 'name': 'Kimi 32K', 'enabled': True, 'context_length': 32768, 'max_tokens': 8192},
            {'id': 'moonshot-v1-128k', 'name': 'Kimi 128K', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
        ],
    },
    'minimax': {
        'id': 'minimax', 'name': 'MiniMax', 'api_type': 'openai-compatible',
        'base_url': 'https://api.minimax.chat/v1',
        'api_key': 'env:MINIMAX_API_KEY', 'timeout': 60, 'max_retries': 3,
        'streaming': True, 'temperature': 0.7, 'top_p': 0.9, 'max_tokens': 4096,
        'enable_thinking': False, 'thinking_budget': 32768,
        'models': [
            {'id': 'abab6.5s-chat', 'name': 'ABAB6.5s', 'enabled': True, 'context_length': 245760, 'max_tokens': 8192},
        ],
    },
    'siliconflow': {
        'id': 'siliconflow', 'name': '硅基流动', 'api_type': 'openai-compatible',
        'base_url': 'https://api.siliconflow.cn/v1',
        'api_key': 'env:SILICONFLOW_API_KEY', 'timeout': 60, 'max_retries': 3,
        'streaming': True, 'temperature': 0.7, 'top_p': 0.9, 'max_tokens': 4096,
        'enable_thinking': False, 'thinking_budget': 32768,
        'models': [
            {'id': 'deepseek-ai/DeepSeek-V3', 'name': 'DeepSeek-V3', 'enabled': True, 'context_length': 65536, 'max_tokens': 8192},
            {'id': 'Qwen/Qwen2.5-72B-Instruct', 'name': 'Qwen2.5-72B', 'enabled': True, 'context_length': 32768, 'max_tokens': 8192},
        ],
    },
    'custom': {
        'id': 'custom', 'name': '自定义接入', 'api_type': 'openai-compatible',
        'base_url': '', 'api_key': '', 'timeout': 60, 'max_retries': 3,
        'streaming': True, 'temperature': 0.7, 'top_p': 0.9, 'max_tokens': 4096,
        'enable_thinking': False, 'thinking_budget': 32768,
        'models': [{'id': '', 'name': '', 'enabled': True, 'context_length': 8192, 'max_tokens': 4096}],
    },
    'claude': {
        'id': 'claude', 'name': 'Claude (Anthropic)', 'api_type': 'anthropic',
        'base_url': 'https://api.anthropic.com',
        'api_key': 'env:ANTHROPIC_API_KEY', 'timeout': 90, 'max_retries': 3,
        'streaming': True, 'temperature': 0.7, 'top_p': 1.0, 'max_tokens': 4096,
        'enable_thinking': False, 'thinking_budget': 32768,
        'models': [
            {'id': 'claude-sonnet-4-5', 'name': 'Claude-Sonnet-4.5', 'enabled': True, 'context_length': 200000, 'max_tokens': 8192},
            {'id': 'claude-opus-4-1', 'name': 'Claude-Opus-4.1', 'enabled': True, 'context_length': 200000, 'max_tokens': 8192},
            {'id': 'claude-haiku-4-5', 'name': 'Claude-Haiku-4.5', 'enabled': True, 'context_length': 200000, 'max_tokens': 8192},
        ],
    },
    'gemini': {
        'id': 'gemini', 'name': 'Google Gemini', 'api_type': 'google-gemini',
        'base_url': 'https://generativelanguage.googleapis.com',
        'api_key': 'env:GEMINI_API_KEY', 'timeout': 90, 'max_retries': 3,
        'streaming': True, 'temperature': 0.7, 'top_p': 0.95, 'max_tokens': 4096,
        'enable_thinking': False, 'thinking_budget': 32768,
        'models': [
            {'id': 'gemini-2.5-flash', 'name': 'Gemini-2.5-Flash', 'enabled': True, 'context_length': 1048576, 'max_tokens': 8192},
            {'id': 'gemini-2.5-pro', 'name': 'Gemini-2.5-Pro', 'enabled': True, 'context_length': 1048576, 'max_tokens': 8192},
        ],
    },
    'ollama': {
        'id': 'ollama', 'name': 'Ollama 本地', 'api_type': 'ollama',
        'base_url': 'http://localhost:11434',
        'api_key': '', 'timeout': 120, 'max_retries': 2,
        'streaming': True, 'temperature': 0.7, 'top_p': 0.9, 'max_tokens': 4096,
        'enable_thinking': False, 'thinking_budget': 32768,
        'models': [
            {'id': 'qwen2.5:7b', 'name': 'Qwen2.5-7B', 'enabled': True, 'context_length': 32768, 'max_tokens': 8192},
            {'id': 'qwen2.5:72b', 'name': 'Qwen2.5-72B', 'enabled': True, 'context_length': 32768, 'max_tokens': 8192},
            {'id': 'deepseek-r1:7b', 'name': 'DeepSeek-R1-7B', 'enabled': True, 'context_length': 32768, 'max_tokens': 8192},
        ],
    },
    'opencode': {
        'id': 'opencode', 'name': 'OpenCode Zen', 'api_type': 'openai-compatible',
        'base_url': 'https://opencode.ai/zen/v1',
        'api_key': 'env:OPENCODE_ZEN_API_KEY', 'timeout': 90, 'max_retries': 3,
        'streaming': True, 'temperature': 0.7, 'top_p': 0.9, 'max_tokens': 4096,
        'enable_thinking': False, 'thinking_budget': 32768,
        'models': [
            {'id': 'deepseek-v4-pro', 'name': 'DeepSeek-V4-Pro', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
            {'id': 'deepseek-v4-flash', 'name': 'DeepSeek-V4-Flash', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
            {'id': 'glm-5.2', 'name': 'GLM-5.2', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
            {'id': 'kimi-k2.7-code', 'name': 'Kimi-K2.7-Code', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
            {'id': 'minimax-m3', 'name': 'MiniMax-M3', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
            {'id': 'deepseek-v4-flash-free', 'name': 'DeepSeek-Flash(免费)', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
            {'id': 'mimo-v2.5-free', 'name': 'MiMo-V2.5(免费)', 'enabled': True, 'context_length': 131072, 'max_tokens': 8192},
        ],
    },
}


def get_provider_presets():
    """返回平台预设模板（不含 api_key 明文，仅结构）"""
    import copy
    return copy.deepcopy(PROVIDER_PRESETS)


def _resolve_api_key(provider):
    """解析 API key：优先配置值，其次环境变量，Ollama 等本地服务不需要 key"""
    cfg_key = (provider.get('api_key') or '').strip()
    if cfg_key:
        # 支持 env:XXX 语法显式指定环境变量
        if cfg_key.startswith('env:'):
            env_name = cfg_key[4:]
            return os.environ.get(env_name, ''), env_name
        return cfg_key, None
    env_name = _ENV_KEY_MAP.get((provider.get('id') or '').lower())
    if env_name:
        return os.environ.get(env_name, ''), env_name
    # 默认按 name 猜
    for key, env in _ENV_KEY_MAP.items():
        if key in (provider.get('name') or '').lower():
            return os.environ.get(env, ''), env
    return '', None


class Provider:
    """单个 AI 提供商配置对象"""

    def __init__(self, data):
        self.data = data or {}

    @classmethod
    def from_dict(cls, data):
        return cls(data)

    def get(self, key, default=None):
        return self.data.get(key, default)

    @property
    def id(self):
        return self.get('id', self.get('name', 'unknown'))

    @property
    def name(self):
        return self.get('name', self.id)

    @property
    def base_url(self):
        return self.get('base_url', '')

    @property
    def api_key(self):
        key, _ = _resolve_api_key(self.data)
        return key

    @property
    def models(self):
        return self.get('models', [])


class AIConfigManager:
    """AI 配置文件管理器"""

    def __init__(self, config_file):
        self.config_file = config_file

    def load(self):
        try:
            if os.path.exists(self.config_file):
                with open(self.config_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
        except (FileNotFoundError, json.JSONDecodeError) as e:
            log.warning(f"[AIConfig] 读取配置失败: {e}")
        return {'providers': []}

    def save(self, config):
        # DM-099：锁 + 临时文件原子替换（原实现直接 open('w') 截断写，
        # 并发保存会写坏 JSON → load 回退默认配置导致模型丢失）
        try:
            with _config_lock:
                os.makedirs(os.path.dirname(self.config_file), exist_ok=True)
                fd, tmp = tempfile.mkstemp(dir=os.path.dirname(self.config_file), suffix='.tmp')
                try:
                    with os.fdopen(fd, 'w', encoding='utf-8') as f:
                        json.dump(config, f, ensure_ascii=False, indent=2)
                    os.replace(tmp, self.config_file)
                except Exception:
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass
                    raise
            return True
        except OSError as e:
            log.error(f"[AIConfig] 保存配置失败: {e}")
            return False

    def get_providers(self):
        config = self.load()
        return config.get('providers', [])

    def get_active_model_configs(self):
        """返回所有启用模型的完整配置列表"""
        configs = []
        for provider in self.get_providers():
            models = provider.get('models', [])
            for model in models:
                # DM-099：严格布尔判断——字符串 "false" 不能判真（原 model.get('enabled') 对 "false" 为 truthy）
                if model.get('enabled') is True:
                    cfg = dict(provider)
                    cfg['provider_id'] = provider.get('id', provider.get('name', ''))
                    cfg['provider_name'] = provider.get('name', '')
                    cfg['model'] = model.get('id', '')
                    cfg['model_name'] = model.get('name', model.get('id', ''))
                    cfg['context_length'] = model.get('context_length', 0)
                    cfg['max_tokens'] = model.get('max_tokens', 0)
                    api_key, env_src = _resolve_api_key(provider)
                    cfg['api_key'] = api_key
                    cfg['api_key_env'] = env_src
                    configs.append(cfg)
        if configs:
            enabled = ', '.join(f"{c['provider_name']}/{c['model']}" for c in configs)
            log.info(f"[AIConfig] 活跃模型: {enabled}")
        return configs

    def test_connection(self, provider):
        """测试 provider 连接是否可用，返回 (success, message)"""
        import requests
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry

        base_url = (provider.get('base_url') or '').rstrip('/')
        api_key = _resolve_api_key(provider)[0]
        timeout = max(30, int(provider.get('timeout') or 30))  # DM-111: /models 探测默认 30s，klapi 不稳时 15s 过短

        if not base_url:
            return False, '未填写 base_url'
        if not api_key and not self._is_local(base_url):
            return False, '未配置 API key（可写入环境变量）'

        # 用 /models 端点探测，不消耗 token
        url = f"{base_url}/models"
        headers = {'Authorization': f'Bearer {api_key}'} if api_key else {}
        session = requests.Session()
        retry = Retry(total=1, backoff_factor=0.5)
        session.mount('https://', HTTPAdapter(max_retries=retry))
        session.mount('http://', HTTPAdapter(max_retries=retry))
        try:
            resp = session.get(url, headers=headers, timeout=timeout)
            if resp.status_code == 200:
                data = resp.json()
                models = data.get('data', [])
                model_ids = [m.get('id', '') for m in models][:8]
                log.info(f"[AIConfig] 连接成功，可用模型示例: {model_ids}")
                return True, f'连接成功，服务器返回 {len(models)} 个模型'
            return False, f'HTTP {resp.status_code}: {_redact_secret(resp.text[:120])}'
        except Exception as e:
            return False, f'连接失败: {type(e).__name__}: {_redact_secret(str(e)[:120])}'

    def fetch_models(self, provider):
        """从 provider 的 /models 接口拉取真实模型列表，返回 (models, error)"""
        import requests
        from requests.adapters import HTTPAdapter
        from urllib3.util.retry import Retry

        base_url = (provider.get('base_url') or '').rstrip('/')
        api_key = _resolve_api_key(provider)[0]
        timeout = max(30, int(provider.get('timeout') or 30))  # DM-111: /models 探测默认 30s，klapi 不稳时 15s 过短

        if not base_url:
            return [], '未填写 base_url'

        url = f"{base_url}/models"
        headers = {'Authorization': f'Bearer {api_key}'} if api_key else {}
        session = requests.Session()
        retry = Retry(total=1, backoff_factor=0.5)
        session.mount('https://', HTTPAdapter(max_retries=retry))
        session.mount('http://', HTTPAdapter(max_retries=retry))
        try:
            resp = session.get(url, headers=headers, timeout=timeout)
            if resp.status_code != 200:
                return [], f'HTTP {resp.status_code}: {_redact_secret(resp.text[:150])}'
            data = resp.json()
            raw = data.get('data', [])
            models = []
            for m in raw:
                mid = m.get('id', '')
                if not mid:
                    continue
                models.append({
                    'id': mid,
                    'name': m.get('name') or m.get('display_name') or mid,
                    'enabled': False,
                    'context_length': m.get('context_length') or 65536,
                    'max_tokens': 8192,
                })
            log.info(f"[AIConfig] 获取模型列表成功: {len(models)} 个")
            return models, None
        except Exception as e:
            return [], f'获取失败: {type(e).__name__}: {_redact_secret(str(e)[:120])}'

    @staticmethod
    def _is_local(base_url):
        return 'localhost' in base_url or '127.0.0.1' in base_url or '0.0.0.0' in base_url

    def _key_for(self, provider):
        key, _ = _resolve_api_key(provider.data if hasattr(provider, 'data') else provider)
        return key


# ══════════════════════════════════════════════════════════════
# T200：启动期 AI 凭据自检（T210 轮重建 —— 原实现随 `ai_config_manager.py` 被 A/B 探针
#       回退到 `.pre-T200.bak` 而丢失，见 T218 / DM-643；`backend/app.py:185` 一直在调它）
# ══════════════════════════════════════════════════════════════
def check_env_keys():
    """启动期 AI 凭据自检 —— **只判「`env:NAME` 在本进程环境里取不到（空）」**。

    能力边界（规则 1 诚实标注）：本函数只覆盖「换 provider 忘了加 env 键 / 名字打错」这类
    **纯离线可判**的断点；「键取到了但上游不认」需要一次真实网络往返
    （`tools/research/t200_ai_key_probe.py`），**不能**进启动路径（会让启动依赖外网、
    且各 provider 额度/资费随时变化）。故本函数在此处只覆盖一半。

    返回 `(ok: bool, problems: list[str])`；日志由本函数自行打（logger 前缀 `[AIConfig]`，
    与 `backend/app.py` 的「详见上方 [AIConfig] 行」对得上）：
      · 非本机 provider 的凭据**全部可解析** → INFO 一行 + `(True, [])`
      · 有取不到者 → 逐条 WARNING（点名 provider / env 名）+ `(False, [...])`
    """
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..')
    cfg_path = os.path.join(base, 'ai_config.json')
    try:
        providers = AIConfigManager(cfg_path).get_providers() or []
    except Exception as e:                                        # noqa: BLE001
        log.warning(f"[AIConfig] 凭据自检读取配置失败: {type(e).__name__}: {e}")
        return False, [f'读取 {cfg_path} 失败: {type(e).__name__}: {e}']

    problems = []
    checked = 0
    for p in providers:
        base_url = (p.get('base_url') or '').strip()
        if not base_url or AIConfigManager._is_local(base_url):
            continue                                              # 本机服务（Ollama 等）无需 key
        checked += 1
        key, env_name = _resolve_api_key(p)
        if not (key or '').strip():
            pid = p.get('id') or p.get('name') or '?'
            who = f'env:{env_name}' if env_name else '（无 env 映射且未填明文 key）'
            problems.append(f'{pid}: 凭据解析为空（{who}）')
            log.warning(f"[AIConfig] 凭据自检: provider「{pid}」凭据为空（{who}）")
    if problems:
        return False, problems
    log.info(f"[AIConfig] 凭据自检: 非本机 provider 的凭据全部可解析 ✓（已检 {checked} 个）")
    return True, []

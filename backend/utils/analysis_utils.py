# Backward-compatible shim — split into:
#   backend/indicators/technical.py  (indicator calculations)
#   backend/services/ai_client.py    (AI API calls + failover)
from backend.indicators.technical import *  # noqa: F401,F403
from backend.indicators.technical import _series, pd_zeros  # noqa: F401
from backend.services.ai_client import *  # noqa: F401,F403
from backend.services.ai_client import (
    _AI_CONFIG_FILE, _thread_local, _usage, _RETRY_ERROR_KEYS,
    _is_retryable_net_error, _sleep_retry, _friendly_api_error,
    _collect_usage, _call_ai_api_impl, _stream_ai_api_impl,
    _stream_ai_messages_impl, _api_type_of,
    _stream_anthropic, _stream_gemini, _stream_ollama,
)

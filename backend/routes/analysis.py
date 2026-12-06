import sys
import os
import time
import logging
import traceback
from flask import Blueprint, jsonify, request, Response

log = logging.getLogger('stock-app')

PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

from ..services.ai_service import (
    run_ai_analysis, run_ai_query, stream_ai_query, stream_auto_analysis,
    _select_history_window,
)
from ..services.ai_client import AIFailure

def _ai_failure_status(err):
    """T198：AI 链路失败的**统一档位**（非流式入口用）。

    背景（T198 实测）：`/api/analysis/ai` 与 `/ai/query` 的失败档位此前随「走哪条分支」漂移 ——
    未配置模型 / 历史数据为空走 `if err → 502`，而上游调用抛错走 `except Exception → 500`；
    同一件事（AI 用不了）在两个状态码之间摇摆，且 500 义为「本程序未预期异常」，
    会让用户/调用方把「上游不可用」误读成「系统 bug」。

    T210：档位映射**只读结构化 `kind`，不再对错误文案做中文子串匹配**。
    病史：旧实现 `if '未配置' in s or '请先' in s: return 503` —— 但 `_friendly_api_error`
    的兜底文案把**上游 error body 原样**拼进 err，上游文案里只要出现「未配置 / 请先」，
    502 类依赖故障就会被误判成 503「本地未就绪」，用户被引向改配置而真凶是上游挂了。
    现在类别由**产生失败的一方**（`ai_service` 返回 `AIFailure(kind=…)`）显式声明。

    口径（4xx/5xx 语义）：
      · 本地未就绪（`AIFailure.NOT_CONFIGURED`：未配置/未启用模型）→ **503**（服务暂时不可用，需先配置）
      · 依赖不可用（其余 / `AIFailure.DEPENDENCY`：上游 LLM、数据源）→ **502**（网关方向上的依赖失败）
      · 参数问题 → 400（各 handler 入口处已就地判定）
      · 500 只留给本程序未预期异常（service 层不再把上游故障 `raise` 上来）
    """
    if getattr(err, 'kind', None) == AIFailure.NOT_CONFIGURED:
        return 503
    return 502


bp = Blueprint('analysis', __name__)


def _clean_str(v, max_len=500):
    """防御性参数清洗（可复用模式）：
    仅接受 str（截断到 max_len）；int/float 转字符串；None 保持 None；
    dict/list/其他对象一律丢弃返回 None —— 防止外部传入不可哈希对象（如 dict）
    导致后续 `strategy in STRATEGY_PRESETS` 等 `in dict` 操作抛 unhashable type 异常。
    max_len=None 表示**不裁剪**（`v[:None]` 返回原串）——M56：history 单条内容不在此处裁，
    裁剪权交给 service 的 T105 保头+保尾，否则纯保头截断会让 T105 失效。
    """
    if v is None:
        return None
    if isinstance(v, str):
        return v[:max_len]
    if isinstance(v, (int, float)):
        return str(v)
    log.warning(f"[AnalysisAPI] 参数类型异常已清洗: {type(v).__name__} -> None")
    return None


@bp.route('/api/analysis/ai/auto', methods=['POST'])
def api_ai_auto():
    """智能分析：单请求串行 4 步（SSE，data 前缀标记步骤）"""
    data = request.get_json()
    if not isinstance(data, dict):
        # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
        return jsonify({'error': '请求体必须为 JSON 对象'}), 400
    # 统一防御清洗：外部参数可能是任意 JSON 类型（dict/list），清洗成 str/None
    code = _clean_str(data.get('code', ''))
    name = _clean_str(data.get('name', '')) or ''
    model_id = _clean_str(data.get('model'))
    strategy = _clean_str(data.get('strategy'))
    if not code:
        return jsonify({'error': '缺少股票代码'}), 400

    log.info(f"[AnalysisAPI] ── 智能分析(单请求) ── code={code} name={name} strategy={strategy or '综合'}")

    def generate():
        try:
            for kind, payload in stream_auto_analysis(code, name, model_id, strategy):
                # SSE 内容编码：AI 文本中的换行（\n 与 \n\n）会与 SSE 事件分隔符冲突，
                # 导致 markdown 段落/表格粘连。统一编码为字面量 \n，前端解码还原。
                # DM-081：先转义单反斜杠再转义换行——否则原文中字面 "\n"（反斜杠+n）会被
                # 前端无差别还原成换行，代码块/正则/字符串字面量被静默改写。
                payload = str(payload).replace('\\', '\\\\').replace('\n', '\\n')
                if kind == '__STEP__':
                    yield f"data: __STEP__:{payload}\n\n"
                elif kind == '__STEP_END__':
                    yield f"data: __STEP_END__:{payload}\n\n"
                elif kind == '__THINKING__':
                    yield f"data: __THINKING__:{payload}\n\n"
                elif kind == '__ERROR__':
                    # DM-099：错误事件必须带 __ERROR__: 前缀（前端 startsWith 匹配），
                    # 原实现与 else 相同漏前缀 → 业务错误被当普通文本渲染
                    yield f"data: __ERROR__:{payload}\n\n"
                elif kind == '__NOTICE__':
                    # T252：截断可见性（历史上下文被精简/召回空/失败）——中性提示，
                    # 与 stream/agent 链路的 __NOTICE__ 同前缀（MCP 聚合为 notice 字段）。
                    yield f"data: __NOTICE__:{payload}\n\n"
                else:
                    yield f"data: {payload}\n\n"
        except Exception as e:
            # 流式过程中异常必须转成 SSE 错误事件，否则 Flask 返回裸 HTTP 500，
            # 前端只能显示"回答失败：HTTP 500"（无法透出真实原因）
            log.error(f"[AnalysisAPI] 智能分析流式异常: {e}")
            yield f"data: __ERROR__:智能分析过程中发生异常：{str(e)[:200]}\n\n"
        yield "data: [DONE]\n\n"

    return Response(generate(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',
        'Connection': 'keep-alive',
    })


@bp.route('/api/analysis/ai/agent', methods=['POST'])
def api_ai_agent():
    """AI 智能体分析（SSE）：自主规划 → 执行本地工具 → 流式撰写 → 动态补查"""
    data = request.get_json()
    if not isinstance(data, dict):
        # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
        return jsonify({'error': '请求体必须为 JSON 对象'}), 400
    code = _clean_str(data.get('code', ''))
    name = _clean_str(data.get('name', '')) or ''
    model_id = _clean_str(data.get('model'))
    strategy = _clean_str(data.get('strategy'))
    if not code:
        return jsonify({'error': '缺少股票代码'}), 400

    log.info(f"[AnalysisAPI] ── AI智能体分析 ── code={code} name={name} strategy={strategy or '综合'}")

    from ..services.agent_service import stream_agent_analysis

    def generate():
        try:
            for kind, payload in stream_agent_analysis(code, name, model_id, strategy):
                # DM-081：先转义反斜杠再转义换行（同 56 行，防字面 \n 被改写）
                payload = str(payload).replace('\\', '\\\\').replace('\n', '\\n')
                if kind == '__AGENT_PHASE__':
                    yield f"data: __AGENT_PHASE__:{payload}\n\n"
                elif kind == '__AGENT_QUERY__':
                    yield f"data: __AGENT_QUERY__:{payload}\n\n"
                elif kind == '__AGENT_THINKING__':
                    yield f"data: __AGENT_THINKING__:{payload}\n\n"
                elif kind == '__NOTICE__':
                    # T168：历史上下文可见性（agent 链路）——中性提示，与 /ai/stream 同一 `__NOTICE__` 通道；
                    # 复用既有 M63/T151 前端胶囊（`.ai-notice`），不新增事件名。
                    yield f"data: __NOTICE__:{payload}\n\n"
                elif kind == '__ERROR__':
                    # DM-099：错误事件带 __ERROR__: 前缀（前端 startsWith 匹配）
                    yield f"data: __ERROR__:{payload}\n\n"
                else:
                    yield f"data: {payload}\n\n"
        except Exception as e:
            log.error(f"[AnalysisAPI] 智能体分析流式异常: {e}")
            yield f"data: __ERROR__:智能体分析过程中发生异常：{str(e)[:200]}\n\n"
        yield "data: [DONE]\n\n"

    return Response(generate(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',
        'Connection': 'keep-alive',
    })


@bp.route('/api/analysis/ai/stream', methods=['POST'])
def api_ai_stream():
    """流式AI提问（SSE）"""
    data = request.get_json()
    if not isinstance(data, dict):
        # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
        return jsonify({'error': '请求体必须为 JSON 对象'}), 400
    code = _clean_str(data.get('code', ''))
    name = _clean_str(data.get('name', '')) or ''
    query = _clean_str(data.get('query', ''), max_len=8000) or ''
    # DM-117：布尔参数显式解析（DM-107 约定）——`"false" is not False` 恒 True，字符串 "false" 会被判真
    # T667：参数正名 —— 该开关只控制「是否随附行情/指标数据给模型」，**不控制对话历史**
    # （历史由独立的 `history` 数组决定）。旧前端传 useHistory，新前端传 useData；
    # 两者都接受、useData 优先、缺省 True ⇒ 行为与旧版完全一致。
    market = _clean_str(data.get('market')) or None   # T681：commodity=外盘商品
    _ud = data.get('useData', None)
    if _ud is None:
        _ud = data.get('useHistory', True)
    use_data = _ud if isinstance(_ud, bool) else str(_ud).lower() in ('1', 'true', 'yes', 'on')
    model_id = _clean_str(data.get('model'))
    strategy = _clean_str(data.get('strategy'))
    history = data.get('history', None)
    # T155：窗口截断前的原始条数（供 service 层下发「中间 N 轮已省略」中性提示）。
    history_total = None
    # history 必须是 [{'role':str,'content':str},...] 结构，非法元素直接过滤（防御 dict/非字符串字段）
    if not isinstance(history, list):
        history = None
    else:
        cleaned = []
        for h in history:
            if not isinstance(h, dict):
                continue
            role = 'assistant' if _clean_str(h.get('role')) == 'assistant' else 'user'
            # M56：此处**不做裁剪**（原 `max_len=2000` 是纯保头截断 `v[:2000]`）。
            # service 层 `ai_service._clip_history_content` 的超限策略是「保头 1200 + 尾 700」（T105），
            # 但它的守卫是 `len(content) <= 2000 → 原样返回` ⇒ route 先砍到 2000 后它就永远看不到
            # 超限内容 → T105 保尾在真链路失效，上一轮的「操作建议（在报告尾部）」再次被丢。
            # 改为 `max_len=None`（`v[:None]` 即原串）把裁剪权统一交给 service 的 T105；
            # 仍有 MAX_CONTENT_LENGTH(16MB) + 「最近 10 条」两道界，且每条最终被裁到 ≤2000 字。
            content = _clean_str(h.get('content'), max_len=None) or ''
            if content:
                cleaned.append({'role': role, 'content': content})
        # T107（T98-F2）：轮数窗口由「纯最近 10 条」改为「首条 user 提问 + 最近 9 条」，
        # 与 service 层共用 `ai_service._select_history_window`（后端单一真相源）。
        history = _select_history_window(cleaned) if cleaned else None
        # T155：把**截断前**的原始条数一并传给 service —— 窗口后 history 恒 ≤10，service 无法
        # 反推原始条数；仅当原始 > 10（真发生截断）时 service 才在流首下发中性 `__NOTICE__`。
        history_total = len(cleaned) if cleaned else None
    if not code or (not query and not strategy):
        return jsonify({'error': '缺少必要参数'}), 400

    log.info(f"[AnalysisAPI] ── 流式AI提问 ── code={code} query={query[:60]} model={model_id or '默认'} strategy={strategy or '默认'} history={len(history or [])}轮")

    def generate():
        try:
            for piece in stream_ai_query(code, name, query, use_data, model_id,
                                         strategy, history, history_total, market=market):
                # DM-099：与 auto/agent 路径一致——先转义反斜杠再转义换行（DM-081 双转义），
                # 原实现只 replace(chr(10)) 漏反斜杠 → AI 字面 \n（代码块/正则）被前端误还原成换行
                _p = str(piece).replace('\\', '\\\\').replace('\n', '\\n')
                if _p.startswith('__ERROR__:'):
                    yield f"data: {_p}\n\n"
                else:
                    yield f"data: {_p}\n\n"
        except Exception as e:
            log.error(f"[AnalysisAPI] 流式提问异常: {e}")
            yield f"data: __ERROR__:AI 提问过程中发生异常：{str(e)[:200]}\n\n"
        yield "data: [DONE]\n\n"

    return Response(generate(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',
        'Connection': 'keep-alive',
    })


@bp.route('/api/analysis/ai', methods=['POST'])
def api_ai_analysis():
    data = request.get_json()
    log.info(f"[AnalysisAPI] ── AI分析请求 ── POST /api/analysis/ai")
    if not isinstance(data, dict):
        # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
        log.warning(f"[AnalysisAPI]   ↳ ✗ 请求体非 JSON 对象")
        return jsonify({'error': '请求体必须为 JSON 对象'}), 400
    if not data:
        log.warning(f"[AnalysisAPI]   ↳ ✗ 缺少请求参数")
        return jsonify({'error': '缺少请求参数'}), 400
    code = _clean_str(data.get('code', ''))
    name = _clean_str(data.get('name', '')) or ''
    instruction = _clean_str(data.get('instruction', 'comprehensive'), max_len=100) or 'comprehensive'
    model_id = _clean_str(data.get('model'))
    log.info(f"[AnalysisAPI]   ↳ code={code} name={name} instruction={instruction} model={model_id or '默认'}")
    if not code:
        log.warning(f"[AnalysisAPI]   ↳ ✗ 缺少股票代码")
        return jsonify({'error': '缺少股票代码'}), 400
    try:
        t0 = time.time()
        result, err = run_ai_analysis(code, name, instruction, model_id)
        elapsed = (time.time() - t0) * 1000
        if err:
            log.warning(f"[AnalysisAPI]   ↳ ✗ AI分析失败: {err} [{elapsed:.0f}ms]")
            return jsonify({'error': err}), _ai_failure_status(err)   # T198：档位统一
        log.info(f"[AnalysisAPI]   ↳ ✓ AI分析成功, 结果长度={len(result) if result else 0} [{elapsed:.0f}ms]")
        return jsonify({'content': result})
    except Exception as e:
        log.error(f"[AnalysisAPI]   ↳ ✗ 异常: {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/analysis/ai/query', methods=['POST'])
def api_ai_query():
    data = request.get_json()
    log.info(f"[AnalysisAPI] ── AI提问请求 ── POST /api/analysis/ai/query")
    if not isinstance(data, dict):
        # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
        log.warning(f"[AnalysisAPI]   ↳ ✗ 请求体非 JSON 对象")
        return jsonify({'error': '请求体必须为 JSON 对象'}), 400
    if not data:
        log.warning(f"[AnalysisAPI]   ↳ ✗ 缺少请求参数")
        return jsonify({'error': '缺少请求参数'}), 400
    code = _clean_str(data.get('code', ''))
    name = _clean_str(data.get('name', '')) or ''
    query = _clean_str(data.get('query', ''), max_len=8000) or ''
    # DM-117：布尔参数显式解析（DM-107 约定）——`"false" is not False` 恒 True，字符串 "false" 会被判真
    # T667：参数正名 —— 该开关只控制「是否随附行情/指标数据给模型」，**不控制对话历史**
    # （历史由独立的 `history` 数组决定）。旧前端传 useHistory，新前端传 useData；
    # 两者都接受、useData 优先、缺省 True ⇒ 行为与旧版完全一致。
    market = _clean_str(data.get('market')) or None   # T681：commodity=外盘商品
    _ud = data.get('useData', None)
    if _ud is None:
        _ud = data.get('useHistory', True)
    use_data = _ud if isinstance(_ud, bool) else str(_ud).lower() in ('1', 'true', 'yes', 'on')
    model_id = _clean_str(data.get('model'))
    strategy = _clean_str(data.get('strategy'))   # 修复：此前引用未定义的 strategy 变量导致 NameError
    log.info(f"[AnalysisAPI]   ↳ code={code} name={name} query={query[:60]}{'...' if len(query)>60 else ''} useData={use_data} model={model_id or '默认'}")
    if not code or not query:
        log.warning(f"[AnalysisAPI]   ↳ ✗ 缺少必要参数")
        return jsonify({'error': '缺少必要参数'}), 400
    try:
        t0 = time.time()
        result, err = run_ai_query(code, name, query, use_data, model_id, strategy, market=market)
        elapsed = (time.time() - t0) * 1000
        if err:
            log.warning(f"[AnalysisAPI]   ↳ ✗ AI提问失败: {err} [{elapsed:.0f}ms]")
            return jsonify({'error': err}), _ai_failure_status(err)   # T198：档位统一
        log.info(f"[AnalysisAPI]   ↳ ✓ AI提问成功, 结果长度={len(result) if result else 0} [{elapsed:.0f}ms]")
        return jsonify({'content': result})
    except Exception as e:
        log.error(f"[AnalysisAPI]   ↳ ✗ 异常: {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


@bp.route('/api/analysis/strategies', methods=['GET'])
def api_ai_strategies():
    """返回专业策略口令预设列表（供前端渲染策略选择器）"""
    from ..services.ai_service import STRATEGY_PRESETS
    return jsonify({
        'strategies': [
            {
                'key': k,
                'name': v['name'],
                # 直接使用显式 desc 字段（完整语义，不再从 prompt 硬截断——历史教训：
                # 旧的 split('【分析框架】') 提取对多数策略得到"请作为XX专家，对"这类半句话，
                # 导致前端自动发送的提问内容不完整）
                'desc': v.get('desc') or v['prompt'].split('【分析框架】')[-1].split('【')[0].strip()[:60],
            }
            for k, v in STRATEGY_PRESETS.items()
        ]
    })


@bp.route('/api/analysis/feedback', methods=['POST'])
def api_analysis_feedback():
    """用户反馈：👍/👎 记录到股票记忆（越用越准）"""
    data = request.get_json()
    if not isinstance(data, dict):
        # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一 400
        return jsonify({'error': '请求体必须为 JSON 对象'}), 400
    # DM-106：参数清洗——原 code 未走 _clean_str、bool("false")==True 判真
    code = _clean_str(data.get('code', ''))
    up_raw = data.get('up', True)
    up = up_raw if isinstance(up_raw, bool) else str(up_raw).lower() in ('1', 'true', 'yes', 'on')
    if not code:
        return jsonify({'error': '缺少股票代码'}), 400
    from ..services.stock_memory import add_feedback
    result = add_feedback(code, up)
    if result is None:
        return jsonify({'error': '记录失败'}), 500
    return jsonify({'ok': True, 'feedback': result})


@bp.route('/api/analysis/memory', methods=['GET'])
def api_analysis_memory():
    """查询某股票的积累记忆（分析次数/最近结论/反馈）"""
    code = request.args.get('code', '')
    if not code:
        return jsonify({'error': '缺少股票代码'}), 400
    # T262：此前无格式校验，非法 code（SQL 注入/特殊字符）直进 get_stock_memory，
    # 被当作「无分析记录」返回 analysisCount:0（误导性成功）；补 _valid_code 统一 400。
    from ..core.code_utils import _valid_code
    if not _valid_code(code):
        return jsonify({'error': '无效的股票代码格式'}), 400
    from ..services.stock_memory import get_stock_memory
    entry = get_stock_memory(code)
    return jsonify({
        'name': entry.get('name', ''),
        'analysisCount': len(entry.get('analyses') or []),
        'lastAnalysis': (entry.get('analyses') or [{}])[-1] if entry.get('analyses') else None,
        'feedback': entry.get('feedback', {'up': 0, 'down': 0}),
        'lastTime': entry.get('last_time', ''),
    })

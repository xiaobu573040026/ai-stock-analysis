# -*- coding: utf-8 -*-
"""交易智能体宠物路由（/api/pet/*）"""
from flask import Blueprint, request, Response, jsonify
import logging

bp = Blueprint('pet', __name__)
log = logging.getLogger('stock-app')


@bp.route('/api/pet/chat', methods=['POST'])
def api_pet_chat():
    """宠物对话（SSE 流式）：宠物人设 + 图表上下文 + 多轮历史"""
    from ..services.pet_service import stream_pet_chat, load_chat_history
    # DM-117：body 为数组/字符串时 get_json 返回非 dict，.get() 抛 AttributeError → 500；统一回落空 dict
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        data = {}
    code = str(data.get('code') or '').strip()
    name = str(data.get('name') or '').strip()
    query = str(data.get('query') or '').strip()
    history = data.get('history')
    ktype = str(data.get('ktype') or 'day')
    if ktype not in ('day', 'week', 'month'):
        ktype = 'day'
    model_id = data.get('model_id')

    if not code or not query:
        return jsonify({'error': '缺少 code 或 query'}), 400

    log.info(f"▶ [API] /api/pet/chat code={code} ktype={ktype} query={query[:40]}")

    def generate():
        hist = history  # 闭包内赋值会遮蔽外层，先取到本地
        try:
            # 历史未传时自动从记忆库加载（同股票最近 10 轮）
            if hist is None:
                hist = load_chat_history(code)
            for piece in stream_pet_chat(code, name, query, hist, ktype, model_id):
                # DM-083：与 analysis.py 编码统一——先转义反斜杠再转义换行（防字面 \n 被前端改写）
                payload = str(piece).replace('\\', '\\\\').replace('\n', '\\n')
                yield f"data: {payload}\n\n"
        except Exception as e:
            log.error(f"  ✗ [异常] 宠物对话 {code}: {e}")
            yield f"data: __ERROR__:宠物对话过程中发生异常：{str(e)[:200]}\n\n"
        yield "data: [DONE]\n\n"

    return Response(generate(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'X-Accel-Buffering': 'no',
    })

import logging
from flask import Blueprint, jsonify

log = logging.getLogger('stock-app')
bp = Blueprint('usage', __name__)


@bp.route('/api/ai/usage', methods=['GET'])
def api_ai_usage():
    """AI 调用用量统计（token/成功率/耗时/按模型/按天）"""
    try:
        from ..services.usage_service import get_stats
        stats = get_stats()
        return jsonify(stats)
    except Exception as e:
        log.error(f"[UsageAPI] 统计失败: {e}")
        return jsonify({'error': str(e)}), 500

import sys
import os
import logging
from flask import Blueprint, jsonify, request

log = logging.getLogger('stock-app')

PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

from ..services.ai_service import get_ai_config, save_ai_config, test_ai_connection, fetch_ai_models

bp = Blueprint('ai_config', __name__)


@bp.route('/api/ai/config/models', methods=['POST'])
def api_ai_config_models():
    """从 provider 拉取真实模型列表"""
    body = request.json or {}
    provider_name = body.get('name', body.get('id', 'unknown'))
    log.info(f"[AIConfigAPI] ── 获取模型列表 ── provider={provider_name}")
    models, err = fetch_ai_models(body)
    if err:
        log.warning(f"[AIConfigAPI]   ↳ ✗ {err}")
        return jsonify({'error': err, 'models': []})
    log.info(f"[AIConfigAPI]   ↳ ✓ 返回 {len(models)} 个模型")
    return jsonify({'models': models})


@bp.route('/api/ai/config')
def api_ai_config_get():
    log.info(f"[AIConfigAPI] ── 获取AI配置 ── GET /api/ai/config")
    config = get_ai_config()
    log.info(f"[AIConfigAPI]   ↳ ✓ 返回 {len(config.get('providers', []))} 个提供商")
    return jsonify(config)


@bp.route('/api/ai/config', methods=['POST'])
def api_ai_config_save():
    body = request.json or {}
    providers = body.get('providers', [])
    log.info(f"[AIConfigAPI] ── 保存AI配置 ── POST /api/ai/config ({len(providers)} 个提供商)")
    save_ai_config(body)
    log.info(f"[AIConfigAPI]   ↳ ✓ 配置已保存")
    return jsonify({'message': '保存成功'})


@bp.route('/api/ai/config/presets')
def api_ai_config_presets():
    """获取国内平台一键预设模板"""
    from backend.services.ai_config_manager import get_provider_presets
    presets = get_provider_presets()
    log.info(f"[AIConfigAPI] ── 获取平台预设 ── {len(presets)} 个平台")
    return jsonify({'presets': presets})


@bp.route('/api/ai/config/test', methods=['POST'])
def api_ai_config_test():
    body = request.json or {}
    provider_name = body.get('name', body.get('id', 'unknown'))
    log.info(f"[AIConfigAPI] ── 测试AI连接 ── POST /api/ai/config/test provider={provider_name}")
    try:
        success, msg = test_ai_connection(body)
        if success:
            log.info(f"[AIConfigAPI]   ↳ ✓ 连接成功: {msg}")
        else:
            log.warning(f"[AIConfigAPI]   ↳ ✗ 连接失败: {msg}")
        return jsonify({'success': success, 'message': msg})
    except Exception as e:
        log.error(f"[AIConfigAPI]   ↳ ✗ 测试异常: {e}")
        return jsonify({'success': False, 'error': str(e)})


@bp.route('/api/ai/config/reset', methods=['POST'])
def api_ai_config_reset():
    """清空全部 AI 配置，重置为默认（仅保留 DeepSeek 预设）。

    T232（服务端加固）：本端点过去**完全不读请求体**、无条件重置 —— 任何误调用 /
    探针扫一遍 / 前端手滑都会把用户辛苦配好的 AI provider 全部清空（T200 抓出的第二根因）。
    现要求显式确认体 `{"confirm": true}`，缺确认体时 400 且**不动配置**（防误触发）。
    """
    body = request.json or {}
    if body.get('confirm') is not True:
        log.warning("[AIConfig] 重置请求缺少显式确认（confirm:true），已拒绝且不动配置")
        return jsonify({'error': '重置配置需显式确认（请求体 {"confirm": true}）'}), 400
    try:
        from backend.services.ai_config_manager import get_provider_presets
        presets = get_provider_presets()
        default = presets.get('deepseek')
        if not default:
            return jsonify({'error': '默认预设缺失'}), 500
        import copy
        from backend.services.ai_service import save_ai_config
        save_ai_config({'providers': [copy.deepcopy(default)]})
        log.info("[AIConfig] 配置已清空重置为默认")
        return jsonify({'ok': True, 'msg': '已清空全部配置，重置为默认（DeepSeek）'})
    except Exception as e:
        log.error(f"[AIConfig] 重置失败: {e}")
        return jsonify({'error': f'重置失败: {str(e)[:100]}'}), 500

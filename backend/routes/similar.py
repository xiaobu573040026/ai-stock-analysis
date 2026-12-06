# -*- coding: utf-8 -*-
"""相似股票路由（T298 · 2026-10-22）

  GET  /api/similar/status             索引状态（ready/building/count/built_at）
  GET  /api/similar?code=600036&limit=20         找相似（权重可用 shape/vol/energy/trend/rsi 覆盖）
  GET  /api/similar/curve?code=600036            单只归一化曲线（前端对比图）
  POST /api/similar/rebuild            强制重建索引（后台线程，立即返回）
"""
import logging
import time

from flask import Blueprint, jsonify, request

from ..services import similar_service as ss

log = logging.getLogger('stock-app')

bp = Blueprint('similar', __name__)


def _f(name, default=None):
    try:
        return float(request.args.get(name))
    except (TypeError, ValueError):
        return default


@bp.route('/api/similar/status', methods=['GET'])
def api_similar_status():
    return jsonify(ss.status())


# ── T337（2026-11-05）：相似股结果缓存 ──
# 病灶：/api/similar 实测 7~14s/次（遍历 5279 只算 DTW），前端 15s 超时几乎卡死，
#   用户跳转后长时间空白 ⇒ 误以为「没自动查」。同参数重复查询命中缓存 <0.1s。
_SIM_CACHE = {}
_SIM_CACHE_TTL = 120.0
_SIM_CACHE_MAX = 300


def _sim_cache_key(code, limit, w, same_only):
    import json as _j
    try:
        wkey = _j.dumps(w or {}, sort_keys=True)
    except Exception:
        wkey = str(w)
    return (str(code).lower(), int(limit), wkey, bool(same_only))


def _sim_cache_get(key):
    hit = _SIM_CACHE.get(key)
    if not hit:
        return None
    if time.time() - hit[0] >= _SIM_CACHE_TTL:
        _SIM_CACHE.pop(key, None)
        return None
    return hit[1]


def _sim_cache_put(key, payload):
    _SIM_CACHE[key] = (time.time(), payload)
    if len(_SIM_CACHE) > _SIM_CACHE_MAX:
        for k, _ in sorted(_SIM_CACHE.items(), key=lambda x: x[1][0])[:max(1, _SIM_CACHE_MAX // 4)]:
            _SIM_CACHE.pop(k, None)


@bp.route('/api/similar', methods=['GET'])
def api_similar():
    code = (request.args.get('code') or '').strip()
    if not code:
        return jsonify({'error': '缺少 code（股票代码或名称）'}), 400
    limit = request.args.get('limit') or 20
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 20
    # T671：上限钳制 —— 实测 `limit=999999` 会把全量候选排序后整包返回（16.0s、响应体巨大）。
    # 前端实际上限 100（形态选股），200 足够覆盖；下限 1 防负数。
    limit = max(1, min(limit, 200))
    # 索引未就绪 → 触发后台构建，返回 202 让前端轮询 status
    d = ss.load_index()
    if not d or not d.get('features'):
        ss.ensure_index_async()
        return jsonify({'building': True, 'hint': '首次构建形态索引（约 20-40 秒），请稍候重试',
                        **ss.status()}), 202

    w = {}
    for k in ('shape', 'vol', 'energy', 'trend', 'rsi', 'industry_bonus'):
        v = _f(k)
        if v is not None:
            w[k] = v
    same_only = str(request.args.get('same_industry') or '').lower() in ('1', 'true', 'yes', 'on')

    # T337：命中缓存直接返回（同 code + 同权重 + 同 limit）
    _ck = _sim_cache_key(code, limit, w, same_only)
    _cached = _sim_cache_get(_ck)
    if _cached is not None:
        return jsonify(_cached)

    res, err = ss.find_similar(code, limit=limit, weights=w or None, same_industry_only=same_only)
    if err == 'is_index':
        # T298b：指数与个股存在同号（sh000001 / sz000001），剥前缀会错配成个股；
        # 本地缓存只有个股日K，指数不参与相似匹配 —— 明确拒绝而不是给错的答案。
        return jsonify({'error': '这是指数代码（大盘/板块指数），相似股匹配只支持个股。'
                                 '请改用具体股票（如 600036），或在个股页右键再试。',
                        'code': code, 'kind': 'index'}), 200
    if err == 'no_local_data':
        return jsonify({'error': '本地暂无该股票日K数据（新股 / 未加载过）。'
                                 '先在「K线图表」页打开一次该股，或等索引下次重建后再查。',
                        'code': code, 'kind': 'no_data'}), 404
    if err == 'not_found':
        return jsonify({'error': '未找到该股票（代码不在本地缓存或名称不匹配）', 'code': code}), 404
    if err:
        return jsonify({'error': err}), 503
    if isinstance(res, dict):
        _sim_cache_put(_ck, res)      # T337：成功结果缓存 120s
    return jsonify(res)


@bp.route('/api/similar/by_pattern', methods=['POST'])
def api_similar_by_pattern():
    data = request.get_json(silent=True) or {}
    label = str(data.get('label') or '').strip()
    if not label:
        return jsonify({'error': '缺少 label（形态标签）'}), 400
    limit = data.get('limit') or 100
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = 100
    limit = max(1, min(limit, 200))   # T671：同上，防超大 limit 触发全量排序
    industry = str(data.get('industry') or '').strip()
    d = ss.load_index()
    if not d or not d.get('features'):
        ss.ensure_index_async()
        return jsonify({'building': True, **ss.status()}), 202
    res, err = ss.find_by_pattern(label, limit=limit, industry=industry)
    if err:
        return jsonify({'error': err}), 503
    return jsonify(res)


@bp.route('/api/similar/history_probe', methods=['POST'])
def api_similar_history_probe():
    data = request.get_json(silent=True) or {}
    code = str(data.get('code') or '').strip()
    if not code:
        return jsonify({'error': '缺少 code'}), 400
    top = data.get('top') or 10
    try:
        top = int(top)
    except (TypeError, ValueError):
        top = 10
    res, err = ss.history_probe(code, top=top)
    if err == 'not_found':
        return jsonify({'error': '未找到该股票'}), 404
    if err == 'not_enough_history':
        return jsonify({'error': '历史数据不足（<90 根），无法回测'}), 400
    if err == 'bad_data':
        return jsonify({'error': '数据异常（含非正价）'}), 500
    if err:
        return jsonify({'error': err}), 503
    return jsonify(res)


@bp.route('/api/similar/curve', methods=['GET'])
def api_similar_curve():
    code = (request.args.get('code') or '').strip()
    if not code:
        return jsonify({'error': '缺少 code'}), 400
    d = ss.load_index()
    if not d or not d.get('features'):
        ss.ensure_index_async()
        return jsonify({'building': True}), 202
    c = ss.curve_of(code)
    if not c:
        return jsonify({'error': '未找到该股票'}), 404
    return jsonify(c)


@bp.route('/api/similar/rebuild', methods=['POST'])
def api_similar_rebuild():
    try:
        payload, secs = ss.build_index(force=True)
        return jsonify({'ok': True, 'count': payload.get('count'), 'seconds': secs})
    except Exception as exc:
        log.warning('[Similar] 重建索引失败: %s', exc)
        return jsonify({'error': str(exc)[:200]}), 500

# -*- coding: utf-8 -*-
"""
盘前资讯聚合接口（news.py）
══════════════════════════════════════════════════════════════
/api/news/premarket：聚合自选股票的新闻，盘前/盘中/盘后通用。
- 入参 codes（逗号分隔）缺省读自选（favorites.json）
- ThreadPoolExecutor 并发拉取各股新闻（get_stock_news 有 30min 缓存）
- 单股失败降级跳过，不阻塞整体；并发总超时 12s（shutdown(wait=False)，超时不等慢线程）
- 聚合结果 180s 缓存，stale-while-revalidate：过期先返旧数据（stale=True）+ 后台刷新
- 返回 {updated, items:[{code,name,count,news:[{title,time,source,url}]}]} 按最新新闻时间倒序
══════════════════════════════════════════════════════════════"""
import os
import json
import time
import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from flask import Blueprint, jsonify, request

from ..services.swr_cache import SWRCache   # T177：进程级 single-flight + SWR 单一真相源（M113）

log = logging.getLogger('stock-app')
PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

bp = Blueprint('news', __name__)


def _load_favs():
    """读自选列表（SQLite favorites 表）。

    2026-08-26 修复：收藏夹已重构为 SQLite（favorites 表），根目录 favorites.json
    是旧镜像不再写入——盘前资讯继续读 JSON 会导致自选新闻聚合不到新增股票。
    返回结构兼容旧逻辑：list of {'code','name'}。"""
    try:
        from ..database.connection import get_db
        with get_db() as db:
            rows = db.execute('SELECT symbol, name FROM favorites').fetchall()
            return [{'code': r['symbol'], 'name': r['name'] or ''} for r in rows if r['symbol']]
    except Exception as e:
        log.warning(f"[News] ✗ 读取自选失败: {str(e)[:60]}")
        return []


# ── 聚合结果缓存：进程级 **single-flight + SWR**（T177，收敛到公共 `SWRCache`，同 M113 范式）──
# 原实现 = 单一 key 槽 + 固定 180s TTL + 手写后台刷新去重（`_AGG_REFRESHING` Event）三处缺口：
#   ① **并发冷调用各自 fan-out 一遍**（无 single-flight）——每次冷调用起 16 并发 worker 逐只自选
#      打新闻源，N 个并发请求 = N 倍重复打源（T177 真链路量级：冷 ~1.2s 起、随自选数增长）；
#   ② 后台刷新去重靠**全局** Event（不同 key 互相抑制）；③ 冷路径同步阻塞、期间无去重。
# T177：收敛为公共 `SWRCache`（TTL 内直返 / TTL≤age<max_age **返旧值 + 后台单飞重建** / 冷则
#   同步单飞：leader 构建、其余等同一结果 / 失败不缓存）。max_age 取 24h ⇒ 与旧实现一致
#   「过期只 stale-serve + 后台刷新、不阻塞」，同时获得冷路径单飞 + 后台重建**按 key** 去重。
# T186：再加**逐条 TTL**（`SWRCache.get_or_build(..., ttl=)`）—— 12s 超时得到的 `partial=True`
#   降级聚合（少聚合了几只自选）写 `_AGG_DEGRADED_TTL`(45s) 短档；正常档仍 180s。
#   否则源恢复后同 key 仍被钉满 180s，用户看不到「少的几只」回来（T172/T157 家族在资讯链路的形态）。
_AGG_CACHE_TTL = 180
_AGG_DEGRADED_TTL = 45
_AGG_MAX_AGE = 24 * 3600
_agg_swr = SWRCache(ttl=_AGG_CACHE_TTL, max_age=_AGG_MAX_AGE, name='news-agg', max_entries=8)
# 兼容别名（/api/perf 暴露条目数；M48 T6）——与 SWR 缓存**同一 dict 对象**，实时反映条目数。
_AGG_CACHE = _agg_swr.store


def _agg_entry_ttl(payload):
    """逐条 TTL：**降级（`partial=True`）档短 TTL**，正常档实例默认（T186）。

    降级 ⇔ `_aggregate_news` 因 12s 超时/异常只聚合到 `len(results) < expected` 只自选
    ⇒ 短 TTL 让源恢复后尽快重新聚合（SWR：过期返旧值 + 后台重建，不阻塞请求）。
    """
    return _AGG_DEGRADED_TTL if (payload or {}).get('partial') else _AGG_CACHE_TTL


def _aggregate_news(items_codes):
    """并发拉取各股新闻并按最新时间倒序。总超时 12s：超时立即返回已完成部分，
    ex.shutdown(wait=False) 不等慢线程跑完（避免 with 退出时阻塞请求）。"""
    from ..services.stock_service import get_stock_news

    def _fetch(item):
        try:
            news = get_stock_news(item['code'], limit=6) or []
            return {'code': item['code'], 'name': item['name'], 'count': len(news), 'news': news}
        except Exception as e:
            log.warning(f"[News] ✗ {item['code']} 新闻获取失败: {str(e)[:60]}")
            return {'code': item['code'], 'name': item['name'], 'count': 0, 'news': [], 'error': str(e)[:60]}

    results = []
    # DM-078：initializer 标记限速（批量新闻线程池工作线程不继承 thread-local）
    from ..services.data_source import mark_scan_thread as _mark_scan
    # DM-122：并发 8→16。实测单只新闻约 3.5s，24 只自选在 8 并发下约 10.5s，
    # 紧贴 12s 上限，稍有波动即丢数据（日志多次出现"已取 20/24"）。
    ex = ThreadPoolExecutor(max_workers=min(16, len(items_codes)), initializer=_mark_scan)
    partial = False
    try:
        futs = {ex.submit(_fetch, it): it['code'] for it in items_codes}
        for fut in as_completed(futs, timeout=12):
            try:
                results.append(fut.result())
            except Exception as e:
                log.warning(f"[News] ⏱ 单股拉取异常: {str(e)[:60]}")
    except Exception as e:
        # as_completed 超时抛 TimeoutError 时，此前迭代收集的 results 仍在，照常返回（缺慢源股票）
        partial = True
        log.warning(f"[News] ⏱ 并发超时/异常，已取 {len(results)}/{len(items_codes)} 只: {str(e)[:80]}")
    finally:
        ex.shutdown(wait=False)  # 关键：不等慢线程，请求立即往下走

    # 按最新新闻时间倒序（无新闻排后）
    def _latest(r):
        ts = [n.get('time', '') for n in r.get('news', []) if n.get('time')]
        return max(ts) if ts else ''
    results.sort(key=_latest, reverse=True)

    total = sum(r.get('count', 0) for r in results)
    expected = len(items_codes)
    if len(results) < expected:
        partial = True
    # DM-122：显式标记资讯不完整。原实现超时只写日志，响应体无任何标记，
    # 前端无从感知"少了 4 只自选"，用户只看到资讯莫名变少。
    if partial:
        log.warning(f"[News] ⚠ 资讯不完整：{len(results)}/{expected} 只")
    log.info(f"[News] ✓ 盘前资讯聚合 {len(results)} 只自选 / {total} 条新闻")
    return {'updated': time.strftime('%Y-%m-%d %H:%M:%S'), 'items': results,
            'partial': partial, 'fetched': len(results), 'expected': expected}


@bp.route('/api/news/premarket')
def api_news_premarket():
    t0 = time.time()
    favs = _load_favs()
    fav_map = {}
    for f in favs:
        if isinstance(f, dict) and f.get('code'):
            fav_map[str(f['code']).lstrip('shsz')] = f.get('name') or ''

    codes_param = request.args.get('codes', '').strip()
    if codes_param:
        items_codes = []
        for c in [x.strip() for x in codes_param.split(',') if x.strip()]:
            items_codes.append({'code': c, 'name': fav_map.get(c.lstrip('shsz'), '')})
    else:
        items_codes = [{'code': str(f['code']), 'name': f.get('name') or ''}
                       for f in favs if isinstance(f, dict) and f.get('code')]

    if not items_codes:
        return jsonify({'updated': time.strftime('%Y-%m-%d %H:%M:%S'), 'items': [],
                        'message': '暂无自选股票，请先在自选页添加'})

    # 缓存 key = 排序后的 codes 串。T177：全链路走公共 `SWRCache`（进程级 single-flight + SWR）——
    #   新鲜→直返；过期→先返旧值(stale)+后台单飞重建；冷→同步单飞（并发冷只聚合 1 次）。
    key = ','.join(sorted(str(it['code']) for it in items_codes))
    # DM-111：用户主动刷新（force=1）跳过 180s 缓存直接重新聚合——否则点刷新命中缓存，
    # 新闻永远不变，前端表现为"只闪不更新"
    force = request.args.get('force', '') == '1'
    if force:
        _agg_swr.invalidate(key)          # T177：丢弃缓存 → 强制同步重建（原为独立同步分支）
    # stale 判定：读「调用前」条目年龄 vs **该条目自身 TTL**（T186：降级档 45s 即算过期
    # ⇒ 与 get_or_build 的 SWR 分支同口径；旧实现用固定 180s 会漏报降级档的「已过期返旧值」）
    _age_before = _agg_swr.age(key)
    _ttl_before = _agg_swr.entry_ttl(_agg_swr.store.get(key))   # 无条目 ⇒ 回落实例默认
    stale = (not force) and _age_before is not None and _age_before >= _ttl_before
    payload, err = _agg_swr.get_or_build(key, lambda: _aggregate_news(items_codes),
                                         ttl=_agg_entry_ttl)
    if err is not None:
        log.error(f"[News] ✗ 聚合构建失败: {str(err)[:80]}")
        return jsonify({'error': f'资讯聚合失败: {str(err)[:80]}'}), 500
    body = {**payload, 'stale': True} if stale else payload
    ms = (time.time() - t0) * 1000
    _tag = '强制刷新' if force else ('过期返旧值+后台重建' if stale else '直返/单飞')
    log.info(f"[News] ✓ 盘前资讯聚合完成（{_tag}，age={_age_before}）耗时={ms:.0f}ms")
    return jsonify(body)


# ═══════════════ 盘前新闻 AI 智能解读（复用现有 AI 链路，PREMARKET_AI_RD） ═══════════════

# AI 解读结果缓存：{code: {ts, key, data}}，30min（新闻 30min 缓存同步）
_AI_CACHE = {}
_AI_CACHE_TTL = 30 * 60

# AI 解读结果缓存：{code: {ts, key, data}}，30min
_AI_CACHE = {}
_AI_CACHE_TTL = 30 * 60
_AI_LOCK = threading.Lock()


def _news_key(code):
    """当前新闻指纹（用最新一条新闻时间，新闻变化即失效）"""
    from ..services.stock_service import get_stock_news
    news = get_stock_news(code, limit=6) or []
    if not news:
        return ''
    return str((news[0] or {}).get('time', ''))


@bp.route('/api/news/premarket/analyze', methods=['POST'])
def api_news_premarket_analyze():
    """AI 解读单股新闻：SSE 流式——status → thinking/stream(AI 流式) → done(结构化结果)/error"""
    from ..services.stock_service import get_stock_news

    # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，统一回落空 dict
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        body = {}
    code = str(body.get('code') or '').strip()
    name = str(body.get('name') or code).strip()
    if not code:
        return jsonify({'error': '缺少 code'}), 400

    k = _news_key(code)
    with _AI_LOCK:
        hit = _AI_CACHE.get(code)
        if hit and hit.get('key') == k and time.time() - hit.get('ts', 0) < _AI_CACHE_TTL:
            return jsonify({**hit['data'], 'cached': True})

    news = get_stock_news(code, limit=6) or []
    if not news:
        return jsonify({'code': code, 'name': name, 'rating': 'neutral', 'summary': '暂无新闻可分析',
                        'items': [], 'cached': False})

    news_lines = '\n'.join([f"- {n.get('time','')} {n.get('source','')}：{n.get('title','')}" for n in news])
    prompt = (
        f"分析【{name}（{code}）】{len(news)}条新闻对股价的影响，严格按格式输出：\n"
        f"1. 首行只写：利好 / 利空 / 中性\n"
        f"2. 每条一行：编号+标题(40字内) → 一句话意义 +（↑利好 / ↓利空 / →中性）\n"
        f"3. 末行：'短线影响：'+一句话（1-5日）\n"
        f"不要输出其他内容。\n【新闻】\n{news_lines}"
    )

    from flask import Response
    from backend.utils.analysis_utils import stream_ai_api

    def _esc(s):
        return str(s).replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n').replace('\r', '').replace('\t', ' ')

    def generate():
        """SSE 事件：status / thinking / stream / done / error"""
        yield "data: {\"type\":\"status\",\"content\":\"已读取 %d 条新闻，AI 解读中...\"}" % len(news) + "\n\n"
        from backend.services.ai_config_manager import AIConfigManager
        mgr = AIConfigManager(os.path.join(PARENT_DIR, 'ai_config.json'))
        configs = mgr.get_active_model_configs()
        if not configs:
            yield "data: {\"type\":\"error\",\"kind\":\"not_configured\",\"content\":\"AI 模型未配置，请到设置中配置\"}" + "\n\n"
            return
        collected = ''
        last_err = ''
        try:
            cfg = dict(configs[0])
            cfg['timeout'] = min(110, int(cfg.get('timeout') or 110))
            for kind, piece in stream_ai_api(prompt, cfg, with_reasoning=True):
                if kind == 'R':
                    yield "data: {\"type\":\"thinking\",\"content\":\"%s\"}" % _esc(piece) + "\n\n"
                else:
                    collected += piece
                    yield "data: {\"type\":\"stream\",\"content\":\"%s\"}" % _esc(piece) + "\n\n"
        except Exception as e:
            last_err = str(e)[:100]
            log.warning(f"[NewsAI] ⚠ {name} 流式解读失败: {last_err}")
        if not collected or not collected.strip():
            yield "data: {\"type\":\"error\",\"kind\":\"ai_failed\",\"content\":\"%s\"}" % _esc(last_err or 'AI 解读失败') + "\n\n"
            return
        lines = [l.strip() for l in collected.strip().split('\n') if l.strip()]
        rating = 'neutral'
        for l in lines[:3]:
            if '利好' in l:
                rating = 'buy'
                break
            if '利空' in l:
                rating = 'sell'
                break
        items = []
        summary = ''
        for l in lines[1:]:
            if l.startswith('短线影响') or '短线' in l[:6]:
                summary = l.replace('短线影响', '').strip().lstrip('：:')
            elif '→' in l or '↑' in l or '↓' in l:
                impact = 'neutral'
                if '↑' in l or '利好' in l:
                    impact = 'buy'
                elif '↓' in l or '利空' in l:
                    impact = 'sell'
                # DM-111：从原始新闻匹配该条对应的新闻时间（AI 输出含标题片段）
                _t = ''
                for _n in news:
                    _tt = str(_n.get('title') or '')
                    if _tt and (_tt[:10] in l or any(_k in _tt for _k in ('利好', '利空', '涨停', '跌停')) and _tt[:6] in l):
                        _t = str(_n.get('time') or '')
                        break
                items.append({'title': l[:80], 'time': _t, 'meaning': l, 'impact': impact})
        data = {'code': code, 'name': name, 'rating': rating, 'summary': summary or '（AI 未给出明确短线判断）',
                'items': items, 'cached': False, 'ok': True}
        with _AI_LOCK:
            _AI_CACHE[code] = {'ts': time.time(), 'key': k, 'data': data}
        log.info(f"[NewsAI] ✓ {name} 新闻AI解读 评级={rating} 条目={len(items)}")
        yield "data: {\"type\":\"done\",\"data\":%s}" % json.dumps(data, ensure_ascii=False) + "\n\n"

    return Response(generate(), mimetype='text/event-stream')


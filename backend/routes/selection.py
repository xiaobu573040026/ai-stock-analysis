import sys
import os
import json
import time
import logging
import traceback
import threading
import urllib.request
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor, as_completed, TimeoutError as _FutTimeout
from flask import Blueprint, jsonify, request, Response, stream_with_context
from werkzeug.exceptions import HTTPException

# R1 限速优先级：标记本文件的后台批量任务线程（扫描请求守限速，交互请求优先放行）
from ..services.data_source import mark_scan_thread
# T152：「建议停用」策略的**唯一真相源**（与 K线页 T62 角标同源）——
#   回测对比「最佳策略」列须能标注，故从 registry 单一真相源取，前端**不再另写一份**停用清单。
from ..strategies.registry import (
    RECOMMENDED_DISABLED, DISABLED_REASONS, BACKTEST_COMPARE_STRATEGIES,
    backtest_compare_scope,   # T266：候选范围披露（含被排除项与人话原因）
    validate_backtest_strategies,   # T271：未知策略 id 必须 400，不得静默跑出「全 0 假指标」
    default_registry,               # T271：合法策略白名单（错误响应里回显）
)
# T152 连带修复：本文件内多处「本机 HTTP 内部转发」自调 `/api/*`，而全站 /api/ 走鉴权中间件
#   （`backend/auth/middleware.py`，除 health/docs/perf 外一律要 Bearer token）——
#   内部转发不带 token ⇒ **必 401**（实测 `/api/selection/backtest` 恒返回
#   `error: HTTP Error 401: UNAUTHORIZED`）。复用进程内同一 API_TOKEN 作服务端自调凭据。
from ..auth.middleware import API_TOKEN as _API_TOKEN
_AUTH_HEADER = {'Authorization': 'Bearer ' + _API_TOKEN}

# 2026-10-09（T-12）：选股缓存层已拆到 services/selection_cache.py（约 600 行）。
# 说明：_stop_flags / _cache_progress 也定义在那里（缓存任务与选股任务共用），
# 这里是同一个 dict 对象，跨模块改内容不影响共享性。
from ..services.selection_cache import (
    PARENT_DIR, STOCK_LIST_FILE, CACHE_DIR, CACHE_META_FILE,
    _stop_flags, _cache_progress, _cache_meta_lock, _cache_write_lock,
    _load_cache_meta, _save_cache_meta, _flush_meta_to_disk, _meta_cache,
    _get_stock_list, _save_stock_list,
    _market_of_code,
    _count_cached_stocks, _count_cache_states, _bump_cache_stats, _invalidate_cache_stats,
    _cache_path, _is_cache_fresh, _cache_state, _cache_skippable,
    _load_cached_kline, _save_cached_kline,
    _fetch_and_cache_single, _incremental_append, _analyze_from_cache,
)

log = logging.getLogger('stock-app')

# DM-122：本模块既请求行情源，又通过 HTTP 自调用本机 API（选股回测拉 /api/stock/kline）。
# urllib 默认读 HTTP_PROXY/HTTPS_PROXY；代理软件退出后环境变量仍在，连本机请求都会
# 失败（WinError 10061）。这里统一用不挂代理的 opener。
_direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

# 日志分隔线
LOG_SEP = "─" * 50
LOG_BORDER = "═" * 60


bp = Blueprint('selection', __name__)

# DM-094：选股任务代际——stop 时 +1，旧任务生成器检测代际变化即退出，
# 新 run 拿新代际不会误活旧任务（原全局 _stop_flags 被新 run 重置 → 旧任务停不死 → "停止后无法再选/并发叠加"）
_selection_generation = {'n': 0}



# DM-098：meta 写盘节流状态——更新线程高频成功（每只股票）时只更新内存，
# 每 3s 或累计 20 次才真写盘一次，防写风暴饿死读端（cache_status 卡 10s+ 的根因）


# DM-098：cached 计数统计——优先读内存（任务驱动增量更新，零磁盘），
# 仅统计失效（任务未运行时/超时）才全量 stat 4672 只；
# 原实现每次请求全量 stat，选股/缓存任务写文件风暴时 stat 被拖到秒级（实测 cache_status 卡 8s+）


@bp.route('/api/selection/stocks')
def api_selection_stocks():
    try:
        stocks = _get_stock_list()
        meta = _load_cache_meta()
        cached = sum(1 for s in stocks if _is_cache_fresh(s.get('code', ''), meta))
        return jsonify({'stocks': stocks, 'count': len(stocks), 'cached': cached})
    except Exception as e:
        return jsonify({'error': str(e)}), 500


@bp.route('/api/selection/strategies')
def api_selection_strategies():
    from ..services.selection_engine import SELECTION_STRATEGIES, CATEGORY_WEIGHTS, SCENES, STRATEGY_SCENE
    # DM-872：带上每个策略的历史有效性（100 只 × 1200 根 × 20 日的单策略实证）。
    # 前端据此打「历史负 alpha」角标 —— 只提示，不禁用：用户仍可看它触发了哪些股票。
    from ..services.selection_eval import SELECTION_EVAL, EVAL_ASOF, EVAL_SOURCE
    cats = {}
    for sid, s in SELECTION_STRATEGIES.items():
        cat = s['category']
        if cat not in cats:
            cats[cat] = []
        cats[cat].append({'id': sid, 'name': s['name'], 'desc': s['desc'], 'category': cat,
                          'scene': STRATEGY_SCENE.get(sid, ''),
                          'ev': SELECTION_EVAL.get(sid)})
    # DM-884：`strategies` 原样返回常量字典，导致进阶模式的勾选行拿不到 ev（只有 categories 有）。
    #   这里返回浅拷贝并挂上 ev，让「进阶模式」也能显示历史有效性角标（与专家模式一致）。
    strategies_with_ev = {sid: dict(s, ev=SELECTION_EVAL.get(sid))
                          for sid, s in SELECTION_STRATEGIES.items()}
    return jsonify({'strategies': strategies_with_ev, 'categories': cats,
                    'category_weights': CATEGORY_WEIGHTS, 'scenes': SCENES,
                    'eval_asof': EVAL_ASOF, 'eval_source': EVAL_SOURCE})


@bp.route('/api/selection/update_stocks', methods=['POST'])
def api_update_stock_list():
    """刷新全市场股票列表。

    M3：原实现同步阻塞「3 次 akshare 拉取 + 2s 睡眠」。实测上游 akshare（常限流）
    无响应时，单次约 8.3s、总计 **21.8s** 才回 502——前端「刷新列表」按钮空转 22s
    才报错。改为**有界等待**：总预算 `SELECTION_UPDATE_TIMEOUT`（默认 12s，env 可调），
    超预算立即返回明确原因 + 已保留的原列表数量（不再无限等待上游）。
    成功路径响应结构与原实现一致（{'success': True, 'count': N}）。
    """
    def _fetch():
        """T335：akshare（东财）优先，失败/残缺时走新浪兜底 —— 原实现只有 akshare，
        东财断连时「刷新列表」必然失败（用户实测）。两条路径都必须过完整性校验。"""
        out = []
        try:
            import akshare as ak
            df = ak.stock_zh_a_spot_em()
            if df is not None and len(df) > 0:
                for _, row in df.iterrows():
                    code = str(row.get('代码', ''))
                    name = str(row.get('名称', ''))
                    if code and name and not name.startswith('*') and not name.startswith('ST'):
                        market, full_code = _market_of_code(code)
                        out.append({'code': code, 'name': name, 'market': market, 'full_code': full_code})
        except Exception as _e:
            log.info(f"[股票池] akshare 不可用（{str(_e)[:60]}）→ 改用新浪兜底")
        if not out:
            from ..services.selection_cache import _fetch_stock_list_sina, _STOCK_LIST_MIN_OK as _MIN
            out = _fetch_stock_list_sina()
            if len(out) < _MIN:
                raise RuntimeError(f'股票池仅 {len(out)} 只（< {_MIN}），判定残缺，拒绝覆盖')
        if not out:
            raise RuntimeError('获取股票列表失败')
        return out

    try:
        budget = float(os.environ.get('SELECTION_UPDATE_TIMEOUT', '12') or 12)
    except ValueError:
        budget = 12.0
    t0 = time.time()
    err = '上游数据源无响应'
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        for attempt in range(3):
            remain = budget - (time.time() - t0)
            if remain <= 4:                      # 预算不足一次完整尝试 → 不再发起（防半截等待）
                break
            fut = pool.submit(_fetch)
            try:
                stocks = fut.result(timeout=remain)
            except _FutTimeout:
                err = f'上游 {int(budget)}s 内无响应'
                break
            except Exception as e:               # 单次拉取失败 → 预算允许则短暂退避后重试
                err = f'网络连接失败: {e}'
                if budget - (time.time() - t0) > 6:
                    time.sleep(1)
                continue
            if not stocks:
                err = '获取股票列表为空'
                continue
            n = _save_stock_list(stocks)
            return jsonify({'success': True, 'count': n})
    finally:
        pool.shutdown(wait=False)                # 不等待残留的上游线程，避免再次阻塞响应
    # T335：超预算不白等 —— 转后台异步用新浪拉全（约 40s），完成后自动生效
    _note = ''
    try:
        import threading as _th
        def _bg_refresh():
            try:
                from ..services.selection_cache import _fetch_stock_list_sina, _STOCK_LIST_MIN_OK as _MIN
                _s = _fetch_stock_list_sina()
                if len(_s) >= _MIN:
                    _save_stock_list(_s)
                    log.info(f"[股票池] 后台刷新完成: {len(_s)} 只")
                else:
                    log.warning(f"[股票池] 后台刷新仅 {len(_s)} 只（< {_MIN}），拒绝覆盖旧数据")
            except Exception as _e:
                log.warning(f"[股票池] 后台刷新失败: {str(_e)[:80]}")
        _th.Thread(target=_bg_refresh, daemon=True, name='stock-list-bg').start()
        _note = '；已转入后台刷新（约 40s，完成后自动生效）'
    except Exception:
        pass
    return jsonify({'error': f'刷新未完成（{err}），已保留原列表{_note}',
                    'success': False, 'count': len(_get_stock_list()), 'background': True}), 502


@bp.route('/api/selection/cache_status')
def api_cache_status():
    _touch_api_time()  # DM-115: 活跃检测（自动缓存判定空闲用）
    ensure_auto_cache()  # DM-115: 首次访问自动接管（后台空闲补缓存）
    meta = _load_cache_meta()
    stocks = _get_stock_list()
    total = len(stocks)
    # DM-844：cached 改为「真新鲜」口径，另报 cooldown / stale 让界面能说实话
    _states = _count_cache_states(stocks, meta)
    cached = _states['fresh']
    running = 'cache' in _stop_flags and not _stop_flags['cache']
    selection_running = 'selection' in _stop_flags and not _stop_flags['selection']
    # DM-846（2026-12-06）：auto 原为 `_auto_cache_started and running` —— running 是**全局**缓存
    #   标志，手动点「全量缓存」时它同样为 True ⇒ 前端把手动任务显示成
    #   「后端自动缓存中（空闲自动，可随时手动停止）」，用户看不到自己这次任务的
    #   「X 成功 / Y 已处理」进度（SelectionView.vue L49-52 用 v-if="cacheStatus.auto" 分流）。
    #   改判据为「持锁者是谁」，并回传 job 名供界面如实显示。
    _owner = _CACHE_JOB_OWNER.get('name') or ''
    return jsonify({'total': total, 'cached': cached, 'need_update': total - cached, 'running': running,
                    'cooldown': _states['cooldown'], 'stale': _states['stale'],
                    'files': _states['files'],
                    'selection_running': selection_running,
                    'job': _owner,
                    'auto': _auto_cache_started and running and _owner in ('auto', 'startup')})


@bp.route('/api/selection/cache_start', methods=['POST'])
def api_cache_start():
    _touch_api_time()  # DM-115: 手动操作算活跃
    _CACHE_USER_STOP['ts'] = 0   # T344：用户显式要跑 → 清除"主动停止"冷却
    # T340：手动任务优先级最高 —— 原实现直接 409「缓存任务已在运行中」，而启动自检/自动补缓存
    #   是「交互优先」的，用户一活跃它就暂停 → 用户点按钮永远被拒且看不到任何进展。
    #   改为：先发停止信号让后台让位（≤10s），后台退出后手动任务接管。
    if 'cache' in _stop_flags and not _stop_flags['cache']:
        _owner = _CACHE_JOB_OWNER.get('name') or '后台缓存'
        _stop_flags['cache'] = True
        if not _wait_cache_job_idle(10):
            return jsonify({'error': f'{_owner} 正在收尾，请 10 秒后重试'}), 409
        log.info(f"[缓存任务] 手动任务接管，{_owner} 已让位")
    # DM-094：缓存与选股互斥（都做全市场 K 线拉取/写盘，并发会重复请求 + 写冲突）
    if 'selection' in _stop_flags and not _stop_flags['selection']:
        return jsonify({'error': '选股任务进行中，请先停止选股再缓存（两者都会全市场拉K线）'}), 409

    stocks = _get_stock_list()
    if not stocks:
        return jsonify({'error': '股票列表为空，请先更新'}), 400

    _stop_flags['cache'] = False
    _cache_progress['done'] = 0
    _cache_progress['success'] = 0
    _cache_progress['total'] = 0

    def run_cache():
        _claim_cache_job('manual-full', wait=5)   # T340：接管全局缓存锁（手动任务已让后台让位）
        try:
            mark_scan_thread()  # R1：缓存任务主线程
            meta = _load_cache_meta()
            need_update = [s for s in stocks if s.get('code') and not _is_cache_fresh(s.get('code', ''), meta)]
            _cache_progress['total'] = len(need_update)

            log.info(f"{LOG_BORDER}")
            log.info(f"▶ [缓存任务] 开始")
            log.info(f"  ├─ 总股票数: {len(stocks)}")
            log.info(f"  ├─ 需要更新: {len(need_update)}")
            log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")

            # R1 GIL 治理：16 并发拉K线+pandas解析挤占 GIL，交互请求饿死；降 6 全站流畅
            max_workers = 6
            # DM-078：initializer 标记限速（工作线程不继承 thread-local）
            executor = ThreadPoolExecutor(max_workers=max_workers, initializer=mark_scan_thread)
            t0 = time.time()

            log.info(f"  ├─ [缓存] 最大线程数: {max_workers}")

            # 批量提交任务，减少锁竞争
            all_futures = {}
            for s in need_update:
                if _stop_flags.get('cache'):
                    break
                code = s.get('code', '')
                if code:
                    future = executor.submit(_fetch_and_cache_single, code)
                    all_futures[future] = s

            # 处理完成的任务
            stopped = False
            for f in as_completed(all_futures):
                if _stop_flags.get('cache'):
                    stopped = True
                    log.info(f"  ├─ [缓存] 收到停止信号")
                    # 取消所有未完成的任务
                    for future in all_futures:
                        if not future.done():
                            future.cancel()
                    break
                s = all_futures[f]
                _cache_progress['done'] += 1
                try:
                    ok = f.result(timeout=60)
                    if ok:
                        _cache_progress['success'] += 1
                        meta[s['code']] = {'updated': time.time(), 'name': s.get('name', '')}
                        _bump_cache_stats()  # DM-098：缓存任务成功也驱动统计（cache_status 秒回）
                except Exception as e:
                    log.error(f"  │   ✗ [缓存异常] {s.get('code')}: {e}")
            
                # 每50个保存一次meta
                if _cache_progress['done'] % 50 == 0:
                    _save_cache_meta(meta)
                    log.info(f"  ├─ [缓存进度] {_cache_progress['done']}/{len(need_update)} (成功{_cache_progress['success']})")

            # 立即关闭线程池，不等待
            executor.shutdown(wait=False)
            _save_cache_meta(meta)
            _invalidate_cache_stats()  # DM-098：缓存任务收尾作废统计（下次请求 stat 刷新）
            # T299（2026-10-26）：缓存完成 → 自动重建相似股索引。
            #   实测断档场景：K 线缓存停摆 10 天（数据源被代理搞挂），索引停在 10-22、数据停在 10-16，
            #   用户查相似股全是旧形态却无从得知。索引 freshness 只在「下次查询时」才检查 —— 加这个钩子
            #   让缓存管道每次追平后索引立刻跟上，不再依赖用户触发。
            if not stopped and _cache_progress['success'] > 0:
                try:
                    from ..services import similar_service as _sim
                    threading.Thread(target=_sim.build_index, kwargs={'force': True}, daemon=True,
                                     name='similar-index-after-cache').start()
                    log.info("  └─ [相似索引] 缓存完成，已触发后台重建")
                except Exception as _e:
                    log.warning("  └─ [相似索引] 重建触发失败: %s", _e)
            elapsed = (time.time() - t0) * 1000
            log.info(f"{LOG_SEP}")
            if stopped:
                log.info(f"✓ [缓存任务] 已停止")
            else:
                log.info(f"✓ [缓存任务] 完成")
            log.info(f"  ├─ 处理: {_cache_progress['done']}只")
            log.info(f"  ├─ 成功: {_cache_progress['success']}只")
            log.info(f"  ├─ 失败: {_cache_progress['done'] - _cache_progress['success']}只")
            log.info(f"  └─ 耗时: {elapsed:.0f}ms")
            # DM-842：整轮 0 成功（且确实处理过）→ 升级为 WARNING，保证 logs/ 可见
            if not stopped and _cache_progress['done'] > 0 and _cache_progress['success'] == 0:
                log.warning(f"⚠ [缓存任务] 整轮 0 成功 / 处理 {_cache_progress['done']} 只"
                            f"（数据源全线不可用或熔断误判，检查 logs 中「熔断」记录与 /api/selection/cache_progress）")
            log.info(f"{LOG_SEP}")
            _stop_flags['cache'] = True
        finally:
            _release_cache_job()   # T340：异常也必须还锁，否则自动缓存永久让位
    t = threading.Thread(target=run_cache, daemon=True)
    t.start()
    return jsonify({'success': True, 'total': len(stocks)})


@bp.route('/api/selection/cache_stop', methods=['POST'])
def api_cache_stop():
    _stop_flags['cache'] = True
    # T344：记录用户主动停止时刻 —— 自动补缓存 30 分钟内不得重新开跑
    _CACHE_USER_STOP['ts'] = time.time()
    log.info("[缓存任务] 用户主动停止，自动补缓存冷却 30 分钟")
    return jsonify({'success': True, 'message': '正在停止缓存（30 分钟内不会自动重启）'})


@bp.route('/api/selection/cache_progress')
def api_cache_progress():
    return jsonify({
        'done': _cache_progress.get('done', 0),
        'success': _cache_progress.get('success', 0),
        'total': _cache_progress.get('total', 0),
        'running': 'cache' in _stop_flags and not _stop_flags['cache']
    })


@bp.route('/api/selection/stop', methods=['POST'])
def api_selection_stop():
    _selection_generation['n'] += 1  # DM-094：代际 +1，所有旧任务下次检查点即退出
    _stop_flags['selection'] = True
    # DM-098：停止时把节流期间的内存 meta 强制落盘（防丢最近更新记录）+ 作废计数统计
    try:
        if _meta_cache['data'] is not None:
            _flush_meta_to_disk(_meta_cache['data'])
    except Exception:
        pass
    _invalidate_cache_stats()
    return jsonify({'success': True})


@bp.route('/api/selection/run', methods=['POST'])
def api_selection_run():
    try:
        # DM-078 并发护栏：已有选股任务在跑时拒绝新任务（防多轮扫描叠加占满网络，
        # 历史教训：冒烟/前端重复触发 → 多线程同时拉全市场 K线+基本面 → 交互接口全卡）
        if 'selection' in _stop_flags and not _stop_flags['selection']:
            return jsonify({'error': '选股任务正在进行中，请等待完成或先调用 /api/selection/stop'}), 409
        # DM-094：缓存任务与选股互斥（并发全市场拉取冲突）
        # DM-843（2026-12-06）：互斥保留，但 T340「手动优先」原则同样适用于选股 ——
        #   后台自动缓存 / 启动自检在跑时，让它们让位，而不是把用户 409 挡在外面
        #   （实测：自动缓存一轮 4000+ 只、周期 600s，用户点「开始」撞上概率不低，
        #    文案「请等待缓存完成」对用户是死路 —— 那一轮可能还要跑十几分钟）。
        #   只有**用户自己发起**的缓存任务（manual-full / manual-incr）才继续拒绝：那是用户的明确意图，
        #   让他自己决定先停哪个，程序不该替他中止。
        if 'cache' in _stop_flags and not _stop_flags['cache']:
            _owner = _CACHE_JOB_OWNER.get('name') or ''
            if _owner in ('auto', 'startup'):
                _stop_flags['cache'] = True       # 发停止信号，让后台本轮退出
                if not _wait_cache_job_idle(10):
                    return jsonify({'error': f'{_owner} 正在收尾，请 10 秒后重试'}), 409
                log.info(f"[选股] 手动选股接管，{_owner} 已让位（暂停后续自动补缓存）")
            else:
                return jsonify({'error': '缓存任务进行中，请等待缓存完成后再选股'}), 409
        data = request.get_json()
        if not isinstance(data, dict):
            # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一回落空 dict
            data = {}
        enabled_strategies = data.get('strategies', None)
        exclude_st_raw = data.get('exclude_st', True)
        # DM-106：显式布尔解析——原 `bool("false")==True`，前端传字符串时排雷过滤被意外开启
        exclude_st = exclude_st_raw if isinstance(exclude_st_raw, bool) else str(exclude_st_raw).lower() in ('1', 'true', 'yes', 'on')
        ktype = data.get('ktype', 'day')  # P1 多周期选股
        if ktype not in ('day', 'week', 'month'):
            ktype = 'day'
        fund_map = None
        # P0-2 基本面策略：启用时懒加载财务缓存（新鲜则直接读，过期则后台刷新）
        if enabled_strategies:
            from ..services.selection_engine import SELECTION_STRATEGIES
            need_fund = any(
                SELECTION_STRATEGIES.get(s, {}).get('category') == '基本面'
                for s in enabled_strategies if s in SELECTION_STRATEGIES
            )
        else:
            need_fund = True
        if need_fund:
            from ..services import fund_cache
            if not fund_cache.is_fresh():
                log.info("[选股] 财务缓存过期，后台刷新中...")
                t = threading.Thread(target=fund_cache.refresh_fund_cache, daemon=True)
                t.start()
            fund_map = fund_cache.get_fundamental_map()
            if fund_map:
                log.info(f"[选股] 财务数据就绪: {len(fund_map)} 只")
        # P1-4 行业维度：懒加载行业映射（7 天缓存）
        industry_map = None
        try:
            from ..services import industry_cache
            if not industry_cache.is_fresh():
                t2 = threading.Thread(target=industry_cache.refresh_industry_map, daemon=True)
                t2.start()
            industry_map = industry_cache.get_industry_map() or None
        except Exception as e:
            log.warning(f"[选股] 行业数据加载失败: {e}")

        stock_list = _get_stock_list()
        if not stock_list:
            return jsonify({'error': '股票列表为空，请先更新'}), 400

        meta = _load_cache_meta()

        # 将股票分为两组：有有效缓存的和需要更新的
        cached_stocks = []
        need_update_stocks = []
        for s in stock_list:
            code = s.get('code', '')
            if not code:
                continue
            # 检查缓存是否有效（文件存在且数据量足够）
            # DM-844：选股分流用 _cache_skippable —— fresh + 失败冷却中的都按「可用缓存」处理
            #   （用旧数据，结果表「数据截止」列会披露真实日期），只有真 stale 才进待更新队列。
            #   原用 _is_cache_fresh 会把「失败冷却中」当待更新 → 一次拉 5000 只，选股卡死。
            if _cache_skippable(code, meta):
                cached_stocks.append(s)
            else:
                need_update_stocks.append(s)

        if not cached_stocks and not need_update_stocks:
            return jsonify({'error': '股票列表为空'}), 400

        _stop_flags['selection'] = False
        # DM-096：新任务启动 → 代际 +1（旧任务含残留线程全部失效，防新旧并发）+ 记录本任务代际
        _selection_generation['n'] += 1
        _my_gen = _selection_generation['n']
        # DM-099：任务启动前预热统计基数（此刻无写风暴，全量 stat 快）——
        # 否则 _bump_cache_stats 从 0 累加，cache_status 显示的 cached 严重失真
        try:
            _count_cached_stocks(stock_list, meta)
        except Exception:
            pass

        log.info(f"{LOG_BORDER}")
        log.info(f"▶ [选股任务] 开始")
        log.info(f"  ├─ 总股票数: {len(stock_list)}")
        log.info(f"  ├─ 已缓存: {len(cached_stocks)}只")
        log.info(f"  ├─ 待更新: {len(need_update_stocks)}只")
        log.info(f"  ├─ 启用策略: {len(enabled_strategies) if enabled_strategies else '全部'}")
        log.info(f"  ├─ 排雷过滤: {'开启' if exclude_st else '关闭'}")
        log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")

        return Response(
            stream_with_context(_generate_selection_with_update(
                cached_stocks, need_update_stocks, enabled_strategies, exclude_st, fund_map, ktype, industry_map, gen=_my_gen
            )),
            mimetype='text/event-stream',
            headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no', 'Connection': 'keep-alive'}
        )
    except HTTPException:
        # M3：畸形/非 JSON 请求体（get_json 抛 400/415）交全局处理器，勿吞成 500
        raise
    except Exception as e:
        log.error(f"[选股] 失败: {e}")
        traceback.print_exc()
        return jsonify({'error': str(e)}), 500


def _generate_selection_with_update(cached_stocks, need_update_stocks, enabled_strategies, exclude_st=True, fund_map=None, ktype='day', industry_map=None, gen=None):
    import pandas as pd
    """选股+自动增量更新事件生成器
    实时缓存实时选股：缓存完成的股票立即加入选股队列
    """
    import queue
    
    total = len(cached_stocks) + len(need_update_stocks)
    results = []
    done_count = 0
    last_yield_count = 0
    _aborted = False  # DM-099：用户停止/客户端断开标记（finally 置 flag 会污染"是否正常完成"判断）
    _failed = False   # M69：生成器内部非连接类异常 → 补发 error 事件且**不发** [DONE]（前端据此判失败）
    _fail_msg = ''

    yield f"data: {json.dumps({'type': 'start', 'total': total, 'cached': len(cached_stocks), 'updating': len(need_update_stocks)})}\n\n"

    if not cached_stocks and not need_update_stocks:
        log.info(f"  ├─ [选股] 无股票需要处理")
        yield f"data: {json.dumps({'type': 'done', 'results': [], 'total_scanned': 0})}\n\n"
        yield "data: [DONE]\n\n"  # M69：流完整性标志（缺它 ⇒ 前端判「连接中断」而非成功）
        return

    # R1 GIL 治理：原 16 并发下 update(16)+analyze(16)=32 线程抢 GIL（analyze 纯 CPU：读CSV+指标计算），
    # 交互请求（自选批量行情/K线）被饿死 15s+ 超时。网络型降 6、CPU 型降 3，扫描稍慢但全站交互流畅。
    # DM-078：update 6→3（防本机 IP 被腾讯限流）、analyze 3→1（纯 CPU 任务在 GIL 下
    # 多线程无益反增切换；配合 250 根截取，单只分析耗时降一个数量级，交互不再被饿死）
    # DM-095（2026-08-25）：用户要求多线程快速处理、默认多线程、互不干扰——
    #   analyze 1 → 自动按 CPU 核数取 min(cpu, 4)，下限 2（analyze 含 CSV 读盘 I/O，
    #   多线程在 I/O 等待期能并行；GIL 限制下 2~4 线程提速明显且不饿死交互）
    #   update 保持 3（防腾讯限流）；线程独立处理各自股票（analyze_stock 纯函数无共享状态），
    #   配合 mark_scan_thread 限速标记 → 全市场扫描与交互请求互不干扰
    _cpu = (os.cpu_count() or 4)
    max_workers = 3
    analyze_workers = max(2, min(_cpu, 4))
    today = datetime.now().strftime('%Y-%m-%d')
    t0 = time.time()

    log.info(f"  ├─ [选股] 更新线程数: {max_workers} / 分析线程数: {analyze_workers}（自动，CPU={_cpu}核）")

    def _incremental_fetch_single(code, days=30):
        import pandas as pd
        """增量获取新数据并追加到缓存（自动检测间隔）"""
        mark_scan_thread()  # R1：增量更新 worker，遵守限速（让路给交互请求）
        from ..services.stock_service import get_history_kline

        # 检查现有缓存的最后日期
        last_date = None
        csv_path = _cache_path(code, compressed=False)
        try:
            if os.path.exists(csv_path):
                df = pd.read_csv(csv_path, encoding='utf-8', usecols=['time'])
                if len(df) > 0:
                    last_date = str(df['time'].iloc[-1])[:10]
        except:
            pass

        # 计算需要获取的天数
        if last_date:
            try:
                last_dt = datetime.strptime(last_date, '%Y-%m-%d')
                current_time = datetime.now()
                gap_days = (current_time - last_dt).days
                # 如果间隔超过30天，扩大获取范围
                if gap_days > days:
                    days = min(gap_days + 7, 365)  # 最多获取1年
            except:
                pass

        # 结束日期设为昨天，确保只获取完整的收盘数据
        end = (datetime.now() - timedelta(days=1)).strftime('%Y%m%d')
        start = (datetime.now() - timedelta(days=days)).strftime('%Y%m%d')
        # DM-098：停止检查点——网络请求前检查，停止后不再发起新请求（在飞的等返回后由调用方丢弃）
        if _stop_flags.get('selection') or (gen is not None and gen != _selection_generation['n']):
            return False
        try:
            df = get_history_kline(code, start, end)
            if df is not None and len(df) > 0:
                return _incremental_append(code, df)
        except Exception:
            pass
        return False

    def _update_single_stock(stock):
        """更新单个股票数据（增量更新或完整缓存）"""
        mark_scan_thread()  # R1：选股扫描 worker，遵守限速（让路给交互请求）
        # DM-098：停止检查点——线程被停止后不再处理新股票（立即退出，不发新网络请求）
        if _stop_flags.get('selection') or (gen is not None and gen != _selection_generation['n']):
            return False
        code = stock.get('code', '')
        name = stock.get('name', '')
        try:
            # 检查是否有缓存且数据量足够
            csv_path = _cache_path(code, compressed=False)
            has_cache = False
            if os.path.exists(csv_path):
                try:
                    file_size = os.path.getsize(csv_path)
                    has_cache = file_size >= 3000  # 至少约60条数据
                except:
                    pass

            if has_cache:
                # 有缓存：增量更新
                success = _incremental_fetch_single(code)
            else:
                # 无缓存：获取250天完整数据
                # DM-845：声明本调用受「选股」停止标志控制（原函数硬编码读 selection，
                #   导致手动/自动缓存任务也被选股空闲状态卡死）
                success = _fetch_and_cache_single(code, days=250, stop_flag='selection')

            if success:
                # DM-099：写 meta 前二次检查停止——防止已越过开头检查点的 worker
                # 在停止后仍写 meta（且发生在 finally flush 之后 → 内存/磁盘不一致）
                if _stop_flags.get('selection') or (gen is not None and gen != _selection_generation['n']):
                    return False
                # DM-099：读-改-写 整体持锁（RLock 可重入）——3 个 update worker 并发
                # load→改→save 非原子会互相覆盖丢失更新（A/B 同时 load，B 后 save 丢 A 的条目）
                with _cache_meta_lock:
                    meta = _load_cache_meta()
                    meta[code] = {'updated': time.time(), 'name': name, 'last_date': today}
                    _save_cache_meta(meta)
                _bump_cache_stats()  # DM-098：任务驱动统计 +1（cache_status 零磁盘秒回）
                return True
            return False
        except Exception as e:
            log.error(f"  ✗ [更新] {code}: {e}")
            return False

    # 创建共享队列：缓存完成的股票放入队列，选股线程从队列获取
    stock_queue = queue.Queue()
    cache_done_event = threading.Event()
    progress_queue = queue.Queue()  # 用于传递进度信息
    
    # 将已缓存的股票放入队列
    for s in cached_stocks:
        stock_queue.put(s)
    
    # 如果没有需要更新的股票，直接标记缓存完成
    if not need_update_stocks:
        cache_done_event.set()

    def cache_worker():
        """缓存工作线程：更新需要更新的股票，完成后放入队列"""
        mark_scan_thread()  # R1：选股 run 缓存主线程
        if not need_update_stocks:
            return
            
        update_count = 0
        update_success = 0
        
        # 使用线程池并行更新
        # DM-078：initializer=mark_scan_thread——线程池工作线程是新建线程，thread-local 标记
        # 不会从主线程继承；不标记则 _throttle 直接放行 → 全市场并发请求不限速 → 交互接口被拖垮
        update_executor = ThreadPoolExecutor(max_workers=max_workers, initializer=mark_scan_thread)
        try:
            # 批量提交所有更新任务
            update_futures = {}
            for s in need_update_stocks:
                if _stop_flags.get('selection') or (gen is not None and gen != _selection_generation['n']):
                    break
                future = update_executor.submit(_update_single_stock, s)
                update_futures[future] = s

            # 处理完成的任务（DM-098：改轮询，停止时立即退出——原 as_completed 阻塞会
            # 等正在跑的 3 个更新线程完成（每只拉K线 1-5s），"停止"后任务仍在后台跑的元凶）
            pending = dict(update_futures)
            while pending and not (_stop_flags.get('selection') or (gen is not None and gen != _selection_generation['n'])):
                done_futures = [f for f in list(pending.keys()) if f.done()]
                if not done_futures:
                    time.sleep(0.05)  # 无完成时低耗轮询，让停止检查点高频生效
                    continue
                for f in done_futures:
                    s = pending.pop(f)
                    update_count += 1
                    try:
                        if f.result(timeout=60):
                            update_success += 1
                            # 缓存成功，立即放入选股队列
                            stock_queue.put(s)
                    except Exception:
                        pass

                    # 发送更新进度
                    if update_count % 10 == 0 or update_count == len(need_update_stocks):
                        progress_queue.put({'type': 'progress', 'current': 0, 'total': total, 'code': '', 'name': '', 'found': False, 'update_progress': f'已更新 {update_count}/{len(need_update_stocks)}'})

            # DM-098：停止路径——取消所有未完成任务（排队未执行的立即取消；
            # 正在执行的在各自内部检查点快速退出，不再发起新网络请求）
            if pending:
                for future in list(pending.keys()):
                    if not future.done():
                        future.cancel()
                log.info(f"  ├─ [更新] 停止时取消 {len(pending)} 个未完成任务")

            log.info(f"  ├─ [更新] 完成: {update_success}/{update_count} 成功")
        finally:
            # DM-098：cancel_futures=True——shutdown 同时取消尚未开始执行的排队任务
            update_executor.shutdown(wait=False, cancel_futures=True)
            cache_done_event.set()  # 标记缓存完成

    def analyze_worker():
        """选股工作线程：从队列获取股票进行分析"""
        nonlocal done_count, last_yield_count, _aborted

        # R1 GIL 治理：_analyze_from_cache 纯 CPU（读CSV+指标计算），3 线程足够（超核数无益反增切换）
        # DM-078：initializer=mark_scan_thread（同 update_executor 修复，工作线程必须继承限速标记）
        analyze_executor = ThreadPoolExecutor(max_workers=analyze_workers, initializer=mark_scan_thread)
        pending_futures = {}
        
        try:
            while not (cache_done_event.is_set() and stock_queue.empty() and len(pending_futures) == 0):
                if _stop_flags.get('selection') or (gen is not None and gen != _selection_generation['n']):
                    # DM-099：标记被停止（正常完成 vs 停止 区分，防 finally 置 flag 污染判断）
                    _aborted = True
                    # 取消所有未完成的任务
                    for future in pending_futures:
                        if not future.done():
                            future.cancel()
                    break
                
                # 检查进度队列
                try:
                    while True:
                        progress = progress_queue.get_nowait()
                        yield f"data: {json.dumps(progress)}\n\n"
                except queue.Empty:
                    pass
                
                # 从队列获取股票
                try:
                    stock = stock_queue.get(timeout=0.1)
                    # 提交分析任务
                    try:
                        future = analyze_executor.submit(_analyze_from_cache, stock, enabled_strategies, exclude_st, fund_map, ktype, industry_map)
                        pending_futures[future] = stock
                    except Exception:
                        done_count += 1
                except queue.Empty:
                    pass
                
                # 检查完成的分析任务
                done_futures = [f for f in list(pending_futures.keys()) if f.done()]
                for f in done_futures:
                    stock = pending_futures.pop(f)
                    done_count += 1
                    try:
                        r = f.result(timeout=5)
                        if 'result' in r:
                            results.append(r['result'])
                            yield f"data: {json.dumps({'type': 'found', 'current': done_count, 'total': total, 'stock': r['result'], 'found_count': len(results)})}\n\n"
                    except Exception:
                        pass
                
                # 进度更新
                if done_count - last_yield_count >= 20:
                    last_yield_count = done_count
                    yield f"data: {json.dumps({'type': 'progress', 'current': done_count, 'total': total, 'code': '', 'name': '', 'found': False})}\n\n"
            
            # 处理剩余的进度信息
            try:
                while True:
                    progress = progress_queue.get_nowait()
                    yield f"data: {json.dumps(progress)}\n\n"
            except queue.Empty:
                pass
            
            # 等待所有分析任务完成（DM-098：改轮询，停止时立即退出——分析任务虽 <100ms，
            # 但 as_completed 阻塞 + 停止语义一致性：停止即退，剩余任务取消）
            pending_rest = dict(pending_futures)
            while pending_rest and not (_stop_flags.get('selection') or (gen is not None and gen != _selection_generation['n'])):
                done_futures = [f for f in list(pending_rest.keys()) if f.done()]
                if not done_futures:
                    time.sleep(0.05)
                    continue
                for f in done_futures:
                    pending_rest.pop(f)
                    done_count += 1
                    try:
                        r = f.result(timeout=5)
                        if 'result' in r:
                            results.append(r['result'])
                            yield f"data: {json.dumps({'type': 'found', 'current': done_count, 'total': total, 'stock': r['result'], 'found_count': len(results)})}\n\n"
                    except Exception:
                        pass
            if pending_rest:
                # DM-099：收尾轮询因停止退出 → 标记被停止（防误判正常完成）
                _aborted = True
            # DM-098：停止路径——取消剩余未完成分析任务
            for f in list(pending_rest.keys()):
                if not f.done():
                    f.cancel()
        finally:
            analyze_executor.shutdown(wait=False, cancel_futures=True)

    # 启动缓存线程
    cache_thread = threading.Thread(target=cache_worker, daemon=True)
    cache_thread.start()

    # 运行选股线程（在主线程中）；客户端断开（GeneratorExit/ConnectionError）→ 立即停止扫描，
    # DM-078：防独立 cache_worker 线程在连接断开后继续拉全市场 K线占满网络几十分钟
    try:
        yield from analyze_worker()
    except (GeneratorExit, ConnectionError, ConnectionResetError):
        # DM-099：客户端断开 → 标记为停止语义（后续发 stopped 而非 done）
        _aborted = True
        log.warning("[选股] 客户端断开，停止扫描任务")
        raise
    except Exception as e:
        # M69：生成器内部**非连接类**异常（原实现直接上抛 → 流被干净关闭、前端 while 正常走完
        # → 把**半截结果当成功**报「选股完成」）。⇒ 记标记，收尾补发 error 事件（用户可见）
        # 且**不发** [DONE]（完整性标志缺失 ⇒ 前端判「连接中断…请重试」）。
        _failed = True
        _aborted = True  # 复用停止语义：不发 done、跳过 cache_thread.join 的正常收尾
        _fail_msg = f"选股任务异常：{str(e)[:200]}"
        log.error(f"[选股] 生成异常: {e}")
        traceback.print_exc()
    finally:
        # DM-096：所有退出路径（正常完成/断开/异常/停止）都清运行标志 + 推进代际，
        # 否则 flag 残留 False → 下次 run 409"还有进程在运行"（幽灵占用）；
        # 代际推进 → 旧任务含残留线程全部失效（防新旧任务并发叠加）
        _stop_flags['selection'] = True
        _selection_generation['n'] += 1
        # DM-098：任务结束兜底——把节流期间的内存 meta 强制落盘 + 作废计数统计
        try:
            if _meta_cache['data'] is not None:
                _flush_meta_to_disk(_meta_cache['data'])
        except Exception:
            pass
        _invalidate_cache_stats()  # 写风暴已停，下次请求全量 stat 更新真实计数
        log.info(f"[选股任务] 结束（标志已清，代际={_selection_generation['n']}，残留线程由线程池 daemon 回收）")

    # M69：异常终止 —— 补发 error 事件（前端可见）+ **不发** [DONE]（完整性缺失 ⇒ 前端失败态）。
    #   注意：此处**不做** cache_thread.join（异常可能发生在 cache_thread 创建之前）。
    if _failed:
        log.info(f"  ├─ [选股] 异常终止：{_fail_msg}")
        yield f"data: {json.dumps({'type': 'error', 'error': _fail_msg})}\n\n"
        _stop_flags['selection'] = True
        return

    # 等待缓存线程完成
    cache_thread.join(timeout=5)

    # 完成
    elapsed = (time.time() - t0) * 1000
    # DM-099：用 _aborted 判断而非 flag——finally 已把 flag 置 True（清运行标记），
    # 原判断恒 False → 正常跑完也发 stopped（前端误显示"已停止"）
    if not _aborted:
        # DM-121：同分排序加 code 次键——原仅按 score，多线程并发 append 下同分顺序随线程调度漂移（结果不稳定）
        results.sort(key=lambda x: (-(x.get('score', 0) or 0), str(x.get('code', ''))))
        log.info(f"{LOG_SEP}")
        log.info(f"✓ [选股任务] 完成")
        log.info(f"  ├─ 扫描: {total}只")
        log.info(f"  ├─ 命中: {len(results)}只")
        log.info(f"  ├─ 耗时: {elapsed:.0f}ms")
        if results:
            log.info(f"  ├─ 最高分: {results[0].get('code')} {results[0].get('name')} ({results[0].get('score')}分)")
        log.info(f"{LOG_SEP}")
        yield f"data: {json.dumps({'type': 'done', 'results': results, 'total_scanned': total})}\n\n"
    else:
        log.info(f"  ├─ [选股] 用户停止")
        yield f"data: {json.dumps({'type': 'stopped', 'results': results, 'scanned': done_count})}\n\n"
    # M69：流完整性标志 —— 正常完成 / 用户停止路径都补发（前端以「是否收到 [DONE]」区分
    #   「完整结束」与「上游断流」；异常路径刻意不发，见上 _failed 分支）。
    yield "data: [DONE]\n\n"
    # DM-079：正常完成也必须复位 flag（置 True=空闲）——原正常完成路径不重置，
    # run 入口守卫会误判"任务进行中"→ 第二次选股被 409 拒绝（浏览器完整收完流后无 GeneratorExit）
    _stop_flags['selection'] = True


@bp.route('/api/selection/incremental_update', methods=['POST'])
def api_incremental_update():
    import pandas as pd
    # DM-099：互斥守卫——选股/缓存任务运行中拒绝增量更新（三者都全市场拉K线写同一批 CSV，
    # 原实现直接置 _stop_flags['cache']=False 覆盖，可与会话中的任务并发写文件 + 错乱 stop 标志）
    _CACHE_USER_STOP['ts'] = 0   # T344：用户显式要跑 → 清除"主动停止"冷却
    # T340：手动按钮优先级最高 —— 后台（启动自检/自动补缓存）在跑时先让它让位，而不是直接 409
    if 'cache' in _stop_flags and not _stop_flags['cache']:
        _owner = _CACHE_JOB_OWNER.get('name') or '后台缓存'
        _stop_flags['cache'] = True
        if not _wait_cache_job_idle(10):
            return jsonify({'error': f'{_owner} 正在收尾，请 10 秒后重试'}), 409
        log.info(f"[增量更新] 手动任务接管，{_owner} 已让位")
    if 'selection' in _stop_flags and not _stop_flags['selection']:
        return jsonify({'error': '选股任务进行中，请停止后再增量更新'}), 409
    stocks = _get_stock_list()
    if not stocks:
        return jsonify({'error': '股票列表为空'}), 400

    meta = _load_cache_meta()
    need_update = []
    for s in stocks:
        code = s.get('code', '')
        if not code:
            continue
        # 检查缓存是否有效
        if not _is_cache_fresh(code, meta):
            need_update.append(s)

    if not need_update:
        log.info(f"[增量更新] 全部数据已是最新")
        return jsonify({'success': True, 'message': '全部数据已是最新', 'total': len(stocks)})

    log.info(f"{LOG_BORDER}")
    log.info(f"▶ [增量更新] 开始")
    log.info(f"  ├─ 总股票数: {len(stocks)}")
    log.info(f"  ├─ 需要更新: {len(need_update)}")
    log.info(f"  └─ 时间: {time.strftime('%Y-%m-%d %H:%M:%S')}")

    _stop_flags['cache'] = False
    _cache_progress['done'] = 0
    _cache_progress['success'] = 0
    _cache_progress['total'] = len(need_update)

    def _incremental_fetch_single(code, days=30):
        import pandas as pd
        """增量获取新数据并追加到缓存（自动检测间隔）"""
        mark_scan_thread()  # R1：增量更新 worker，遵守限速（让路给交互请求）
        from ..services.stock_service import get_history_kline

        # 检查现有缓存的最后日期
        last_date = None
        csv_path = _cache_path(code, compressed=False)
        try:
            if os.path.exists(csv_path):
                df = pd.read_csv(csv_path, encoding='utf-8', usecols=['time'])
                if len(df) > 0:
                    last_date = str(df['time'].iloc[-1])[:10]
        except:
            pass

        # 计算需要获取的天数
        if last_date:
            try:
                last_dt = datetime.strptime(last_date, '%Y-%m-%d')
                current_time = datetime.now()
                gap_days = (current_time - last_dt).days
                # 如果间隔超过30天，扩大获取范围
                if gap_days > days:
                    days = min(gap_days + 7, 365)  # 最多获取1年
            except:
                pass

        # 结束日期设为昨天，确保只获取完整的收盘数据
        end = (datetime.now() - timedelta(days=1)).strftime('%Y%m%d')
        start = (datetime.now() - timedelta(days=days)).strftime('%Y%m%d')
        try:
            df = get_history_kline(code, start, end)
            if df is not None and len(df) > 0:
                return _incremental_append(code, df)
        except Exception:
            pass
        return False

    def run_incremental():
        _claim_cache_job('manual-incr', wait=5)   # T340：接管全局缓存锁（手动任务已让后台让位）
        try:
            mark_scan_thread()  # R1：增量更新主线程
            local_meta = _load_cache_meta()
            today = datetime.now().strftime('%Y-%m-%d')
            # R1 GIL 治理：降 6 防挤占 GIL
            max_workers = 6
            # DM-078：initializer 标记限速（工作线程不继承 thread-local）
            executor = ThreadPoolExecutor(max_workers=max_workers, initializer=mark_scan_thread)
            t0 = time.time()

            log.info(f"  ├─ [增量更新] 最大线程数: {max_workers}")

            # 批量提交所有任务
            all_futures = {}
            for s in need_update:
                if _stop_flags.get('cache'):
                    break
                code = s.get('code', '')
                if code:
                    future = executor.submit(_incremental_fetch_single, code)
                    all_futures[future] = s

            # 处理完成的任务
            stopped = False
            for f in as_completed(all_futures):
                if _stop_flags.get('cache'):
                    stopped = True
                    log.info(f"  ├─ [增量更新] 收到停止信号，取消任务")
                    # 取消所有未完成的任务
                    for future in all_futures:
                        if not future.done():
                            future.cancel()
                    break
                s = all_futures[f]
                _cache_progress['done'] += 1
                try:
                    ok = f.result(timeout=60)
                    if ok:
                        _cache_progress['success'] += 1
                        local_meta[s['code']] = {'updated': time.time(), 'name': s.get('name', ''), 'last_date': today}
                        _bump_cache_stats()  # DM-098：增量缓存成功也驱动统计（cache_status 秒回）
                except Exception as e:
                    log.error(f"  │   ✗ [增量更新异常] {s.get('code')}: {e}")
            
                # 每50个保存一次meta
                if _cache_progress['done'] % 50 == 0:
                    _save_cache_meta(local_meta)
                    log.info(f"  ├─ [增量更新进度] {_cache_progress['done']}/{len(need_update)} (成功{_cache_progress['success']})")

            # 立即关闭线程池，不等待
            executor.shutdown(wait=False)
            _save_cache_meta(local_meta)
            _invalidate_cache_stats()  # DM-098：增量缓存收尾作废统计（下次请求 stat 刷新）
            elapsed = (time.time() - t0) * 1000
            log.info(f"{LOG_SEP}")
            if stopped:
                log.info(f"✓ [增量更新] 已停止")
            else:
                log.info(f"✓ [增量更新] 完成")
            log.info(f"  ├─ 处理: {_cache_progress['done']}只")
            log.info(f"  ├─ 成功: {_cache_progress['success']}只")
            log.info(f"  ├─ 失败: {_cache_progress['done'] - _cache_progress['success']}只")
            log.info(f"  └─ 耗时: {elapsed:.0f}ms")
            log.info(f"{LOG_SEP}")
            _stop_flags['cache'] = True
        finally:
            _release_cache_job()   # T340：异常也必须还锁，否则自动缓存永久让位
    t = threading.Thread(target=run_incremental, daemon=True)
    t.start()
    return jsonify({'success': True, 'need_update': len(need_update)})


# ═══════════════════════════════════════════════════════════════
#  P1-1  AI 精排选股（复用前端已扫描候选，SSE 流式）
# ═══════════════════════════════════════════════════════════════
def _build_ai_ranking_prompt(candidates):
    """构建 AI 精排 prompt：候选池 → Top 榜单"""
    lines = []
    for i, c in enumerate(candidates):
        strats = '、'.join(f"{s.get('name', '')}({s.get('category', '')})" for s in (c.get('strategies') or []))
        lines.append(
            f"{i+1}. {c.get('name', '')}({c.get('code', '')}) 现价{c.get('price', 0)} "
            f"涨跌{c.get('change', 0)}% 策略评分{c.get('score', 0)} 信号{c.get('signal', '看涨')} "
            f"触发策略: {strats or '无'}"
        )
    return (
        "你是量化选股精排专家。以下是策略扫描系统筛选出的候选股票池（含策略得分与触发信号），"
        "候选已按系统得分降序排列：\n\n"
        + "\n".join(lines) + "\n\n"
        "请按以下要求输出精排榜单：\n"
        "1. 从候选中选出你认为综合质量最高的 Top5，按优先级排序；若候选不足 5 只则全选\n"
        "2. 每只给出：**排名、代码名称、现价与涨跌**，以及**一句话入选理由**"
        "（结合触发策略组合、涨幅位置是否健康、得分合理性，避免只按得分排序的机械复读）\n"
        "3. 明确排除有明显风险项的：短期涨幅过大追高风险、仅单一弱信号、得分虚高但逻辑存疑\n"
        "4. 最后用一段「整体点评」：当前市场风格下哪些信号类型更可靠、整体仓位建议\n"
        "输出用 Markdown，榜单用有序列表，语言中文。"
    )


@bp.route('/api/selection/ai', methods=['POST'])
def api_selection_ai():
    """AI 精排选股（SSE 流式）：
    前端把已扫描的候选列表发来 → 先回 __CANDIDATES__ 事件 → AI 流式输出精排榜单
    """
    data = request.get_json()
    if not isinstance(data, dict):
        # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一回落空 dict
        data = {}
    candidates = data.get('candidates') or []
    try:
        top_n = int(data.get('top_n') or 12)
    except (TypeError, ValueError):
        top_n = 12
    top_n = max(1, min(top_n, 50))
    model_id = data.get('model_id')
    cleaned = []
    for c in candidates[:top_n]:
        try:
            cleaned.append({
                'code': str(c.get('code', '')), 'name': str(c.get('name', '')),
                'price': float(c.get('price') or 0), 'change': float(c.get('change') or 0),
                'score': int(c.get('score') or 0), 'signal': str(c.get('signal') or '看涨'),
                'strategies': [{'name': str(s.get('name', '')), 'category': str(s.get('category', ''))}
                               for s in (c.get('strategies') or [])],
            })
        except (TypeError, ValueError):
            continue
    if not cleaned:
        return jsonify({'error': '无候选股票，请先运行选股扫描'}), 400
    log.info(f"[选股AI] 精排开始，候选 {len(cleaned)} 只，model={model_id or '默认'}")

    def generate():
        try:
            # 1. 先推候选池（前端展示候选 + 精排进度）
            yield f"data: __CANDIDATES__:{json.dumps(cleaned, ensure_ascii=False)}\n\n"
            # 2. AI 流式精排
            from ..services.ai_service import get_active_model_config
            from backend.utils.analysis_utils import stream_ai_api
            config, err = get_active_model_config(model_id)
            if err:
                yield f"data: __ERROR__:{err}\n\n"
            else:
                prompt = _build_ai_ranking_prompt(cleaned)
                for kind, piece in stream_ai_api(prompt, config, with_reasoning=True):
                    # DM-117：与 analysis 链路统一双转义——先转义反斜杠再转义换行（原只转 \n，
                    # AI 输出字面 \n（代码/正则）会被前端无差别还原成换行，且孤立反斜杠传输后翻倍）
                    payload = str(piece).replace('\\', '\\\\').replace('\n', '\\n')
                    if kind == 'R':
                        yield f"data: __THINKING__:{payload}\n\n"
                    else:
                        yield f"data: {payload}\n\n"
        except Exception as e:
            log.error(f"[选股AI] 精排异常: {e}")
            traceback.print_exc()
            yield f"data: __ERROR__:AI精排失败：{str(e)[:200]}\n\n"
        yield "data: [DONE]\n\n"

    return Response(
        stream_with_context(generate()),
        mimetype='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no', 'Connection': 'keep-alive'}
    )


# ═══════════════════════════════════════════════════════════════
#  P2  选股结果回测对比（内部转发 /api/stock/kline + /api/stock/backtest）
# ═══════════════════════════════════════════════════════════════
def _pick_best_strategy(items, key='total_return_pct'):
    """从回测对比条目里挑「总收益最高者」（T266 复核：0.0 是合法值，不得当「无值」）。

    病灶：原内联写法 `(item[key] or -999) > (best[key] or -999)` —— **0.0 是 falsy**，
    `0.0 or -999` ⇒ -999，于是「零交易/空仓的 0.00%」被排到「-5% 的亏损策略」后面，
    面板会把亏损策略报成「最佳策略」。真值语义应为：只有 `None`（指标缺失）才排最后。
    """
    best = None
    for item in items:
        if best is None:
            best = item
            continue
        a, b = item.get(key), best.get(key)
        a = float('-inf') if a is None else a
        b = float('-inf') if b is None else b
        if a > b:
            best = item
    return best


@bp.route('/api/selection/backtest', methods=['POST'])
def api_selection_backtest():
    """对勾选的股票跑策略回测，输出对比指标（总收益/年化/胜率/回撤/夏普）"""
    data = request.get_json()
    if not isinstance(data, dict):
        # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一回落空 dict
        data = {}
    codes = [str(c).strip() for c in (data.get('codes') or []) if str(c).strip()]
    # T170：默认候选集收敛为单一真相源（不含「建议停用」策略）；前端已不再显式下发候选集。
    strategies = data.get('strategies') or BACKTEST_COMPARE_STRATEGIES
    if not codes:
        return jsonify({'error': '未选择股票'}), 400
    # T271：未知策略 id 必须显式拒绝 —— 下游 /api/stock/backtest 对未知 id 静默忽略，
    #   原实现返回 200 + `best` 全 0（`total_trades:0 / total_return_pct:0.0`）+ name 退化成 id，
    #   调用方会把「策略根本不存在」读成「该策略收益为 0」。
    if not isinstance(strategies, list):
        return jsonify({'error': 'strategies 必须是数组'}), 400
    strategies = [str(s).strip() for s in strategies if str(s).strip()]
    unknown = validate_backtest_strategies(strategies)
    if unknown:
        return jsonify({
            'error': '未知策略：' + '、'.join(unknown),
            'unknown_strategies': unknown,
            'valid_strategies': sorted(default_registry.to_strategies_dict().keys()),
        }), 400
    codes = codes[:10]
    base = request.host_url.rstrip('/')
    log.info(f"[选股回测] {len(codes)} 只对比，策略 {strategies}")

    def _bt_one(code):
        try:
            import urllib.request
            # 2026-10-09（资源泄漏修复）：open() 后未 close，句柄随调用累积；改用 with
            with _direct_opener.open(urllib.request.Request(
                    f'{base}/api/stock/kline?code={code}&ktype=day',
                    headers=dict(_AUTH_HEADER)), timeout=30) as _r:
                kd = json.loads(_r.read())
            kline = kd.get('kline') or []
            if len(kline) < 60:
                return {'code': code, 'error': 'K线数据不足'}
            req = urllib.request.Request(f'{base}/api/stock/backtest',
                data=json.dumps({'kline': kline, 'strategies': strategies}).encode(),
                headers={'Content-Type': 'application/json', **_AUTH_HEADER})
            with _direct_opener.open(req, timeout=120) as _resp:
                r = json.loads(_resp.read())
            st = r.get('strategies') or {}
            items = []
            for sid, s in st.items():
                items.append({
                    'id': sid, 'name': s.get('strategy_name', sid),
                    'total_return_pct': s.get('total_return_pct'),
                    'annualized_return': s.get('annualized_return'),
                    'win_rate': s.get('win_rate'), 'total_trades': s.get('total_trades'),
                    'profit_loss_ratio': s.get('profit_loss_ratio'),
                    'max_drawdown': s.get('max_drawdown'),
                    'sharpe_ratio': s.get('sharpe_ratio'),
                    'avg_holding_days': s.get('avg_holding_days'),
                    # T152：建议停用标记（单源 registry.RECOMMENDED_DISABLED，供前端「最佳策略」列角标）
                    'recommended_disabled': sid in RECOMMENDED_DISABLED,
                    'disabled_reason': DISABLED_REASONS.get(sid),
                })
            # T266 复核：0.00% 是合法收益（空仓/零交易），不得被 `or -999` 当成「无值」而判给亏损策略。
            best = _pick_best_strategy(items)
            return {'code': code, 'strategies': st, 'best': best}
        except Exception as e:
            return {'code': code, 'error': str(e)[:120]}

    results = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for r in ex.map(_bt_one, codes):
            results.append(r)
    # T266：候选范围必须可披露 —— 候选集被 T170 收窄到 2 个后，「最佳策略」四个字若不说是
    #   「几个策略里的最优」，用户会当成「全部策略里的最优」；被排除的停用策略也要能看见原因。
    scope = backtest_compare_scope(strategies)
    return jsonify({
        'results': results,
        'strategies': strategies,
        'candidates': scope['candidates'],
        'excluded_strategies': scope['excluded_strategies'],
    })


# ═══════════════════════════════════════════════════════════════
#  P0-4  自然语言选股（问财式）：AI 把大白话解析为策略+条件 JSON
# ═══════════════════════════════════════════════════════════════
_NL_STRATEGY_DICT = {
    # 基本面
    'roe': 'roe_high', '净资产收益率': 'roe_high', '高roE': 'roe_high',
    '营收': 'revenue_growth', '收入增长': 'revenue_growth',
    '净利': 'profit_growth', '利润增长': 'profit_growth', '业绩': 'profit_growth',
    '低估值': 'low_pe_value', '市盈率低': 'low_pe_value', 'pe低': 'low_pe_value',
    '盈利': 'profit_positive', '不亏': 'profit_positive',
    # 技术面
    '金叉': 'double_cross_resonance', 'macd金叉': 'macd_hist_turn', 'macd': 'macd_hist_turn',
    '均线多头': 'ma_bull_align', '多头排列': 'ma_bull_align', '站上均线': 'ma_bull_align',
    'rsi超卖': 'rsi_bounce', '超卖': 'rsi_bounce',
    'kdj': 'kdj_oversold',
    '布林': 'boll_lower_bounce', '下轨': 'boll_lower_bounce',
    '突破': 'turtle_break', '海龟': 'turtle_break', '新高': 'breakout_high',
    '涨停': 'limitup_shakeout', '放量': 'ma_volume_break', '缩量': 'ma_pullback',
    '底部': 'bottom_volume', '长阳': 'bottom_volume',
    '回调': 'strong_stock_pullback', '回踩': 'breakout_pullback',
    '背离': 'rsi_divergence_select', '共振': 'multi_confirm',
    '主力': 'smart_money_flow', '吸筹': 'smart_money_flow',
    '强势': 'trend_strength', '趋势': 'trend_strength',
}


def _build_nl_prompt(query):
    """把自然语言选股需求解析为结构化条件 JSON"""
    all_names = []
    from ..services.selection_engine import SELECTION_STRATEGIES
    for sid, s in SELECTION_STRATEGIES.items():
        all_names.append(f'{sid}（{s["name"]}，{s["category"]}）')
    return (
        "你是股票选股条件解析引擎。用户会用大白话描述选股需求，你需要把它翻译成系统能执行的结构化条件。\n\n"
        "系统现有策略清单（id + 名称 + 分类）：\n"
        + '\n'.join(all_names) + "\n\n"
        "解析规则：\n"
        "1. 从用户描述中提取【策略】：匹配语义最接近的策略 id（可多个，取 2-6 个）；"
        "若描述含'基本面/业绩/估值'等词优先基本面策略，含'技术/形态/均线'等词优先技术面策略\n"
        "2. 提取【行情条件】：涨幅（change_min/change_max）、价格（price_min/price_max），"
        "只能填数字，没提到的字段省略\n"
        "3. 必须输出严格的 JSON（不要 markdown 代码块、不要解释文字），格式：\n"
        "{\"strategies\": [\"策略id1\", \"策略id2\"], \"cond\": {\"change_min\": null, \"change_max\": null, \"price_min\": null, \"price_max\": null}, \"note\": \"一句话说明你如何理解用户需求\"}\n"
        f"\n用户需求：{query}"
    )


@bp.route('/api/selection/nl_parse', methods=['POST'])
def api_selection_nl_parse():
    """自然语言选股解析：query → {strategies, cond, note}"""
    import re
    data = request.get_json()
    if not isinstance(data, dict):
        # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一回落空 dict
        data = {}
    query = str(data.get('query', '')).strip()
    if not query:
        return jsonify({'error': '请输入选股条件'}), 400
    if len(query) > 200:
        query = query[:200]
    log.info(f"[选股NL] 解析: {query}")
    try:
        from backend.utils.analysis_utils import call_ai_api
        from ..services.ai_service import get_active_model_config
        config, err = get_active_model_config()
        if err:
            return jsonify({'error': err}), 500
        prompt = _build_nl_prompt(query)
        # DM-094：NL 解析要求快——线程池强制 15s 总超时 + 零重试，
        # AI 渠道不可用时快速失败给友好提示（原 60s×4 重试挂起 4 分钟）
        from concurrent.futures import ThreadPoolExecutor
        nl_config = dict(config)
        nl_config['timeout'] = 15
        _nl_ex = ThreadPoolExecutor(max_workers=1)
        try:
            _nl_fut = _nl_ex.submit(call_ai_api, prompt, nl_config, None, 0)
            try:
                text = (_nl_fut.result(timeout=15) or '').strip()
            except Exception as _e:
                _nl_fut.cancel()
                log.warning(f"[选股NL] AI 解析超时/失败: {str(_e)[:80]}")
                return jsonify({'error': 'AI 解析超时（AI 服务当前不可用？），请稍后再试'}), 500
        finally:
            _nl_ex.shutdown(wait=False)  # 不等待挂起的 AI 请求线程（进程退出时回收）
        if '```' in text:
            text = text.split('```')[1].lstrip('json').strip()
        m = re.search(r'\{.*\}', text, re.S)
        if not m:
            return jsonify({'error': 'AI 解析失败，请换一种说法'}), 500
        parsed = json.loads(m.group(0))
    except json.JSONDecodeError:
        return jsonify({'error': 'AI 解析失败，请换一种说法'}), 500
    except Exception as e:
        log.error(f"[选股NL] 解析异常: {e}")
        return jsonify({'error': f'解析失败：{str(e)[:100]}'}), 500

    from ..services.selection_engine import SELECTION_STRATEGIES
    raw_strategies = parsed.get('strategies') or []
    strategies = []
    for s in raw_strategies:
        s = str(s).strip()
        if s in SELECTION_STRATEGIES and s not in strategies:
            strategies.append(s)
    # 兜底：没解析出有效策略时用关键词词典再扫一遍（关键词按长度倒序，长词优先匹配，避免“macd金叉”误命中“金叉”）
    if not strategies:
        for kw, sid in sorted(_NL_STRATEGY_DICT.items(), key=lambda x: -len(str(x[0]))):
            if kw in query.lower() and sid in SELECTION_STRATEGIES:
                strategies.append(sid)
        if not strategies:
            # DM-078：rsi_oversold 已改名为 rsi_bounce（原引用不存在被静默跳过 → 兜底全失效）
            strategies = ['multi_confirm', 'ma_bull_align', 'rsi_bounce']
    # 清洗行情条件（只留数字）
    cond_raw = parsed.get('cond') or {}
    cond = {}
    for key in ('change_min', 'change_max', 'price_min', 'price_max'):
        v = cond_raw.get(key)
        try:
            if v is not None and str(v).strip() != '':
                cond[key] = float(v)
        except (TypeError, ValueError):
            pass
    log.info(f"[选股NL] 解析结果: strategies={strategies} cond={cond} note={(parsed.get('note') or '')[:50]}")
    return jsonify({
        'strategies': strategies,
        'cond': cond,
        'note': parsed.get('note') or '',
        'query': query,
    })


# ═══════════════════════════════════════════════════════════════
#  P1-5  策略有效性回测：策略逻辑全历史验证（触发→持有N日→胜率/收益）
# ═══════════════════════════════════════════════════════════════
@bp.route('/api/selection/strategy_backtest', methods=['POST'])
def api_selection_strategy_backtest():
    """对指定选股策略在全历史 K 线上找触发点，统计持有 N 日收益分布。
    输入: {strategy_id, hold_days, sample_size} → 胜率/均收益/中位数/分布"""
    data = request.get_json()
    if not isinstance(data, dict):
        # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一回落空 dict
        data = {}
    strategy_id = str(data.get('strategy_id', '')).strip()
    # DM-079：非数字参数回退默认（原 int("abc") 抛 ValueError → 500，已实测）
    try:
        hold_days = max(1, min(int(data.get('hold_days', 10)), 60))
    except (TypeError, ValueError):
        hold_days = 10
    try:
        sample_size = max(5, min(int(data.get('sample_size', 30)), 100))
    except (TypeError, ValueError):
        sample_size = 30
    from ..services.selection_engine import SELECTION_STRATEGIES, _compute_indicators, _check_at
    if strategy_id not in SELECTION_STRATEGIES:
        return jsonify({'error': '未知策略'}), 400
    strat = SELECTION_STRATEGIES[strategy_id]
    params = strat.get('params', {})
    log.info(f"[策略回测] {strat['name']}({strategy_id}) 持有{hold_days}日 样本{sample_size}只")

    # 取样本股票（缓存列表前 N 只）
    stock_list = _get_stock_list()
    if not stock_list:
        return jsonify({'error': '股票列表为空'}), 400
    sample_codes = [s.get('code') for s in stock_list[:sample_size] if s.get('code')]

    trades = []      # 每次触发持有收益（%）
    triggers = 0
    sample_used = 0
    for code in sample_codes:
        try:
            kline = _load_cached_kline(code, with_indicators=True)
            if not kline or len(kline) < 80:
                continue
            sample_used += 1
            recs = [{'time': k.get('time', ''), 'open': k['open'], 'high': k['high'],
                     'low': k['low'], 'close': k['close'], 'volume': k['volume']} for k in kline]
            ind = _compute_indicators(recs)
            if ind is None:
                continue
            n = len(recs)
            for i in range(60, n - hold_days - 1):
                score, _ = _check_at(ind, strategy_id, params, i)
                if score > 0:
                    triggers += 1
                    entry = recs[i]['close']
                    exit_p = recs[i + hold_days]['close']
                    if entry > 0:
                        trades.append(round((exit_p - entry) / entry * 100, 2))
                    if triggers > 800:
                        break
        except Exception:
            continue
        if triggers > 800:
            break

    if not trades:
        return jsonify({'strategy_id': strategy_id, 'name': strat['name'], 'triggers': triggers,
                        'sample_used': sample_used, 'error': '样本内无触发记录，无法评估'})

    wins = [t for t in trades if t > 0]
    trades_sorted = sorted(trades)
    med = trades_sorted[len(trades_sorted) // 2]
    return jsonify({
        'strategy_id': strategy_id,
        'name': strat['name'],
        'category': strat.get('category', ''),
        'hold_days': hold_days,
        'sample_used': sample_used,
        'triggers': len(trades),
        'win_rate': round(len(wins) / len(trades) * 100, 1),
        'avg_return': round(sum(trades) / len(trades), 2),
        'median_return': round(med, 2),
        'best': max(trades), 'worst': min(trades),
        'positive_avg': round(sum(wins) / len(wins), 2) if wins else 0,
        'distribution': {
            '>10%': len([t for t in trades if t > 10]),
            '0~10%': len([t for t in trades if 0 < t <= 10]),
            '-5~0%': len([t for t in trades if -5 < t <= 0]),
            '<-5%': len([t for t in trades if t <= -5]),
        },
        'note': '样本: 缓存股票池前{}只全历史；持有{}日；仅供参考，非投资建议'.format(sample_used, hold_days),
    })


# ═══════════════════════════════════════════════════════════════
#  P1-1  自定义选股方案保存/加载（JSON 持久化 data/selection_plans.json）
# ═══════════════════════════════════════════════════════════════
_PLANS_FILE = os.path.join(PARENT_DIR, 'data', 'selection_plans.json')


def _load_plans():
    try:
        with open(_PLANS_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return []


def _save_plans(plans):
    os.makedirs(os.path.dirname(_PLANS_FILE), exist_ok=True)
    with open(_PLANS_FILE, 'w', encoding='utf-8') as f:
        json.dump(plans, f, ensure_ascii=False, indent=1)


@bp.route('/api/selection/plan', methods=['GET'])
def api_selection_plan_list():
    return jsonify({'plans': _load_plans()})


@bp.route('/api/selection/plan', methods=['POST'])
def api_selection_plan_save():
    data = request.get_json()
    if not isinstance(data, dict):
        # DM-117：body 为数组/字符串等畸形 JSON 时 .get() 抛 AttributeError → 500，入口统一回落空 dict
        data = {}
    name = str(data.get('name', '')).strip()
    strategies = data.get('strategies') or []
    cond = data.get('cond') or {}
    if not name:
        return jsonify({'error': '请输入方案名称'}), 400
    if not strategies:
        return jsonify({'error': '至少选择一个策略'}), 400
    plans = _load_plans()
    plan = {
        'id': int(time.time() * 1000),
        'name': name[:20],
        'strategies': [str(s) for s in strategies][:20],
        'cond': {k: v for k, v in cond.items() if v not in (None, '')},
        'created_at': time.strftime('%m-%d %H:%M'),
    }
    plans.insert(0, plan)
    plans = plans[:30]  # 最多 30 个方案
    _save_plans(plans)
    log.info(f"[选股方案] 保存: {name} ({len(strategies)}策略)")
    return jsonify({'success': True, 'plan': plan, 'plans': plans})


@bp.route('/api/selection/plan/<int:plan_id>', methods=['DELETE'])
def api_selection_plan_delete(plan_id):
    plans = [p for p in _load_plans() if p.get('id') != plan_id]
    _save_plans(plans)
    return jsonify({'success': True, 'plans': plans})


# ═══════════════════════════════════════════════════════════════
# DM-115: 智能自动缓存（后端自动接管）
# 1) 前端打开页面即触发（幂等），无需用户手动点"缓存全部"
# 2) 空闲检测：距上次 API 请求 >45s 才启动，不抢交互请求
# 3) 智能增量：_is_cache_fresh 自动跳过已完整/新鲜的，只拉缺失+过期
# 4) 低并发 4（手动缓存 6），GIL 治理不卡顿
# ═══════════════════════════════════════════════════════════════
_AUTO_CACHE_LOCK = threading.Lock()
_auto_cache_started = False
_startup_checked = False   # T336：启动自检独立幂等（不被 _auto_cache_started 抢先跳过）
_LAST_API_TIME = time.time()
_AUTO_IDLE_SECONDS = 45   # 距上次 API 请求 45s 才算空闲（让路判定阈值）
_AUTO_WARMUP_SECONDS = 45 # T340：线程刚起时的观察期（与空闲阈值分开，便于单测/调参）
_AUTO_LOOP_SECONDS = 600  # 循环检查间隔 10 分钟

# ═══════════════════════════════════════════════════════════════
# T340（2026-11-05）：全局缓存作业互斥锁
#   病灶（实测日志证据）：`startup_cache_check`（T336 新增）与 `_auto_cache_worker`（DM-115 原有）
#   是**两条独立链路**，都置/清同一个 `_stop_flags['cache']` —— 15:18:38 同一秒出现 6 条 K线记录，
#   而启动检查已改串行 1 并发；且先结束的一方把 flag 置 True 会**提前腰斩**另一方。
#   修法：所有缓存作业（启动自检 / 自动补缓存 / 手动全量 / 增量）共用一把**非阻塞**锁，
#        谁先拿到谁跑，其余一律让位，从根本上消灭并行。
#   手动任务特殊：有用户意图，先置停止信号让自动任务退出，再带超时抢锁。
# ═══════════════════════════════════════════════════════════════
_CACHE_JOB_LOCK = threading.Lock()
_startup_done = threading.Event()   # 启动自检完成信号：自动补缓存必须等它（自检优先做健康度分类）
_CACHE_JOB_OWNER = {'name': ''}     # 当前持锁者（日志可追溯）

# T344（2026-11-05）：用户主动停止的冷却期
#   病灶：`_stop_flags['cache']` 一个标志承担两种语义 ——
#     ①「停止当前任务」（用户点停止按钮）②「当前没有任务在跑」（空闲）。
#   后台自动补缓存的判定是 `if not _stop_flags['cache']: 让位`，即 **True = 空闲 = 可以开跑**
#   ⇒ 用户点「停止缓存」把 flag 置 True，10 分钟后自动补缓存认为"没人在跑"又自己开跑，
#     用户视角就是"我明明停了它又动了"（实测：flag=True + 空闲 4s → worker 拉了 10 只）。
#   修法：单独记「用户主动停止时刻」，冷却期内自动补缓存一律不启动；
#         用户手动点「全量缓存 / 增量缓存」时清除该标记（显式意图优先）。
_CACHE_USER_STOP = {'ts': 0.0}
_CACHE_USER_STOP_COOLDOWN = 1800   # 30 分钟


def _claim_cache_job(name, wait=0):
    """抢缓存作业锁。返回 True=抢到，False=别的作业在跑。"""
    ok = _CACHE_JOB_LOCK.acquire(blocking=bool(wait), timeout=wait if wait else -1)
    if ok:
        _CACHE_JOB_OWNER['name'] = name
    return ok


def _release_cache_job():
    _CACHE_JOB_OWNER['name'] = ''
    try:
        _CACHE_JOB_LOCK.release()
    except RuntimeError:
        pass


def _wait_cache_job_idle(timeout=10):
    """T340：等其它缓存作业退出（调用前需先置 `_stop_flags['cache']=True` 发停止信号）。

    手动按钮（全量缓存 / 增量缓存）优先级**高于**后台任务：后台任务在每只之前检查
    `_stop_flags['cache']`，看到 True 会在 ≤3s 内退出并释放锁；这里带超时轮询等它让位。
    """
    _deadline = time.time() + timeout
    while time.time() < _deadline:
        if _CACHE_JOB_LOCK.acquire(blocking=False):
            _release_cache_job()   # 立刻归还，真正的持有者在自己的线程里抢
            return True
        time.sleep(0.2)
    return False


def _touch_api_time():
    """记录最近一次 API 请求时间（活跃检测）"""
    global _LAST_API_TIME
    _LAST_API_TIME = time.time()


def _system_idle():
    return (time.time() - _LAST_API_TIME) > _AUTO_IDLE_SECONDS


def _auto_cache_worker():
    """后台守护线程：空闲时智能补缓存（跳过已完整/新鲜的，只拉缺失+过期）。

    T340 重写要点：
      1. **等启动自检先完成**（`_startup_done`）—— 自检负责 missing/corrupt 的删文件重建，
         被 worker 抢先跑会让残缺文件被当成「已新鲜」跳过。
      2. **抢全局缓存锁**，抢不到说明别的缓存在跑 → 让位，不与它并行（原 4 worker 池已撤）。
      3. **串行 1 并发**（原 4 并发）：实测 6 并发 kline 21.7s、2 并发时好时坏、串行 0.5~3.3s。
      4. **每只之前查 `_system_idle()`**：用户在浏览就暂停让路（原实现只在循环开始判一次，
         进入 `as_completed` 后不再检查 → 用 4 worker 持续拉数据把交互接口拖垮）。
      5. 每只之间 0.3s 留缝，给交互请求让出 sina 连接。
    """
    log.info("▶ [自动缓存] 后台智能缓存线程启动（交互优先，串行让路）")
    _startup_done.wait(timeout=600)      # T340：先等启动自检（最多 10 分钟）
    time.sleep(_AUTO_WARMUP_SECONDS)     # 首轮再观察：用户是否活跃浏览
    _last_prune = 0
    while True:
        try:
            # DM-115: 每日一次清理过期 K线磁盘缓存（data/stock_cache 无容量上限，过期文件只增不减）
            if time.time() - _last_prune > 86400:
                _prune_stale_cache()
                _last_prune = time.time()
            if 'cache' in _stop_flags and not _stop_flags['cache']:
                time.sleep(60)          # T340：别的缓存作业在跑 → 60s 后再看（原 600s 太钝）
                continue
            # T344：用户主动点过「停止」→ 冷却期内不许自动重启
            if _CACHE_USER_STOP['ts'] and (time.time() - _CACHE_USER_STOP['ts']) < _CACHE_USER_STOP_COOLDOWN:
                _left = int(_CACHE_USER_STOP_COOLDOWN - (time.time() - _CACHE_USER_STOP['ts']))
                log.info(f"  │  [自动缓存] 用户已主动停止，冷却中（剩 {_left // 60} 分钟）")
                time.sleep(_AUTO_LOOP_SECONDS)
                continue
            if 'selection' in _stop_flags and not _stop_flags['selection']:
                time.sleep(_AUTO_LOOP_SECONDS)
                continue
            if not _system_idle():
                time.sleep(_AUTO_LOOP_SECONDS)
                continue
            stocks = _get_stock_list()  # 内含股票池 24h 自动刷新
            if not stocks:
                time.sleep(_AUTO_LOOP_SECONDS)
                continue
            meta = _load_cache_meta()
            need = [s for s in stocks if s.get('code') and not _is_cache_fresh(str(s['code']), meta)]
            if not need:
                time.sleep(_AUTO_LOOP_SECONDS)
                continue
            # DM-843（2026-12-06）：反向互斥 —— 选股进行中时自动缓存必须让位。
            #   原实现只挡「选股启动时缓存已在跑」（DM-094 入口守卫），不挡「缓存启动时选股在跑」：
            #   选股是长连接（全市场扫描 3~5 分钟），期间用户不再点页面 → 45s 后 _system_idle() 判空闲
            #   → 下一轮自动缓存照常抢锁开跑 → 两个全市场拉取叠加，正是 DM-078 记录的「交互接口全卡」。
            if 'selection' in _stop_flags and not _stop_flags['selection']:
                log.info("  │  [自动缓存] 选股任务进行中，本轮让位")
                time.sleep(60)
                continue
            # T340：抢锁成功才动手；抢不到（启动自检/手动任务在跑）→ 让位
            if not _claim_cache_job('auto'):
                log.info(f"  │  [自动缓存] 其它缓存作业（{_CACHE_JOB_OWNER.get('name') or '?'}）进行中，本轮让位")
                time.sleep(60)
                continue
            try:
                log.info(f"▶ [自动缓存] 空闲补缓存：{len(need)} 只需更新（跳过已完整 {len(stocks) - len(need)} 只）")
                _cache_progress['done'] = 0
                _cache_progress['success'] = 0
                _cache_progress['total'] = len(need)
                _stop_flags['cache'] = False
                _done = 0
                _ok = 0
                for _s in need:
                    if _stop_flags.get('cache'):
                        log.info("  │  [自动缓存] 收到停止信号，退出本轮")
                        break
                    # T340：交互优先——用户在用就等（与原 4 worker 池行为的本质区别）
                    _w = 0
                    while not _system_idle():
                        if _stop_flags.get('cache'):
                            break
                        if _w == 0:
                            log.info("  │  [自动缓存] 检测到用户活跃，暂停让路（空闲 45s 后继续）")
                        time.sleep(3)
                        _w += 3
                        if _w % 60 == 0:
                            log.info(f"  │  [自动缓存] 用户活跃中，已暂停 {_w}s")
                    if _stop_flags.get('cache'):
                        break
                    _done += 1
                    _cache_progress['done'] = _done
                    try:
                        if _fetch_and_cache_single(str(_s['code'])):
                            _ok += 1
                            _cache_progress['success'] = _ok
                            meta[_s['code']] = {'updated': time.time(), 'name': _s.get('name', '')}
                            _bump_cache_stats()
                        else:
                            # DM-845：停止信号导致的 False 不是「抓取失败」，绝不能写 failed 标记——
                            #   否则用户点一次「停止」就把剩余股票全部标成失败并进入 4h 冷却。
                            if _stop_flags.get('cache'):
                                break
                            # T341：失败落标记（4h 内不重试），避免无数据股票反复啃
                            # DM-844：updated 必须保留「上次成功时间」，尝试时间单独记 attempt
                            #   —— 原实现把 updated 刷成尝试时间，导致失败条目被当成「刚更新」。
                            _p0 = meta.get(_s['code']) or {}
                            meta[_s['code']] = {'updated': _p0.get('updated', 0), 'name': _s.get('name', ''),
                                                'failed': True, 'attempt': time.time()}
                    except Exception as _e:
                        _p0 = meta.get(_s['code']) or {}
                        meta[_s['code']] = {'updated': _p0.get('updated', 0), 'name': _s.get('name', ''),
                                            'failed': True, 'attempt': time.time()}
                        log.error(f"  ✗ [自动缓存异常] {_s['code']}: {_e}")
                    if _done % 100 == 0:
                        _save_cache_meta(meta)
                        log.info(f"  │  [自动缓存] 进度 {_done}/{len(need)}（成功 {_ok}）")
                    time.sleep(0.3)     # 每只留缝，给交互请求让 sina 连接
                _save_cache_meta(meta)
                _invalidate_cache_stats()
                # DM-842（2026-12-06）：0 成功必须能被日志看见。
                #   病灶：本轮结果原本只用 log.info 打印，而后端文件日志级别是 WARNING ⇒
                #   「done=1672 / success=0 的整轮空转」在 logs/ 里**一个字都没有**，
                #   只能从 /api/selection/cache_progress 的 success=0 倒推（实测 2026-12-06 撞到）。
                #   全轮 0 成功 = 数据源全线不可用或熔断误判，属必须告警的状态，不能静默。
                if _ok == 0 and len(need) > 0:
                    log.warning(f"⚠ [自动缓存] 本轮 0 成功 / {len(need)} 只待更新"
                                f"（查数据源熔断：logs 搜索「熔断」，或 /api/selection/cache_progress）")
                else:
                    log.info(f"✓ [自动缓存] 本轮完成：成功 {_ok}/{len(need)} 只")
            finally:
                _stop_flags['cache'] = True
                _release_cache_job()
        except Exception as _e:
            log.error(f"✗ [自动缓存] 异常: {_e}")
            try:
                _stop_flags['cache'] = True
                _release_cache_job()
            except Exception:
                pass
        time.sleep(_AUTO_LOOP_SECONDS)


# DM-115: K线磁盘缓存清理（data/stock_cache 无容量上限，过期文件只增不减 → 每日清理）
_CACHE_MAX_AGE = 7 * 24 * 3600  # 7 天未更新的缓存视为过期


def _prune_stale_cache():
    """清理超过 7 天未更新的 K线磁盘缓存，防无限增长（当前 947 文件 39MB）。"""
    try:
        meta = _load_cache_meta()
        now = time.time()
        removed = 0
        # 1. meta 记录中过期（>7 天未更新）的缓存文件
        for code, m in list(meta.items()):
            if now - (m.get('updated') or 0) > _CACHE_MAX_AGE:
                p = _cache_path(str(code))
                if os.path.exists(p):
                    try:
                        os.remove(p)
                        removed += 1
                    except OSError:
                        pass
                meta.pop(code, None)
        # 2. 孤儿文件（有文件无 meta 记录，且文件 mtime 超期）
        try:
            fns = os.listdir(CACHE_DIR)
        except OSError:
            fns = []
        for fn in fns:
            if not (fn.endswith('.csv') or fn.endswith('.csv.gz')):
                continue
            code = fn.split('.')[0]
            if code in meta:
                continue
            p = os.path.join(CACHE_DIR, fn)
            try:
                if now - os.path.getmtime(p) > _CACHE_MAX_AGE:
                    os.remove(p)
                    removed += 1
            except OSError:
                pass
        if removed:
            log.info(f"🧹 [缓存清理] 删除 {removed} 个过期 K线缓存（>7 天未更新）")
            _flush_meta_to_disk(meta)
            _invalidate_cache_stats()
        return removed
    except Exception as e:
        log.warning(f"✗ [缓存清理] 异常: {e}")
        return 0


def startup_cache_check():
    """T336（2026-11-05）：系统启动后的缓存自检（一次性）。

    逻辑（按用户要求）：
      1. 先判今天是否交易日（周末直接跳过）
      2. 取「缓存目标日期」= 上证最近交易日（收盘后才是当天）
      3. 扫全市场缓存：missing（无文件）/ corrupt（残缺）/ stale（末根 < 目标）/ ok
      4. missing + corrupt → **删除文件强制全量重建**（_fetch_and_cache_single 见 _existing=0 走完整历史）
      5. stale → **增量更新**（_fetch_and_cache_single 见 _existing>=500 只拉近 250 天）
      6. 全部最新 → 不动
    """
    _launched = {'v': False}   # T340：是否已起真正干活的 _run 线程（决定谁负责 set _startup_done）
    try:
        from ..services.selection_cache import (
            is_trading_day, get_latest_trading_day, cache_health, _cache_path,
        )
        if not is_trading_day():
            log.info("[启动检查] 今天非交易日（周末），跳过缓存更新")
            return
        stocks = _get_stock_list()
        if not stocks:
            log.warning("[启动检查] 股票池为空，跳过")
            return
        target = get_latest_trading_day()
        h = cache_health(stocks)
        c = h['counts']
        log.info(f"{LOG_BORDER}")
        log.info(f"▶ [启动检查] 缓存自检")
        log.info(f"  ├─ 今天: 交易日  目标交易日: {target or '未知'}")
        log.info(f"  ├─ 无缓存 {c['missing']} / 残缺 {c['corrupt']} / 落后 {c['stale']} / 最新 {c['ok']}")
        full_codes = list(h['missing']) + list(h['corrupt'])
        stale_codes = list(h['stale'])
        if not full_codes and not stale_codes:
            log.info(f"  └─ ✓ 缓存已是最新，无需更新")
            return
        # 缺失/残缺 → 删文件（强制 _fetch_and_cache_single 走完整历史）
        for code in full_codes:
            try:
                os.remove(_cache_path(code, compressed=False))
            except Exception:
                pass
        log.info(f"  ├─ 全量重建 {len(full_codes)} 只（已删残缺文件）")
        log.info(f"  └─ 增量更新 {len(stale_codes)} 只")

        _stop_flags['cache'] = False
        _cache_progress['done'] = 0
        _cache_progress['success'] = 0
        _cache_progress['total'] = len(full_codes) + len(stale_codes)

        def _run():
            mark_scan_thread()
            # T340：抢全局缓存锁 —— 抢不到说明别的缓存作业在跑，本次自检让位
            #   （原实现无条件开跑 → 与 _auto_cache_worker 并行，两条链路共踩 _stop_flags['cache']）
            if not _claim_cache_job('startup'):
                log.warning(f"  └─ [启动检查] 其它缓存作业（{_CACHE_JOB_OWNER.get('name') or '?'}）在运行，本次自检让位")
                _startup_done.set()
                return
            try:
                meta = _load_cache_meta()
                todo = full_codes + stale_codes
                # T339（2026-11-05）：**交互优先** —— 用户在用（45s 内有 /api/ 请求）就暂停，
                # 空闲才继续。串行 1 并发，不再起线程池。
                # 实测演进：6 并发 → kline 21.7s / favorites 45~60s 超时；2 并发 → 时好时坏（17.7s↔2.5s）；
                #           串行 → 0.5~3.3s。再加交互优先后，用户操作时后台完全让路。
                _done = 0
                _ok = 0
                for code in todo:
                    if _stop_flags.get('cache'):
                        break
                    # 等用户空闲（最多等到用户停手；期间每 60s 打一次日志）
                    _waited = 0
                    while not _system_idle():
                        if _stop_flags.get('cache'):
                            break
                        if _waited == 0:
                            log.info("  │  [启动检查] 检测到用户活跃，缓存暂停让路（空闲 45s 后继续）")
                        time.sleep(3)
                        _waited += 3
                        if _waited % 60 == 0:
                            log.info(f"  │  [启动检查] 用户活跃中，缓存已暂停 {_waited}s")
                    if _stop_flags.get('cache'):
                        break
                    _done += 1
                    _cache_progress['done'] = _done
                    try:
                        if _fetch_and_cache_single(str(code)):
                            _ok += 1
                            _cache_progress['success'] = _ok
                            meta[code] = {'updated': time.time(), 'name': ''}
                            _bump_cache_stats()
                        else:
                            # DM-845：停止信号 → 不写失败标记（同自动缓存 worker 的处理）
                            if _stop_flags.get('cache'):
                                break
                            # T341：失败（三源都无数据）也要落一条标记 → 4h 内不再重试，
                            #   否则每次启动都从这只重新啃，整体永远跑不完
                            # DM-844：updated 保留上次成功时间，尝试时间记 attempt（详见 _cache_state）
                            _p0 = meta.get(code) or {}
                            meta[code] = {'updated': _p0.get('updated', 0), 'name': '',
                                          'failed': True, 'attempt': time.time()}
                    except Exception as _e:
                        _p0 = meta.get(code) or {}
                        meta[code] = {'updated': _p0.get('updated', 0), 'name': '',
                                      'failed': True, 'attempt': time.time()}
                        log.error(f"  ✗ [启动检查] {code}: {_e}")
                    if _done % 50 == 0:
                        _save_cache_meta(meta)
                        log.info(f"  │  [启动检查] 进度 {_done}/{_cache_progress['total']}")
                    time.sleep(0.3)   # 每只之间留缝，给交互请求让 sina 连接
                _save_cache_meta(meta)
                log.info(f"✓ [启动检查] 完成：成功 {_ok}/{_cache_progress['total']} 只")
            finally:
                _invalidate_cache_stats()
                _stop_flags['cache'] = True
                _release_cache_job()
                _startup_done.set()   # 放行自动补缓存

        _launched['v'] = True
        threading.Thread(target=_run, daemon=True, name='startup-cache').start()
    except Exception as e:
        log.error(f"[启动检查] 异常: {str(e)[:120]}")
    finally:
        if not _launched['v']:
            _startup_done.set()   # 没起实际缓存任务（非交易日/已最新/异常）→ 立刻放行自动补缓存


def ensure_auto_cache():
    """幂等：首个请求触发后台智能缓存线程"""
    global _auto_cache_started, _startup_checked
    # T336：启动自检与 worker 各自幂等 —— 原实现共用一个 flag，前端首个请求先把 flag 置 True
    # 就会把启动检查整条跳过（实测日志只有 app.py 那行「已触发」，没有健康度统计）。
    if not _startup_checked:
        _startup_checked = True
        threading.Thread(target=startup_cache_check, daemon=True, name='startup-check').start()
    with _AUTO_CACHE_LOCK:
        if _auto_cache_started:
            return
        _auto_cache_started = True
        threading.Thread(target=_auto_cache_worker, daemon=True, name='auto-cache').start()

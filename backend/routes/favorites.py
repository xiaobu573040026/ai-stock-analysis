import sys
import os
import json
import logging
from datetime import datetime
from flask import Blueprint, jsonify, request

from ..database.connection import get_db

log = logging.getLogger('stock-app')

from ..services.stock_service import (get_realtime_data, get_realtime_batch, get_stock_info,
                                        data_trading_date as _data_trading_date)
from ..core.code_utils import _prefix_code   # T651：favorites/prices 的 codes 参数过滤
from ..services.swr_cache import SWRCache   # T264：不存在码负缓存（M113 单一真相源）

bp = Blueprint('favorites', __name__)

# ── T264：不存在码「负缓存」（DM-373「失败 vs 无数据」家族 · 性能面）──────────────
# 病灶（真链路实测，2026-10-18）：`GET /api/stock/detail/999999` 两次连续请求 26.4s / 18.6s，
# 同一错码反复查询反复满额打源 —— 三层数据缓存（realtime TTLCache / info / kline）**只缓存成功**，
# 「查无此股」这个结果没有任何一层记录下来 ⇒ 用户输错码、前端重试、agent 重入都要重付 5~26s。
#
# 关键裁定：**「源故障」不缓存，「确实不存在」才缓存**（雪崩期缓存失败会让自愈倒退）。
# 判据沿用 T263 洞察空态的两分口径（同源 `_stock_list_membership`）：
#   · 不在非空市场清单（data/stock_list.json，本地毫秒级）⇒ 确实不存在 → 负缓存 30s；
#   · 在清单但两源皆空 / 清单读失败或为空 ⇒ 源故障/无法判定 → **不写缓存**（下次重试）。
# 负缓存 TTL 取 30s（卡面 30~60s 下沿）：既让重复查询秒回，又保证「新上市 / 清单滞后」
# 这类边缘误判最多钉住 30 秒即自愈（`ttl == max_age` ⇒ 到期即阻塞重建，不返陈旧「查无此股」）。
_DETAIL_NEG_TTL = 30.0
_detail_neg_swr = SWRCache(ttl=_DETAIL_NEG_TTL, max_age=_DETAIL_NEG_TTL,
                           name='detail-neg', max_entries=128)

# T268：末根 K 线日探针的硬墙钟（秒）。取不到就回落市场交易日，**绝不**让「取一个日期」
# 变成 26s 的请求（旧 `get_history_kline` 全量三源链的最坏尾延迟 ≈ 30s）。
_DATE_PROBE_TIMEOUT = 6.0


def _stock_list_membership(pure):
    """股票代码「存在性」三态判定：True=在清单 / False=清单非空且确实不在 / None=无法判定。

    实现已提升到 `services.selection_cache.stock_list_membership`（T277）：
    分时三态（`get_intraday`）与本详情负缓存必须**同一判据**，否则同一代码在
    「详情说查无此股、分时说还没开盘」之间打架。此处仅保留原调用点（名字不变）。
    """
    from ..services.selection_cache import stock_list_membership
    return stock_list_membership(pure)


def _row_to_dict(row):
    """将 sqlite3.Row 转为前端期望的 dict 格式（字段名与原 JSON 保持一致）"""
    return {
        'code': row['symbol'],
        'name': row['name'] or '',
        'remark': row['notes'] or '',
        'group': row['group_name'] or '默认组',
        'added_time': row['added_at'] or '',
        'last_update': row['updated_at'] or '',
    }


def _zero_trade(q):
    """T276：本轮完全无成交（有价 ∧ open/high/low/volume/amount 全 0）。

    ⚠️ 这是**成本门的粗判**，不是「残值价」的最终判据 —— 最终判据在前端唯一真相源
    `utils/quoteState.js::isStaleQuote`（= isNoTrade ∧ 数据日 > 15 天），后端
    `market.py::_is_stale_quote` 与之同序同阈值。此处只用来决定「要不要读一次 CSV 取数据日」，
    判错只影响该行是否带 `data_date`（缺键 ⇒ 前端 false），不会误报。
    """
    try:
        if not (float(q.get('price') or 0) > 0):
            return False
        for k in ('open', 'high', 'low', 'volume', 'amount'):
            if k not in q:
                return False
            if float(q.get(k) or 0):
                return False
        return True
    except (TypeError, ValueError):
        return False


# T276rev：本地缓存缺失时的远端末根日**成本门**（每请求最多几行触网 / 单行超时秒数）。
#   本地无 CSV 的零成交股 = 换码旧码（430047）/ 退市新摘牌 —— 正是最需要「残值价」提示的样本；
#   只给它们补一次单源小载荷探针（`get_last_bar_date`，成功档 30s 记忆），其余行零网络。
_STALE_DATE_REMOTE_MAX = 3
_STALE_DATE_REMOTE_TIMEOUT = 2.0


def _remote_last_bar_date(code):
    """T276rev：本地无 CSV 时远端取「末根 K 线日」（单源小载荷，非三源全量 K 线）。

    真链路实测（2026-10-19）：430047（北交所旧码，本地 `stock_cache/430047.csv` 已被换码清理）
    在 `favorites/prices` 里 `data_date=''`（本地读不到）⇒ 前端 `isStaleQuote` 恒 false ⇒
    自选列表仍写「尚无成交」，而详情页（`_stock_data_date` 有远端回退）已写「残值价 2025-09-30」
    —— T276 要收口的「同一只股两页口径打架」在本地无缓存的样本上仍然成立。

    ⚠️ 取不到（源故障 / 超时）一律返回 ''，**不写负缓存**（DM-373 口径：失败不许被钉住）；
    成功结果由 `get_last_bar_date` 内部按 30s 记忆，重复刷新零成本。
    """
    try:
        from ..services.stock_service import get_last_bar_date
        return get_last_bar_date(code, timeout=_STALE_DATE_REMOTE_TIMEOUT) or ''
    except Exception as e:  # noqa: BLE001
        log.warning(f"[FavoritesAPI]   ↳ 远端末根日探针失败 {code}: {e}")
        return ''


def _local_last_bar_date(code):
    """M94：读本地 stock_cache/{纯代码}.csv 末根 K 线的日期（毫秒级·不触网）。

    用于个股「数据所属日」的**个股口径**（停牌 / 未开盘时 = 该股最后有成交的交易日）。
    与 M58 的 monitor 数据日同源思路（数据日 = 实际用到的 bar 日），但此处不起分析、只读磁盘
    缓存末行，避免给 detail 引入一次网络 K 线拉取。读不到 / 空 / 无日期列 → 返回 ''。
    缓存列约 19 列（time,open,high,low,close,volume,…），日期列名为 `time`（旧缓存或为 `date`）。
    """
    try:
        import pandas as pd
        pure = code.replace('sh', '').replace('sz', '').replace('bj', '').replace('.', '').strip()
        if not pure:
            return ''
        cache_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'data', 'stock_cache')
        path = os.path.join(cache_dir, f'{pure}.csv')
        if not os.path.exists(path):
            return ''
        df = pd.read_csv(path, encoding='utf-8')
        if df is None or df.empty:
            return ''
        col = 'time' if 'time' in df.columns else ('date' if 'date' in df.columns else None)
        if not col:
            return ''
        return str(df[col].iloc[-1])[:10]
    except Exception as e:
        log.warning(f"[FavoritesAPI]   ↳ 本地K线末根读取失败 {code}: {e}")
        return ''


def _stock_data_date(code, realtime=None, network_fallback=True):
    """M94：个股「数据所属日」—— 该股行情数据实际截止的交易日（**非**市场交易日）。

    M93 裁决②：`/api/stock/detail` 原先无 `data_date`，唯一时间戳 `realtime.time` 是**抓取时刻**
    （停牌股 002388 实测显示 10-13 12:05，而停牌于 09-30）⇒ 用户误以为「刚更新」。补此字段：
      · 有成交（realtime.volume > 0）→ 该股当日有 bar ⇒ = data_trading_date()（市场交易日）；
      · 无成交（停牌 / 未开盘 / 源缺）→ = 本地缓存末根 K 线日（停牌前 / 上一交易日）；
      · 缓存亦读不到 → 回落 data_trading_date()。

    T264：`network_fallback=False` 时**跳过** `get_history_kline` 网络兜底（见下方注释）——
    调用方已判定「该代码不在市场清单且实时行情为空」时，那条多源 K 线链（实测 16~23s）纯属白打。
    """
    try:
        if realtime and (realtime.get('volume') or 0) > 0:
            return _data_trading_date()
    except Exception:
        pass
    local = _local_last_bar_date(code)
    if local:
        return local
    # T256：本地缓存缺失（北交所 43/83 旧码已换 920 新码 / 退市 / 新上市）时，回退到
    #   **远端末根 K 线日**，而非 _data_trading_date()（市场交易日 = 今天）。
    #   实测 430047（北交所旧码，已换 920047）：缓存文件不存在、kline 末根 2025-09-30，
    #   原实现回落「今天」⇒ 前端 detailStale=isStaleKlineDate(data_date) 恒 false、
    #   「数据已停更」披露条永不触发，详情看板把换码残留实时价（8.17，成交额 0）当「今天」渲染。
    #
    # T264：该回退是**唯一**会给 detail 引入远端请求的路径，故调用方在 `_in_list is False` 时
    #   传 network_fallback=False 直接跳过；此时 data_date 由调用方在「查无此股」分支置 ''。
    #
    # T268：远端回退从 `get_history_kline(code)`（全量三源链）换成 `get_last_bar_date(code)`
    #   （单源小载荷探针）。**口径不变、成本差两个数量级**：
    #     · 只要「末根 bar 在哪一天」⇒ 与复权无关 ⇒ 单源足够；只要最后 1 根 ⇒ datalen=5；
    #     · 旧链单源最坏 3×10s 重试 + 等腾讯 grace + 与批量刷新抢同一个 6 worker 池
    #       ⇒ 真链路首查 430047 **26.2s** / 830799 10.5s；探针实测 2.56s / 0.68s；
    #     · 探针取不到（源故障）仍回落市场交易日，与旧实现「读不到才回落」的语义一致。
    if not network_fallback:
        return _data_trading_date()
    try:
        from ..services.stock_service import get_last_bar_date
        remote = get_last_bar_date(code, timeout=_DATE_PROBE_TIMEOUT)
        if remote:
            return remote
    except Exception as e:
        log.warning(f"[FavoritesAPI]   ↳ 末根K线日探针失败 {code}: {type(e).__name__}")
    return _data_trading_date()


def load_favorites():
    """从 SQLite 读取自选列表，返回与原 JSON 格式一致的 list[dict]"""
    try:
        with get_db() as db:
            rows = db.execute('SELECT symbol, name, group_name, notes, added_at, updated_at FROM favorites ORDER BY id').fetchall()
            return [_row_to_dict(r) for r in rows]
    except Exception as e:
        log.warning(f"[FavoritesAPI] 读取自选失败: {e}")
        return []


def _clean_str(v, default=''):
    """DM-079：非字符串字段统一回退（原 dict/list 传 .strip() 抛 AttributeError → 500）"""
    return v.strip() if isinstance(v, str) else default


def _normalize_code(code):
    """DM-115: 归一化股票代码——与 add 接口保持一致（600519 → sh600519）。
    原 group/remove 接口不归一化：前端传裸代码查不到记录（'股票不存在'/假删除成功）。

    2026-10-09（待办 T-5）：加格式校验。原实现是 `startswith` 链，无长度限制——
    实测提交 5000 个 '6' 会补成 `sh6666…` 并成功落库（返回 200），产生无法删除的
    脏数据。现在统一复用 core.code_utils._valid_code（`re.fullmatch(r'(sh|sz|bj)?\\d{6}')`），
    非法一律返回 ''，调用方据此回 400。
    """
    code = _clean_str(code)
    if not code:
        return ''
    if code.startswith(('sh', 'sz', 'bj')):
        normalized = code
    elif code.startswith('6'):
        normalized = f'sh{code}'
    elif code.startswith(('0', '3')):
        normalized = f'sz{code}'
    # DM-122：920 为北交所新代码段（4x/8x 是传统段），漏判会导致裸码查库失败
    elif code.startswith(('4', '8', '920')):
        normalized = f'bj{code}'
    else:
        return ''
    # 长度与字符集校验：_valid_code 用 fullmatch，超长/含非法字符一律不通过
    from ..core.code_utils import _valid_code
    return normalized if _valid_code(normalized) else ''


@bp.route('/api/favorites')
def api_favorites_get():
    favs = load_favorites()
    log.info(f"[FavoritesAPI] ── 获取自选列表 ── {len(favs)} 只股票")
    return jsonify({'favorites': favs})


@bp.route('/api/favorites/add', methods=['POST'])
def api_favorites_add():
    body = request.json or {}
    raw_code = _clean_str(body.get('code'))
    name = _clean_str(body.get('name'))
    remark = _clean_str(body.get('remark'))
    group = _clean_str(body.get('group')) or '默认组'
    log.info(f"[FavoritesAPI] ── 添加自选 ── code={str(raw_code)[:20]} name={name} group={group}")
    if not raw_code:
        return jsonify({'error': '缺少股票代码'}), 400
    # 待办 T-5：统一走 _normalize_code（内含 _valid_code 格式+长度校验）。
    # 原为内联 startswith 链，实测 '6'*5000 可通过并落库。
    code = _normalize_code(raw_code)
    if not code:
        return jsonify({'error': f'无效的股票代码: {str(raw_code)[:20]}'}), 400
    with get_db() as db:
        existing = db.execute('SELECT id FROM favorites WHERE symbol = ?', (code,)).fetchone()
        if existing:
            log.warning(f"[FavoritesAPI]   ↳ ✗ 股票已存在: {code}")
            return jsonify({'error': '该股票已在自选列表中'}), 409
        if not name:
            data = get_realtime_data(code)
            if data and data.get('name'): name = data['name']
        if not name:
            return jsonify({'error': f'未找到股票 {code}，请确认代码'}), 404
        now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        # DM-121：INSERT OR IGNORE 并发兜底——原 check-then-insert，并发 add 同码都过 SELECT 后撞 UNIQUE(symbol) → 500
        db.execute(
            'INSERT OR IGNORE INTO favorites (symbol, name, group_name, notes, added_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)',
            (code, name, group, remark, now, '')
        )
        if db.execute('SELECT changes()').fetchone()[0] == 0:
            log.warning(f"[FavoritesAPI]   ↳ ✗ 股票已存在: {code}")
            return jsonify({'error': '该股票已在自选列表中'}), 409
        db.commit()
    log.info(f"[FavoritesAPI]   ↳ ✓ 添加成功: {code} {name}")
    return jsonify({'message': '添加成功'})


@bp.route('/api/favorites/remove', methods=['POST'])
def api_favorites_remove():
    body = request.json or {}
    raw_code = _clean_str(body.get('code'))
    if not raw_code:
        return jsonify({'error': '缺少股票代码'}), 400
    # 待办 T-5：_normalize_code 现在对非法格式也返回 ''，需与「缺少」区分
    code = _normalize_code(raw_code)
    if not code:
        return jsonify({'error': f'无效的股票代码: {str(raw_code)[:20]}'}), 400
    log.info(f"[FavoritesAPI] ── 删除自选 ── code={code}")
    with get_db() as db:
        cur = db.execute('DELETE FROM favorites WHERE symbol = ?', (code,))
        db.commit()
        if cur.rowcount == 0:
            log.warning(f"[FavoritesAPI]   ↳ ✗ 股票不存在: {code}")
            return jsonify({'error': '该股票不在自选列表中'}), 404
    log.info(f"[FavoritesAPI]   ↳ ✓ 删除成功")
    return jsonify({'message': '删除成功'})


@bp.route('/api/favorites/group', methods=['POST'])
def api_favorites_group():
    """设置股票分组（body: {code, group}）"""
    body = request.json or {}
    code = _normalize_code(body.get('code'))  # DM-115: 归一化（与 add 一致）
    group = _clean_str(body.get('group')) or '默认组'
    with get_db() as db:
        row = db.execute('SELECT id FROM favorites WHERE symbol = ?', (code,)).fetchone()
        if not row:
            return jsonify({'error': '股票不存在'}), 404
        db.execute('UPDATE favorites SET group_name = ?, updated_at = ? WHERE symbol = ?',
                   (group, datetime.now().strftime('%Y-%m-%d %H:%M:%S'), code))
        db.commit()
    return jsonify({'message': '分组已更新'})


@bp.route('/api/favorites/prices')
def api_favorites_prices():
    favs = load_favorites()
    log.info(f"[FavoritesAPI] ── 刷新价格 ── {len(favs)} 只股票")
    # ── T651：MCP `favorites_prices(codes=...)` 契约修复 ─────────────────────────
    # 病灶（真链路实测 2026-11-05）：MCP 工具参数文档承诺「codes 逗号分隔；留空=全部自选股」
    # 且确实传参，但本端点从未读 request.args —— 传 3 只也返回全部自选（实测 3→31 只）；
    # 且请求的代码若不在自选里会**静默缺失**（AI agent 问 A/B 的价，拿到一堆无关票还找不到 A/B）。
    # 修法：codes 非空 ⇒ 按请求集合出数（不在自选里的代码照常出，本就是「批量查价」应有语义）；
    # 留空 ⇒ 维持全量自选（前端 FavoritesView 无参调用，口径零变化）。
    req_codes = [c.strip() for c in (request.args.get('codes') or '').split(',') if c.strip()]
    if req_codes:
        codes_list = []
        for c in req_codes:
            fc = _prefix_code(c)
            if fc not in codes_list:
                codes_list.append(fc)
        log.info(f"[FavoritesAPI]   ↳ codes 过滤: 请求 {len(codes_list)} 只（自选共 {len(favs)} 只）")
    else:
        codes_list = [f['code'] for f in favs]
    prices = {}
    indices = {}
    # 行业映射（industry_cache 7天缓存，秒级）
    try:
        from ..services import industry_cache
        ind_map = industry_cache.get_industry_map() or {}
    except Exception:
        ind_map = {}
    index_codes = ['sh000001', 'sz399001', 'sz399006']
    all_codes = index_codes + codes_list
    try:
        batch = get_realtime_batch(all_codes) or {}
    except Exception as e:
        log.error(f"[FavoritesAPI]   ↳ 批量行情失败: {e}")
        batch = {}
    for code in index_codes:
        data = batch.get(code)
        if not data:
            try:
                data = get_realtime_data(code)
            except Exception as e:
                log.error(f"[FavoritesAPI]   ↳ 获取指数失败 {code}: {e}")
        if data:
            indices[code] = {'price': data.get('price', 0), 'change': data.get('change', 0),
                             'changePercent': data.get('changePercent', 0), 'name': data.get('name', '')}
    # DM-120：批量行情失败后的单只兜底改并发——原串行 get_realtime_data（每只含超时重试），
    # 批量整体失败时数十只自选可阻塞请求线程数分钟；并发 8 线程 + 15s 兜底
    _miss_codes = [c for c in codes_list if not batch.get(c)]
    _miss_data = {}
    if _miss_codes:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        _pool = ThreadPoolExecutor(max_workers=8)
        try:
            _futs = {_pool.submit(get_realtime_data, c): c for c in _miss_codes}
            for _f in as_completed(_futs, timeout=15):
                try:
                    _d = _f.result()
                    if _d:
                        _miss_data[_futs[_f]] = _d
                except Exception:
                    continue
        except TimeoutError:
            log.warning(f"[FavoritesAPI]   ↳ 兜底行情超时（15s），{len(_miss_codes)} 只未全部完成")
        finally:
            _pool.shutdown(wait=False)
    # T276rev：本次请求还允许几行做「远端末根日」探针（本地无 CSV 的零成交股才用得上）
    _remote_budget = _STALE_DATE_REMOTE_MAX
    for code in codes_list:
        try:
            data = batch.get(code) or _miss_data.get(code)
            if data:
                p = {
                    'price': data.get('price', 0),
                    'change': data.get('change', 0),
                    'changePercent': data.get('changePercent', 0),
                    'name': data.get('name', ''),
                    'open': data.get('open', 0),
                    'high': data.get('high', 0),
                    'low': data.get('low', 0),
                    'volume': data.get('volume', 0),
                    'amount': data.get('amount', 0),
                    'prev_close': data.get('prev_close', 0),
                    'time': data.get('time', ''),
                    # T270：批量行情**源里有** turnover / volume_ratio（腾讯批量
                    # `_parse_tencent_line` 的 38 / 49 号字段），原实现把 turnover 硬编码 0、
                    # volume_ratio 直接丢弃 ⇒ 自选列表与 MCP `favorites_prices` 对**每一只票**
                    # 都报「换手率 0%」，AI agent 会读成「全日无成交」。
                    # 改为**透传 + 缺值 None**：0 只表示真实 0，取不到不写 0（T265/T246 同口径）。
                    'market_cap': data.get('market_cap'),
                    'industry': '',
                    'turnover': data.get('turnover'),
                    'volume_ratio': data.get('volume_ratio'),
                }
                # T237：退市股（名称以「退」结尾，A股退市整理期/终止上市命名规则）列表「市值」列归 0 ——
                # 与详情估值卡（T236 `valText` → '--'）、T235 后端 `_fetch_stock_info` 市值归 0 同口径；
                # 不归 0 会显腾讯残留快照（实测「天龙退」rt_market_cap=2400 万），与「已退市无市值」自相矛盾。
                # 复用 detail 的 delisted 判据（`_det_name.rstrip().endswith('退')`），仅影响市值字段。
                if str(p['name']).rstrip().endswith('退'):
                    p['market_cap'] = 0
                # T276：零成交股才下发「个股数据日」—— 前端据此判「残值价」
                # （`quoteState.js::isStaleQuote` = isNoTrade ∧ 数据日 > 15 天）：
                #   同一只退市股在洞察页写「残值价」、自选列表却只写「尚无成交」，
                #   用户不知道哪个可信。
                # 只对零成交股读 CSV：正常成交股每次刷新都给 31 只票读末根 = 白白 IO，
                #   且它们的 `_local_last_bar_date` 恒等于今天（前端判据自动 false）。
                # 缺本地缓存（换码旧码 / 已清理的退市股）→ 远端单源探针补一次（成本门限 3 行）：
                #   不补的话这些行 `data_date=''`，前端判据恒 false ⇒ 列表「尚无成交」、
                #   详情「残值价」，同一只股两页口径又打架（本轮真链路实证 430047）。
                if _zero_trade(p):
                    _dd = _local_last_bar_date(code)
                    if not _dd and _remote_budget > 0:
                        _remote_budget -= 1
                        _dd = _remote_last_bar_date(code)
                    p['data_date'] = _dd
                pure = code[2:] if code[:2] in ('sh', 'sz', 'bj') else code
                ind = ind_map.get(pure) if ind_map else None
                p['industry'] = (ind or {}).get('industry') or ''
                prices[code] = p
        except Exception as e:
            log.error(f"[FavoritesAPI]   ↳ 获取价格失败 {code}: {e}")
    log.info(f"[FavoritesAPI]   ↳ ✓ 价格刷新完成: {len(prices)} 只股票, {len(indices)} 个指数")
    # 2026-10-09（MCP 巡检）：补顶层时间字段。原本只有每只股票的条目级 `time`（数据源给的
    # 行情时刻），响应级没有汇总时间——前端/MCP 想显示「这批价格是什么时候刷的」取不到。
    # updated=服务端刷新时刻；data_date=数据所属交易日（与其他 market 接口口径统一）。
    return jsonify({'prices': prices, 'indices': indices,
                    'updated': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                    'data_date': _data_trading_date()})


@bp.route('/api/stock/detail/<code>')
def api_stock_detail(code):
    """获取股票详细信息"""
    from ..core.code_utils import _valid_code, _pure_code
    if not _valid_code(code):  # DM-126：code 格式校验（favorites 蓝图此前无校验，脏 code 直接进数据源/缓存路径）
        log.warning(f"[FavoritesAPI]   ↳ ✗ 非法股票代码: {code}")
        return jsonify({'error': '无效的股票代码格式'}), 400
    _pure = _pure_code(code)
    # T264：负缓存命中（同一错码 30s 内重复查询 ⇒ 秒回，不再 5~26s 满额打源）
    _neg = _detail_neg_swr.peek(_pure)
    if _neg is not None:
        _neg_age = _detail_neg_swr.age(_pure)
        if _neg_age is not None and _neg_age < _DETAIL_NEG_TTL:
            log.info(f"[FavoritesAPI] ── 股票详情（负缓存命中 {_neg_age:.1f}s）code={code}")
            _hit = dict(_neg)
            _hit['negative_cached'] = True
            return jsonify(_hit)
    log.info(f"[FavoritesAPI] ── 获取股票详情 ── code={code}")
    # 2026-10-09（MCP 巡检发现）：原实现 realtime 取不到时静默返回 null，
    # 调用方无法区分「数据源故障/被限流」与「股票正常但无行情」——
    # 实测 MCP 调用遇到过 realtime=null 而 HTTP 200 的情况（日志里该次缺
    # 「↳ 实时行情」记录，说明 get_realtime_data 返回了空）。
    # 补 realtime_error / basic_info_error 两个字段说明失败原因，保持 200（不改变既有契约）。
    result = {'realtime': None, 'basic_info': {}, 'realtime_error': None, 'basic_info_error': None,
              'data_date': None}

    # 实时行情
    try:
        data = get_realtime_data(code)
        if data:
            result['realtime'] = data
            log.info(f"[FavoritesAPI]   ↳ 实时行情: {data.get('name', '?')} {data.get('price', 0)}")
        else:
            result['realtime_error'] = '实时行情数据源未返回数据（可能被限流或源端波动），可稍后重试'
            log.warning(f"[FavoritesAPI]   ↳ ✗ 实时行情为空: {code}")
    except Exception as e:
        result['realtime_error'] = f'实时行情获取异常: {type(e).__name__}'
        log.error(f"[FavoritesAPI]   ↳ 获取实时数据失败: {e}")

    # M94：补「数据所属日」——个股口径（末根 bar 日），非市场日。停牌/未开盘标的
    #   不再让 realtime.time（抓取时刻）冒充行情所属日（M93 裁决②）。须在 realtime 之后算。
    # T264：存在性三态**惰性**求值——仅在实时行情为空时才读清单（正常路径零额外开销）；
    #   `_in_list is False` ⇒ 该代码不在市场清单且行情为空，K 线网络兜底必然全空，直接跳过（省 16~23s）。
    _in_list = None
    if not result.get('realtime'):
        _in_list = _stock_list_membership(_pure)
    result['data_date'] = _stock_data_date(code, result.get('realtime'),
                                           network_fallback=(_in_list is not False))

    # 基本信息
    try:
        info = get_stock_info(code)
        if info:
            result['basic_info'] = info
            log.info(f"[FavoritesAPI]   ↳ 基本信息: {len(info)} 个字段")
        else:
            result['basic_info_error'] = '基本信息数据源未返回数据，可稍后重试'
            log.warning(f"[FavoritesAPI]   ↳ ✗ 基本信息为空: {code}")
    except Exception as e:
        result['basic_info_error'] = f'基本信息获取异常: {type(e).__name__}'
        log.error(f"[FavoritesAPI]   ↳ 获取基本信息失败: {e}")

    # 退市标记：名称以「退」结尾（A股退市整理期/终止上市命名规则，如「天龙退」）。
    # 供调用方区分「已退市」与「正常无数据」——退市股详情不再「总股本 0 + 总市值残留」自相矛盾，
    # 前端据此给「已退市」提示而非把 0 股本/残留市值当正常数据渲染。
    _det_name = ''
    if result.get('realtime'):
        _det_name = result['realtime'].get('name', '') or ''
    if not _det_name and result.get('basic_info'):
        _det_name = result['basic_info'].get('股票简称', '') or result['basic_info'].get('name', '') or ''
    result['delisted'] = bool(_det_name) and str(_det_name).rstrip().endswith('退')

    # ── T264：不存在码负缓存（收口口径见模块顶部注释）──────────────────────────────
    # 「查无此股」= 两源皆空 ∧ 清单非空且确实不含该码；三种例外一律**不写缓存**：
    #   ① 在清单但两源皆空（源故障，须重试自愈）；② 清单读失败/为空（无法判定）；③ 有任一行情。
    _not_found = bool((not result.get('realtime')) and (not result.get('basic_info'))
                      and (_in_list is False))
    result['code_not_found'] = _not_found
    result['negative_cached'] = False   # 本次是**实查**结果（命中负缓存的那条分支返回 True）
    if _not_found:
        # 空态不标数据日（与 T263 洞察空态同口径：留着「最近交易日」= 暗示「这是今天的分析」）
        result['data_date'] = ''
        _nf_msg = '未找到该代码对应的标的，请核对代码是否正确'
        result['realtime_error'] = _nf_msg
        result['basic_info_error'] = _nf_msg
        try:
            _detail_neg_swr.put(_pure, dict(result), ttl=_DETAIL_NEG_TTL)
            log.info(f"[FavoritesAPI]   ↳ 负缓存写入 {_pure}（TTL {_DETAIL_NEG_TTL:.0f}s，查无此股）")
        except Exception as e:      # 缓存故障不应影响响应体（可逆降级为「每次都实查」）
            log.warning(f"[FavoritesAPI]   ↳ 负缓存写入失败 {_pure}: {e}")
    log.info(f"[FavoritesAPI]   ↳ ✓ 详情获取完成")
    return jsonify(result)


# ── T302（2026-10-26）自选股「异动雷达」：扫描每只自选股的历史信号 ──
_SIG_RESULT_CACHE = {}      # {code: (ts, sigs)}  T334：结果缓存 60s
_SIG_RESULT_TTL = 60.0
# T672：陈旧可服务窗口 + 后台刷新标记。
# 病灶（2026-11-06 实测）：TTL 60s 到期后下一次请求走同步冷扫（31 只 × 实时 K 线 ≈ 8.8s），
#   而前端 `timeout: 8000` ⇒ 超时丢弃 ⇒ `signalCount=0` ⇒ 异动悬浮球被 v-if 隐藏（用户「看不到异动」）。
# 修法：TTL 内直接返回；TTL~30min 返回旧值并**后台刷新**（SWR）；>30min 才当冷启动重扫。
_SIG_STALE_MAX = 1800.0
_SIG_REFRESHING = set()
# T673：CSV 兜底的**数据新鲜度门槛**。原实现只要能读到 CSV 就算信号，
#   哪怕文件停在 10 天前（T334 注释里记过「最后更新 10-30」），也会被当成「今日异动」展示。
#   超过该天数直接放弃兜底（宁可无信号，也不给过期结论）。
_SIG_CSV_MAX_DAYS = 10


def _signals_from_rows(_rows):
    """从 [(close, vol)] 尾部序列算异动信号（原 _scan_signals 计算段原样搬入）。

    信号体系（level: risk=风险/机会下跌，opp=机会/上涨，info=技术参考）：
      · new_low_20/60   20/60 日新低（risk）
      · new_high_20/60  20/60 日新高（opp）
      · streak_up/down  N 连涨 / N 连跌（opp / risk）
      · vol_up / vol_shrink  放量上涨 / 缩量下跌
      · z_up / z_down   Z-Score 相对自身波动的异常
    """
    if len(_rows) < 20:
        return []
    _rows = _rows[-120:]
    closes = [r[0] for r in _rows]
    vols = [r[1] for r in _rows]
    sig = []
    last = closes[-1]
    lo20, hi20 = min(closes[-20:]), max(closes[-20:])
    if last <= lo20:
        sig.append({'type': 'new_low_20', 'level': 'risk', 'text': '20日新低'})
    if last >= hi20:
        sig.append({'type': 'new_high_20', 'level': 'opp', 'text': '20日新高'})
    if len(closes) >= 60:
        lo60, hi60 = min(closes[-60:]), max(closes[-60:])
        if last <= lo60:
            sig.append({'type': 'new_low_60', 'level': 'risk', 'text': '60日新低'})
        if last >= hi60:
            sig.append({'type': 'new_high_60', 'level': 'opp', 'text': '60日新高'})
    n_up = 0
    for i in range(len(closes) - 1, 0, -1):
        if closes[i] > closes[i - 1]:
            n_up += 1
        else:
            break
    n_dn = 0
    for i in range(len(closes) - 1, 0, -1):
        if closes[i] < closes[i - 1]:
            n_dn += 1
        else:
            break
    if n_up >= 3:
        sig.append({'type': 'streak_up', 'level': 'opp', 'text': f'{n_up}连涨'})
    if n_dn >= 3:
        sig.append({'type': 'streak_down', 'level': 'risk', 'text': f'{n_dn}连跌'})
    if len(closes) >= 25:
        v_base = sum(vols[-25:-5]) / 20
        if v_base > 0:
            ratio = (sum(vols[-5:]) / 5) / v_base
            chg = closes[-1] / closes[-2] - 1 if len(closes) >= 2 else 0
            if ratio > 2.0 and chg > 0:
                sig.append({'type': 'vol_up', 'level': 'opp', 'text': '放量上涨'})
            if ratio < 0.5 and chg < 0:
                sig.append({'type': 'vol_shrink', 'level': 'risk', 'text': '缩量下跌'})
    # Z-Score 异动检测（开源共识：Real-Time-Stock-Alert / Price-Watch / Market-Anomaly 均用）
    #   z = (今日涨跌幅 - 近20日均涨跌幅) / 近20日涨跌幅标准差，|z|>2 即「相对该股自身」的异常
    #   比固定阈值更准：波动大的股跌 3% 是常态不报，波动小的股跌 2% 就是异常。
    if len(closes) >= 22:
        rets = [closes[i] / closes[i - 1] - 1 for i in range(len(closes) - 20, len(closes))]
        mean = sum(rets) / len(rets)
        std = (sum((r - mean) ** 2 for r in rets) / len(rets)) ** 0.5
        if std > 0:
            z = (rets[-1] - mean) / std
            if z > 2.0:
                sig.append({'type': 'z_up', 'level': 'opp', 'text': '异动大涨'})
            if z < -2.0:
                sig.append({'type': 'z_down', 'level': 'risk', 'text': '异动大跌'})
    return sig      # T334b：切片时丢了这行 → 函数返回 None → 接口判为「无信号」（实测 hit=0 全空）


def _scan_signals(code):
    """扫描单只自选股异动信号。

    T334（2026-11-05）：改为「实时 K 线优先」——原实现只读 data/stock_cache/*.csv
    （回测缓存，最后更新 2026-10-30），用户看到的是 6 天前的信号。
    实时源走 get_history_kline（sina_qfq 前复权 + 5min 缓存）；失败/数据不足才退回 CSV。
    """
    pure = str(code or '').replace('sh', '').replace('sz', '').replace('bj', '').replace('.', '').strip()
    if not pure:
        return []
    # ── 1) 实时 K 线（sina_qfq + 5min 缓存）──
    try:
        from ..services.stock_service import get_history_kline
        df = get_history_kline(code, ktype='day')
        if df is not None and len(df) >= 20:
            try:
                rows = [(float(c), float(v)) for c, v in zip(df['close'].tail(120), df['volume'].tail(120))]
            except Exception:
                rows = [(float(c), 0.0) for c in df['close'].tail(120)]
            return _signals_from_rows(rows)
    except Exception as e:
        log.debug(f"[FavoritesAPI] 异动 {pure} 实时源失败({str(e)[:50]}) → 退回 CSV")
    # ── 2) 本地 CSV 兜底（不触网）──
    cache_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'data', 'stock_cache')
    path = os.path.join(cache_dir, f'{pure}.csv')
    if not os.path.exists(path):
        return []
    try:
        _size = os.path.getsize(path)
        _blk = min(_size, 32768)
        with open(path, 'rb') as _fh:
            _fh.seek(_size - _blk)
            _raw = _fh.read().decode('utf-8', 'replace')
        _rows = []
        _last_dt = ''
        for _ln in _raw.splitlines():
            _p = _ln.split(',')
            if len(_p) < 6 or _p[0] in ('time', 'date'):
                continue
            try:
                _rows.append((float(_p[4]), float(_p[5])))
                _last_dt = str(_p[0])[:10]
            except (ValueError, IndexError):
                continue
        # T673：陈旧 CSV 不产生信号（否则会把多日前的走势当成今日异动）
        if _last_dt:
            try:
                from datetime import date as _date
                _y, _m, _d = (int(x) for x in _last_dt.split('-'))
                _age = (_date.today() - _date(_y, _m, _d)).days
                if _age > _SIG_CSV_MAX_DAYS:
                    log.info(f"[FavoritesAPI] 异动 {pure}: CSV 停留 {_age} 天前（>{_SIG_CSV_MAX_DAYS}天），放弃兜底")
                    return []
            except Exception:
                pass
        return _signals_from_rows(_rows)
    except Exception as e:
        log.warning(f"[FavoritesAPI] 信号扫描失败 {pure}: {e}")
        return []


def _refresh_signals_async(items):
    """T672：后台刷新陈旧信号（不阻塞请求）。同一 code 已在刷新中则跳过。"""
    import threading as _th
    from concurrent.futures import ThreadPoolExecutor, as_completed

    todo = [(c, n) for c, n in items if c not in _SIG_REFRESHING]
    if not todo:
        return
    for c, _ in todo:
        _SIG_REFRESHING.add(c)

    def _run():
        import time as _t   # T672：模块级没有 time，后台线程不能用路由内的局部 `_time`
        pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix='fav-sig-bg')
        try:
            futs = {pool.submit(_scan_signals, c): (c, nm) for c, nm in todo}
            for fut in as_completed(futs, timeout=90):
                code, _nm = futs[fut]
                try:
                    sigs = fut.result()
                except Exception:
                    sigs = []
                _SIG_RESULT_CACHE[code] = (_t.time(), sigs)
        except Exception as e:
            log.warning(f"[FavoritesAPI] 异动后台刷新异常: {type(e).__name__}: {e}")
        finally:
            for c, _ in todo:
                _SIG_REFRESHING.discard(c)
            pool.shutdown(wait=False)

    _th.Thread(target=_run, daemon=True, name='fav-sig-bg').start()


@bp.route('/api/favorites/signals', methods=['GET'])
def api_favorites_signals():
    """自选股异动信号扫描：一次扫全部自选股的历史信号（读本地 CSV，毫秒级）。"""
    import time as _time
    from concurrent.futures import ThreadPoolExecutor, as_completed
    favs = load_favorites()
    out = {}
    _now = _time.time()
    _todo, _bg = [], []
    for f in favs:
        code = f.get('code') or ''
        if not code:
            continue
        hit = _SIG_RESULT_CACHE.get(code)
        if hit:
            _age = _now - hit[0]
            if hit[1]:
                out[code] = {'name': f.get('name') or '', 'signals': hit[1]}
            if _age < _SIG_RESULT_TTL:
                continue                       # 新鲜：直接用
            if _age < _SIG_STALE_MAX:
                _bg.append((code, f.get('name') or ''))   # 陈旧但可服务：先给旧的，后台刷新
                continue
        _todo.append((code, f.get('name') or ''))
    if _bg:
        _refresh_signals_async(_bg)

    if _todo:
        _pool = ThreadPoolExecutor(max_workers=12, thread_name_prefix='fav-sig')
        try:
            futs = {_pool.submit(_scan_signals, c): (c, nm) for c, nm in _todo}
            for fut in as_completed(futs, timeout=45):
                code, nm = futs[fut]
                try:
                    sigs = fut.result()
                except Exception:
                    sigs = []
                _SIG_RESULT_CACHE[code] = (_time.time(), sigs)
                if sigs:
                    out[code] = {'name': nm, 'signals': sigs}
        finally:
            _pool.shutdown(wait=False)

    total = sum(len(v['signals']) for v in out.values())
    # T334：数据截止日（前端可提示「数据截至 X」）
    _dd = ''
    try:
        from ..services.stock_service import get_history_kline
        for f in favs:
            _df0 = get_history_kline(f.get('code') or '', ktype='day')
            if _df0 is not None and len(_df0):
                _dd = str(_df0['date'].iloc[-1])[:10]
                break
    except Exception:
        _dd = ''
    log.info(f"[FavoritesAPI] 异动扫描：{len(favs)} 只自选，{len(out)} 只有信号，共 {total} 条（数据截至 {_dd or '?'}）")
    return jsonify({'stocks': out, 'hit': len(out), 'signal_count': total,
                    'data_date': _dd, 'stale': bool(_bg)})

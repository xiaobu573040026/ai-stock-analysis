# -*- coding: utf-8 -*-
import sys
import os
import json
import time
import logging
import threading
import urllib.request
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from flask import Blueprint, jsonify, request, current_app

# 2026-10-09（MCP 巡检）：给市场接口补 data_date —— 原只有 updated（服务端刷新时刻），
# 凌晨请求会显示 02:20，看着像"凌晨有行情"。data_date 明确数据所属交易日。
from ..services.stock_service import data_trading_date as _data_trading_date
from ..core.code_utils import _valid_code
from ..cache import CountedDict  # M48：给裸 dict 缓存补命中/未命中计数（零侵入）
from ..services.swr_cache import SWRCache  # T205：indices/sectors 冷路径进程级 single-flight（M113 单一真相源）

log = logging.getLogger('stock-app')

PARENT_DIR = os.path.join(os.path.dirname(__file__), '..', '..')

STOCK_LIST_FILE = os.path.join(PARENT_DIR, 'stock_list.json')

bp = Blueprint('market', __name__)

# DM-122：行情源（新浪/腾讯/东财）均为境内站点，不应经系统代理。
# 若环境存在 HTTP_PROXY/HTTPS_PROXY 而代理未在运行（代理软件已退出、端口变更），
# urllib 会读环境变量并尝试连代理 → `WinError 10061 由于目标计算机积极拒绝`，
# 表现为大盘页 indices / sectors / top_movers 全部返回空数据，前端无从感知。
# 这里显式构造不挂代理的 opener：build_opener 会用传入的 ProxyHandler({})
# 顶替默认那个读环境变量的 handler，确保行情请求始终直连。
_direct_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

_cache = {}
CACHE_TTL = 30

# ── T172：「降级/失败结果与成功结果共用同一长 TTL 缓存」反模式收口 ──────────────
# T157 只治了 `stock_service._fetch_stock_info`（降级版钉 120s）。本卡横向扫描后发现
# 同一 failure mode 在本模块有 3 处：**源失败时写进缓存的「降级 payload」（全 0 指数 /
# 空板块 / 整页 0 价行情）与成功 payload 共用同一个固定 TTL** ⇒ 源恢复后用户仍看到
# 降级内容直到 TTL 走完（盘后全量行情最长 300s）。修法与 T157 同构：**逐条 TTL**
# —— 降级档写极短 TTL，源恢复后下一次请求即自愈。
_CACHE_DEGRADED_TTL = 5.0   # indices / sectors 这类轻量端点：降级档 5s（构建廉价）
_MALL_DEGRADED_TTL = 45.0   # 全量行情构建昂贵（4600 只 × 116 批）⇒ 降级档 45s，仍 ≪ 90/300

_UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'


_SECTORS_TTL = 120   # 板块成功档 TTL（原实现是读路径里的内联 120；T172 抽成常量，T205 作 SWR 默认档）


# ── T205：indices / sectors 收敛到公共 SWRCache（逐条 TTL + **冷路径进程级 single-flight**）──────
# T172 已把「降级 payload 写极短 TTL」做成**逐条 TTL**（`_cache_fresh`/`_cache_put`），但这两条
# 冷路径仍**没有进程级去重**：并发冷调用（服务刚起 / 多标签同时打开大盘页 / 源挂时降级档 5s 到期
# 后的重复请求）各自打一遍新浪+腾讯（指数：1 次批量；板块：1 次 gb18030 拉取）。
# 本卡收敛到 `backend/services/swr_cache.py::SWRCache`（M113 单一真相源，不再手写第三个形态）。
# 语义裁定：**ttl == max_age ⇒ 纯单飞、不 stale-serve** —— 指数/板块随行情秒级变化，
# 返旧值会与页面其它区块口径打架（与 T193 chan 同口径，非 M113/T177 的 SWR 语义）。
_indices_swr = SWRCache(ttl=CACHE_TTL, max_age=CACHE_TTL, name='indices', max_entries=8)
_sectors_swr = SWRCache(ttl=_SECTORS_TTL, max_age=_SECTORS_TTL, name='sectors', max_entries=8)


def _indices_degraded(payload):
    """T172/T205：指数 payload 是否「源全挂降级版」＝任一指数的价格缺失（新浪+腾讯全挂 → 全 0）。"""
    return any((r.get('price') or 0) <= 0 for r in (payload or {}).get('indices', []))


def _sectors_degraded(payload):
    """T172/T205：板块 payload 是否「抓取失败降级版」＝`sectors` 为空（源挂 → 板块一片空白）。"""
    return not (payload or {}).get('sectors')

INDEX_LIST = [
    {'sina_code': 'sh000001', 'code': 'sh000001', 'name': '上证指数'},
    {'sina_code': 'sz399001', 'code': 'sz399001', 'name': '深证成指'},
    {'sina_code': 'sz399006', 'code': 'sz399006', 'name': '创业板指'},
    {'sina_code': 'sh000688', 'code': 'sh000688', 'name': '科创50'},
    {'sina_code': 'sh000300', 'code': 'sh000300', 'name': '沪深300'},
    {'sina_code': 'sh000905', 'code': 'sh000905', 'name': '中证500'},
]


def _sina_batch(codes_str):
    """新浪批量行情（gb18030 解码，带重试）
    DM-099：遵守 data_source 全局限速（扫描线程标记时生效；交互线程直接放行）"""
    from ..services.data_source import _throttle
    _throttle()
    url = f'http://hq.sinajs.cn/list={codes_str}'
    headers = {
        'User-Agent': _UA,
        'Referer': 'http://finance.sina.com.cn',
        'Accept-Encoding': 'identity',
    }
    for i in range(3):
        try:
            # 2026-10-09（资源泄漏修复）：原写法 open() 后不 close —— urllib response
            # 持有 socket 句柄，泄漏会随请求数线性累积（实测 400 次请求句柄 264→416）。
            with _direct_opener.open(urllib.request.Request(url, headers=headers), timeout=10) as r:
                return r.read().decode('gb18030', errors='replace')
        except Exception:
            if i < 2:
                time.sleep(0.3)
    return ''


def _tencent_batch(codes_str):
    """腾讯批量行情（备用）。DR-036：腾讯可能返回 UTF-8/GBK 漂移，
    硬编码 gbk 会把 UTF-8 字节按 GBK 解成乱码（如"涓婅瘉鎸囨暟"）→ 先 UTF-8 失败回退 GBK。"""
    url = f'http://qt.gtimg.cn/q={codes_str}'
    headers = {
        'User-Agent': _UA,
        'Referer': 'http://stockpage.10jqka.com.cn/',
    }
    for i in range(3):
        try:
            # 同上：open() 必须 close（原为裸调用，句柄泄漏）
            with _direct_opener.open(urllib.request.Request(url, headers=headers), timeout=10) as r:
                raw = r.read()
            try:
                return raw.decode('utf-8')
            except UnicodeDecodeError:
                return raw.decode('gbk', errors='replace')
        except Exception:
            if i < 2:
                time.sleep(0.3)
    return ''


def _parse_sina_stock(line):
    try:
        parts = line.split('"')
        if len(parts) < 2:
            return None
        code_full = parts[0].split('=')[0].split('_')[-1]
        fields = parts[1].split(',')
        if len(fields) < 10:
            return None
        name = fields[0]
        open_p = float(fields[1]) if fields[1] else 0
        yesterday = float(fields[2]) if fields[2] else 0
        price = float(fields[3]) if fields[3] else 0
        high = float(fields[4]) if fields[4] else 0
        low = float(fields[5]) if fields[5] else 0
        vol = float(fields[8]) if fields[8] else 0
        amount = float(fields[9]) if fields[9] else 0
        change = price - yesterday
        pct = (change / yesterday * 100) if yesterday > 0 else 0
        if price <= 0:
            return None
        return {
            'code': code_full, 'name': name, 'price': round(price, 2),
            'pct': round(pct, 2), 'change': round(change, 2),
            'open': round(open_p, 2), 'high': round(high, 2), 'low': round(low, 2),
            'vol': vol, 'amount': amount,
        }
    except (IndexError, ValueError):
        return None


def _parse_sina_index(line):
    try:
        parts = line.split('"')
        if len(parts) < 2:
            return None
        fields = parts[1].split(',')
        if len(fields) < 6:
            return None
        # DO-041：指数串量为 fields[6]/[7] 的说法不成立——实测 hq.sinajs.cn 三指数
        # fields[8]=成交量、fields[9]=成交额均非0（个股亦同）；fields[6]/[7]=买一/卖一(指数恒0)。
        # 故保留 fields[8]/[9]，仅删除未被使用的冗余 price=fields[1]。
        yesterday = float(fields[2]) if fields[2] else 0
        cur = float(fields[3]) if fields[3] else 0
        change = cur - yesterday
        pct = (change / yesterday * 100) if yesterday > 0 else 0
        high = float(fields[4]) if fields[4] else cur
        low = float(fields[5]) if fields[5] else cur
        vol = float(fields[8]) if len(fields) > 8 and fields[8] else 0
        amount = float(fields[9]) if len(fields) > 9 and fields[9] else 0
        return {
            'price': round(cur, 2), 'yesterday': round(yesterday, 2),
            'change': round(change, 2), 'pct': round(pct, 2),
            'high': round(high, 2), 'low': round(low, 2),
            'volume': vol, 'amount': amount,
        }
    except (IndexError, ValueError):
        return None


def _parse_tencent_index(line):
    """腾讯指数行情解析：v_sh000001="1~上证指数~000001~现价~昨收~今开~..." """
    try:
        parts = line.split('~')
        if len(parts) < 40:
            return None
        name = parts[1]
        cur = float(parts[3]) if parts[3] else 0
        yesterday = float(parts[4]) if parts[4] else 0
        open_p = float(parts[5]) if parts[5] else 0
        vol = float(parts[6]) * 100 if parts[6] else 0  # DM-122：腾讯指数成交量手→股（与新浪 fields[8]=股统一，降级切换不再差 100 倍）
        change = cur - yesterday
        pct = (change / yesterday * 100) if yesterday > 0 else 0
        high = float(parts[33]) if parts[33] else cur
        low = float(parts[34]) if parts[34] else cur
        amount = float(parts[37]) if parts[37] else 0
        return {
            'price': round(cur, 2), 'yesterday': round(yesterday, 2),
            'change': round(change, 2), 'pct': round(pct, 2),
            'high': round(high, 2), 'low': round(low, 2),
            'volume': vol, 'amount': amount,
        }
    except (IndexError, ValueError):
        return None


def _get_stock_list():
    if not os.path.exists(STOCK_LIST_FILE):
        return []
    try:
        with open(STOCK_LIST_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data.get('stocks', [])
    except (FileNotFoundError, json.JSONDecodeError):
        return []


# ── 板块代码判定（DM-122）─────────────────────────────────────────────
# 920 段是北交所 2023 年后启用的新代码段。此前代码只认传统 4/8 段，导致：
#   · 346 只北交所股票涨跌停阈值算成 10%（应 30%）→ 涨停家数虚高
#   · 板块分类错标为"沪A"
#   · 行情批次前缀拼成 'sh920725' → 数据源全部取不到（日志 887 条 ERROR 来源）
# 前端 FavoritesView.vue:740 已按 /^(4|8|920)/ 处理，此处对齐该口径。
_BJ_PREFIXES = ('4', '8', '920')      # 北交所：4x/8x 传统段 + 920 新段
_CN_PREFIXES = ('sh', 'sz', 'bj')


def _strip_prefix(code):
    """剥离 sh/sz/bj 前缀，返回裸代码。"""
    p = str(code)
    if p.startswith(_CN_PREFIXES):
        p = p[2:]
    return p


def _is_bj_code(code):
    """是否北交所（含 920 新代码段）。入参可带 sh/sz/bj 前缀。"""
    return _strip_prefix(code).startswith(_BJ_PREFIXES)


def _is_sh_code(code):
    """是否沪市：6 开头（主板/科创板），9 开头 B 股（920 属北交所，须排除）。"""
    p = _strip_prefix(code)
    return p.startswith('6') or (p.startswith('9') and not p.startswith('920'))


def _limit_pct(code, name=''):
    """按板块返回涨停幅度%，与前端 fmtZt 口径一致：
    主板10%、ST 5%、科创688与创业300/301 20%、北交所4/8/920 30%。code 形如 'sh600519'。"""
    p = _strip_prefix(code)
    if name and 'ST' in str(name).upper():
        return 5.0
    if _is_bj_code(p):
        return 30.0
    if p.startswith(('688', '300', '301')):
        return 20.0
    return 10.0


def _limit_touch(s, direction=1):
    """按板块判断是否触板（含±0.5 容差，沿用原 ±9.5 对 10% 板的口径）。
    direction=1 涨停，-1 跌停。

    两类股票不参与涨跌停判定（实测发现）：
    1) 上市首日新股：名称以 C（上市首日）或 N（上市首日）开头，当日无涨跌幅限制。
       实测 C力勤 sz001246 首日 -17.73% 被误判为跌停。
    2) 退市整理期：名称含「退」。交易规则不同，实测「国华退」10.87% 被误判涨停。
    """
    name = str(s.get('name', '') or '').strip()
    if name[:1] in ('C', 'N') or '退' in name:
        return False
    thr = _limit_pct(s.get('code', ''), name)
    pct = s.get('pct', 0)
    # T244：补上界，与前端 AStockView isLimitUp/isLimitDown 口径一致（thr-0.5 ≤ |pct| ≤ thr+0.5）。
    # 旧判据无上界（pct ≥ thr-0.5），超限 pct（名称滞后摘帽/数据异常）会被误计为涨停/跌停。
    # 实测 *ST广糖 sz000911 名称仍带 ST 但单日 +7.69% > 5% 板，旧判据误计涨停。
    if direction > 0:
        return (thr - 0.5) <= pct <= (thr + 0.5)
    return -(thr + 0.5) <= pct <= -(thr - 0.5)


def _exclude_from_market_stats(s):
    """从涨跌统计与涨跌幅分布中排除的股票（新股首日 / 退市整理期）。

    这类股票的价格波动不代表市场情绪，计入会让 limit_up/limit_down 与
    multi_space_strength 的 limit_ratio 情绪指标失真。
    """
    name = str(s.get('name', '') or '').strip()
    return name[:1] in ('C', 'N') or '退' in name


def _build_indices():
    """纯构建：新浪批量指数 + 腾讯兜底 → payload（不落缓存、不 jsonify）。T205 抽自路由体。"""
    codes = ','.join([idx['sina_code'] for idx in INDEX_LIST])
    text = _sina_batch(codes)
    lines = [l.strip() for l in text.strip().split('\n') if l.strip()]

    result = []
    all_parsed = False
    for i, idx in enumerate(INDEX_LIST):
        parsed = None
        if i < len(lines):
            parsed = _parse_sina_index(lines[i])
        if parsed and parsed['price'] > 0:
            parsed['code'] = idx['code']
            parsed['name'] = idx['name']
            result.append(parsed)
            all_parsed = True
            continue
        result.append({'code': idx['code'], 'name': idx['name'], 'price': 0, 'change': 0, 'pct': 0, 'high': 0, 'low': 0, 'volume': 0, 'amount': 0, 'yesterday': 0})

    # ── 兜底：新浪全挂时用腾讯行情 ──
    if not all_parsed:
        log.warning("[MarketAPI] 新浪指数全失败，尝试腾讯行情")
        tencent_codes = ','.join([idx['sina_code'] for idx in INDEX_LIST])
        ttext = _tencent_batch(tencent_codes)
        tlines = [l.strip() for l in ttext.strip().split('\n') if l.strip()]
        for i, idx in enumerate(INDEX_LIST):
            if result[i].get('price', 0) > 0:
                continue
            if i < len(tlines):
                parsed = _parse_tencent_index(tlines[i])
                if parsed and parsed['price'] > 0:
                    parsed['code'] = idx['code']
                    parsed['name'] = idx['name']
                    result[i] = parsed

    return {'indices': result, 'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
            'data_date': _data_trading_date()}


@bp.route('/api/market/indices')
def api_market_indices():
    """大盘指数（新浪主 + 腾讯兜底）。

    T205：经 `_indices_swr` 进程级 single-flight（并发冷调用共享同一次构建）；T172：任一指数的
    价格缺失（新浪+腾讯全挂时的全 0 降级版）⇒ 写极短 TTL，源恢复后下一次请求即升级为真实数据
    （原实现把全 0 版钉满 CACHE_TTL=30s）。
    """
    out, err = _indices_swr.get_or_build(
        'indices', _build_indices,
        ttl=lambda p: _CACHE_DEGRADED_TTL if _indices_degraded(p) else CACHE_TTL)
    if err is not None:
        log.error(f"[MarketAPI] 指数构建异常: {err}")
        return jsonify({'error': f'指数获取异常: {str(err)[:120]}'}), 500
    return jsonify(out)


def _build_sectors():
    """纯构建：新浪行业板块 → payload（不落缓存、不 jsonify）。T205 抽自路由体。"""
    sectors = []
    try:
        # 新浪行业板块（gb18030 解码 + JSON 解析）
        url = 'http://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php'
        headers = {
            'User-Agent': _UA,
            'Referer': 'http://finance.sina.com.cn',
        }
        req = urllib.request.Request(url, headers=headers)
        with _direct_opener.open(req, timeout=10) as resp:
            raw = resp.read()
        # 编码探测（历史教训：新浪该接口实际返回 UTF-8，旧代码按 gb18030 硬解导致
        # 板块名乱码如"陶瓷行业"→"闄剁摲琛屼笟"。优先 utf-8，失败回退 gb18030）
        try:
            text = raw.decode('utf-8')
        except UnicodeDecodeError:
            text = raw.decode('gb18030', errors='replace')
        # 格式：var S_Finance_bankuai_sinaindustry = {"new_blhy":"new_blhy,玻璃行业,19,...", ...}
        s = text.find('{')
        e = text.rfind('}')
        if s != -1 and e != -1:
            data = json.loads(text[s:e + 1])
            # 字段: [1]名称 [2]股票数 [5]涨跌幅% [7]成交额 [8]领涨股代码 [9]领涨股涨跌 [12]领涨股名称
            for k, v in data.items():
                try:
                    fields = v.split(',')
                    if len(fields) < 13:
                        continue
                    name = fields[1]
                    pct = float(fields[5]) if fields[5] else 0
                    amount = float(fields[7]) if fields[7] else 0
                    leader = fields[12] if fields[12] else ''
                    leader_pct = float(fields[9]) if fields[9] else 0
                    # 2026-10-09（待办 T-6）：原 price/change 硬编码 0，前端拿到一片 0。
                    # 实测字段语义（6/6 板块验算 `[3]×[5]/100 ≈ [4]`，误差≤0.013）：
                    #   [3] 板块平均价  [4] 平均涨跌额  [5] 涨跌幅%
                    # 取真值填入，字段名保持与个股接口一致（price=均价 / change=涨跌额）。
                    try:
                        avg_price = round(float(fields[3]), 2) if fields[3] else 0
                        avg_change = round(float(fields[4]), 3) if fields[4] else 0
                    except (ValueError, IndexError):
                        avg_price, avg_change = 0, 0
                    if name:
                        sectors.append({
                            'name': name,
                            'price': avg_price,
                            'pct': round(pct, 2),
                            'change': avg_change,
                            'leader': leader,
                            'leader_pct': round(leader_pct, 2),
                            'amount': amount,
                        })
                except (IndexError, ValueError):
                    continue
            sectors.sort(key=lambda x: x['pct'], reverse=True)
    except Exception as e:
        log.warning(f"[MarketAPI] 新浪板块获取失败: {e}")

    return {'sectors': sectors, 'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
            'data_date': _data_trading_date()}


@bp.route('/api/market/sectors')
def api_market_sectors():
    """行业板块（新浪单源）。

    T205：经 `_sectors_swr` 进程级 single-flight（并发冷调用共享同一次拉取）；T172：抓取失败时
    `sectors=[]`（降级版）写极短 TTL —— 原实现把它钉满 120s，用户会看到「板块一片空白」两分钟
    且源恢复也不自愈。
    """
    out, err = _sectors_swr.get_or_build(
        'sectors', _build_sectors,
        ttl=lambda p: _CACHE_DEGRADED_TTL if _sectors_degraded(p) else _SECTORS_TTL)
    if err is not None:
        log.error(f"[MarketAPI] 板块构建异常: {err}")
        return jsonify({'error': f'板块获取异常: {str(err)[:120]}'}), 500
    return jsonify(out)


def _build_top_movers(limit):
    """DM-115: 构建 top_movers 全量数据（预热与请求共用；路由装饰器由 api_market_top_movers 持有）"""
    stock_list = _get_stock_list()
    if not stock_list:
        return {'gainers': [], 'losers': [], 'up': 0, 'down': 0, 'flat': 0, 'limit_up': 0, 'limit_down': 0, 'total': 0, 'error': '股票列表为空'}

    # DM-099：全市场批量拉取（4672 只 / 6 批）标记扫描线程 → _sina_batch 内 _throttle 生效，
    # 遵守 0.4s/批全局限速保护新浪（原实现无标记无限速，冷却后直接连打 6 批易触发风控）
    from ..services.data_source import mark_scan_thread
    mark_scan_thread()

    all_stocks = []
    batch_size = 800

    for batch_start in range(0, len(stock_list), batch_size):
        batch = stock_list[batch_start:batch_start + batch_size]
        sina_codes = []
        for s in batch:
            code = s.get('code', '')
            if code.startswith('6'):
                sina_codes.append(f'sh{code}')
            elif code.startswith(('0', '3')):
                sina_codes.append(f'sz{code}')
        if not sina_codes:
            continue
        try:
            text = _sina_batch(','.join(sina_codes))
            for line in text.strip().split('\n'):
                parsed = _parse_sina_stock(line)
                if parsed:
                    all_stocks.append(parsed)
        except Exception:
            continue

    all_stocks.sort(key=lambda x: x['pct'], reverse=True)
    # 新股首日 / 退市整理期不计入涨跌家数与涨跌停统计（否则情绪指标失真）
    stat_stocks = [s for s in all_stocks if not _exclude_from_market_stats(s)]
    up = sum(1 for s in stat_stocks if s['pct'] > 0)
    down = sum(1 for s in stat_stocks if s['pct'] < 0)
    flat = sum(1 for s in stat_stocks if s['pct'] == 0)
    # DO-041：涨跌停按板块分档（主板10/ST5/科创创业20/北交所30），口径与前端 fmtZt 一致；
    # 原固定 ±9.5 会把 20%/30% 板漏计。
    limit_up = sum(1 for s in stat_stocks if _limit_touch(s, 1))
    limit_down = sum(1 for s in stat_stocks if _limit_touch(s, -1))

    # 涨幅分布
    dist = {
        'gt7': sum(1 for s in stat_stocks if s['pct'] >= 7),
        'gt5': sum(1 for s in stat_stocks if 5 <= s['pct'] < 7),
        'gt3': sum(1 for s in stat_stocks if 3 <= s['pct'] < 5),
        'gt0': sum(1 for s in stat_stocks if 0 < s['pct'] < 3),
        'eq0': flat,
        'lt0': sum(1 for s in stat_stocks if -3 < s['pct'] < 0),
        'lt3': sum(1 for s in stat_stocks if -5 < s['pct'] <= -3),
        'lt5': sum(1 for s in stat_stocks if -7 < s['pct'] <= -5),
        'lt7': sum(1 for s in stat_stocks if s['pct'] <= -7),
    }

    # 量价统计
    total_amount = sum(s['amount'] for s in all_stocks)
    avg_pct = sum(s['pct'] for s in all_stocks) / len(all_stocks) if all_stocks else 0

    # 涨停详情（分板块判定）
    limit_up_stocks = [s for s in all_stocks if _limit_touch(s, 1)][:limit]
    limit_down_stocks = [s for s in all_stocks if _limit_touch(s, -1)][:limit]

    # 振幅排行
    for s in all_stocks:
        if s.get('open', 0) > 0:
            s['amp'] = round((s['high'] - s['low']) / s['open'] * 100, 2) if s['open'] > 0 else 0
        else:
            s['amp'] = 0
    amp_stocks = sorted([s for s in all_stocks if s['amp'] > 0], key=lambda x: x['amp'], reverse=True)[:limit]

    # 强势股（涨幅>3%且成交额>1亿）
    strong_stocks = [s for s in all_stocks if s['pct'] >= 3 and s['amount'] >= 1e8][:limit]

    # 弱势股（跌幅>3%且成交额>1亿）
    weak_stocks = [s for s in all_stocks if s['pct'] <= -3 and s['amount'] >= 1e8][:limit]

    # 成交额榜 TOP15（全市场按成交额排序）
    amount_top = sorted([s for s in all_stocks if s['amount'] > 0], key=lambda x: x['amount'], reverse=True)[:limit]
    # 量比榜 TOP15（成交额/成交均量近似，用 vol 排序代替换手率——Sina 简版无换手字段）
    vol_top = sorted([s for s in all_stocks if s['vol'] > 0], key=lambda x: x['vol'], reverse=True)[:limit]

    out = {
        'gainers': all_stocks[:limit],
        'losers': [s for s in reversed(all_stocks) if s['pct'] < 0][:limit],
        'amount_top': amount_top,
        'vol_top': vol_top,
        'up': up, 'down': down, 'flat': flat,
        'limit_up': limit_up, 'limit_down': limit_down,
        'total': len(all_stocks),
        'dist': dist,
        'total_amount': total_amount,
        'avg_pct': round(avg_pct, 2),
        'limit_up_stocks': limit_up_stocks,
        'limit_down_stocks': limit_down_stocks,
        'amp_stocks': amp_stocks,
        'strong_stocks': strong_stocks,
        'weak_stocks': weak_stocks,
        'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
        'data_date': _data_trading_date(),
    }
    return out


# ── DM-406（M44）：top_movers 单键「上限缓存 + 切片派生」──────────────────────────
# 原实现按 limit 各存一份全量缓存（top_movers_1/20/50/100…）→ 每个**新 limit** 首次命中
# 都触发一次冷构建（全市场 4600+ 只 × 6 批新浪，实测 ~6.5s）。但 _build_top_movers 的输出中，
# 列表字段全是「全市场排序后的前缀」（`[:limit]`）、标量字段与 limit 无关 ——
# 故只需按**上限档**（limit=100，= 路由 clamp 上限）构建一次，其余档位对列表切片派生即可。
_TOP_MOVERS_KEY = 'top_movers'   # 单键（原为 f'top_movers_{limit}' 多键）
_TOP_MOVERS_MAX = 100            # 与路由 limit clamp 上限一致；limit ∈ [1,100] ⇒ 切片必落在缓存内
_TOP_MOVERS_LIST_FIELDS = (
    'gainers', 'losers', 'amount_top', 'vol_top',
    'limit_up_stocks', 'limit_down_stocks',
    'amp_stocks', 'strong_stocks', 'weak_stocks',
)


def _derive_top_movers(full, limit):
    """从上限档缓存按 limit 切片派生视图。

    等价性：上游每个列表均源自同一份全市场数据、按同一 key 全量排序后取 `[:limit]`
    （见 _build_top_movers）→ 对上限缓存取 `[:limit]` 与「直接按 limit 构建」逐元素一致
    （limit ≤ _TOP_MOVERS_MAX）。标量字段（up/down/…/updated/data_date）与 limit 无关，原样透传。
    """
    out = dict(full)
    for k in _TOP_MOVERS_LIST_FIELDS:
        v = full.get(k)
        if isinstance(v, list):
            out[k] = v[:limit]
    return out


# ── DM-411（M46）：top_movers 冷构建「进程级 single-flight」──────────────────────
# M44 已把冷构建从「每档一次」降为「一次」，但**单次冷构建仍 ~7s**，且预热线程 boot 后
# ~9s 才就绪（`_prewarm_mall_worker` 的 time.sleep(2) + _build_top_movers ~7s）→ 该窗口内
# 若有用户请求，路由会**与预热并发各跑一次**全市场构建（重复 6 批新浪批量 + 重复统计，
# 并放大对数据源的瞬时压力 → DM-161 熔断风险）。M46 给单键 top_movers 加**进程级
# single-flight**：同一时刻只允许一次构建，并发调用等待同一结果、不重复发起；
# 构建失败（异常 / 结果带 error）**不写缓存**，把失败交给各自调用方（下次调用可重试）。
_TOP_MOVERS_TTL = 60            # 与路由缓存判据一致（原 route 内联 60）
_tm_lock = threading.Lock()     # 只保护 in-flight 注册表（构建本体在锁外，不阻塞别人取缓存）
_tm_inflight = {}               # key -> _TopMoversFlight（当前正在构建的那一次）
_TOP_MOVERS_BUILD_COUNT = 0     # 计数钩子：全市场构建实际发生次数（诊断/single-flight 护栏）


class _TopMoversFlight:
    """一次 in-flight 构建的共享槽：leader 构建、其余 waiter 等同一结果。

    失败也共享（waiter 拿到 leader 的同一 error），但**不写 `_cache`**——故「并发的那一批」
    只构建一次，「之后」的调用仍会重试（与「失败不缓存」不冲突）。
    """
    __slots__ = ('event', 'result', 'error')

    def __init__(self):
        self.event = threading.Event()
        self.result = None
        self.error = None


def _get_top_movers_full(force=False):
    """single-flight 获取 top_movers 上限档数据（路由 + 预热线程共用，保证同一时刻只构建一次）。

    - 非 force：先查 `_cache` 的 60s TTL 快路径，命中直接返回；
    - force：跳过 TTL 快路径（预热线程到期主动重建），但**仍参与 single-flight**
      —— 若有别的线程正在构建，则等待其同一结果，不重复发起；
    - 成功（结果非空且无 error）→ 写 `_cache` 并返回；
    - 失败（异常 / 结果带 error）→ **不写缓存**：异常向上抛、error 结果原样返回给调用方。
    """
    key = _TOP_MOVERS_KEY
    if not force:
        ent = _cache.get(key)
        if ent and (time.time() - ent['t'] < _TOP_MOVERS_TTL):
            return ent['d']
    with _tm_lock:
        if not force:  # double-check：等锁期间可能已被 leader 填好
            ent = _cache.get(key)
            if ent and (time.time() - ent['t'] < _TOP_MOVERS_TTL):
                return ent['d']
        fl = _tm_inflight.get(key)
        if fl is None:
            fl = _TopMoversFlight()
            _tm_inflight[key] = fl
            leader = True
        else:
            leader = False
    if not leader:
        fl.event.wait()          # 等 leader 完成（构建在锁外，故此处不会死锁）
        if fl.error is not None:
            raise fl.error
        return fl.result
    try:
        global _TOP_MOVERS_BUILD_COUNT
        _TOP_MOVERS_BUILD_COUNT += 1
        out = _build_top_movers(_TOP_MOVERS_MAX)
        if out and not out.get('error'):
            _cache[key] = {'d': out, 't': time.time()}
            _snapshot_save()   # T660：落盘供下次启动复用（内部节流 20s）
        fl.result = out
        return out
    except BaseException as e:   # noqa: BLE001 —— 异常也要共享给 waiter（否则它们会各自重试）
        fl.error = e
        raise
    finally:
        with _tm_lock:
            _tm_inflight.pop(key, None)
        fl.event.set()


@bp.route('/api/market/top_movers')
def api_market_top_movers():
    """大盘涨跌榜：60s 缓存 + 预热提前重建（DM-115；DM-406 单键上限缓存 + 切片派生；
    DM-411 single-flight 冷构建去重）"""
    try:
        # DM-079：负数/0 钳制——原 limit=-5 时 [: -5] 去掉末尾 5 条 = 返回全市场 4657 条 3.4MB
        limit = max(1, min(int(request.args.get('limit', 20)), _TOP_MOVERS_MAX))
    except (TypeError, ValueError):
        limit = 20  # DM-078：limit 非数字回退默认，防 500
    full = _get_top_movers_full()   # DM-411：并发冷调用共享同一次全市场构建（不再各自重建）
    return jsonify(_derive_top_movers(full, limit))


# ══════════════════════════════════════════════════════════════
# 个股深度分析 + 异动归因（规则引擎，60s 缓存）
# 四源聚合：消息面(news关键词) / 资金面(capital_flow) / 板块联动(industry+sectors) / 业绩面(fundamental)
# ══════════════════════════════════════════════════════════════
_BULL_KW = ["利好","政策","增持","回购","中标","预增","扭亏","签约","合作","获批","核准","突破","新高","超预期","分红","送转","补贴","上调","盈利","涨停","扩产","投产","收购","重组","翻倍","领涨","放量","订单","业绩","批件","注册"]
_BEAR_KW = ["减持","利空","亏损","处罚","立案","退市","风险","诉讼","质押","违约","下调","暴跌","跌停","计提","减值","警告","调查","冻结","终止","失败","下滑","萎缩","预警","问询","监管","警示"]


# ── M49：stock_insight 冷路径「进程级 single-flight + SWR」──────────────────────
# M48 画像实测 `/api/market/stock_insight?code=600036` **冷首调 2365ms**（四源 fan-out：
# kline + capital_flow + news + fundamental，冷 kline 占大头）。原实现只有 60s TTL 缓存，
# 存在两处缺口：
#   ① **并发冷调用各自 fan-out 一遍**（原路由无 single-flight）→ 重复打源，放大 DM-161
#      熔断风险；实测（M49 A/B）5 并发冷发 = **5 次独立构建**、末位请求被争用拖到 8.9s；
#   ② **每个 TTL 到期后的首个请求同步阻塞重建**（原实现 TTL 过期即整段重建）→ 用户重开
#      详情页仍要再等 ~1.4~2.4s。
# 本层给 insight 补 **进程级 single-flight + SWR**（与 market/top_movers 的 M46/M47、
# monitor 的 M48 同范式）：
#   age < TTL        → 直接返回缓存（fresh）；
#   TTL ≤ age < MAX  → **立即返回旧值** + 后台 single-flight 重建（不阻塞用户）；
#   age ≥ MAX / 全冷 → 同步 single-flight：leader 构建、其余等同一结果（不重复发起）。
# 失败（异常）**不写缓存**：leader/waiter 各自拿到错误，下次调用可重试。
_INSIGHT_TTL = 60               # 与路由原缓存判据一致（原内联 60）
_INSIGHT_SWR_MAX_AGE = 120      # stale 可服务的最大年龄（≤ 2×TTL；超过则同步重建）
_insight_lock = threading.Lock()   # 只保护 in-flight 注册表（构建本体在锁外，不阻塞取缓存）
_insight_inflight = {}          # key -> _InsightFlight（当前在途构建）
_INSIGHT_BUILD_COUNT = 0        # 计数钩子：实际构建次数（诊断 / single-flight 护栏）


class _InsightFlight:
    """一次 in-flight 构建的共享槽：leader 构建、其余 waiter 等同一结果。

    失败也共享（waiter 拿到 leader 的同一 error），但**不写 `_cache`**——故「并发的那一批」
    只构建一次，「之后」的调用仍会重试（与「失败不缓存」不冲突）。
    """
    __slots__ = ('event', 'result', 'error')

    def __init__(self):
        self.event = threading.Event()
        self.result = None
        self.error = None


def _insight_run(key, pure, raw, fl, app=None):
    """构建 + 落缓存 + 唤醒 waiter。失败不写缓存（异常共享给 waiter）。

    SWR 后台线程无请求上下文 ⇒ 传入 `app` 时补一个 app 上下文（供构建内 `jsonify` 使用）。
    """
    try:
        if app is not None:
            with app.app_context():
                payload = _build_stock_insight(pure, raw)
        else:
            payload = _build_stock_insight(pure, raw)
        with _insight_lock:
            _cache[key] = {'d': payload, 't': time.time()}
        fl.result = payload
    except BaseException as e:   # noqa: BLE001 —— 异常也要共享给 waiter（否则它们会各自重试）
        fl.error = e
    finally:
        with _insight_lock:
            _insight_inflight.pop(key, None)
        fl.event.set()


def _kick_insight_refresh(key, pure, raw, app):
    """SWR：后台触发一次重建（若已有在途构建则跳过，避免重复打源）。"""
    with _insight_lock:
        if key in _insight_inflight:
            return
        fl = _InsightFlight()
        _insight_inflight[key] = fl
    threading.Thread(target=_insight_run, args=(key, pure, raw, fl, app),
                     name='insight-swr', daemon=True).start()


def _get_stock_insight(key, pure, raw):
    """single-flight + SWR 获取 insight。返回 (payload, error)：成功 (dict, None) / 失败 (None, 异常)。"""
    ent = _cache.get(key)
    if ent:
        age = time.time() - ent['t']
        if age < _INSIGHT_TTL:
            return ent['d'], None
        if age < _INSIGHT_SWR_MAX_AGE:      # stale-but-servable：立即返旧值 + 后台重建
            _kick_insight_refresh(key, pure, raw, current_app._get_current_object())
            return ent['d'], None
    with _insight_lock:
        ent = _cache.get(key)               # double-check：等锁期间可能已被 leader 填好
        if ent and (time.time() - ent['t']) < _INSIGHT_TTL:
            return ent['d'], None
        fl = _insight_inflight.get(key)
        if fl is None:
            fl = _InsightFlight()
            _insight_inflight[key] = fl
            leader = True
        else:
            leader = False
    if not leader:
        fl.event.wait(timeout=60)           # 等 leader 完成（构建在锁外，故此处不会死锁）
        if fl.result is not None:
            return fl.result, None
        if fl.error is not None:
            return None, fl.error
        ent = _cache.get(key)               # leader 超时且无结果 → 退而用 stale（若有）
        if ent:
            return ent['d'], None
        return None, RuntimeError('insight 构建超时')
    _insight_run(key, pure, raw, fl)        # leader：请求上下文内构建
    if fl.result is not None:
        return fl.result, None
    return None, (fl.error or RuntimeError('insight 构建失败'))


@bp.route("/api/market/stock_insight")
def api_market_stock_insight():
    """个股深度分析 + 异动归因：进程级 single-flight + SWR（M49）+ data_date 口径（M6）。"""
    raw = (request.args.get("code") or "").strip()
    if not raw:
        return jsonify({"error": "缺少 code"}), 400
    pure = raw[2:] if raw[:2] in ("sh", "sz", "bj") else raw
    # M3：补代码格式校验（原实现零校验——实测 code=99999 / 5000 串 / 中文均放行，
    # 触发 4 路并行上游拉取并返回"看似有效"的空壳 insight；据 DM-161 该路径还会
    # 因查不到而把数据源打进 600s 熔断，全站变慢）。与 stock_realtime / favorites 对齐。
    if not _valid_code(pure):
        return jsonify({"error": f"无效的股票代码: {raw[:20]}"}), 400
    payload, err = _get_stock_insight("insight_" + pure, pure, raw)
    if err is not None:
        return jsonify({"error": str(err)[:100]}), 500
    return jsonify(payload)


# ── T269：停牌/退市「残值价」判据 ─────────────────────────────────────────────
# 背景：T265 只问「有没有价」（`price>0`）⇒ 300029（天龙退）0.12 / 430047（旧码）8.17 这类
#   **零成交的残留价**仍 `quote_available=true`，面板头部照渲「¥0.12 +0.00%」——用户读到的是
#   「今天这只股票 0.12 元、平盘」，实际是停牌/退市前最后一笔价格，且 Tencent 的 time 字段
#   会给一个**当日 09:0x 的占位时间**（实测 300029 → 2026-10-16 09:10、430047 → 09:00），
#   拿 quote.time 与今天比根本判不出来。
# 判据（两条合取，缺一不可）：
#   ① 本轮**完全无成交**：open/high/low/volume/amount 五字段都存在且全为 0
#      （= `utils/quoteState.js::isNoTrade` 同口径；字段缺失视为「无法判定」⇒ 不报）；
#   ② 数据日本身已停更：`data_date` 距今 > 15 自然日（= 前端 `STALE_KLINE_DAYS`
#      唯一真相源；长假最长 13 天 ⇒ 不误报长假休市，见 T188/DM-609）。
#   只取①会在**盘前**（全市场都还没成交）把每只股票标成残值 ⇒ 必须配②。
#   只取②会在**长期休假**期间把正常股标成残值 ⇒ 必须配①。
_QUOTE_STALE_DAYS = 15
_NO_TRADE_FIELDS = ('open', 'high', 'low', 'volume', 'amount')


def _is_stale_quote(q, quote_available, data_date):
    """停牌/退市残值价判据（纯函数，便于护栏直接判定）。

    `quote_available=False`（无价）不属于本判据 —— 那是 T265 的「无值」分支，
    两态必须分开：无价 = 没有数据；残值价 = **有价但不是今日成交价**。
    """
    if not quote_available or not isinstance(q, dict) or not data_date:
        return False
    if not all(k in q for k in _NO_TRADE_FIELDS):
        return False
    try:
        if any(float(q.get(k) or 0) for k in _NO_TRADE_FIELDS):
            return False
    except (TypeError, ValueError):
        return False
    try:
        from datetime import date, datetime
        d = datetime.strptime(str(data_date)[:10], '%Y-%m-%d').date()
    except Exception:
        return False
    return (date.today() - d).days > _QUOTE_STALE_DAYS


def _build_stock_insight(pure, raw):
    """构建个股洞察 payload（四源聚合 + 规则引擎）。

    纯计算：不落缓存、不 jsonify（唯一上下文依赖 = 异动归因里调 `api_market_sectors()`
    的 `jsonify` —— SWR 后台线程由 `_insight_run` 补 app 上下文满足）。失败抛异常，
    由调用方（single-flight 层）决定错误处理与是否落缓存。
    """
    global _INSIGHT_BUILD_COUNT
    _INSIGHT_BUILD_COUNT += 1
    import numpy as np
    from ..services.stock_service import (
        get_realtime_data, get_history_kline,
        merge_realtime_to_history, market_phase,  # M6：三阶段合并实时（与 stock_kline 同款口径）
    )
    from ..services.data_source import get_capital_flow, get_stock_news, get_stock_fundamental

    _pool = None
    try:

        # 四源并行拉取（kline/capital_flow/news/fundamental），首调 5.8s → ~2s
        _pool = ThreadPoolExecutor(max_workers=4)
        _futures = {
            "kline": _pool.submit(get_history_kline, pure, None, None, "day"),
            "flow": _pool.submit(lambda: (get_capital_flow(pure) if True else None)),
            "news": _pool.submit(get_stock_news, pure, 5),
            "fund": _pool.submit(get_stock_fundamental, pure),
        }
        _df_fut = _futures["kline"]
        _flow_fut = _futures["flow"]
        _news_fut = _futures["news"]
        _fund_fut = _futures["fund"]

        # ── 1. 实时行情 ──
        # T265：现价可用性标记 + 「无值 = null，不是 0」。原实现 `q.get("price", 0) if q else 0`
        # 在实时源缺失/停牌（price=0）时把「取不到现价」写成 **0.00** —— 本前端靠 no_data 分支
        # 躲过了，但 MCP `market_stock_insight` 把 payload 原样交给 AI agent、任何「读
        # quote.price 就下结论」的消费方都会把 0 当「0 元股票」。0 只是**合法真实值**的一种
        # （平盘涨跌幅 0.00%），无值必须是 null 才能与平盘区分（T246「未知≠零」同口径）。
        q = get_realtime_data(pure)
        _qp = float((q or {}).get("price") or 0)
        quote_available = bool(q) and _qp > 0
        quote = {
            "price": (q.get("price") if quote_available else None),
            "changePercent": (q.get("changePercent") if quote_available else None),
            "turnover": (q.get("turnover") if quote_available else None),
            "volume_ratio": (q.get("volume_ratio") if quote_available else None),
        }
        name = (q or {}).get("name", "")

        # ── 2. K线指标（复用缓存，命中秒级） ──
        ki = {"ma_bull": False, "ma_text": "--", "rsi": None, "macd_hist": None, "vol_ratio_5d": None}
        try:
            df = _df_fut.result(timeout=15)
        except Exception:
            df = None
        # ── M6：三阶段合并实时（口径与 stock_kline 路由对齐）─────────────────────────
        # 原实现：指标直接用 get_history_kline 的原始末根（**不合并实时**）→ 盘中末根=上一
        # 交易日；但 `data_date` 走 data_trading_date()（盘中/盘后=今天）⇒ 两口径分家，
        # 面板「更新于 now」+ 昨日 RSI/MACD，且与 K线页（该路由盘中会先把实时价合并进当日
        # bar 再算 talib）**同股同日不同值**。
        # 修法（DM-090 同款三阶段）：盘中合并实时价进当日 bar；盘后数据源未出当日行时用
        # 收盘快照兜底；`data_date` 改为「**指标所在 bar 的日期**」——结构性保证
        # 「data_date == 末根指标日」，停牌 / 无实时价（price<=0）时也不会误标今天。
        # 注：盘中 vol_ratio_5d 因此变为「今日累计量 / 前 5 日均量」（无时间归一，非"量比"；
        # 真实"量比"见 quote.volume_ratio）——已在报告与 DM-428 中显式披露。
        _bar_date = ''
        try:
            if df is not None and len(df) > 0 and 'date' in df.columns:
                _bar_date = str(df['date'].iloc[-1])[:10]
                _rt_price = float((q or {}).get('price') or 0)
                _ph = market_phase()
                _merged = False
                if _rt_price > 0 and _ph['phase'] == 'intraday':
                    df = merge_realtime_to_history(df, q)
                    _merged = True
                elif _rt_price > 0 and _ph['phase'] == 'post' and _bar_date != _ph['today']:
                    df = merge_realtime_to_history(df, q)
                    _merged = True
                if _merged and df is not None and len(df) > 0 and 'date' in df.columns:
                    _bar_date = str(df['date'].iloc[-1])[:10]
                    log.info("[Insight] %s 已合并实时（%s），指标 bar=%s", pure, _ph['phase'], _bar_date)
        except Exception as e:
            log.warning("[Insight] 实时合并失败 %s: %s", pure, e)
        if df is not None and len(df) > 60:
            close = df["close"].astype(float).values
            vol = df["volume"].astype(float).values
            try:
                import talib
                ma5 = talib.SMA(close, 5)
                ma10 = talib.SMA(close, 10)
                ma20 = talib.SMA(close, 20)
                macd, macd_signal, macd_hist = talib.MACD(close, 12, 26, 9)
                rsi = talib.RSI(close, 14)
                last = -1
                if not np.isnan(ma5[last]) and not np.isnan(ma10[last]) and not np.isnan(ma20[last]):
                    if ma5[last] > ma10[last] > ma20[last]:
                        ki["ma_bull"] = True
                        ki["ma_text"] = "MA5>MA10>MA20 多头排列"
                    elif ma5[last] < ma10[last] < ma20[last]:
                        ki["ma_text"] = "MA5<MA10<MA20 空头排列"
                    else:
                        ki["ma_text"] = "均线交织，方向未明"
                ki["rsi"] = round(float(rsi[last]), 2) if not np.isnan(rsi[last]) else None
                ki["macd_hist"] = round(float(macd_hist[last]), 4) if not np.isnan(macd_hist[last]) else None
                if len(vol) > 6:
                    avg5 = vol[-6:-1].mean()
                    ki["vol_ratio_5d"] = round(float(vol[-1] / avg5), 2) if avg5 > 0 else None
            except Exception as e:
                log.warning("[Insight] talib计算失败 %s: %s", pure, e)

        # ── T263：数据可用性门（DM-373「失败 vs 无数据」家族 · 洞察面收口）────────────
        # T262 真链路矩阵实测：code=999999/000000 时四源全空（price=0 / name='' / df 空），
        # 却照常产出 advice{观望,等待方向明确,中} + trend{震荡观望} + data_date=最近交易日
        # —— 把「查无此股」包装成「经过分析的观望建议」。收口口径（两分）：
        #   ① 不在市场清单（data/stock_list.json，本地毫秒级）→「确实不存在」：请核对代码；
        #   ② 在清单但四源全空 →「数据源临时故障」：请稍后重试（不武断说查无此股）；
        #   ③ 清单本身读不到 → 按②保守口径（不把「清单故障」误判成「查无此股」）。
        _has_quote = bool(q) and (float(q.get("price") or 0) > 0 or bool(q.get("name")))
        _has_kline = df is not None and len(df) > 0
        if not (_has_quote or _has_kline):
            _in_list = None
            try:
                from ..services.selection_cache import _get_stock_list
                # T263b：`_get_stock_list()` 对「文件缺失 / JSON 损坏」是 **return []**（不抛异常），
                # 若直接 `pure in set()` 会得到 False ⇒ 把「清单本身读不到」误判成「查无此股」，
                # 与上面注释③的保守口径相反。清单为空 ⇒ 无法判断存在性 ⇒ 保持 None 走保守口径②。
                _codes = {s.get('code') for s in (_get_stock_list() or []) if s.get('code')}
                _in_list = (pure in _codes) if _codes else None
            except Exception:
                _in_list = None
            if _in_list is False:
                _no_data_reason = "code_not_found"
                _advice_reason = "未在市场中找到该代码对应的标的，请核对代码是否正确"
            else:
                _no_data_reason = "data_unavailable"
                _advice_reason = "该标的行情数据暂不可用，请稍后重试"
            return {
                "code": raw,
                "name": name,
                # T265：无数据时 quote 各字段**一律 null（不是 0）**。键保留以维持形状契约，
                # 值表达「无值」；配对 `quote_available=False` 供只读数值的消费方（AI agent /
                # 报表 / 其它前端）区分「0 = 无值」与「0 = 平盘」。
                "quote": {"price": None, "changePercent": None,
                          "turnover": None, "volume_ratio": None},
                "quote_available": False,
                # T269：形状契约对齐 —— 无数据路径恒 False（残值判据的前提是「有价」）
                "quote_stale": False,
                "key_indicators": ki,
                "key_indicators_available": False,
                "trend": {"verdict": "数据不足，暂无法判断趋势", "level": 2},
                "advice": {"action": "暂无法评估", "reason": _advice_reason, "risk": ""},
                "attribution": [],
                "updated": time.strftime('%Y-%m-%d %H:%M:%S'),
                "data_date": "",   # 无数据不标注数据日（防「数据看着是新的」误导）
                "no_data": True,
                "no_data_reason": _no_data_reason,
            }

        # ── 3. 趋势判断 ──
        trend = {"verdict": "震荡观望", "level": 2}
        if ki["ma_bull"]:
            trend["verdict"] = "短期偏强，均线多头排列"
            trend["level"] = 1
        elif "空头" in ki["ma_text"]:
            trend["verdict"] = "短期偏弱，均线空头排列"
            trend["level"] = 3
        r = ki["rsi"]
        if r is not None:
            if r > 75:
                trend["verdict"] += "，RSI超买需防回调"
            elif r < 25:
                trend["verdict"] += "，RSI超卖或迎反弹"

        # ── 4. 买卖建议（规则引擎） ──
        advice = {"action": "观望", "reason": "等待方向明确", "risk": "中"}
        if ki["ma_bull"]:
            if r is not None and r > 70:
                advice = {"action": "持有", "reason": "多头排列但RSI偏高，持有不加仓，回调再关注", "risk": "中高"}
            else:
                advice = {"action": "买入关注", "reason": "多头排列且未超买，回踩均线可关注", "risk": "中"}
        elif "空头" in ki["ma_text"]:
            if r is not None and r < 30:
                advice = {"action": "超卖观察", "reason": "空头排列但RSI超卖，急跌勿割，等企稳信号", "risk": "高"}
            else:
                advice = {"action": "卖出规避", "reason": "空头排列，反弹减仓为主", "risk": "高"}
        # 资金面修正
        cf = None
        try:
            try:
                cf = _flow_fut.result(timeout=15)
            except Exception:
                cf = None
        except Exception:
            cf = None
        if cf and cf.get("main_net"):
            mn = cf["main_net"]
            if mn > 5e7 and "买入" not in advice["action"]:
                advice = {"action": "买入关注", "reason": "主力大幅净流入，资金面强势", "risk": "中"}

        # ── 5. 异动归因（|涨跌幅|>=3% 才聚合四源） ──
        attribution = []
        pct = quote["changePercent"] or 0
        if abs(pct) >= 3:
            # 5.1 消息面
            try:
                try:
                    news = _news_fut.result(timeout=15) or []
                except Exception:
                    news = []
                for n in news[:3]:
                    t = n.get("title", "")
                    hit = None
                    for w in _BULL_KW:
                        if w in t:
                            hit = w
                            break
                    if hit is None:
                        for w in _BEAR_KW:
                            if w in t:
                                hit = w
                                break
                    if hit:
                        attribution.append({"source": "消息面", "text": "“" + t[:22] + "…”（" + hit + "）", "confidence": 2})
            except Exception:
                pass
            # 5.2 资金面
            if cf and cf.get("main_net"):
                mn = cf["main_net"]
                # DM-111：金额自适应格式化——1.2亿 比 12345万 更可读（原固定"万"单位在亿级时阅读别扭）
                amt_str = ('%.2f亿' % (mn / 1e8)) if abs(mn) >= 1e8 else ('%.0f万' % (mn / 1e4))
                src = ('东财' if str(cf.get('source', '')) == '东财实时' else '新浪')
                if mn > 5e6:
                    attribution.append({"source": "资金面", "text": "主力净流入 %s（%s），资金承接强" % (amt_str, src), "confidence": 2})
                elif mn < -5e6:
                    out_str = ('%.2f亿' % (abs(mn) / 1e8)) if abs(mn) >= 1e8 else ('%.0f万' % (abs(mn) / 1e4))
                    attribution.append({"source": "资金面", "text": "主力净流出 %s（%s），资金撤离" % (out_str, src), "confidence": 2})
            # 5.3 板块联动
            try:
                from ..services import industry_cache
                ind_map = industry_cache.get_industry_map() or {}
                ind = (ind_map.get(pure) or {}).get("industry", "")
                if ind:
                    sec_res = api_market_sectors()
                    secs = sec_res.get_json().get("sectors", [])
                    for sc in secs:
                        if sc.get("name") == ind and sc.get("pct"):
                            sp = sc["pct"]
                            if sp >= 1.5:
                                attribution.append({"source": "板块联动", "text": "所属“" + ind + "”板块当日 +" + str(sp) + "%，板块共振", "confidence": 1})
                            elif sp <= -1.5:
                                attribution.append({"source": "板块联动", "text": "所属“" + ind + "”板块当日 " + str(sp) + "%，板块拖累", "confidence": 1})
                            break
            except Exception:
                pass
            # 5.4 业绩面
            try:
                try:
                    f = _fund_fut.result(timeout=15)
                except Exception:
                    f = None
                if f:
                    pg = f.get("profit_growth")
                    if pg is not None and pg > 20:
                        attribution.append({"source": "业绩面", "text": "净利增速 +%.1f%%，业绩驱动" % pg, "confidence": 1})
                    elif pg is not None and pg < -20:
                        attribution.append({"source": "业绩面", "text": "净利增速 %.1f%%，业绩拖累" % pg, "confidence": 1})
            except Exception:
                pass

        # T269：数据日先行算出（quote_stale 与下发字段共用同一口径，禁两处各算一次）
        #
        # T269b：`_bar_date` 为空（kline future 超时 / 源故障）时**不得直接回落市场交易日**。
        #   真链路实测（busy 服务下 kline 15s 超时）：300029/430047 的 data_date 被抹成
        #   2026-10-16（= 上个交易日），`quote_stale` 恒 False —— 残值价又变回「今日实时价」，
        #   本次修复在源故障时静默失效。回落链改为：
        #     ① 本地缓存末根（毫秒级、不触网；与 detail 的 `_local_last_bar_date` 同一实现）
        #     ② 单源末根日探针（T268 `get_last_bar_date`，~2.5s，带 30s memo）
        #     ③ 最后才回落 `_data_trading_date()`（两者都取不到 = 无法判定，与旧语义一致）
        _out_date = _bar_date
        if not _out_date:
            try:
                from .favorites import _local_last_bar_date   # 延迟导入，避免模块级循环依赖
                _out_date = _local_last_bar_date(pure)
            except Exception as _e:
                log.warning("[Insight] %s 本地末根日读取失败: %s", pure, _e)
                _out_date = ''
        if not _out_date:
            try:
                from ..services.stock_service import get_last_bar_date
                _out_date = get_last_bar_date(pure) or ''
            except Exception as _e:
                log.warning("[Insight] %s 末根日探针失败: %s", pure, _e)
                _out_date = ''
        _out_date = _out_date or _data_trading_date()
        # T269：零成交 + 数据日停更 ⇒ 当前价是停牌/退市前残值，不得当「今日实时价」
        _quote_stale = _is_stale_quote(q, quote_available, _out_date)
        # ── T275：残值价态**不给方向性结论** ────────────────────────────────────────
        # T269 只收口了「价格」与「涨跌幅」，趋势/建议仍是上面规则引擎用**停更日前**的
        # K 线指标算出来的：真链路 300029（数据日 2026-07-09，距今 100+ 天）渲
        # 「短期偏强，均线多头排列 / 持有 风险:中高」，与同屏「数据已停更」披露条自相矛盾；
        # MCP agent 直接读 `advice.action` 更会把它当今日信号。
        # 口径：判据与 quote_stale 共用同一值（禁第二处各算一次），action 置「暂不评估」
        # 并说明指标所属数据日；正常/盘前/真平盘路径零改动（负控制见护栏 T3/T4）。
        if _quote_stale:
            trend = {"verdict": "数据已停更，暂不判断趋势", "level": 2}
            advice = {
                "action": "暂不评估",
                "reason": "指标取自 %s 的 K 线（已停更），不代表当前可交易信号"
                          % (_out_date or "未知日期"),
                "risk": "",
            }
        out = {
            "code": raw,
            "name": name,
            "quote": quote,
            "quote_available": quote_available,      # T265：实时源缺失/停牌 ⇒ False + quote 全 null
            # T269：有价但**非今日成交价**（停牌/退市残值）⇒ True。与 quote_available 是
            # 两个正交维度：available 答「有没有值」，stale 答「这个值是不是今天的」。
            "quote_stale": _quote_stale,
            "key_indicators": ki,
            # T265：指标是否真算出来（talib 分支未走 / NaN 时全默认值）
            "key_indicators_available": bool(
                ki["rsi"] is not None or ki["macd_hist"] is not None or ki["ma_text"] != "--"),
            "trend": trend,
            "advice": advice,
            "attribution": attribution[:5],
            "updated": time.strftime('%Y-%m-%d %H:%M:%S'),
            # M6：data_date 取「指标所在 bar 的日期」（合并实时后重算），无指标时回落交易日。
            # 原为恒定 _data_trading_date()（盘中/盘后=今天）→ 与指标日差一天。
            # T269：与 quote_stale 判据共用同一个值（`_out_date`），禁两处各算一次。
            "data_date": _out_date,
            # T263：显式数据可用性标记（空态路径 no_data=True；本正常路径恒 False）
            "no_data": False,
        }
        return out
    except Exception as e:
        log.warning("[Insight] 生成失败 %s: %s", raw, e)
        raise
    finally:
        # DM-079：无论成功/异常都要释放线程池（原只成功路径 shutdown → 异常时 4 个非 daemon 线程滞留）
        if _pool is not None:
            try:
                _pool.shutdown(wait=False)
            except Exception:
                pass


# ═══════════════ A股市场（DM-111：新页面数据源）═══════════════
# 板块分类：沪A(sh6xx) / 深A主(sz0x/2xx) / 创业板(sz3xx) / 科创板(sh688) / 北交所(bj4x/8x/9x)
_MARKET_LABEL = {'sh': '沪A', 'sz_main': '深A主', 'sz_gem': '创业板', 'kcb': '科创板', 'bj': '北交所'}


def _parse_tencent_quote(line):
    """解析腾讯批量行情单行 v_sh600000="1~名称~..."，返回 dict 或 None"""
    try:
        body = line.split('"')[1]
        f = body.split('~')
        if len(f) < 40:
            return None
        return {
            'name': f[1],
            'price': float(f[3] or 0),
            'prev_close': float(f[4] or 0),
            'change': float(f[31] or 0),
            'pct': float(f[32] or 0),
            # DM-115: 腾讯 f[37] 单位是【万元】，转成元（否则涨停股成交额显示 28.2万 而非 28.2亿）
            'amount': float(f[37] or 0) * 10000,
            'turnover': float(f[38] or 0),
        }
    except Exception:
        return None


_AGG_LOCK = threading.Lock()
_MALL_CACHE = CountedDict()  # M48：带 hit/miss 计数（原裸 dict，无任何可观测性）
_MALL_CACHE_TTL = 300  # DM-115: 全市场行情 5 分钟缓存（前端 F5/重复访问直接命中秒开，后端负责去重缓存）
_MALL_INFLIGHT = {}  # DM-115: 同键并发请求去重（首个在构建时，后续等待共享结果）
_MALL_KEY = 'all|pct|desc|p1|s10000'  # DM-118: 预热键必须与请求 key 格式一致（f"{market}|{sort}|{order}|p{page}|s{page_size}"）——DM-117 请求 key 加 p{page} 后旧预热键 'all|pct|desc' 永不命中，预热白拉
_MALL_BUILD_COUNT = 0  # DM-413（M47）：全量行情构建实际发生次数（诊断 / single-flight 护栏钩子）


def _mall_ttl():
    """DM-115: 盘中 90s 更新更及时，盘后/节假日 5 分钟不浪费请求"""
    try:
        from ..services.stock_service import is_trading_hours
        return 90 if is_trading_hours() else 300
    except Exception:
        return 300


# ── T172：全量行情缓存的「逐条 TTL」（降级档 45s，不再与成功档共用 90/300s）──────
def _mall_degraded(res):
    """T172：全量行情 payload 是否「源失败降级版」＝整页没有一条有效价。

    腾讯批量源全挂时 `quotes` 为空 ⇒ 每行 `price/pct` 都是 0，用户看到整页 0.00。
    原实现把这个降级版按 90s（盘中）/300s（盘后）钉住，源恢复也不自愈。
    """
    stocks = (res or {}).get('stocks') or []
    return not any((s.get('price') or 0) for s in stocks)


def _mall_fresh(ent):
    """T172：按条目自身 TTL 判命中（缺 `ttl` 的旧条目回落 `_mall_ttl()`）。"""
    return bool(ent) and (time.time() - ent['t']) < ent.get('ttl', _mall_ttl())


def _build_mall_all():
    """DM-115: 构建 market=all 全量响应（预热线程与首次请求共用）。
    前端请求固定 market=all&pageSize=10000&sort=pct&order=desc → 缓存键 _MALL_KEY 命中。"""
    from .selection import _get_stock_list
    stocks = _get_stock_list()
    if not stocks:
        return None
    page_stocks = sorted(stocks, key=lambda s: str(s.get('code', '')))[:10000]

    def _fetch_batch(batch):
        _out = {}
        codes = ','.join(('sh' if _is_sh_code(s.get('code', '')) else 'bj' if _is_bj_code(s.get('code', '')) else 'sz') + s['code'] for s in batch)
        text = _tencent_batch(codes)
        for line in text.strip().split('\n'):
            q = _parse_tencent_quote(line)
            if q:
                code = line.split('~')[0].split('"')[0].split('=')[0].replace('v_', '').replace('sh', '').replace('sz', '')
                _out[code] = q
        return _out

    quotes = {}
    batches = [page_stocks[i:i + 40] for i in range(0, len(page_stocks), 40)]
    if len(batches) > 1:
        with ThreadPoolExecutor(max_workers=8) as _ex:
            for _q in _ex.map(_fetch_batch, batches):
                quotes.update(_q)
    else:
        quotes.update(_fetch_batch(batches[0]) if batches else {})

    try:
        from ..services.industry_cache import get_industry_map
        _ind_map = get_industry_map() or {}
    except Exception:
        _ind_map = {}

    out = []
    for s in page_stocks:
        code = str(s.get('code', ''))
        q = quotes.get(code, {})
        m = s.get('market', '')
        _bd = '北交所' if _is_bj_code(code) else ('科创板' if code.startswith('688') else ('沪A' if (m == 'sh' or _is_sh_code(code)) else ('创业板' if code.startswith('3') else ('深A主' if code.startswith(('0', '2')) else m))))
        out.append({
            'code': code, 'name': s.get('name', ''), 'market': m, 'board': _bd,
            'price': q.get('price') or 0, 'pct': q.get('pct') or 0, 'change': q.get('change') or 0,
            'amount': q.get('amount') or 0, 'turnover': q.get('turnover') or 0,
            'industry': (_ind_map.get(code) or {}).get('industry', '') or '',
        })
    out.sort(key=lambda x: x.get('pct', 0), reverse=True)
    return {'total': len(stocks), 'stocks': out,
            'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
        'data_date': _data_trading_date(),  # DM-115: 前端显示数据时间戳
            'stats': {'total': len(stocks), 'page': 1, 'pageSize': 10000}}


# ── DM-413（M47）：全量行情默认键「进程级 single-flight」──────────────────────────
# M46 已给 top_movers 加 single-flight，但它只覆盖 `_MALL_KEY` 之外的构建；**全量行情自身**
# 仍有两处独立构建者：① 预热线程 `_build_mall_all()`（**从不登记 `_MALL_INFLIGHT`**）；
# ② 路由内联构建。二者共用同一缓存键 `_MALL_KEY` ⇒ 预热首建/重建窗口（boot 后 ~9s 起、
# 每 30s 一轮）内若有默认键请求，两边**各跑一次**全市场腾讯批量（4600+ 只 · 40/批 · 8 线程），
# 放大数据源瞬时压力（DM-161 熔断风险）。更隐蔽：两条路径的**响应结构不一致** —— 预热带
# `updated`/`data_date`，路由内联不带（前端 `AStockView.vue` 读 `d.updated` → 缺字段时"数据时间"
# 空白）⇒ 同一 URL 的响应随"谁先填缓存"而变。本函数把默认键收敛为**唯一构建者 + 唯一结构**：
# 预热与路由（默认键）统一经此 single-flight，成功写缓存、失败不写（下次可重试）。
def _get_mall_all_full(force=False):
    """single-flight 获取全量行情默认档（_MALL_KEY；路由默认键 + 预热线程共用）。

    - 非 force：先查 `_MALL_CACHE` 的 `_mall_ttl()` 快路径（盘中 90s / 盘后 300s），命中直接返回；
    - force：跳过 TTL 快路径（预热线程到期主动重建），但**仍参与 single-flight**
      —— 若有别的线程正在构建，则等待其同一结果、不重复发起；
    - 成功（结果非空）→ 写 `_MALL_CACHE` 并返回；
    - 失败（None / 异常）→ **不写缓存**：异常向上抛（由调用方兜底），None 原样返回。
    """
    _ck = _MALL_KEY
    if not force:
        with _AGG_LOCK:
            _hit = _MALL_CACHE.get(_ck)
        if _mall_fresh(_hit):                 # T172：逐条 TTL（降级档 45s）
            return _hit['d']
    with _AGG_LOCK:
        if not force:  # double-check：等锁期间可能已被 leader 填好
            _hit = _MALL_CACHE.get(_ck)
            if _mall_fresh(_hit):
                return _hit['d']
        _evt = _MALL_INFLIGHT.get(_ck)
        if _evt is None:
            _evt = threading.Event()
            _MALL_INFLIGHT[_ck] = _evt
            _leader = True
        else:
            _leader = False
    if not _leader:
        _evt.wait(timeout=35)      # 等 leader 完成（构建在锁外，故此处不会死锁）
        with _AGG_LOCK:
            _hit = _MALL_CACHE.get(_ck)
        return _hit['d'] if _hit else None
    try:
        global _MALL_BUILD_COUNT
        _MALL_BUILD_COUNT += 1
        _res = _build_mall_all()
        if _res:
            # T172：整页 0 价（行情源全挂）⇒ 降级档写极短 TTL，源恢复即自愈
            _ttl = _MALL_DEGRADED_TTL if _mall_degraded(_res) else _mall_ttl()
            with _AGG_LOCK:
                _MALL_CACHE[_ck] = {'t': time.time(), 'd': _res, 'ttl': _ttl}
            if _ck == _MALL_KEY:
                _snapshot_save()   # T660：只落盘默认键（预热/首屏用），内部节流 20s
        return _res
    finally:
        with _AGG_LOCK:
            _MALL_INFLIGHT.pop(_ck, None)
        _evt.set()


def _prewarm_mall_worker():
    """DM-115: 后端启动即预热全量行情缓存；过期前自动提前重建 → 前端访问永远命中秒开"""
    _log = logging.getLogger('stock-app')
    _log.info("▶ [A股市场] 预热线程启动（后端自动构建全量行情缓存，前端直接命中秒开）")
    time.sleep(2)  # 等 app 就绪
    try:
        _res = _get_mall_all_full()   # M47：single-flight，与并发默认键请求共享同一次构建
        if _res:
            _log.info(f"✓ [A股市场] 预热完成：{_res['total']} 只全量行情已缓存")
    except Exception as _e:
        _log.error(f"✗ [A股市场] 首次预热异常: {_e}")
    # ── 首次也构建涨跌榜（大盘页启动即秒开）──
    try:
        _mk0 = _TOP_MOVERS_KEY   # DM-406：单键上限缓存
        if _mk0 not in _cache:
            _m0 = _get_top_movers_full()   # DM-411：single-flight，与并发用户请求共享同一次构建
            if _m0 and not _m0.get('error'):
                _log.info(f"✓ [涨跌榜] 首次预热完成（{_m0.get('total')} 只）")
    except Exception as _e:
        _log.error(f"✗ [涨跌榜] 首次预热异常: {_e}")
    while True:
        time.sleep(30)  # DM-115: 30s 粒度同时管 mall(300s) 和 top_movers(60s)
        # ── A股全量行情（300s TTL，剩<90s 重建）──
        try:
            with _AGG_LOCK:
                _hit = _MALL_CACHE.get(_MALL_KEY)
            _age = (time.time() - _hit['t']) if _hit else 99999
            # T172：重建节流按**条目自身 TTL**（降级档 45s ⇒ 源挂时每 ~30s 重试一次，
            # 而不是按成功档 300s 把降级内容钉到最后）；`max(...,20)` 防降级档把循环打得更密。
            _ttl = (_hit.get('ttl', _mall_ttl()) if _hit else _mall_ttl())
            if not _hit or _age > max(_ttl - 30, 20):  # 缓存快过期/不存在 → 提前重建
                _log.info(f"▶ [A股市场] 预热重建（缓存 {int(_age)}s，TTL {_ttl}s）")
                _res = _get_mall_all_full(force=True)   # M47：仍走 single-flight（若请求正在建则加入、不重复）
                if _res:
                    _log.info(f"✓ [A股市场] 预热重建完成：{_res['total']} 只")
        except Exception as _e:
            _log.error(f"✗ [A股市场] 预热异常: {_e}")
        # ── 大盘涨跌榜（60s TTL，剩<30s 重建；避免缓存过期让用户等 5s）──
        try:
            _mk = _TOP_MOVERS_KEY   # DM-406：单键上限缓存
            _mhit = _cache.get(_mk)
            _mage = (time.time() - _mhit['t']) if _mhit else 99999
            if not _mhit or _mage > 30:
                # DM-411：force=跳过 TTL 快路径做主动重建，但仍走 single-flight
                # （若此刻恰有用户请求在构建，则加入它、不重复发起）
                _mout = _get_top_movers_full(force=True)
                if _mout and not _mout.get('error'):
                    _log.info(f"✓ [涨跌榜] 预热重建完成（缓存 {int(_mage)}s）")
        except Exception as _e:
            _log.error(f"✗ [涨跌榜] 预热异常: {_e}")


def _start_mall_prewarm():
    """幂等：模块加载即启动预热线程（后端启动自动接管，前端无需等待）"""
    if not getattr(_start_mall_prewarm, '_started', False):
        _start_mall_prewarm._started = True
        threading.Thread(target=_prewarm_mall_worker, daemon=True, name='mall-prewarm').start()


# ── DM-430（M57）：/api/market/all 各 key 响应**结构唯一**（补 updated/data_date）─────────
# M47 只把**默认键** `_MALL_KEY`（`market=all&pct&desc&p1&s10000`，走 `_build_mall_all`）收敛为唯一结构
# （含 `updated` 刷新时刻 + `data_date` 数据所属交易日）；其余键（**默认分页 `pageSize=50`**、非默认
# `sort/order`、`market=sh` 等）走**路由内联通用路径** → 返回 `{total, stocks, stats}` **无任何时间字段**
# ⇒ 同一 URL 的"数据时效"随请求参数而变；且实测 **MCP `market_all` 默认参数（page_size=50/sort=code/
# order=asc）正好命中此路径**，MCP 调用者拿不到数据时效。修＝给通用路径三处返回点统一经 `_mall_resp`
# 补 `updated`/`data_date`，与默认键结构对齐（DM-413「结构随谁先填缓存而变」的同族残留）。
def _mall_resp(total, stocks, stats):
    """`/api/market/all` 通用路径的**统一响应结构**（与 `_build_mall_all` 的键集一致）。

    `updated` = 服务端本次响应生成时刻（通用路径按请求实时构建/命中非默认键缓存）；
    `data_date` = 数据所属交易日（凌晨/盘前回溯上一交易日，与默认键同口径）。
    """
    return {
        'total': total,
        'stocks': stocks,
        'stats': stats,
        'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
        'data_date': _data_trading_date(),
    }


@bp.route('/api/market/all')
def api_market_all():
    """A股全市场列表（股票池 + 当前页批量行情），支持板块/搜索/排序/分页。
    参数：market=all|sh|sz_main|sz_gem|kcb|bj, page, pageSize, sort=code|price|pct|amount|turnover, order=asc|desc, search"""
    from .selection import _get_stock_list
    market = request.args.get('market', 'all')
    # DM-117：int() 异常守卫——?page=abc 原直接 ValueError → 500；非法入参回退默认
    try:
        page = max(1, int(request.args.get('page', 1) or 1))
    except (ValueError, TypeError):
        page = 1
    try:
        page_size = min(10000, max(10, int(request.args.get('pageSize', 50) or 50)))  # DM-111: 支持全量加载
    except (ValueError, TypeError):
        page_size = 50
    sort = request.args.get('sort', 'pct')
    order = request.args.get('order', 'desc')
    search = (request.args.get('search') or '').strip().lower()

    # DM-118：缓存 key 并入 page+pageSize——page=2 命中 page=1 缓存 / pageSize=1000 与 10000 互串（DM-107 教训复发）
    _ck = f"{market}|{sort}|{order}|p{page}|s{page_size}"
    _evt = None
    if page_size >= 1000 and not search:
        # DM-413（M47）：默认键（== 预热线程同键 _MALL_KEY）→ 统一走 single-flight 全量构建，
        # 与预热线程共享同一次构建（不再"预热 + 请求各跑一次"），并保证响应结构唯一（含 updated/data_date）。
        if _ck == _MALL_KEY:
            _full = _get_mall_all_full()
            if _full is None:   # 全量列表为空（_get_stock_list 空）→ 与通用路径同款空态（M57：结构仍含时间字段）
                return jsonify(_mall_resp(0, [], {}))
            return jsonify(_full)
        with _AGG_LOCK:
            _hit = _MALL_CACHE.get(_ck)
        if _mall_fresh(_hit):  # DM-115/T172: 逐条 TTL（盘中 90s / 盘后 300s / 降级 45s）
            return jsonify(_hit['d'])
        # DM-120：in-flight 检查与设置原子化——原 get(_ck) 与赋值 [_ck]= 均无锁，
        # 并发 miss 双双读到 None 各自构建 → 全量行情双重打源
        with _AGG_LOCK:
            _inflight = _MALL_INFLIGHT.get(_ck)
            if not _inflight:
                _evt = threading.Event()
                _MALL_INFLIGHT[_ck] = _evt
        if _inflight:
            _inflight.wait(timeout=35)
            with _AGG_LOCK:
                _hit = _MALL_CACHE.get(_ck)
            if _hit:
                return jsonify(_hit['d'])

    try:
        stocks = _get_stock_list()
        # 板块过滤（DM-111：按代码前缀判定，兼容旧 market 字段）
        def _bd(code):
            code = str(code)
            if code.startswith('688'): return 'kcb'
            # DM-122：北交所判定须先于沪市——920 段会被 startswith('9') 误判为沪市
            if _is_bj_code(code): return 'bj'
            if _is_sh_code(code): return 'sh'
            if code.startswith('3'): return 'sz_gem'
            if code.startswith(('0', '2')): return 'sz_main'
            return ''
        if market != 'all':
            stocks = [s for s in stocks if _bd(s.get('code', '')) == market]
        # 搜索
        if search:
            stocks = [s for s in stocks if search in str(s.get('code', '')).lower() or search in str(s.get('name', '')).lower()]
        total = len(stocks)
        # 排序（按 code 预排，行情在分页后取）
        stocks.sort(key=lambda s: str(s.get('code', '')))
        page_stocks = stocks[(page - 1) * page_size: page * page_size]
        if not page_stocks:
            return jsonify(_mall_resp(total, [], {}))   # M57：空页也结构对齐（含 updated/data_date）

        # 批量行情（腾讯，40 只/批；DM-115: 8 线程并发拉取，25s → 约 4s）
        def _fetch_batch(batch):
            _out = {}
            codes = ','.join(('sh' if _is_sh_code(s.get('code', '')) else 'bj' if _is_bj_code(s.get('code', '')) else 'sz') + s['code'] for s in batch)
            text = _tencent_batch(codes)
            for line in text.strip().split('\n'):
                q = _parse_tencent_quote(line)
                if q:
                    code = line.split('~')[0].split('"')[0].split('=')[0].replace('v_', '').replace('sh', '').replace('sz', '')
                    _out[code] = q
            return _out

        quotes = {}
        batches = [page_stocks[i:i + 40] for i in range(0, len(page_stocks), 40)]
        if len(batches) > 1:
            with ThreadPoolExecutor(max_workers=8) as _ex:
                for _q in _ex.map(_fetch_batch, batches):
                    quotes.update(_q)
        else:
            quotes.update(_fetch_batch(batches[0]) if batches else {})

        # 行业补全（industry_cache 全市场映射）
        try:
            from ..services.industry_cache import get_industry_map
            _ind_map = get_industry_map() or {}
        except Exception:
            _ind_map = {}

        out = []
        for s in page_stocks:
            code = str(s.get('code', ''))
            q = quotes.get(code, {})
            m = s.get('market', '')
            # DM-111：board 按代码前缀判定（兼容旧数据 market='sz'/'sh'）
            _bd = '北交所' if _is_bj_code(code) else ('科创板' if code.startswith('688') else ('沪A' if (m == 'sh' or _is_sh_code(code)) else ('创业板' if code.startswith('3') else ('深A主' if code.startswith(('0', '2')) else m))))
            out.append({
                'code': code,
                'name': s.get('name', ''),
                'market': m,
                'board': _bd,
                'price': q.get('price') or 0,
                'pct': q.get('pct') or 0,
                'change': q.get('change') or 0,
                'amount': q.get('amount') or 0,
                'turnover': q.get('turnover') or 0,
                'industry': (_ind_map.get(code) or {}).get('industry', '') or '',
            })
        # 行情排序
        reverse = order != 'asc'
        out.sort(key=lambda x: x.get(sort, 0) if sort != 'code' else str(x.get('code', '')), reverse=reverse)
        stats = {'total': total, 'page': page, 'pageSize': page_size}
        _res = _mall_resp(total, out, stats)   # M57：通用路径统一结构（补 updated/data_date）
        if page_size >= 1000 and not search:
            # T172：与默认键同口径——整页 0 价（源全挂）写降级档极短 TTL
            _ttl = _MALL_DEGRADED_TTL if _mall_degraded(_res) else _mall_ttl()
            with _AGG_LOCK:
                _MALL_CACHE[_ck] = {'t': time.time(), 'd': _res, 'ttl': _ttl}
                # 无论构建成功与否都释放 in-flight，避免后续请求无限等待
                _MALL_INFLIGHT.pop(_ck, None)
                _evt.set()
        return jsonify(_res)
    finally:
        # DM-118：无论成功/早退/异常都释放 in-flight——早退(空列表)/行情拉取异常原漏清理，
        # 同 key 后续请求 wait(35s) 全卡；与正常路径幂等
        with _AGG_LOCK:
            _MALL_INFLIGHT.pop(_ck, None)
        if _evt is not None:
            _evt.set()



# ── T660：市场缓存跨重启复用（短 TTL，新鲜度预算与既有缓存完全相同）────────────
# 病灶（实测 DM-660）：重启后首次访问 A股市场/涨跌榜要现建全市场缓存 ——
#   `top_movers` 7362ms、`market/all` 1320ms（稳态分别 15ms / 45ms）。
# 修法：把两份缓存连同**其原本的 TTL**落盘；启动时只在 TTL 内复用。
#   关键安全边界：复用窗口 == 既有缓存 TTL（涨跌榜 60s、全量 90s/盘后300s），
#   即"跨重启复用"绝不比"同进程缓存命中"更陈旧，不需要额外的陈旧标记。
_DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'data')
_SNAPSHOT_FILE = os.path.join(_DATA_DIR, 'market_snapshot.json')
_SNAPSHOT_MIN_INTERVAL = 20.0      # 写盘节流：缓存每 30~60s 重建一次，没必要每次都写
_snap_lock = threading.Lock()
_last_snap_ts = 0.0


def _snapshot_save():
    """把两份市场缓存原子落盘（节流 20s）。只在构建成功后调用。"""
    global _last_snap_ts
    with _snap_lock:
        if time.time() - _last_snap_ts < _SNAPSHOT_MIN_INTERVAL:
            return
        _last_snap_ts = time.time()
    try:
        _mall_ent = _MALL_CACHE[_MALL_KEY] if _MALL_KEY in _MALL_CACHE else None
        payload = {'saved_at': time.time(),
                   'top_movers': _cache.get(_TOP_MOVERS_KEY),
                   'mall': (dict(_mall_ent) if isinstance(_mall_ent, dict) else None)}
        os.makedirs(_DATA_DIR, exist_ok=True)
        _tmp = _SNAPSHOT_FILE + '.tmp'
        with open(_tmp, 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False)
        os.replace(_tmp, _SNAPSHOT_FILE)
    except Exception as e:
        log.debug(f"[市场缓存] 快照落盘失败: {type(e).__name__}: {e}")


def _snapshot_load():
    """启动时复用上次快照 —— 仅接受仍在**原 TTL**内的条目，过期一律丢弃（回落冷建）。"""
    try:
        with open(_SNAPSHOT_FILE, encoding='utf-8') as f:
            raw = json.load(f)
    except FileNotFoundError:
        return
    except Exception as e:
        log.warning(f"[市场缓存] 快照读取失败: {type(e).__name__}: {e}")
        return
    now = time.time()
    got = []
    tm = raw.get('top_movers')
    if isinstance(tm, dict) and isinstance(tm.get('d'), dict):
        try:
            t = float(tm.get('t') or 0)
            if 0 <= now - t < _TOP_MOVERS_TTL:
                _cache[_TOP_MOVERS_KEY] = {'d': tm['d'], 't': t}
                got.append(f"涨跌榜({int(now - t)}s)")
        except Exception:
            pass
    mall = raw.get('mall')
    if isinstance(mall, dict) and isinstance(mall.get('d'), dict):
        try:
            t = float(mall.get('t') or 0)
            ttl = float(mall.get('ttl') or _mall_ttl())
            if 0 <= now - t < ttl:
                _MALL_CACHE[_MALL_KEY] = {'t': t, 'd': mall['d'], 'ttl': ttl}
                got.append(f"全量行情({int(now - t)}s/{int(ttl)}s)")
        except Exception:
            pass
    if got:
        log.info(f"[市场缓存] ✓ 已复用上次快照：{'、'.join(got)}（跨重启免冷建）")


# DM-115: 模块加载即启动预热线程（后端自动构建全量行情缓存）
# T660：先复用快照，再起预热（预热只在 TTL 过期时才真正重建）
_snapshot_load()
_start_mall_prewarm()

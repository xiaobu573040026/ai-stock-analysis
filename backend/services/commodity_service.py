# -*- coding: utf-8 -*-
"""大宗商品（外盘 + 国内期货）数据服务。

覆盖不可再生资源（贵金属 / 能源 / 基本金属 / 农产品），核心资产品类同时给出
**国内价与国际价**，并按「国际为锚、折算后对比」计算内外价差。

数据源（全部实测，2026-11-20）：
  · 外盘实时：`hq.sinajs.cn/list=hf_GC,...`（Referer 必需，gb18030）
  · 外盘日K ：`GlobalFuturesService.getGlobalFuturesDailyKLine?symbol=GC`
  · 外盘分时：`GlobalFuturesService.getGlobalFuturesMinLine?symbol=GC`
  · 国内实时：`hq.sinajs.cn/list=nf_AU0,...`
  · 国内日K ：`InnerFuturesNewService.getDailyKLine?symbol=AU0`（沪金 2008 起 4595 条）
  · 国内分时：`InnerFuturesNewService.getMinLine?symbol=AU0`（21:00 夜盘起连续）
  · 汇率    ：`hq.sinajs.cn/list=fx_susdcny`（第 1 位 = USD/CNY）

字段口径（均与日K 交叉验证）：
  · 外盘实时第 0=现价、4=最高、5=最低；第 7/8 位**不是**昨收/开盘
  · 国内实时第 2=开盘、3=最高、4=最低、9=最新（与日K 的 o/h/l/c 完全一致）
  ⇒ 涨跌幅统一「现价 vs 日K 前收」，内外盘同口径。
"""
import json
import logging
import re
import threading
import time
import urllib.request

log = logging.getLogger('stock-app')

SINA_HQ = 'https://hq.sinajs.cn/list={codes}'
SINA_FX = 'https://hq.sinajs.cn/list=fx_susdcny'
SINA_INTL_DAILY = ('https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_=/'
                   'GlobalFuturesService.getGlobalFuturesDailyKLine?symbol={sym}')
SINA_INTL_MIN = ('https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/'
                 'GlobalFuturesService.getGlobalFuturesMinLine?symbol={sym}')
SINA_CN_DAILY = ('https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20_=/'
                 'InnerFuturesNewService.getDailyKLine?symbol={sym}')
SINA_CN_MIN = ('https://stock2.finance.sina.com.cn/futures/api/jsonp.php/var%20t=/'
               'InnerFuturesNewService.getMinLine?symbol={sym}')
_HEADERS = {
    'Referer': 'https://finance.sina.com.cn',
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36',
    'Accept-Encoding': 'identity',
}
OZ_TO_GRAM = 31.1035
LB_TO_TON = 2204.62

# market: intl=外盘 / cn=国内；anchor=对应国际锚点；factor=折算方式
# unit = 对外展示的**常规单位**；scale = 价格换算系数（原始价 × scale = 展示价）；
# unit_raw = 数据源原始单位（仅用于说明与排错）
#   实测换算依据（2026-11-21）：
#     · 沪银 AG0 源数据 元/千克 → 展示 元/克（×0.001）
#     · 美铜 HG   源数据 美分/磅 → 展示 美元/吨（×22.0462 = 2204.62/100）
#     · 铂金 PT9995 为上金所**现货**（新浪 gds_ 前缀），非期货，单独标注
COMMODITIES = [
    # ── 贵金属 ──
    {'code': 'hf_GC', 'sym': 'GC', 'market': 'intl', 'name': '纽约黄金', 'group': '贵金属', 'unit': '美元/盎司', 'exchange': 'COMEX'},
    {'code': 'hf_SI', 'sym': 'SI', 'market': 'intl', 'name': '纽约白银', 'group': '贵金属', 'unit': '美元/盎司', 'exchange': 'COMEX'},
    {'code': 'nf_AU0', 'sym': 'AU0', 'market': 'cn', 'name': '沪金主力', 'group': '贵金属', 'unit': '元/克', 'exchange': '上期所', 'anchor': 'hf_GC', 'factor': ('oz_g', 1.0), 'vat': 0.0},
    {'code': 'nf_AG0', 'sym': 'AG0', 'market': 'cn', 'name': '沪银主力', 'group': '贵金属', 'unit': '元/克', 'unit_raw': '元/千克', 'scale': 0.001, 'exchange': '上期所', 'anchor': 'hf_SI', 'factor': ('oz_g', 1.0), 'vat': 0.13},
    {'code': 'gds_PT9995', 'sym': 'PT9995', 'market': 'cn', 'name': '铂金9995', 'group': '贵金属', 'unit': '元/克', 'exchange': '上金所(现货)'},

    # ── 能源 ──
    {'code': 'hf_CL', 'sym': 'CL', 'market': 'intl', 'name': '纽约原油', 'group': '能源', 'unit': '美元/桶', 'exchange': 'NYMEX'},
    {'code': 'hf_OIL', 'sym': 'OIL', 'market': 'intl', 'name': '布伦特原油', 'group': '能源', 'unit': '美元/桶', 'exchange': 'ICE'},
    {'code': 'hf_NG', 'sym': 'NG', 'market': 'intl', 'name': '美国天然气', 'group': '能源', 'unit': '美元/百万英热', 'exchange': 'NYMEX'},
    {'code': 'hf_HO', 'sym': 'HO', 'market': 'intl', 'name': '美燃油', 'group': '能源', 'unit': '美元/加仑', 'exchange': 'NYMEX'},
    {'code': 'nf_SC0', 'sym': 'SC0', 'market': 'cn', 'name': '上海原油', 'group': '能源', 'unit': '元/桶', 'exchange': '上期能源', 'anchor': 'hf_OIL', 'factor': ('usd', 1.0), 'vat': 0.0},
    {'code': 'nf_FU0', 'sym': 'FU0', 'market': 'cn', 'name': '燃料油主力', 'group': '能源', 'unit': '元/吨', 'exchange': '上期所', 'vat': 0.0},
    {'code': 'nf_LU0', 'sym': 'LU0', 'market': 'cn', 'name': '低硫燃料油', 'group': '能源', 'unit': '元/吨', 'exchange': '上期能源'},
    {'code': 'nf_BU0', 'sym': 'BU0', 'market': 'cn', 'name': '石油沥青', 'group': '能源', 'unit': '元/吨', 'exchange': '上期所'},
    {'code': 'nf_PG0', 'sym': 'PG0', 'market': 'cn', 'name': '液化石油气', 'group': '能源', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_NR0', 'sym': 'NR0', 'market': 'cn', 'name': '20号胶', 'group': '能源', 'unit': '元/吨', 'exchange': '上期能源'},

    # ── 基本金属 ──
    {'code': 'hf_HG', 'sym': 'HG', 'market': 'intl', 'name': '美铜', 'group': '基本金属', 'unit': '美元/吨', 'unit_raw': '美分/磅', 'scale': 22.0462, 'exchange': 'COMEX'},
    {'code': 'nf_CU0', 'sym': 'CU0', 'market': 'cn', 'name': '沪铜主力', 'group': '基本金属', 'unit': '元/吨', 'exchange': '上期所', 'anchor': 'hf_HG', 'factor': ('usd_ton', 1.0), 'vat': 0.13},
    {'code': 'nf_AL0', 'sym': 'AL0', 'market': 'cn', 'name': '沪铝主力', 'group': '基本金属', 'unit': '元/吨', 'exchange': '上期所'},
    {'code': 'nf_ZN0', 'sym': 'ZN0', 'market': 'cn', 'name': '沪锌主力', 'group': '基本金属', 'unit': '元/吨', 'exchange': '上期所'},
    {'code': 'nf_PB0', 'sym': 'PB0', 'market': 'cn', 'name': '沪铅主力', 'group': '基本金属', 'unit': '元/吨', 'exchange': '上期所'},
    {'code': 'nf_NI0', 'sym': 'NI0', 'market': 'cn', 'name': '沪镍主力', 'group': '基本金属', 'unit': '元/吨', 'exchange': '上期所'},
    {'code': 'nf_SN0', 'sym': 'SN0', 'market': 'cn', 'name': '沪锡主力', 'group': '基本金属', 'unit': '元/吨', 'exchange': '上期所'},
    {'code': 'nf_AO0', 'sym': 'AO0', 'market': 'cn', 'name': '氧化铝主力', 'group': '基本金属', 'unit': '元/吨', 'exchange': '上期所'},
    {'code': 'nf_BC0', 'sym': 'BC0', 'market': 'cn', 'name': '国际铜主力', 'group': '基本金属', 'unit': '元/吨', 'exchange': '上期能源'},

    # ── 黑色系（钢铁/煤焦/铁合金）──
    {'code': 'nf_RB0', 'sym': 'RB0', 'market': 'cn', 'name': '螺纹钢主力', 'group': '黑色系', 'unit': '元/吨', 'exchange': '上期所'},
    {'code': 'nf_HC0', 'sym': 'HC0', 'market': 'cn', 'name': '热轧卷板', 'group': '黑色系', 'unit': '元/吨', 'exchange': '上期所'},
    {'code': 'nf_SS0', 'sym': 'SS0', 'market': 'cn', 'name': '不锈钢主力', 'group': '黑色系', 'unit': '元/吨', 'exchange': '上期所'},
    {'code': 'nf_I0', 'sym': 'I0', 'market': 'cn', 'name': '铁矿石主力', 'group': '黑色系', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_J0', 'sym': 'J0', 'market': 'cn', 'name': '焦炭主力', 'group': '黑色系', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_JM0', 'sym': 'JM0', 'market': 'cn', 'name': '焦煤主力', 'group': '黑色系', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_SF0', 'sym': 'SF0', 'market': 'cn', 'name': '硅铁主力', 'group': '黑色系', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_SM0', 'sym': 'SM0', 'market': 'cn', 'name': '锰硅主力', 'group': '黑色系', 'unit': '元/吨', 'exchange': '郑商所'},

    # ── 化工（原油/煤化工下游，同为不可再生衍生）──
    {'code': 'nf_TA0', 'sym': 'TA0', 'market': 'cn', 'name': 'PTA主力', 'group': '化工', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_MA0', 'sym': 'MA0', 'market': 'cn', 'name': '甲醇主力', 'group': '化工', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_L0', 'sym': 'L0', 'market': 'cn', 'name': '塑料主力', 'group': '化工', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_PP0', 'sym': 'PP0', 'market': 'cn', 'name': '聚丙烯主力', 'group': '化工', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_V0', 'sym': 'V0', 'market': 'cn', 'name': 'PVC主力', 'group': '化工', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_EG0', 'sym': 'EG0', 'market': 'cn', 'name': '乙二醇主力', 'group': '化工', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_EB0', 'sym': 'EB0', 'market': 'cn', 'name': '苯乙烯主力', 'group': '化工', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_SA0', 'sym': 'SA0', 'market': 'cn', 'name': '纯碱主力', 'group': '化工', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_FG0', 'sym': 'FG0', 'market': 'cn', 'name': '玻璃主力', 'group': '化工', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_UR0', 'sym': 'UR0', 'market': 'cn', 'name': '尿素主力', 'group': '化工', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_PF0', 'sym': 'PF0', 'market': 'cn', 'name': '短纤主力', 'group': '化工', 'unit': '元/吨', 'exchange': '郑商所'},

    # ── 农产品（可再生，保留既有覆盖）──
    {'code': 'hf_C', 'sym': 'C', 'market': 'intl', 'name': '美国玉米', 'group': '农产品', 'unit': '美分/蒲式耳', 'exchange': 'CBOT'},
    {'code': 'hf_S', 'sym': 'S', 'market': 'intl', 'name': '美国大豆', 'group': '农产品', 'unit': '美分/蒲式耳', 'exchange': 'CBOT'},
    {'code': 'hf_W', 'sym': 'W', 'market': 'intl', 'name': '美国小麦', 'group': '农产品', 'unit': '美分/蒲式耳', 'exchange': 'CBOT'},
    {'code': 'hf_BO', 'sym': 'BO', 'market': 'intl', 'name': '美黄豆油', 'group': '农产品', 'unit': '美分/磅', 'exchange': 'CBOT'},
    {'code': 'hf_SM', 'sym': 'SM', 'market': 'intl', 'name': '美黄豆粉', 'group': '农产品', 'unit': '美元/短吨', 'exchange': 'CBOT'},
    {'code': 'hf_CT', 'sym': 'CT', 'market': 'intl', 'name': '美国棉花', 'group': '农产品', 'unit': '美分/磅', 'exchange': 'ICE'},
    {'code': 'hf_KC', 'sym': 'KC', 'market': 'intl', 'name': '美国咖啡', 'group': '农产品', 'unit': '美分/磅', 'exchange': 'ICE'},
    {'code': 'hf_CC', 'sym': 'CC', 'market': 'intl', 'name': '可可', 'group': '农产品', 'unit': '美元/吨', 'exchange': 'ICE'},
    {'code': 'hf_OJ', 'sym': 'OJ', 'market': 'intl', 'name': '橙汁', 'group': '农产品', 'unit': '美分/磅', 'exchange': 'ICE'},
    {'code': 'hf_LE', 'sym': 'LE', 'market': 'intl', 'name': '活牛', 'group': '农产品', 'unit': '美分/磅', 'exchange': 'CME'},
    {'code': 'nf_A0', 'sym': 'A0', 'market': 'cn', 'name': '豆一主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_B0', 'sym': 'B0', 'market': 'cn', 'name': '豆二主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_C0', 'sym': 'C0', 'market': 'cn', 'name': '玉米主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_CS0', 'sym': 'CS0', 'market': 'cn', 'name': '淀粉主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_M0', 'sym': 'M0', 'market': 'cn', 'name': '豆粕主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_Y0', 'sym': 'Y0', 'market': 'cn', 'name': '豆油主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_P0', 'sym': 'P0', 'market': 'cn', 'name': '棕榈油主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '大商所'},
    {'code': 'nf_OI0', 'sym': 'OI0', 'market': 'cn', 'name': '菜油主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_RM0', 'sym': 'RM0', 'market': 'cn', 'name': '菜粕主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_RS0', 'sym': 'RS0', 'market': 'cn', 'name': '菜籽主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_SR0', 'sym': 'SR0', 'market': 'cn', 'name': '白糖主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_CF0', 'sym': 'CF0', 'market': 'cn', 'name': '棉花主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_CY0', 'sym': 'CY0', 'market': 'cn', 'name': '棉纱主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_JD0', 'sym': 'JD0', 'market': 'cn', 'name': '鸡蛋主力', 'group': '农产品', 'unit': '元/500千克', 'unit_raw': '元/500千克', 'exchange': '大商所'},
    {'code': 'nf_AP0', 'sym': 'AP0', 'market': 'cn', 'name': '苹果主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_CJ0', 'sym': 'CJ0', 'market': 'cn', 'name': '红枣主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '郑商所'},
    {'code': 'nf_RR0', 'sym': 'RR0', 'market': 'cn', 'name': '粳米主力', 'group': '农产品', 'unit': '元/吨', 'exchange': '大商所'},
]

_BY_CODE = {c['code']: c for c in COMMODITIES}
_BY_SYM = {c['sym'].upper(): c for c in COMMODITIES}
_GROUPS = ['贵金属', '能源', '基本金属', '黑色系', '化工', '农产品']

_RT_TTL = 3.0
_DAILY_TTL = 600.0
_MIN_TTL = 60.0
_FX_TTL = 300.0
_lock = threading.Lock()
_rt_cache = {'ts': 0.0, 'data': {}}
_daily_cache = {}
_min_cache = {}
_prv_close = {}
_fx = {'ts': 0.0, 'v': 7.1}


# ── HTTP 连接复用（T704 性能优化，实测 4 倍提升）──
# 病灶：原来每次请求都 `urllib.request.urlopen` **新建连接**，TLS 握手占大头。
#   实测同一接口连续 5 次：urllib 2344/1556/1142/1300/2218ms，requests.Session 1156/367/357/355/358ms。
#   `get_realtime` 单次 1.08s 里绝大部分就是这个握手成本。
# 修法：每个线程一个持久 Session（Flask 是多线程 WSGI，requests.Session 非线程安全 ⇒ 必须 thread-local）。
#   失败时回退 urllib，保证「优化失败也不影响功能」。
import threading

_tls = threading.local()


def _http_session():
    s = getattr(_tls, 'session', None)
    if s is None:
        import requests
        s = requests.Session()
        s.headers.update(_HEADERS)
        s.trust_env = False          # 不吃系统代理设置（本机有代理时会绕路变慢）
        _tls.session = s
    return s


def _get_gb(url, timeout=12):
    try:
        r = _http_session().get(url, timeout=timeout)
        return r.content.decode('gb18030', 'replace')
    except Exception:
        return urllib.request.urlopen(urllib.request.Request(url, headers=_HEADERS), timeout=timeout).read().decode('gb18030', 'replace')


def _get_utf8(url, timeout=15):
    try:
        r = _http_session().get(url, timeout=timeout)
        return r.content.decode('utf-8', 'replace')
    except Exception:
        return urllib.request.urlopen(urllib.request.Request(url, headers=_HEADERS), timeout=timeout).read().decode('utf-8', 'replace')


def _parse_jsonp(raw):
    m = re.search(r'=\s*\(', raw)
    if not m:
        return None
    body = raw[m.end() - 1:].strip()
    if body.startswith('(') and body.endswith(')'):
        body = body[1:-1]
    try:
        return json.loads(body)
    except Exception:
        m2 = re.search(r'[\[{].*[\]}]', body, re.S)
        try:
            return json.loads(m2.group(0)) if m2 else None
        except Exception:
            return None


def get_usdcny():
    now = time.time()
    with _lock:
        if now - _fx['ts'] < _FX_TTL:
            return _fx['v']
    try:
        raw = _get_gb(SINA_FX)
        m = re.search(r'fx_susdcny="([^"]+)"', raw)
        if m:
            v = float(m.group(1).split(',')[1])
            if 5 < v < 10:
                with _lock:
                    _fx['v'] = v
                    _fx['ts'] = now
                return v
    except Exception as e:
        log.warning(f"[Commodity] 汇率获取失败: {type(e).__name__}")
    return _fx['v']


def _parse_intl(code, payload):
    """外盘 hf_*（实测 15 字段，2026-11-21 复核）。

    [0]最新价 [1]空 [2]买价 [3]卖价 [4]最高 [5]最低 [6]时间 [7]昨收 [8]今开
    [9][10][11] 量相关 [12]日期 [13]名称 [14]0
    """
    f = payload.split(',')
    if len(f) < 13 or not f[0]:
        return None
    try:
        price = float(f[0])
    except ValueError:
        return None

    def _n(i):
        try:
            return float(f[i]) if f[i] not in ('', None) else None
        except (ValueError, IndexError):
            return None

    meta = _BY_CODE.get(code) or {}
    return {
        'price': price,
        'high': _n(4), 'low': _n(5), 'open': _n(8),
        'bid': _n(2), 'ask': _n(3),
        'prev_settle': _n(7),          # 外盘 [7] = 昨收（作"较昨收"参考）
        # 外盘 hq 的 [9]/[10]/[11] 实测为 0/2/2 这类值，不是成交量/持仓量 ⇒ 不回传假数据
        'volume': None, 'oi': None,
        'time': (f[6] or '').strip(), 'date': (f[12] or '').strip(),
        'name': meta.get('name') or (f[13] if len(f) > 13 else code),
    }


def _parse_cn(code, payload):
    """国内期货 nf_*（实测 **44** 字段，2026-11-21 复核）。

    ★ 修复（原实现取错索引 ⇒ 现价恒为 0、涨跌幅恒 -100%）：
      [0]名称 [1]时间HHMMSS [2]开盘 [3]最高 [4]最低 [5]0 [6]买价 [7]卖价
      [8]**最新价**（原来误取 [9]=0.000）[9]0 [10]**昨结算** [11]买量 [12]卖量
      [13]成交量 [14]持仓量 [15]交易所简称 [16]品种 [17]**日期**（原来误取 [18]="1"）
      [27]均价 [28..]五档盘口
    """
    f = payload.split(',')
    if len(f) < 18:
        return None
    try:
        price = float(f[8])
    except (ValueError, IndexError):
        return None
    if not price:
        # 极端保险：若 [8] 也为 0（停牌/集合竞价前），退回买价/昨结算，绝不把 0 当现价
        try:
            price = float(f[6]) or float(f[10]) or 0.0
        except (ValueError, IndexError):
            price = 0.0

    def _n(i):
        try:
            return float(f[i]) if f[i] not in ('', None) else None
        except (ValueError, IndexError):
            return None

    meta = _BY_CODE.get(code) or {}
    t = str(f[1] or '')
    if len(t) == 6 and t.isdigit():
        t = f'{t[:2]}:{t[2:4]}:{t[4:6]}'
    return {
        'price': price,
        'high': _n(3), 'low': _n(4), 'open': _n(2),
        'bid': _n(6), 'ask': _n(7),
        'prev_settle': _n(10),          # 期货涨跌幅行业口径 = 相对昨结算
        'volume': _n(13), 'oi': _n(14),
        'time': t, 'date': (f[17] or '').strip() if len(f) > 17 else '',
        'name': meta.get('name') or (f[16] if len(f) > 16 else code),
    }


def _parse_gds(code, payload):
    """上金所**现货**（gds_*，实测 12 字段，2026-11-21）。

    [0]现价 [3]买一 [4]最高 [5]最低 [6]时间 [7]昨收 [8]卖一(或高) [9]成交量
    例：gds_AUTD = 756.00,0,755.00,771.00,771.50,756.00,02:30:00,764.00,769.00,16152,1.00
    说明：没有"开盘"字段 ⇒ open 返回 None（不猜）。
    """
    f = payload.split(',')
    if len(f) < 8:
        return None
    try:
        price = float(f[0])
    except ValueError:
        return None

    def _n(i):
        try:
            return float(f[i]) if f[i] not in ('', None) else None
        except (ValueError, IndexError):
            return None

    meta = _BY_CODE.get(code) or {}
    return {
        'price': price,
        'high': _n(4), 'low': _n(5), 'open': None,
        'bid': _n(3), 'ask': _n(8),
        'prev_settle': _n(7),          # 现货只有"昨收"，UI 会标注「较前收」
        'volume': _n(9), 'oi': None,
        'time': (f[6] or '').strip(), 'date': time.strftime('%Y-%m-%d'),
        'name': meta.get('name') or code,
    }


def _fetch_realtime(codes):
    if not codes:
        return {}
    try:
        raw = _get_gb(SINA_HQ.format(codes=','.join(codes)))
    except Exception as e:
        log.warning(f"[Commodity] 实时行情失败: {type(e).__name__}: {e}")
        return {}
    out = {}
    for line in raw.strip().splitlines():
        m = re.match(r'var hq_str_((?:hf|nf|gds)_\w+)="(.*)";', line.strip())
        if not m:
            continue
        code, payload = m.group(1), m.group(2)
        if code.startswith('gds_'):
            q = _parse_gds(code, payload)
        elif code.startswith('nf_'):
            q = _parse_cn(code, payload)
        else:
            q = _parse_intl(code, payload)
        if not q:
            continue
        meta = _BY_CODE.get(code) or {}
        out[code] = {
            'code': code, 'sym': meta.get('sym', code.split('_')[-1]),
            'name': q['name'], 'group': meta.get('group', '其他'),
            'market': meta.get('market', 'intl'),
            'unit': meta.get('unit', ''), 'exchange': meta.get('exchange', ''),
            'price': q['price'], 'high': q['high'], 'low': q['low'],
            'open': q.get('open'), 'bid': q.get('bid'), 'ask': q.get('ask'),
            'prev_settle': q.get('prev_settle'),
            'volume': q.get('volume'), 'oi': q.get('oi'),
            'time': q['time'], 'date': q['date'],
        }
    return out


def get_realtime(codes=None, ttl=None):
    """实时行情。带 per-code 缓存 + 按 code 集合 single-flight（T705）。

    病灶：原来只有「codes is None（全量）」才有缓存；`get_realtime(['nf_AU0'])` 这种**精确取一只**
    每次都打新浪 hq（实测 0.36s/次，改 Session 复用前是 1.08s）。而 K 线页/详情页每次请求都要
    `get_realtime([code])` 取现价 ⇒ 每个 K 线请求白等 0.36s。
    修法：per-code 短缓存（同 ttl=3s），只抓缓存缺失的那些 code。
    """
    ttl = _RT_TTL if ttl is None else ttl
    now = time.time()
    if codes is None:
        with _lock:
            if _rt_cache['data'] and now - _rt_cache['ts'] < ttl:
                return dict(_rt_cache['data'])
        want = [c['code'] for c in COMMODITIES]
        data = _fetch_realtime(want)
        if data:
            with _lock:
                _rt_cache['data'].update(data)
                _rt_cache['ts'] = now
                for c, q in data.items():
                    _rt_by_code[c] = (now, q)
        return data

    # 精确取：先看 per-code 缓存
    out, miss = {}, []
    with _lock:
        for c in codes:
            h = _rt_by_code.get(c)
            if h and now - h[0] < ttl:
                out[c] = h[1]
            else:
                miss.append(c)
    if not miss:
        return out
    # 只抓缺的；同集合 single-flight（并发下不重复打 hq）
    gkey = '|'.join(sorted(miss))
    with _key_lock(gkey, _rt_locks, _rt_locks_guard):
        # 二次检查：等锁期间可能已被别人抓过
        still = []
        with _lock:
            for c in miss:
                h = _rt_by_code.get(c)
                if h and time.time() - h[0] < ttl:
                    out[c] = h[1]
                else:
                    still.append(c)
        if still:
            fresh = _fetch_realtime(still)
            if fresh:
                ts = time.time()
                with _lock:
                    for c, q in fresh.items():
                        _rt_by_code[c] = (ts, q)
                        _rt_cache['data'][c] = q
                    _rt_cache['ts'] = ts
                out.update(fresh)
    return out


def _key_lock(key, pool, guard):
    """按 key 取一把锁（T705 缓存击穿修复用）。锁对象按 key 复用，数量 = key 数量，可接受。"""
    with guard:
        lk = pool.get(key)
        if lk is None:
            lk = threading.Lock()
            pool[key] = lk
        return lk


# 单飞锁池：同一品种/周期在并发下只让一个线程去抓，其余等它抓好直接命中缓存
_daily_locks = {}
_daily_locks_guard = threading.Lock()
# 实时行情的 per-code 缓存与单飞锁池
_rt_by_code = {}
_rt_locks = {}
_rt_locks_guard = threading.Lock()


def fetch_daily(meta_or_code):
    meta = meta_or_code if isinstance(meta_or_code, dict) else _BY_CODE.get(str(meta_or_code))
    if not meta:
        return []
    sym, mk = meta['sym'], meta.get('market', 'intl')
    key = f'{mk}:{sym}'
    now = time.time()
    with _lock:
        hit = _daily_cache.get(key)
    if hit and now - hit[0] < _DAILY_TTL:
        return hit[1]                     # 快速路径：无锁命中
    # ── 慢路径：single-flight（T705）──
    # 病灶实测：20 并发请求同一品种的 K 线时 p50 = **26 秒**（单请求 0.3s，85 倍劣化）。
    #   根因是「检查 → 抓取 → 写缓存」全在锁外：20 个线程同时未命中 ⇒ 20 次重复抓新浪日K
    #   （4595 根）+ 20 次 pandas 解析 + GIL 争抢。经典缓存击穿。
    # 修法：按 key 加锁 + 二次检查（double-checked），后到者等锁期间数据已被第一个线程抓好。
    with _key_lock(key, _daily_locks, _daily_locks_guard):
        with _lock:
            hit = _daily_cache.get(key)
        now2 = time.time()
        if hit and now2 - hit[0] < _DAILY_TTL:
            return hit[1]
        rows = []
        try:
            if mk == 'cn':
                for r in (_parse_jsonp(_get_utf8(SINA_CN_DAILY.format(sym=sym))) or []):
                    try:
                        rows.append({'date': str(r.get('d')), 'open': float(r.get('o') or 0),
                                     'high': float(r.get('h') or 0), 'low': float(r.get('l') or 0),
                                     'close': float(r.get('c') or 0), 'volume': float(r.get('v') or 0)})
                    except (TypeError, ValueError):
                        continue
            else:
                for r in (_parse_jsonp(_get_utf8(SINA_INTL_DAILY.format(sym=sym))) or []):
                    try:
                        rows.append({'date': str(r.get('date')), 'open': float(r.get('open') or 0),
                                     'high': float(r.get('high') or 0), 'low': float(r.get('low') or 0),
                                     'close': float(r.get('close') or 0), 'volume': float(r.get('volume') or 0)})
                    except (TypeError, ValueError):
                        continue
            with _lock:
                _daily_cache[key] = (now2, rows)
            return rows
        except Exception as e:
            log.warning(f"[Commodity] 日线失败 {sym}: {type(e).__name__}: {e}")
            return []


def fetch_minline(meta_or_code):
    meta = meta_or_code if isinstance(meta_or_code, dict) else _BY_CODE.get(str(meta_or_code))
    if not meta:
        return []
    # 上金所现货（gds_*）没有分时接口 ⇒ 直接返回空，不发无意义的网络请求
    if str(meta.get('code', '')).startswith('gds_'):
        return []
    sym, mk = meta['sym'], meta.get('market', 'intl')
    key = f'min:{mk}:{sym}'
    now = time.time()
    with _lock:
        hit = _min_cache.get(key)
    if hit and now - hit[0] < _MIN_TTL:
        return hit[1]
    pts = []
    try:
        if mk == 'cn':
            for row in (_parse_jsonp(_get_utf8(SINA_CN_MIN.format(sym=sym))) or []):
                if isinstance(row, list) and len(row) >= 2:
                    try:
                        pts.append({'time': str(row[0]), 'price': float(row[1])})
                    except (ValueError, IndexError):
                        continue
        else:
            d = _parse_jsonp(_get_utf8(SINA_INTL_MIN.format(sym=sym)))
            if isinstance(d, dict):
                for i, row in enumerate(d.get('minLine_1d') or []):
                    if not isinstance(row, list) or len(row) < 5 or i == 0:
                        continue
                    try:
                        pts.append({'time': str(row[0]), 'price': float(row[1])})
                    except (ValueError, IndexError):
                        continue
        with _lock:
            _min_cache[key] = (now, pts)
        return pts
    except Exception as e:
        log.warning(f"[Commodity] 分时失败 {sym}: {type(e).__name__}: {e}")
        return []


def get_prev_close(meta_or_code):
    meta = meta_or_code if isinstance(meta_or_code, dict) else _BY_CODE.get(str(meta_or_code))
    if not meta:
        return None
    key = f"prev:{meta.get('market')}:{meta['sym']}"
    now = time.time()
    with _lock:
        hit = _prv_close.get(key)
    if hit and now - hit[0] < _DAILY_TTL:
        return hit[1]
    rows = fetch_daily(meta)
    if not rows:
        return None
    today = time.strftime('%Y-%m-%d')
    val = rows[-2]['close'] if rows[-1]['date'][:10] == today and len(rows) >= 2 else rows[-1]['close']
    with _lock:
        _prv_close[key] = (now, val)
    return val


def _anchor_fair(meta, anchor_price, fx):
    """国际锚价 → 国内计价单位（元/克、元/千克、元/桶、元/吨）。

    注意：anchor_price 是**已按展示单位换算过**的价格
    （美铜已从 美分/磅 → 美元/吨），所以这里的 factor 一律按"展示单位"定义。
    """
    fac = meta.get('factor')
    if not fac or anchor_price is None:
        return None
    kind, mult = fac
    if kind == 'oz_g':                      # 美元/盎司 → 元/克（或 ×mult 得 元/千克）
        return anchor_price * fx / OZ_TO_GRAM * mult
    if kind == 'usd':                       # 美元/桶 → 元/桶
        return anchor_price * fx * mult
    if kind == 'usd_ton':                   # 美元/吨 → 元/吨（美铜已换算到美元/吨）
        return anchor_price * fx * mult
    if kind == 'cent_lb':                   # 兼容旧配置：美分/磅 → 元/吨
        return anchor_price / 100.0 * LB_TO_TON * fx * mult
    if kind == 'usd_barrel_ton':
        return anchor_price * fx * 7.33 * mult
    return None


def scale_of(meta_or_code):
    """价格换算系数（原始价 × scale = 展示价）。未配置即 1.0。"""
    meta = meta_or_code if isinstance(meta_or_code, dict) else _BY_CODE.get(str(meta_or_code))
    if not meta:
        return 1.0
    try:
        return float(meta.get('scale') or 1.0)
    except (TypeError, ValueError):
        return 1.0


def _scale_vals(obj, keys, s):
    """就地把 obj 里 keys 的数值乘 s（保留 6 位，避免 0.001 累积误差）。"""
    if not obj or s == 1.0:
        return obj
    for k in keys:
        v = obj.get(k)
        if isinstance(v, (int, float)):
            obj[k] = round(v * s, 6)
    return obj


def _spark_of(meta, n=30):
    """近 n 根日收盘（行内迷你走势）。走 fetch_daily 的 600s 缓存 ⇒ 与 prev_close 共用一次抓取。"""
    rows = fetch_daily(meta)
    if not rows:
        return []
    return [round(float(r['close']), 4) for r in rows[-n:]]


def _stat_one(meta):
    """单个品种的 (前收, spark)。两者都基于同一份日K缓存，不额外发请求。"""
    try:
        prev = get_prev_close(meta)
        rows = fetch_daily(meta)
        spark = [round(float(r['close']), 4) for r in rows[-30:]] if rows else []
        return prev, spark
    except Exception:
        return None, []


def list_snapshot(market=None, lite=False):
    """全部品种快照。

    lite=True：**不拉 spark**，且「有昨结算的国内品种」连前收都不拉（省 53 次日K 请求）
               ⇒ 首屏 <3s；前端随后再请求一次完整版把 spark 补上。
    """
    rt = get_realtime(None)
    fx = get_usdcny()
    from concurrent.futures import ThreadPoolExecutor
    targets = [m for m in COMMODITIES if not market or m.get('market') == market]

    def _need_daily(meta):
        """国内品种有昨结算时，涨跌幅无需日K；lite 模式下就彻底跳过。"""
        if not lite:
            return True
        q = rt.get(meta['code']) or {}
        return not (meta.get('market') == 'cn' and q.get('prev_settle'))

    def _stat(meta):
        if not _need_daily(meta):
            return None, []
        return _stat_one(meta)

    prev_map, spark_map = {}, {}
    with ThreadPoolExecutor(max_workers=16) as ex:
        for m, (pv, sp) in zip(targets, ex.map(_stat, targets)):
            prev_map[m['code']] = pv
            spark_map[m['code']] = sp

    items = []
    for meta in targets:
        code = meta['code']
        q = rt.get(code) or {}
        prev = prev_map.get(code)
        price = q.get('price')
        settle = q.get('prev_settle')
        # ── 涨跌幅口径 ──
        #   国内期货/上金所现货：相对**昨结算/昨收**（行情源自带，行业惯例）
        #   外盘：相对日K前收（外盘 [7] 字段可靠性不如日K）
        base, pct_base = (settle, 'settle') if (meta.get('market') == 'cn' and settle) else (prev, 'prev_close')
        chg = pct = None
        if price and base:
            chg = round(price - base, 4)
            pct = round(chg / base * 100, 2) if base else None
        # 兜底：字段若被上游改版（如 gds_ 现货字段错位），涨跌幅会出现离谱值 ⇒ 宁可不显示
        if pct is not None and abs(pct) > 25:
            pct = None
            chg = None
        row = {
            **{k: meta.get(k) for k in ('code', 'sym', 'name', 'group', 'market', 'unit', 'exchange')},
            'price': price, 'prev_close': prev, 'prev_settle': settle,
            'change': chg, 'pct': pct, 'pct_base': pct_base,
            'high': q.get('high'), 'low': q.get('low'), 'open': q.get('open'),
            'volume': q.get('volume'), 'oi': q.get('oi'),
            'bid': q.get('bid'), 'ask': q.get('ask'),
            'time': q.get('time'), 'date': q.get('date'),
            'spark': spark_map.get(code) or [],
        }
        if meta.get('unit_raw'):
            row['unit_raw'] = meta.get('unit_raw')
        # ── 单位换算（原始价 → 常规展示单位）──
        s = scale_of(meta)
        if s != 1.0:
            _scale_vals(row, ('price', 'prev_close', 'prev_settle', 'change', 'high', 'low', 'open', 'bid', 'ask'), s)
            if row['spark']:
                row['spark'] = [round(v * s, 6) for v in row['spark']]
        # 日内位置（0=最低 1=最高）：用来画一个"日内区间条"，比单独看高低价直观
        try:
            hi, lo = row.get('high'), row.get('low')
            if hi and lo and row.get('price') and hi > lo:
                row['day_pos'] = round((row['price'] - lo) / (hi - lo), 3)
        except Exception:
            row['day_pos'] = None
        anchor = meta.get('anchor')
        if anchor:
            aq = rt.get(anchor) or {}
            am = _BY_CODE.get(anchor) or {}
            a_scale = scale_of(am)
            ap = aq.get('price')
            ap_show = round(ap * a_scale, 6) if isinstance(ap, (int, float)) else None
            fair = _anchor_fair(meta, ap_show, fx)
            # 国内价含增值税、国际价不含：折算后乘 (1+vat) 才是可比口径
            vat = meta.get('vat', 0.0)
            if fair and vat:
                fair = fair * (1 + vat)
            a_settle = aq.get('prev_settle')
            a_pct = None
            if ap and a_settle:
                a_pct = round((ap - a_settle) / a_settle * 100, 2)
            row.update({
                'anchor_code': anchor, 'anchor_name': am.get('name'),
                'anchor_price': ap_show, 'anchor_unit': am.get('unit'),
                'anchor_pct': a_pct,
                'anchor_fair': round(fair, 4) if fair else None,
                'vat': vat,
                'premium_pct': round((row['price'] - fair) / fair * 100, 2) if (row['price'] and fair) else None,
            })
        items.append(row)

    order = {g: i for i, g in enumerate(_GROUPS)}
    items.sort(key=lambda x: (order.get(x['group'], 99), x.get('market') != 'cn',
                              -(abs(x['pct']) if x['pct'] is not None else -1)))

    # ── 概览统计（前端顶部概览条用，避免前端再算一遍又算错口径）──
    scored = [i for i in items if i.get('pct') is not None]
    ups = [i for i in scored if i['pct'] > 0]
    downs = [i for i in scored if i['pct'] < 0]
    strongest = max(scored, key=lambda x: x['pct']) if scored else None
    weakest = min(scored, key=lambda x: x['pct']) if scored else None
    by_group = {}
    for g in _GROUPS:
        gs = [i for i in scored if i['group'] == g]
        if not gs:
            continue
        by_group[g] = {
            'n': len(gs),
            'up': sum(1 for i in gs if i['pct'] > 0),
            'down': sum(1 for i in gs if i['pct'] < 0),
            'avg_pct': round(sum(i['pct'] for i in gs) / len(gs), 2),
        }

    def _brief(x):
        return None if not x else {'code': x['code'], 'name': x['name'], 'pct': x['pct'], 'price': x['price'], 'unit': x['unit']}

    return {
        'items': items,
        'groups': [g for g in _GROUPS if any(i['group'] == g for i in items)],
        'fx_usdcny': round(fx, 4),
        'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
        'total': len(items),
        'intl_count': sum(1 for i in items if i['market'] == 'intl'),
        'cn_count': sum(1 for i in items if i['market'] == 'cn'),
        'stats': {
            'scored': len(scored),
            'up': len(ups), 'down': len(downs),
            'flat': len(scored) - len(ups) - len(downs),
            'strongest': _brief(strongest),
            'weakest': _brief(weakest),
            'by_group': by_group,
        },
    }


def meta_of(code):
    return _BY_CODE.get(code)


def resolve_code(raw):
    if not raw:
        return None
    s = str(raw).strip()
    if s in _BY_CODE:
        return s
    low = s.lower()
    for pref in ('hf_', 'nf_'):
        if low.startswith(pref):
            up = pref + low[len(pref):].upper()
            if up in _BY_CODE:
                return up
    up = s.upper()
    if up in _BY_SYM:
        return _BY_SYM[up]['code']
    if ('hf_' + up) in _BY_CODE:
        return 'hf_' + up
    if ('nf_' + up) in _BY_CODE:
        return 'nf_' + up
    for c in COMMODITIES:
        if c['name'] == s:
            return c['code']
    return None

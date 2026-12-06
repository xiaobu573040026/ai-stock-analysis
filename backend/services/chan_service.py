# -*- coding: utf-8 -*-
"""缠论分析服务：封装 GitHub 开源库 chan.py（ChanTrade/chan.py，开放式缠论框架）。

职责：
- 用本地 K 线数据（DataFrame）喂给 chan.py 引擎
- 计算分型/笔/线段/中枢/买卖点
- 输出结构化数据供 K 线图叠加 & AI 解读

参考：https://github.com/ChanTrade/chan.py（MIT 协议，原生支持 akshare 数据源）
"""
import os
import sys
import logging
from collections import OrderedDict

log = logging.getLogger('stock-app')

# chan.py 核心代码在 third_party/chanpy
# 2026-09-21 同步至上游 Vespa314/chan.py @429d6ed（2026-06-25），替代已停更的
# ChanTrade/chan.py fork（该 fork 停在 2025-03-28，落后上游 82 commits）。
# 本地保留改动：DataAPI/LocalAPI.py（内存数据池注入）+ Seg/EigenFX.py 的 DM-084 修复。
_CHAN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'third_party', 'chanpy')

# 缠论结果缓存（同 ktype+code 10 分钟，避免每次重复几十秒计算）
_CHAN_CACHE = OrderedDict()
_CHAN_CACHE_MAX = 512  # 缓存容量上限：LRU 弹出最旧，防止无界增长撑爆内存
_DF_POOL_MAX = 256     # 本地数据池容量上限（等价控制内存占用）
import threading as _th
_CHAN_LOCK = _th.Lock()

# 缠论分析窗口：完整版应对"已知的全部历史至今"做分析，与 K 线图全量数据严格对齐，
# 保证用户往前翻到任意历史位置都能看到缠论标记（笔/线段/中枢/买卖点/背驰）。
# A 股日 K 最多约 30 年 × 250 交易日 ≈ 7500 根，实测 8413 根全量分析约 13s，
# 在前后端 60s 超时内，且结果 10 分钟缓存后毫秒级返回。设 20000 作为安全上限，
# 覆盖所有 A 股全量历史，同时避免极端异常数据导致超时。
_CHAN_WINDOW = 20000
if _CHAN_DIR not in sys.path:
    sys.path.insert(0, _CHAN_DIR)

try:
    from Chan import CChan
    from ChanConfig import CChanConfig
    from Common.CEnum import AUTYPE, KL_TYPE
    from DataAPI.LocalAPI import LocalStockAPI
    # 绕过 chan.py 的 custom: 数据源机制（其函数内 exec+eval 在 CPython 局部作用域
    # 找不到动态 import 的名字，是 chan.py 自身的坑）——直接 patch GetStockAPI
    def _chan_get_stock_api(self):
        return LocalStockAPI
    CChan.GetStockAPI = _chan_get_stock_api

    # [历史兼容] 上游 @429d6ed 已彻底移除 logging（func_util.py 不再有 logger / FileHandler），
    # 本段原为旧版 ChanTrade fork 防 cchan.log 写爆磁盘而设，现为无害空转，保留以防版本回退。
    try:
        import logging as _chan_lg
        _chan_lg.getLogger('ChanMaLogger').setLevel(_chan_lg.ERROR)
        for _h in list(_chan_lg.getLogger('ChanMaLogger').handlers):
            try:
                _h.close()
                _chan_lg.getLogger('ChanMaLogger').removeHandler(_h)
            except Exception:
                pass
        # 清掉导入时 FileHandler 顺手创建的空日志文件
        import os as _os
        _cchan = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), '..', '..', 'cchan.log')
        if _os.path.exists(_cchan):
            try:
                _os.remove(_cchan)
            except Exception:
                pass
    except Exception:
        pass

    _CHAN_OK = True
except Exception as e:
    _CHAN_OK = False
    log.error(f"[Chan] 缠论引擎导入失败: {e}")


def _t(t):
    """CTime → 'YYYY-MM-DD' 字符串"""
    try:
        return f"{t.year:04d}-{t.month:02d}-{t.day:02d}"
    except Exception:
        return str(t)


def _bi_list(chan, lv):
    """提取笔列表：[{start, start_time, end, end_time, dir}]

    已做清洗，保证输出严格时间有序（供前端图表 setData，乱序会抛错/不渲染）：
    1. 剔除非法笔（start_time > end_time，chan.py 尾部合并产生的脏数据）
    2. 按 (start_time, end_time) 去重（chan.py 会复制历史笔到列表尾部）
    3. 按 start_time 升序排序
    """
    out = []
    try:
        kl_datas = chan.kl_datas.get(lv)
        if not kl_datas:
            return out
        for bi in kl_datas.bi_list:
            try:
                bklu = bi.get_begin_klu()
                eklu = bi.get_end_klu()
                st, et = _t(bklu.time), _t(eklu.time)
                if st > et:  # 剔除脏笔
                    continue
                out.append({
                    'start': round(float(bklu.close), 3),
                    'start_time': st,
                    'end': round(float(eklu.close), 3),
                    'end_time': et,
                    'dir': 'up' if bi.dir.value == 1 else 'down',
                })
            except Exception:
                continue
    except Exception as e:
        log.warning(f"[Chan] 笔提取失败: {e}")
    seen = set()
    uniq = []
    for b in sorted(out, key=lambda x: (x['start_time'], x['end_time'])):
        k = (b['start_time'], b['end_time'], b['start'], b['end'])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(b)
    return uniq


def _zs_list(chan, lv):
    """提取中枢列表：[{begin_time, high, low, end_time}, ...]"""
    out = []
    try:
        kl_datas = chan.kl_datas.get(lv)
        if not kl_datas:
            return out
        # 按 begin_time 升序排序（解决 lightweight-charts setData 乱序抛错/不渲染）
        zs_list = sorted(kl_datas.zs_list, key=lambda z: z.begin.time)
        for zs in zs_list:
            try:
                out.append({
                    'begin_time': _t(zs.begin.time),
                    'high': round(float(zs.high), 3),
                    'low': round(float(zs.low), 3),
                    'end_time': _t(zs.end.time),
                })
            except Exception:
                continue
    except Exception as e:
        log.warning(f"[Chan] 中枢提取失败: {e}")
    return out


def _bsp_list(chan, lv):
    """提取买卖点：[{time, type, buy, is_sure}]  type: 1买/2买/3买/1卖/2卖/3卖（按时间升序）

    is_sure：该买卖点所依附的笔是否已确定。False = "待确认"——缠论永远按"当前帧"计算，
    未确定的买卖点会随新 K 线重画甚至消失（这是"马后炮"体感的来源）。前端据此降级渲染。
    """
    out = []
    try:
        # get_latest_bsp(number=0) 取全部：集合与旧的 get_bsp() 完全一致（同源于 bsp_iter 的
        # 数据，仅排序相反），但避免 get_bsp 已 deprecated 的打印，内部按 bi.idx 归并更高效
        for bp in chan.get_latest_bsp(number=0):
            try:
                types = [t.value for t in bp.type]
                buy = bp.is_buy
                label = '买' if buy else '卖'
                out.append({
                    'time': _t(bp.klu.time),
                    'price': round(float(bp.klu.close), 3),
                    'type': types[0] if types else '?',
                    # DM-218（T81）：新增 types —— 暴露原始 bp.type 全列表（纯新增，不动 type/label/buy）。
                    # 同一买卖点可同时属于多类（如 ['2','3b']），旧字段 type 只取 types[0] 会折叠该信息；
                    # 前端不消费此字段（useKline 只用 label/buy/is_sure/time/price），纯可观测性补充。
                    'types': list(types),
                    'label': f"{types[0] if types else '?'}{label}",
                    'buy': buy,
                    # CBS_Point 自身无 is_sure，取其依附的笔（线段级则取线段）的确定状态
                    'is_sure': bool(getattr(bp.bi, 'is_sure', True)),
                    'level': 'bi',  # DM-120：前端用 level==='seg' 区分线段级买卖点（原缺字段恒为笔级判定）
                })
            except Exception:
                continue
    except Exception as e:
        log.warning(f"[Chan] 买卖点提取失败: {e}")
    out.sort(key=lambda b: b['time'])
    return out


def _fractal_list(bi_list):
    """从笔列表推导分型（每笔的起止点即顶/底分型）。

    dir=up : start=底分型(bottom), end=顶分型(top)
    dir=down: start=顶分型(top), end=底分型(bottom)
    返回 [{time, price, type: 'top'|'bottom'}] 按时间升序。
    """
    frac = {}
    for b in bi_list:
        if b['dir'] == 'up':
            frac[b['start_time']] = ('bottom', b['start'])
            frac[b['end_time']] = ('top', b['end'])
        else:
            frac[b['start_time']] = ('top', b['start'])
            frac[b['end_time']] = ('bottom', b['end'])
    out = [{'time': t, 'price': p, 'type': tp} for t, (tp, p) in frac.items()]
    out.sort(key=lambda x: x['time'])
    return out


def _segment_list(chan, lv):
    """提取线段列表（完整版）：[{start, start_time, end, end_time, dir}]，时间升序去重。"""
    out = []
    try:
        kl_datas = chan.kl_datas.get(lv)
        if not kl_datas:
            return out
        for seg in kl_datas.seg_list:
            try:
                bklu = seg.get_begin_klu()
                eklu = seg.get_end_klu()
                st, et = _t(bklu.time), _t(eklu.time)
                if st > et:
                    continue
                out.append({
                    'start': round(float(bklu.close), 3),
                    'start_time': st,
                    'end': round(float(eklu.close), 3),
                    'end_time': et,
                    'dir': 'up' if seg.is_up() else 'down',
                })
            except Exception:
                continue
    except Exception as e:
        log.warning(f"[Chan] 线段提取失败: {e}")
    seen = set()
    uniq = []
    for s in sorted(out, key=lambda x: (x['start_time'], x['end_time'])):
        k = (s['start_time'], s['end_time'], s['start'], s['end'])
        if k in seen:
            continue
        seen.add(k)
        uniq.append(s)
    return uniq


def _seg_zs_list(chan, lv):
    """提取线段中枢列表（完整版）：[{begin_time, high, low, end_time}]。"""
    out = []
    try:
        kl_datas = chan.kl_datas.get(lv)
        if not kl_datas:
            return out
        zs_list = sorted(kl_datas.segzs_list, key=lambda z: z.begin.time)
        for zs in zs_list:
            try:
                out.append({
                    'begin_time': _t(zs.begin.time),
                    'high': round(float(zs.high), 3),
                    'low': round(float(zs.low), 3),
                    'end_time': _t(zs.end.time),
                })
            except Exception:
                continue
    except Exception as e:
        log.warning(f"[Chan] 线段中枢提取失败: {e}")
    return out


def _seg_bsp_list(chan, lv):
    """提取线段买卖点（完整版）：[{time, type, buy, label, is_sure}] 按时间升序。

    is_sure 语义同 _bsp_list，此处取所依附线段的确定状态。
    """
    out = []
    try:
        kl_datas = chan.kl_datas.get(lv)
        if not kl_datas:
            return out
        # 与 _bsp_list 同口径：用 get_latest_bsp(0) 取代 getSortedBspList()，集合一致仅顺序相反
        for bp in kl_datas.seg_bs_point_lst.get_latest_bsp(0):
            try:
                types = [t.value for t in bp.type]
                buy = bp.is_buy
                label = '买' if buy else '卖'
                out.append({
                    'time': _t(bp.klu.time),
                    'price': round(float(bp.klu.close), 3),
                    'type': types[0] if types else '?',
                    'label': f"{types[0] if types else '?'}{label}",
                    'buy': buy,
                    'is_sure': bool(getattr(bp.bi, 'is_sure', True)),
                    'level': 'seg',  # DM-120：线段级买卖点标记（前端置信度 90 + "线段级"文案）
                })
            except Exception:
                continue
    except Exception as e:
        log.warning(f"[Chan] 线段买卖点提取失败: {e}")
    out.sort(key=lambda b: b['time'])
    return out


def _beichi_list(chan, lv):
    """标准 MACD 面积背驰（完整版，基于 chan.py Cal_MACD_area 全量红绿柱面积）。

    笔级别(bi) + 线段级别(seg) 各自独立判断相邻同向段：
    - 顶背驰：向上段创新高，但 MACD 面积 < 前一同向向上段 → 上攻动能衰竭
    - 底背驰：向下段创新低，但 MACD 面积 < 前一同向向下段 → 下杀动能衰竭
    返回 [{time, price, type: 'top'|'bottom', level: 'bi'|'seg'}] 按时间升序。
    """
    out = []
    try:
        kl_datas = chan.kl_datas.get(lv)
        if not kl_datas:
            return out
        for level, lst in (('bi', kl_datas.bi_list), ('seg', kl_datas.seg_list)):
            prev_up = prev_down = None
            seen_end = set()
            for s in lst:
                try:
                    # DM-120：CSeg 无 Cal_MACD_area（仅 CBi 有）→ 原对 seg 调用 AttributeError 被吞，线段背驰恒空；
                    # seg 用 Cal_MACD_slope（斜率近似力度，同降序比较语义）兜底
                    if hasattr(s, 'Cal_MACD_area'):
                        area = float(s.Cal_MACD_area())
                    else:
                        area = float(s.Cal_MACD_slope())
                    eku = s.get_end_klu()
                    et = _t(eku.time)
                except Exception:
                    continue
                if et in seen_end:  # 去重虚拟笔/重复段
                    continue
                seen_end.add(et)
                ep = float(eku.close)
                if s.is_up():
                    if prev_up is not None and ep >= prev_up['p'] and area < prev_up['a']:
                        out.append({'time': et, 'price': ep, 'type': 'top', 'level': level})
                    prev_up = {'p': ep, 'a': area}
                else:
                    if prev_down is not None and ep <= prev_down['p'] and area < prev_down['a']:
                        out.append({'time': et, 'price': ep, 'type': 'bottom', 'level': level})
                    prev_down = {'p': ep, 'a': area}
    except Exception as e:
        log.warning(f"[Chan] 背驰计算失败: {e}")
    out.sort(key=lambda x: (x['time'], x['level']))
    return out


def _load_kline_fast(code):
    """优先从本地 stock_cache 读 K 线（毫秒级），失败返回 None。

    stock_cache/{纯代码}.csv 由选股引擎预缓存（列: time,open,high,low,close,volume,...）。
    归一化为 date/open/high/low/close/volume，供 chan.py LocalStockAPI 消费。
    """
    import pandas as pd
    try:
        pure = code.replace('sh', '').replace('sz', '').replace('bj', '').replace('.', '').strip()
        cache_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'data', 'stock_cache')
        path = os.path.join(cache_dir, f'{pure}.csv')
        if not os.path.exists(path):
            return None
        df = pd.read_csv(path, encoding='utf-8')
        if df is None or df.empty:
            return None
        # 归一化日期列
        if 'time' in df.columns and 'date' not in df.columns:
            df = df.rename(columns={'time': 'date'})
        if 'date' not in df.columns:
            return None
        df['date'] = pd.to_datetime(df['date'])
        for col in ('open', 'high', 'low', 'close', 'volume'):
            if col not in df.columns:
                return None
            df[col] = pd.to_numeric(df[col], errors='coerce')
        df = df[['date', 'open', 'high', 'low', 'close', 'volume']].dropna().reset_index(drop=True)
        if len(df) < 60:
            return None
        return df
    except Exception as e:
        log.warning(f"[Chan] 本地K线读取失败 {code}: {e}")
        return None


def analyze_chan(df, code, ktype='day', force=False):
    """跑缠论，返回 {bi, zs, bsp, error} 结构化数据。带 10 分钟缓存（按 ktype+code 隔离）。

    df: 系统 K 线 DataFrame（date/open/high/low/close/volume 列）
    ktype: day/week/month —— 数据来自对应周期 K 线
    force: True 时跳过 10 分钟缓存强制重算（盘中缠论轮询重算用，拿到最新 K 线后的新结构）
    失败返回 {'error': msg}。
    """
    import time as _t
    now = _t.time()
    # DM-120：key 并入数据长度——monitor 传 tail(300) 与图表全量（8800+根）结果不同却共用
    # f'{ktype}:{code}'，monitor 的 300 根缠论结构会污染图表全量缓存（历史笔/中枢/买卖点消失）
    cache_key = f'{ktype}:{code}:{0 if df is None else len(df)}'
    if not force:
        with _CHAN_LOCK:
            cached = _CHAN_CACHE.get(cache_key)
            if cached and now - cached[0] < 600:
                _CHAN_CACHE.move_to_end(cache_key)  # LRU 命中即提升到最新
                return cached[1]
    if not _CHAN_OK:
        return {'error': '缠论引擎未加载（chan.py 导入失败）'}
    if df is None or len(df) < 60:
        return {'error': f'K线数据不足（{0 if df is None else len(df)}条，需≥60条）'}

    # 有界窗口：只分析最近 N 根（见 _CHAN_WINDOW 说明），既保证速度又与图表最新数据对齐
    if len(df) > _CHAN_WINDOW:
        df = df.tail(_CHAN_WINDOW).reset_index(drop=True)

    bsp_warning = None
    try:
        config = CChanConfig({
            'trigger_step': False,
            'skip_step': 0,
            'print_warning': False,
            'auto_skip_illegal_sub_lv': True,
            'kl_data_check': True,
            'max_kl_misalgin_cnt': 10,
            'max_kl_inconsistent_cnt': 20,
            'bi_strict': True,
        })
        lv = KL_TYPE.K_DAY
        # 数据放入本地 API 池：键用 f"{ktype}:{code}" 对齐 _CHAN_CACHE（同股不同周期不串数据）。
        # DM-099：再加进程内唯一后缀——同 code+ktype 并发（页面加载 + nc=1 盘中重算轮询）时，
        # 各请求写独立池键，杜绝"后写者覆盖先写者 → 先写者 CChan 读到别人 df → 缠论结果错乱"；
        # LocalStockAPI 按 self.code 查池，key 仅为字典标识，加后缀不影响读取。
        pool_key = f"{cache_key}:{id(df)}:{_t.time_ns()}"
        with _CHAN_LOCK:
            LocalStockAPI._DF_POOL[pool_key] = df
            while len(LocalStockAPI._DF_POOL) > _DF_POOL_MAX:
                LocalStockAPI._DF_POOL.pop(next(iter(LocalStockAPI._DF_POOL)))  # 弹出最旧入库项，防无界增长
        # // 池键改为 composite，须让 CChan/LocalStockAPI 用同一复合键读取（LocalAPI 按 self.code 查池）
        # DM-101：构造器已执行完整 load（Chan.py:51-53 `for _ in self.load()` + GetStockAPI
        # 已 patch 为 LocalStockAPI 用本地池）——原实现又手动 load_stock_data + 二次 load，
        # 同一批 K 线喂两遍：kl_datas 翻倍（实测 300 根 → 600 根）+ 缠论计算量翻倍（实测 2.0 倍耗时）。
        try:
            chan = CChan(code=pool_key, lv_list=[lv], config=config, autype=AUTYPE.QFQ)
        except Exception as e:
            # chanpy 库缺陷：周线/月线等长周期数据会触发 BSPointList.add_bsp1
            # 的 `assert bsp1_list[-1].bi.idx < bsp.bi.idx`（空消息 AssertionError）。
            # 构造器异常：对象引用丢失 → 降级返回明确错误（原二次 load 可"保留结构"，
            # 但那是重复喂数据算出来的，结构本身已不可信）
            bsp_warning = f"买卖点计算跳过（{type(e).__name__}）"
            log.warning(f"[Chan] {code} {ktype} 构造降级: {type(e).__name__}: {e}")
            return {'error': bsp_warning, 'code': code, 'ktype': ktype, 'kl_count': len(df)}

        bi_list = _bi_list(chan, lv)
        result = {
            'code': code,
            'ktype': ktype,
            'bi': bi_list,
            'segments': _segment_list(chan, lv),
            'fractals': _fractal_list(bi_list),
            'zs': _zs_list(chan, lv),
            'seg_zs': _seg_zs_list(chan, lv),
            'bsp': _bsp_list(chan, lv) if not bsp_warning else [],
            'seg_bsp': _seg_bsp_list(chan, lv) if not bsp_warning else [],
            'beichi': _beichi_list(chan, lv) if not bsp_warning else [],
            'kl_count': len(df),
        }
        if bsp_warning:
            result['warning'] = bsp_warning
        with _CHAN_LOCK:
            _CHAN_CACHE[cache_key] = (_t.time(), result)
            _CHAN_CACHE.move_to_end(cache_key)
            while len(_CHAN_CACHE) > _CHAN_CACHE_MAX:
                _CHAN_CACHE.popitem(last=False)  # 弹出最旧，防止无界增长
        log.info(f"[Chan] ✓ {code} {ktype} 笔{len(result['bi'])} 线段{len(result['segments'])} 中枢{len(result['zs'])} 买卖点{len(result['bsp'])} 背驰{len(result['beichi'])}{' ' + bsp_warning if bsp_warning else ''}")
        return result
    except Exception as e:
        log.error(f"[Chan] {code} {ktype} 分析异常: {e}")
        return {'error': f"缠论分析异常: {str(e)[:120]}"}

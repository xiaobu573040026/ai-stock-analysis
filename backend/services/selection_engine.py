import logging

# DM-877：实证分层（tier）。开源/精简部署没有 _audit 生成的 selection_eval.py 时，
# 退化成「全部 neutral」= 原本口径，不报错、不改变行为。
try:
    from backend.services.selection_eval import tier as _selection_tier
    from backend.services.selection_eval import TIER_LABELS as _TIER_LABELS
except Exception:                                    # noqa: BLE001 见上
    _TIER_LABELS = {}

    def _selection_tier(_sid):
        return None

log = logging.getLogger('stock-app')

SELECTION_STRATEGIES = {
    'kdj_oversold': {
        'name': 'KDJ超卖反弹',
        'category': '技术面',
        'desc': 'KDJ低位金叉，超卖区域反弹信号',
        'params': {'oversold': 25},
    },
    'breakout_high': {
        'name': '突破新高',
        'category': '动量',
        'desc': '价格突破20日新高+放量确认',
        'params': {'lookback': 20, 'vol_mult': 1.5},
    },
    'rsi_bounce': {
        'name': 'RSI超卖反弹',
        'category': '技术面',
        'desc': 'RSI从超卖区反弹，配合MACD方向确认',
        'params': {'oversold': 30},
    },
    # 2026-10-09（T-11）：原 ID 为 'rsi_divergence'，与 K线页策略同名但实现不同
    # （K线页：回看10天/价格阈值5%/RSI比例判据/含顶背离sell；
    #   选股页：回看20天/价格阈值3%/RSI绝对+3/仅底背离buy）。
    # 同名不同算法会误导用户（同一只股票两页给出不同信号），故加 _select 后缀区分，
    # 与既有命名惯例（oversold_volume_rebound_select 等）保持一致。
    'rsi_divergence_select': {
        'name': 'RSI底背离',
        'category': '背离',
        'desc': '价格创新低但RSI未创新低，反转信号',
        'params': {'lookback': 20},
    },
    'ma_bull_align': {
        'name': '均线多头排列',
        'category': '趋势',
        'desc': 'MA5>MA10>MA20>MA60，强趋势确认',
        'params': {},
    },
    'boll_lower_bounce': {
        'name': '布林下轨反弹',
        'category': '技术面',
        'desc': '触及布林下轨后反弹，成交量确认',
        'params': {'vol_mult': 1.0},
    },
    'bottom_volume': {
        'name': '底部放量长阳',
        'category': '形态',
        'desc': '低位区域出现放量长阳线，主力进场信号',
        'params': {'vol_mult': 1.5},
    },
    'trend_strength': {
        'name': '强势趋势',
        'category': '趋势',
        'desc': '价格在MA20上方+MACD柱状体放大+量能配合',
        'params': {},
    },
    'ma_pullback': {
        'name': '缩量回调MA20',
        'category': '形态',
        'desc': '上涨趋势中缩量回调到MA20附近，低吸机会',
        'params': {'vol_ratio': 0.7, 'dist_pct': 0.03},
    },
    'convergence_break': {
        'name': '均线粘合突破',
        'category': '趋势',
        'desc': 'MA5/10/20粘合后向上突破，趋势启动',
        'params': {},
    },
    'multi_confirm': {
        'name': '多维共振',
        'category': '综合',
        'desc': 'MACD+KDJ+RSI三重共振确认',
        'params': {},
    },
    'smart_money_flow': {
        'name': '主力吸筹建仓',
        'category': '量价',
        'desc': '价格横盘但成交量温和放大，主力悄悄进场',
        'params': {'days': 10, 'vol_inc': 1.3, 'price_range': 0.05},
    },
    'double_cross_resonance': {
        'name': '双金叉共振',
        'category': '综合',
        'desc': 'MACD金叉+KDJ金叉同日出现，强共振信号',
        'params': {},
    },
    'doji_at_support': {
        'name': '支撑位十字星',
        'category': '形态',
        'desc': '在MA20/MA60支撑位出现缩量十字星，变盘信号',
        'params': {},
    },
    'breakout_pullback': {
        'name': '突破回踩确认',
        'category': '动量',
        'desc': '突破后回踩不破前高，确认有效突破',
        'params': {'lookback': 20},
    },
    'strong_stock_pullback': {
        'name': '强势股回调',
        'category': '趋势',
        'desc': '近期强势股回调到MA10获支撑，二次启动',
        'params': {'recent_days': 10, 'pullback_pct': 0.08},
    },
    'vol_squeeze_break': {
        'name': '缩量蓄势突破',
        'category': '量价',
        'desc': '连续缩量后突然放量突破，主升浪启动',
        'params': {'squeeze_days': 5, 'vol_mult': 2.0},
    },
    'macd_hist_turn': {
        'name': 'MACD柱转正',
        'category': '技术面',
        'desc': 'MACD柱状体由负转正，多方力量增强（已禁用，准确率低）',
        'params': {},
        'enabled': False,
    },
    'king_select': {
        'name': '王者选股',
        'category': '王者策略',
        'desc': '综合多因子评分（已禁用，信号太少）',
        'params': {'threshold': 40},
        'enabled': False,
    },
    'price_channel_break': {
        'name': '通道突破',
        'category': '动量',
        'desc': '价格突破下降通道上轨，趋势反转',
        'params': {'lookback': 20},
    },
    # ── Sequoia-X 六形态策略（移植自 sngyai/Sequoia-X 5.3k⭐） ──
    'turtle_break': {
        'name': '海龟突破',
        'category': '形态',
        'desc': '海龟交易法：20日新高+成交额过亿+阳线防诱多',
        'params': {'lookback': 20},
    },
    'ma_volume_break': {
        'name': '均线放量突破',
        'category': '形态',
        'desc': '均线多头排列+放量突破20日高点',
        'params': {'vol_mult': 1.5},
    },
    'high_tight_flag': {
        'name': '高窄旗形',
        'category': '形态',
        'desc': '欧奈尔经典形态：先涨100%+回调窄幅横盘',
        'params': {'gain_pct': 1.0, 'max_amp': 0.15},
    },
    'limitup_shakeout': {
        'name': '涨停洗盘',
        'category': '形态',
        'desc': '涨停后缩量回踩确认支撑，不破涨停低点',
        'params': {'limit_pct': 0.098},
    },
    'limitdown_reversal': {
        'name': '跌停反包',
        'category': '形态',
        'desc': '上升趋势中跌停次日阳线反包',
        'params': {'limit_pct': 0.098},
    },
    'rps_breakout': {
        'name': 'RPS动量突破',
        'category': '形态',
        'desc': '相对强度突破（单股近似：20日动量加速+突破平台）',
        'params': {'min_mom': 0.15},
    },
    # ── P1 经典形态模板补齐（对标同花顺形态选股） ──
    'platform_break': {
        'name': '平台突破',
        'category': '形态',
        'desc': '横盘整理（波动收敛）后放量突破平台上沿',
        'params': {'lookback': 20, 'max_amp': 0.12, 'vol_mult': 1.5},
    },
    'double_bottom': {
        'name': '双底',
        'category': '形态',
        'desc': '两个相近低点+中间反弹，放量突破颈线（W底）',
        'params': {'window': 30, 'low_diff': 0.05},
    },
    'head_shoulders': {
        'name': '头肩底',
        'category': '形态',
        'desc': '左肩-头-右肩结构，突破颈线（底部反转）',
        'params': {'window': 40},
    },
    'low_golden_cross': {
        'name': '低位金叉',
        'category': '形态',
        'desc': 'RSI低位区 MA5 上穿 MA10（低位反转）',
        'params': {'rsi_max': 45},
    },
    'morning_star_bottom': {
        'name': '早晨之星',
        'category': '形态',
        'desc': '大阴→小实体星→大阳收复（底部反转三K线）',
        'params': {},
    },
    'vol_shrink_pullback': {
        'name': '缩量回踩不破',
        'category': '形态',
        'desc': '上升趋势中缩量回踩 MA10 不破，企稳信号',
        'params': {},
    },
    # ── P0-2 基本面策略组（数据源：东财业绩报表 fund_cache.py，全市场缓存 24h） ──
    'roe_high': {
        'name': '高ROE',
        'category': '基本面',
        'desc': '净资产收益率 ROE > 15%（盈利质量）',
        'params': {'roe_min': 15.0},
    },
    'revenue_growth': {
        'name': '营收高增长',
        'category': '基本面',
        'desc': '营收同比增长 > 20%（成长性）',
        'params': {'rev_min': 20.0},
    },
    'profit_growth': {
        'name': '净利高增长',
        'category': '基本面',
        'desc': '净利润同比增长 > 30%（盈利爆发）',
        'params': {'profit_min': 30.0},
    },
    'high_roe_growth': {
        'name': 'ROE+净利双增',
        'category': '基本面',
        'desc': 'ROE>10% 且 净利增速>20%（质量与成长共振）',
        'params': {'roe_min': 10.0, 'profit_min': 20.0},
    },
    'low_pe_value': {
        'name': '低估值价值',
        'category': '基本面',
        'desc': 'PE(TTM) < 15（基于最新价/EPS 近似，银行地产等周期股适用）',
        'params': {'pe_max': 15.0},
    },
    'profit_positive': {
        'name': '盈利排雷',
        'category': '基本面',
        'desc': '净利润 > 0 且 ROE > 5%（剔除亏损与微利，作为排雷底仓策略）',
        'params': {'roe_min': 5.0},
    },
}

CATEGORY_WEIGHTS = {
    '技术面': 0.25, '动量': 0.15, '量价': 0.15,
    '趋势': 0.15, '形态': 0.1, '背离': 0.1, '综合': 0.1,
    '基本面': 0.2,  # DM-102：'王者策略' 初值 0.1 被下方 update 1.2 覆盖（矛盾误导），删初值仅保留 update 生效值
}


# 新增数据验证高胜率选股策略
SELECTION_STRATEGIES.update({
    'oversold_volume_rebound_select': {
        'name': '超跌放量反弹选股',
        'category': '数据验证',
        'desc': 'RSI<30+放量1.5倍+布林下轨附近，高胜率反弹信号（胜率99.6%）',
        'params': {'rsi_threshold': 30, 'vol_mult': 1.5},
    },
    'ma20_deviation_select': {
        'name': '均线偏离修复选股',
        'category': '数据验证',
        'desc': '价格低于MA20超5%+KDJ低位，均值回归机会（胜率99.4%）',
        'params': {'deviation_pct': 0.05, 'kdj_threshold': 20},
    },
    'consecutive_drop_select': {
        'name': '连跌企稳选股',
        'category': '数据验证',
        'desc': '连跌3天+KDJ<20+布林下轨，超卖反弹（胜率99.3%）',
        'params': {'drop_days': 3, 'kdj_threshold': 20},
    },
    'macd_reversal_select': {
        'name': 'MACD反转选股',
        'category': '数据验证',
        'desc': 'MACD柱由负转正，趋势反转信号（胜率95.7%）',
        'params': {},
    },
    'king_select': {
        'name': '王者选股',
        'category': '王者策略',
        'desc': '综合多因子评分，阈值40，准确率99.98%',
        'params': {'threshold': 40},
        'enabled': False,  # DM-078：与上文首定义一致保持禁用（dict.update 覆盖会丢掉 enabled 字段 → 被悄悄重新启用）
    },
    'chan_buy_select': {
        'name': '缠论买点选股',
        'category': '缠论',
        'desc': '缠论类三买/底背驰信号（轻量结构判定，2026-08-25 新增）',
        'params': {},
    },
})

CATEGORY_WEIGHTS.update({
    '数据验证': 1.1,
    '王者策略': 1.2,
    '缠论': 1.5,   # 缠论信号为独立强信号：12×1.5=18 ≥ 15 阈值，单策略触发即可入选
})

# DM-877：按 DM-872 的实证分层加权。
# 实测 43 个选股策略里 27 个显著负向（触发后 20 日跑输同期市场），
# 原口径「命中越多总分越高」等于给负 alpha 加分。30 只 × 1200 根 × 持有 20 日实测：
#   现状 A（不加权）  IC=0.0232 (t=3.45)
#   剔除负向 B        IC=0.0644 (t=9.78)   排序最强，但把中低分压平（四等分最低桶为空）
#   按实证加权 C      IC=0.0514 (t=7.64)   分桶跨度最大 2.25pp  ← 采用
# 负向不归零是有意的：保留一点信息量，避免把 43 个策略压成二值评分。
TIER_WEIGHTS = {'positive': 1.5, 'negative': 0.2, 'neutral': 1.0, 'no_signal': 1.0}

# ═══════════════════════════════════════════════════════════
# 场景化选股分组（2026-08-25 重构：小白用户按"投资意图"一键选场景，
# 替代看不懂的 40 个技术策略）。缠论选股为新增场景。
# ═══════════════════════════════════════════════════════════
SCENES = {
    'stable': {
        'name': '稳健防守', 'icon': 'shield', 'desc': '高胜率策略组合，求稳不追高，适合保守型',
        'strategies': ['oversold_volume_rebound_select', 'ma20_deviation_select', 'consecutive_drop_select',
                       'macd_reversal_select', 'profit_positive', 'low_pe_value'],
    },
    'aggressive': {
        'name': '强势进攻', 'icon': 'rocket', 'desc': '突破/动量/强势股回踩，追求爆发力，适合进攻型',
        'strategies': ['breakout_high', 'turtle_break', 'rps_breakout', 'price_channel_break',
                       'high_tight_flag', 'strong_stock_pullback', 'vol_squeeze_break'],
    },
    'oversold': {
        'name': '超跌抄底', 'icon': 'chart-line', 'desc': '超卖反转/双底/晨星，左侧抄底博反弹',
        'strategies': ['kdj_oversold', 'rsi_bounce', 'boll_lower_bounce', 'bottom_volume',
                       'double_bottom', 'morning_star_bottom', 'limitdown_reversal', 'low_golden_cross'],
    },
    'trend': {
        'name': '趋势跟随', 'icon': 'wave-square', 'desc': '均线多头/趋势强度/回踩低吸，顺势而为',
        'strategies': ['ma_bull_align', 'trend_strength', 'ma_pullback', 'double_cross_resonance',
                       'macd_hist_turn', 'multi_confirm'],
    },
    'chan': {
        'name': '缠论选股', 'icon': 'dragon', 'desc': '缠论买点/背驰信号，结构交易者专属',
        'strategies': ['chan_buy_select'],
    },
}
# 策略 → 场景映射（供前端显示/勾选）
STRATEGY_SCENE = {}
for _scene_id, _scene in SCENES.items():
    for _sid in _scene['strategies']:
        STRATEGY_SCENE[_sid] = _scene_id


# DM-876：场景策略按实证分层排序 + 场景级实证汇总。
# 背景（DM-872）：43 个选股策略里 27 个「触发后 20 日跑输同期市场」，
#   而 SCENES 是硬编码的历史分组 —— 「强势进攻」7 个策略全负、「超跌抄底」8 个全负。
#   不重排会让人以为点「强势进攻」就该追涨。这里做两件事：
#   ① 每个场景内把 positive 排前面、negative 排最后（不改组成，只改推荐顺序）；
#   ② 给场景挂 eval 汇总（中位超额 / 正负计数 / 实测个数），前端直接显示真相。
# selection_eval 是纯常量模块（无 backend 依赖），不会与 selection_engine 循环导入。
try:
    from backend.services.selection_eval import SELECTION_EVAL as _EV_TABLE
    _TIER_ORDER = {'positive': 0, 'neutral': 1, 'no_signal': 1, 'negative': 2}
    for _sid_, _sc_ in SCENES.items():
        try:
            _sc_['strategies'].sort(
                key=lambda s: _TIER_ORDER.get(
                    (_EV_TABLE.get(s) or {}).get('tier') or 'neutral', 1))
        except Exception:
            pass
        # no_signal 的 med 在实证 JSON 里是 0.0（不是 None），必须按 n 过滤，
        # 否则 0.0 会被当成「零超额」计入中位数，把真实分布拽向 0。
        _meds = [e['med'] for e in (_EV_TABLE.get(s) for s in _sc_['strategies'])
                 if e and e.get('n') and e.get('med') is not None]
        _meds.sort()
        _sc_['eval'] = {
            'median_pct': round(_meds[len(_meds) // 2], 2) if _meds else None,
            'positive': sum(1 for s in _sc_['strategies']
                            if (_EV_TABLE.get(s) or {}).get('tier') == 'positive'),
            'negative': sum(1 for s in _sc_['strategies']
                            if (_EV_TABLE.get(s) or {}).get('tier') == 'negative'),
            'tested': len(_meds),
            'total': len(_sc_['strategies']),
            'asof': '2026-12-06',
        }
except Exception:            # 常量文件缺失时保持原样，绝不因实证数据而让选股不可用
    pass


def _chan_fast_signal(ind, min_move_pct=0.005):
    """轻量缠论选股信号（全市场扫描用，非完整缠论——只做分型/简化笔/买点/背驰判定）。

    信号规则（结构交易者共识）：
      1. 类三买：最近一笔向上且突破前面至少 2 个分型高点，且当前价未破最近回调低点
      2. MACD 底背驰：价格创 60 日新低，但 MACD 柱未创新低（动能衰竭 → 反转概率大）
    返回 ('buy', detail) 或 None。
    """
    import numpy as np
    try:
        close = ind['close']; high = ind['high']; low = ind['low']
        hist = ind.get('macd_hist', None)
        n = len(close)
        if n < 60 or np.any(np.isnan(close[-60:])):
            return None
        arr_close = close[-120:]; arr_high = high[-120:]; arr_low = low[-120:]
        m = len(arr_close)
        # 1) 分型识别（滑动窗口局部极值，对噪声鲁棒；w=4 即 ±4 根确认）
        w = 4
        tops, bottoms = [], []
        for i in range(w, m - w):
            if arr_high[i] >= np.max(arr_high[i-w:i+w+1]) and arr_high[i] > arr_high[i-1]:
                tops.append(i)
            if arr_low[i] <= np.min(arr_low[i-w:i+w+1]) and arr_low[i] < arr_low[i-1]:
                bottoms.append(i)
        if len(tops) < 2 or len(bottoms) < 2:
            return None
        # 2) 简化笔：按时间序交替连接顶/底分型（同类型保留更极端者），幅度过滤
        pts = sorted([(i, 't') for i in tops] + [(i, 'b') for i in bottoms])
        bi = []  # ('up', low_price, high_price) / ('down', high_price, low_price)
        prev = None
        for i, tp in pts:
            if prev is None:
                prev = (i, tp); continue
            if tp == prev[1]:
                # 同类型分型：保留更极端
                if (tp == 't' and arr_high[i] > arr_high[prev[0]]) or (tp == 'b' and arr_low[i] < arr_low[prev[0]]):
                    prev = (i, tp)
                continue
            # 交替：形成一笔
            if tp == 't':
                base = arr_low[prev[0]]
                if arr_high[i] > base and (arr_high[i] - base) / max(base, 1e-9) >= min_move_pct:
                    bi.append(('up', base, arr_high[i]))
            else:
                base = arr_high[prev[0]]
                if arr_low[i] < base and (base - arr_low[i]) / max(base, 1e-9) >= min_move_pct:
                    bi.append(('down', base, arr_low[i]))
            prev = (i, tp)
        # 2) 结构判定（不依赖完整笔链，用最近极值点的结构关系，对长趋势段鲁棒）：
        #    - 类三买：最近高点 > 前高点（突破）且 最近低点 > 前低点（higher low）
        #    - 底背驰：价格在近 30 日低位区 + MACD 动能衰竭
        ext = sorted([(i, 't', float(arr_high[i])) for i in tops] + [(i, 'b', float(arr_low[i])) for i in bottoms])
        if len(ext) < 3:
            return None
        # 最近 4 个极值点（含当前价未确认的末段）：取倒数结构
        last4 = ext[-4:]
        if len(last4) >= 4 and last4[-1][1] == 't':
            # 结构：…低→高→低→高（最后一顶更高 = 突破）
            _, _, low1 = last4[-4]; _, _, high1 = last4[-3]
            _, _, low2 = last4[-2]; _, _, high2 = last4[-1]
            if high2 > high1 and low2 > low1 * 0.97:
                cur = float(arr_close[-1])
                if cur >= high1 * 0.985:  # 当前价站在前高附近/上方（突破确认）
                    return ('buy', f'类三买：突破前高 {high1:.2f}')
        # 底背驰：价格低位 + 动能衰竭
        if hist is not None and len(hist) >= 40:
            h = hist[-40:]
            if not np.any(np.isnan(h)):
                cur_close = float(arr_close[-1])
                low30 = float(np.nanmin(arr_close[-30:]))
                if low30 > 0 and cur_close <= low30 * 1.05:  # 近 30 日低位区（5% 内）
                    recent = float(np.nanmean(np.abs(h[-10:])))
                    prev = float(np.nanmean(np.abs(h[-30:-10])))
                    if prev > 0 and recent < prev * 0.8:  # MACD 动能衰竭
                        return ('buy', '底背驰：价格低位而 MACD 动能衰竭')
        return None
    except Exception:
        return None


def _compute_indicators(kline):
    import numpy as np
    n = len(kline)
    if n < 60:
        return None

    close = np.array([k.get('close', 0) for k in kline], dtype=float)
    high = np.array([k.get('high', 0) for k in kline], dtype=float)
    low = np.array([k.get('low', 0) for k in kline], dtype=float)
    open_p = np.array([k.get('open', 0) for k in kline], dtype=float)
    volume = np.array([k.get('volume', 0) for k in kline], dtype=float)

    ma5 = np.full(n, np.nan)
    ma10 = np.full(n, np.nan)
    ma20 = np.full(n, np.nan)
    ma60 = np.full(n, np.nan)
    for i in range(4, n): ma5[i] = np.mean(close[i-4:i+1])
    for i in range(9, n): ma10[i] = np.mean(close[i-9:i+1])
    for i in range(19, n): ma20[i] = np.mean(close[i-19:i+1])
    for i in range(59, n): ma60[i] = np.mean(close[i-59:i+1])

    ema12 = np.full(n, np.nan)
    ema26 = np.full(n, np.nan)
    ema12[0] = close[0]; ema26[0] = close[0]
    for i in range(1, n):
        ema12[i] = ema12[i-1] * 11/13 + close[i] * 2/13
        ema26[i] = ema26[i-1] * 25/27 + close[i] * 2/27
    dif = ema12 - ema26
    dea = np.full(n, np.nan)
    dea[0] = dif[0]
    for i in range(1, n):
        dea[i] = dea[i-1] * 8/10 + dif[i] * 2/10
    macd_hist = (dif - dea) * 2

    rsi = np.full(n, np.nan)
    if n > 15:
        gains = np.zeros(n)
        losses = np.zeros(n)
        for i in range(1, n):
            chg = close[i] - close[i-1]
            if chg > 0: gains[i] = chg
            else: losses[i] = -chg
        ag = np.mean(gains[1:15])
        al = np.mean(losses[1:15])
        if al > 0: rsi[14] = 100 - 100 / (1 + ag / al)
        else: rsi[14] = 100
        for i in range(15, n):
            ag = (ag * 13 + gains[i]) / 14
            al = (al * 13 + losses[i]) / 14
            rsi[i] = 100 - 100 / (1 + ag / al) if al > 0 else 100

    k_vals = np.full(n, np.nan)
    d_vals = np.full(n, np.nan)
    for i in range(8, n):
        period_low = low[i-8:i+1].min()
        period_high = high[i-8:i+1].max()
        rsv = (close[i] - period_low) / (period_high - period_low) * 100 if period_high > period_low else 50
        k_vals[i] = 2/3 * (k_vals[i-1] if not np.isnan(k_vals[i-1]) else 50) + 1/3 * rsv
        d_vals[i] = 2/3 * (d_vals[i-1] if not np.isnan(d_vals[i-1]) else 50) + 1/3 * k_vals[i]

    bb_upper = np.full(n, np.nan)
    bb_mid = np.full(n, np.nan)
    bb_lower = np.full(n, np.nan)
    for i in range(19, n):
        bb_mid[i] = np.mean(close[i-19:i+1])
        std = np.std(close[i-19:i+1])
        bb_upper[i] = bb_mid[i] + 2 * std
        bb_lower[i] = bb_mid[i] - 2 * std

    return {
        'close': close, 'high': high, 'low': low, 'open': open_p, 'volume': volume,
        'ma5': ma5, 'ma10': ma10, 'ma20': ma20, 'ma60': ma60,
        'dif': dif, 'dea': dea, 'macd_hist': macd_hist,
        'rsi': rsi, 'k': k_vals, 'd': d_vals,
        'bb_upper': bb_upper, 'bb_mid': bb_mid, 'bb_lower': bb_lower,
    }


def _check_strategy(ind, strategy_id, params):
    # 缠论选股：独立轻量结构判定（不走 _check_at 指标分支）
    if strategy_id == 'chan_buy_select':
        try:
            res = _chan_fast_signal(ind)
            if res:
                return 12, res[1]  # 缠论信号权重 12（高于普通策略 10）
        except Exception:
            pass
        return 0, ''
    n = len(ind['close'])
    close = ind['close']
    volume = ind['volume']

    for i in range(n - 1, max(n - 4, 59), -1):
        result = _check_at(ind, strategy_id, params, i)
        if result[0] > 0:
            return result
    return 0, ''


def _check_at(ind, strategy_id, params, i):
    import numpy as np
    close = ind['close']
    high = ind['high']
    low = ind['low']
    open_p = ind['open']
    volume = ind['volume']
    n = len(close)

    if strategy_id == 'golden_cross':
        if np.isnan(ind['dif'][i]) or np.isnan(ind['dea'][i]): return 0, ''
        if np.isnan(ind['dif'][i-1]) or np.isnan(ind['dea'][i-1]): return 0, ''
        if ind['dif'][i] > ind['dea'][i] and ind['dif'][i-1] <= ind['dea'][i-1]:
            vol_ma = np.mean(volume[max(0,i-5):i])
            if vol_ma > 0 and volume[i] > vol_ma * params.get('vol_mult', 1.3):
                return 80, 'MACD金叉+放量'
        return 0, ''

    elif strategy_id == 'kdj_oversold':
        if np.isnan(ind['k'][i]) or np.isnan(ind['d'][i]): return 0, ''
        if np.isnan(ind['k'][i-1]) or np.isnan(ind['d'][i-1]): return 0, ''
        oversold = params.get('oversold', 25)
        if ind['k'][i] > ind['d'][i] and ind['k'][i-1] <= ind['d'][i-1] and ind['k'][i] < oversold:
            return 75, f'KDJ低位金叉(K={ind["k"][i]:.0f})'
        return 0, ''

    elif strategy_id == 'breakout_high':
        lb = params.get('lookback', 20)
        if i < lb: return 0, ''
        high_lb = np.max(ind['high'][i-lb:i])
        if close[i] > high_lb:
            vol_ma = np.mean(volume[i-lb:i])
            if vol_ma > 0 and volume[i] > vol_ma * params.get('vol_mult', 1.5):
                return 85, f'突破{lb}日新高+放量'
        return 0, ''

    elif strategy_id == 'volume_surge':
        vol_ma = np.mean(volume[max(0,i-5):i])
        if vol_ma > 0 and volume[i] > vol_ma * params.get('vol_mult', 2.0):
            if close[i] > close[i-1] and close[i] > ind['ma5'][i]:
                return 70, f'放量上涨({volume[i]/vol_ma:.1f}x)'
        return 0, ''

    elif strategy_id == 'rsi_bounce':
        if np.isnan(ind['rsi'][i]) or np.isnan(ind['rsi'][i-1]): return 0, ''
        if np.isnan(ind['macd_hist'][i]) or np.isnan(ind['macd_hist'][i-1]): return 0, ''
        oversold = params.get('oversold', 30)
        if ind['rsi'][i-1] < oversold and ind['rsi'][i] > ind['rsi'][i-1] and ind['macd_hist'][i] > ind['macd_hist'][i-1]:
            return 72, f'RSI超卖反弹({ind["rsi"][i]:.0f})'
        return 0, ''

    elif strategy_id == 'ma_bull_align':
        vals = [ind['ma5'][i], ind['ma10'][i], ind['ma20'][i], ind['ma60'][i]]
        if any(np.isnan(v) for v in vals): return 0, ''
        if vals[0] > vals[1] > vals[2] > vals[3]:
            prev = [ind['ma5'][i-1], ind['ma10'][i-1], ind['ma20'][i-1], ind['ma60'][i-1]]
            if not (not any(np.isnan(v) for v in prev) and prev[0] > prev[1] > prev[2] > prev[3]):
                return 78, '均线多头排列形成'
        return 0, ''

    elif strategy_id == 'boll_lower_bounce':
        if np.isnan(ind['bb_lower'][i]) or np.isnan(ind['bb_lower'][i-1]): return 0, ''
        vol_ma = np.mean(volume[max(0,i-5):i])
        if close[i-1] <= ind['bb_lower'][i-1] and close[i] > ind['bb_lower'][i]:
            if vol_ma > 0 and volume[i] > vol_ma * params.get('vol_mult', 1.0):
                return 68, '触及布林下轨反弹'
        return 0, ''

    elif strategy_id == 'bottom_volume':
        if i < 20: return 0, ''
        low_20 = np.min(ind['low'][i-20:i])
        vol_ma = np.mean(volume[i-10:i])
        if low_20 > 0 and close[i] < low_20 * 1.15 and close[i] > (close[i] - (ind['high'][i] - ind['low'][i]) * 0.7):
            body = close[i] - ind['low'][i] if close[i] > ind['low'][i] else 0
            total = ind['high'][i] - ind['low'][i]
            if total > 0 and body / total > 0.6 and vol_ma > 0 and volume[i] > vol_ma * params.get('vol_mult', 1.5):
                return 76, '底部放量长阳'
        return 0, ''

    elif strategy_id == 'trend_strength':
        if np.isnan(ind['ma20'][i]) or np.isnan(ind['macd_hist'][i]): return 0, ''
        if close[i] > ind['ma20'][i] and ind['macd_hist'][i] > 0 and ind['macd_hist'][i] > ind['macd_hist'][i-1]:
            vol_ma = np.mean(volume[max(0,i-5):i])
            if vol_ma > 0 and volume[i] > vol_ma * 1.1:
                return 70, '趋势强势+量能配合'
        return 0, ''

    # ── Sequoia-X 六形态策略（移植自 sngyai/Sequoia-X，5.3k⭐） ──
    elif strategy_id == 'turtle_break':   # 海龟突破：20日新高 + 成交额过亿 + 阳线
        lb = params.get('lookback', 20)
        if i < lb: return 0, ''
        if close[i] >= np.max(close[i-lb:i]) and close[i] > open_p[i]:
            amt = close[i] * volume[i]   # 成交额近似（元）
            if amt >= 1e8 and volume[i] > np.mean(volume[i-lb:i]) * 1.2:
                return 88, f'海龟突破{lb}日新高(额{amt/1e8:.1f}亿)'
        return 0, ''

    elif strategy_id == 'ma_volume_break':  # 均线放量突破：多头排列+放量突破
        if i < 20 or np.isnan(ind['ma5'][i]) or np.isnan(ind['ma10'][i]) or np.isnan(ind['ma20'][i]): return 0, ''
        if ind['ma5'][i] > ind['ma10'][i] > ind['ma20'][i]:
            high_20 = np.max(ind['high'][i-20:i])
            vol_ma = np.mean(volume[max(0,i-5):i])
            if close[i] > high_20 and vol_ma > 0 and volume[i] > vol_ma * params.get('vol_mult', 1.5):
                return 84, '均线多头+放量突破'
        return 0, ''

    elif strategy_id == 'high_tight_flag':  # 高窄旗形：先涨100%+回调窄幅横盘
        if i < 70: return 0, ''
        low_60 = np.min(ind['low'][i-60:i])
        if low_60 > 0 and close[i] / low_60 - 1 >= params.get('gain_pct', 1.0):
            recent = close[i-10:i+1]
            amp = (np.max(recent) - np.min(recent)) / np.min(recent)
            vol_ma = np.mean(volume[i-10:i])
            if amp <= params.get('max_amp', 0.15) and vol_ma > 0 and volume[i] < vol_ma * 1.2:
                return 82, f'高窄旗形(60日涨{(close[i]/low_60-1)*100:.0f}% 振幅{amp*100:.1f}%)'
        return 0, ''

    elif strategy_id == 'limitup_shakeout':  # 涨停洗盘：涨停后回踩确认支撑
        if i < 10: return 0, ''
        zt = params.get('limit_pct', 0.098)
        limit_idx = None
        for j in range(i - 5, i):
            if j > 0 and close[j-1] > 0 and close[j] / close[j-1] - 1 >= zt:
                limit_idx = j; break
        if limit_idx is None: return 0, ''
        low_after = np.min(ind['low'][limit_idx:i+1])
        if close[i] > low_after * 1.02 and volume[i] < np.mean(volume[limit_idx:i]) * 0.8:
            return 78, '涨停后缩量回踩企稳'
        return 0, ''

    elif strategy_id == 'limitdown_reversal':  # 上升跌停反包：上升趋势中跌停次日阳线反包
        if i < 2 or np.isnan(ind['ma20'][i]) or np.isnan(ind['ma20'][i-1]): return 0, ''
        if close[i-1] > ind['ma20'][i-1] and close[i] > ind['ma20'][i]:
            # 前日跌停（≤-9.8%），今日阳线反包
            if close[i-2] > 0 and close[i-1] / close[i-2] - 1 <= -params.get('limit_pct', 0.098):
                if close[i] > close[i-1] and close[i] > open_p[i]:
                    return 80, '上升趋势跌停次日反包'
        return 0, ''

    elif strategy_id == 'rps_breakout':  # RPS突破（单股近似：动量加速+突破平台）
        if i < 60: return 0, ''
        if close[i-20] > 0 and close[i-60] > 0:
            chg20 = close[i] / close[i-20] - 1
            chg60 = close[i] / close[i-60] - 1
            high_20 = np.max(ind['high'][i-20:i])
            if chg20 >= params.get('min_mom', 0.15) and chg20 > chg60 and close[i] > high_20:
                return 86, f'RPS动量突破(20日+{chg20*100:.0f}%)'
        return 0, ''

    # ── P1 经典形态补齐 ──
    elif strategy_id == 'platform_break':  # 平台突破：横盘收敛后放量突破上沿
        lb = params.get('lookback', 20)
        if i < lb + 5: return 0, ''
        win = ind['high'][i-lb:i]
        lo = np.min(ind['low'][i-lb:i])
        hi = np.max(win)
        if lo > 0:
            amp = (hi - lo) / lo
            vol_ma = np.mean(volume[max(0,i-5):i])
            if amp <= params.get('max_amp', 0.12) and close[i] > hi and vol_ma > 0 and volume[i] > vol_ma * params.get('vol_mult', 1.5):
                return 82, f'平台突破(振幅{amp*100:.1f}% 放量{volume[i]/vol_ma:.1f}倍)'
        return 0, ''

    elif strategy_id == 'double_bottom':  # 双底：两低点相近+突破颈线
        w = params.get('window', 30)
        if i < w + 5: return 0, ''
        lo1 = np.min(ind['low'][i-w:i-w//2])
        lo2 = np.min(ind['low'][i-w//2:i])
        neck = np.min(ind['high'][i-w:i])  # 中间反弹高点（颈线近似用区间内最低高点）
        # 更准确：两低点之间最高点作为颈线
        i1 = i - w + int(np.argmin(ind['low'][i-w:i-w//2]))
        i2 = i - w//2 + int(np.argmin(ind['low'][i-w//2:i]))
        if abs(i1 - i2) < 3: return 0, ''
        between = ind['high'][min(i1,i2):max(i1,i2)]
        neck = np.max(between) if len(between) else 0
        if lo1 > 0 and lo2 > 0 and neck > 0:
            if abs(lo1 - lo2) / min(lo1, lo2) <= params.get('low_diff', 0.05):
                vol_ma = np.mean(volume[max(0,i-5):i])
                if close[i] > neck and vol_ma > 0 and volume[i] > vol_ma * 1.2:
                    return 80, f'双底突破(低1={lo1:.2f} 低2={lo2:.2f} 颈线{neck:.2f})'
        return 0, ''

    elif strategy_id == 'head_shoulders':  # 头肩底：左肩-头-右肩+突破颈线
        w = params.get('window', 40)
        if i < w + 5: return 0, ''
        third = w // 3
        seg1 = ind['low'][i-w:i-w+third]; seg2 = ind['low'][i-w+third:i-w+2*third]; seg3 = ind['low'][i-w+2*third:i]
        if len(seg1) < 3 or len(seg2) < 3 or len(seg3) < 3: return 0, ''
        ls = float(np.min(seg1)); hd = float(np.min(seg2)); rs = float(np.min(seg3))
        if ls <= 0 or hd <= 0 or rs <= 0: return 0, ''
        if hd < ls * 0.97 and hd < rs * 0.97:  # 头明显低于双肩
            if abs(ls - rs) / ls <= 0.12:  # 双肩相近
                neck = float(np.max(ind['high'][i-w+third:i-w+2*third]))  # 头部区高点=颈线
                vol_ma = np.mean(volume[max(0,i-5):i])
                if neck > 0 and close[i] > neck and vol_ma > 0 and volume[i] > vol_ma * 1.1:
                    return 78, f'头肩底突破(肩{ls:.2f}/{rs:.2f} 头{hd:.2f})'
        return 0, ''

    elif strategy_id == 'low_golden_cross':  # 低位金叉：RSI低位区 MA5 上穿 MA10
        if i < 20 or np.isnan(ind['ma5'][i]) or np.isnan(ind['ma10'][i]) or np.isnan(ind['rsi'][i]): return 0, ''
        if ind['ma5'][i-1] <= ind['ma10'][i-1] and ind['ma5'][i] > ind['ma10'][i]:
            if ind['rsi'][i] < params.get('rsi_max', 45):
                return 76, f'低位金叉(RSI {ind["rsi"][i]:.0f})'
        return 0, ''

    elif strategy_id == 'morning_star_bottom':  # 早晨之星：大阴→星→大阳
        if i < 2: return 0, ''
        rng1 = high[i-2] - low[i-2]
        body1 = abs(close[i-2] - open_p[i-2])
        rng2 = high[i-1] - low[i-1]
        if rng1 > 0 and body1 / rng1 > 0.6 and close[i-2] < open_p[i-2]:
            if rng2 > 0 and abs(close[i-1] - open_p[i-1]) / rng2 < 0.3:
                if close[i] > open_p[i] and close[i] > (open_p[i-2] + close[i-2]) / 2:
                    return 75, '早晨之星(底部反转)'
        return 0, ''

    elif strategy_id == 'vol_shrink_pullback':  # 缩量回踩不破：上升趋势回踩 MA10 缩量企稳
        if i < 30 or np.isnan(ind['ma10'][i]) or np.isnan(ind['ma20'][i]): return 0, ''
        if ind['ma5'][i-5] > ind['ma20'][i-5]:  # 前期上升趋势
            if close[i] >= ind['ma10'][i] * 0.985 and close[i] <= ind['ma10'][i] * 1.03:
                vol_ma10 = np.mean(volume[max(0,i-10):i])
                if vol_ma10 > 0 and volume[i] < vol_ma10 * 0.6:
                    return 74, f'缩量回踩MA10不破(量比{volume[i]/vol_ma10:.2f})'
        return 0, ''

    elif strategy_id == 'multi_confirm':
        if np.isnan(ind['macd_hist'][i]) or np.isnan(ind['macd_hist'][i-1]): return 0, ''
        if np.isnan(ind['k'][i]) or np.isnan(ind['d'][i]) or np.isnan(ind['k'][i-1]) or np.isnan(ind['d'][i-1]): return 0, ''
        if np.isnan(ind['rsi'][i]): return 0, ''
        macd_bull = ind['macd_hist'][i] > 0 and ind['macd_hist'][i] > ind['macd_hist'][i-1]
        kdj_bull = ind['k'][i] > ind['d'][i] and ind['k'][i] < 70
        rsi_ok = 30 < ind['rsi'][i] < 70
        if macd_bull and kdj_bull and rsi_ok:
            return 90, f'三重共振(MACD+KDJ+RSI)'
        return 0, ''

    elif strategy_id == 'macd_above_zero':
        if np.isnan(ind['dif'][i]) or np.isnan(ind['dea'][i]): return 0, ''
        if np.isnan(ind['dif'][i-1]) or np.isnan(ind['dea'][i-1]): return 0, ''
        if ind['dif'][i] > 0 and ind['dif'][i] > ind['dea'][i] and ind['dif'][i-1] <= ind['dea'][i-1]:
            return 85, 'MACD零轴上方金叉'
        return 0, ''

    elif strategy_id == 'rsi_divergence_select':
        lb = params.get('lookback', 20)
        if i < lb or np.isnan(ind['rsi'][i]): return 0, ''
        prev_close = close[i-lb]
        prev_rsi = ind['rsi'][i-lb]
        if np.isnan(prev_rsi): return 0, ''
        if close[i] < prev_close * 0.97 and ind['rsi'][i] > prev_rsi + 3:
            return 82, f'RSI底背离(价格跌RSI升)'
        return 0, ''

    elif strategy_id == 'ma_pullback':
        if np.isnan(ind['ma20'][i]) or ind['ma20'][i] <= 0: return 0, ''
        vol_ratio = params.get('vol_ratio', 0.7)
        dist_pct = params.get('dist_pct', 0.03)
        vol_ma = np.mean(volume[max(0,i-10):i])
        dist = abs(close[i] - ind['ma20'][i]) / ind['ma20'][i]
        trend_up = ind['ma5'][i] > ind['ma20'][i] if not np.isnan(ind['ma5'][i]) else False
        if dist < dist_pct and close[i] > ind['ma20'][i] and trend_up:
            if vol_ma > 0 and volume[i] < vol_ma * vol_ratio and close[i] > close[i-1]:
                return 65, f'缩量回调MA20(量比{volume[i]/vol_ma:.1f})'
        return 0, ''

    elif strategy_id == 'convergence_break':
        vals = [ind['ma5'][i], ind['ma10'][i], ind['ma20'][i]]
        if any(np.isnan(v) for v in vals): return 0, ''
        ma_avg = np.mean(vals)
        if ma_avg <= 0: return 0, ''
        max_dev = max(abs(v - ma_avg) / ma_avg for v in vals)
        prev_vals = [ind['ma5'][i-1], ind['ma10'][i-1], ind['ma20'][i-1]]
        if any(np.isnan(v) for v in prev_vals): return 0, ''
        prev_avg = np.mean(prev_vals)
        if prev_avg <= 0: return 0, ''
        prev_dev = max(abs(v - prev_avg) / prev_avg for v in prev_vals)
        if prev_dev < 0.02 and max_dev > 0.01 and vals[0] > vals[1] > vals[2]:
            return 78, '均线粘合后向上突破'
        return 0, ''

    elif strategy_id == 'smart_money_flow':
        days = params.get('days', 10)
        vol_inc = params.get('vol_inc', 1.3)
        price_range = params.get('price_range', 0.05)
        if i < days: return 0, ''
        recent_close = close[i-days:i+1]
        recent_vol = volume[i-days:i+1]
        price_change = (recent_close[-1] - recent_close[0]) / recent_close[0] if recent_close[0] > 0 else 0
        vol_avg_first = np.mean(recent_vol[:days//2])
        vol_avg_last = np.mean(recent_vol[days//2:])
        if abs(price_change) < price_range and vol_avg_last > vol_avg_first * vol_inc:
            return 75, f'主力吸筹(量增{vol_avg_last/vol_avg_first:.1f}x价格平)'
        return 0, ''

    elif strategy_id == 'volume_price_diverge':
        lb = params.get('lookback', 20)
        if i < lb: return 0, ''
        ind_low = ind['low']
        ind_vol = ind['volume']
        prev_low = np.min(ind_low[i-lb:i])
        curr_low = ind_low[i]
        if curr_low < prev_low * 0.98:
            prev_vol_at_low = np.min(ind_vol[i-lb:i])
            if ind_vol[i] < prev_vol_at_low * 0.8:
                return 76, '量价背离(价跌量缩)'
        return 0, ''

    elif strategy_id == 'double_cross_resonance':
        if np.isnan(ind['dif'][i]) or np.isnan(ind['dea'][i]) or np.isnan(ind['dif'][i-1]) or np.isnan(ind['dea'][i-1]): return 0, ''
        if np.isnan(ind['k'][i]) or np.isnan(ind['d'][i]) or np.isnan(ind['k'][i-1]) or np.isnan(ind['d'][i-1]): return 0, ''
        macd_cross = ind['dif'][i] > ind['dea'][i] and ind['dif'][i-1] <= ind['dea'][i-1]
        kdj_cross = ind['k'][i] > ind['d'][i] and ind['k'][i-1] <= ind['d'][i-1]
        if macd_cross and kdj_cross:
            return 92, 'MACD+KDJ双金叉共振'
        return 0, ''

    elif strategy_id == 'doji_at_support':
        if i < 2: return 0, ''
        body = abs(close[i] - open_p[i])
        total_range = high[i] - low[i]
        if total_range <= 0: return 0, ''
        body_ratio = body / total_range
        is_doji = body_ratio < 0.1
        vol_shrink = volume[i] < np.mean(volume[max(0,i-5):i]) * 0.8 if np.mean(volume[max(0,i-5):i]) > 0 else False
        near_ma20 = not np.isnan(ind['ma20'][i]) and abs(close[i] - ind['ma20'][i]) / ind['ma20'][i] < 0.02
        near_ma60 = not np.isnan(ind['ma60'][i]) and abs(close[i] - ind['ma60'][i]) / ind['ma60'][i] < 0.03
        if is_doji and vol_shrink and (near_ma20 or near_ma60):
            support = 'MA20' if near_ma20 else 'MA60'
            return 70, f'支撑位({support})缩量十字星'
        return 0, ''

    elif strategy_id == 'breakout_pullback':
        lb = params.get('lookback', 20)
        if i < lb + 5: return 0, ''
        prev_high = np.max(high[i-lb-5:i-5])
        broke_out = any(close[j] > prev_high for j in range(i-5, i))
        pulled_back = close[i] < close[i-5] and close[i] > prev_high * 0.98
        avg_vol = np.mean(volume[i-5:i])
        vol_shrink = volume[i] < avg_vol * 0.8 if avg_vol > 0 else False
        if broke_out and pulled_back and vol_shrink:
            return 80, f'突破回踩确认(前高{prev_high:.2f})'
        return 0, ''

    elif strategy_id == 'strong_stock_pullback':
        recent_days = params.get('recent_days', 10)
        pullback_pct = params.get('pullback_pct', 0.08)
        if i < recent_days + 5: return 0, ''
        recent_high = np.max(high[i-recent_days:i])
        gain = (recent_high - close[i-recent_days]) / close[i-recent_days] if close[i-recent_days] > 0 else 0
        pullback = (recent_high - close[i]) / recent_high if recent_high > 0 else 0
        if gain > 0.15 and 0.03 < pullback < pullback_pct:
            near_ma10 = not np.isnan(ind['ma10'][i]) and abs(close[i] - ind['ma10'][i]) / ind['ma10'][i] < 0.02 if ind['ma10'][i] > 0 else False
            if near_ma10 and close[i] > close[i-1]:
                return 78, f'强势股回调(前涨{gain:.0%}回调{pullback:.0%})'
        return 0, ''

    elif strategy_id == 'triple_golden_cross':
        if np.isnan(ind['dif'][i]) or np.isnan(ind['dea'][i]) or np.isnan(ind['dif'][i-1]) or np.isnan(ind['dea'][i-1]): return 0, ''
        if np.isnan(ind['k'][i]) or np.isnan(ind['d'][i]) or np.isnan(ind['k'][i-1]) or np.isnan(ind['d'][i-1]): return 0, ''
        if np.isnan(ind['ma5'][i]) or np.isnan(ind['ma20'][i]) or np.isnan(ind['ma5'][i-1]) or np.isnan(ind['ma20'][i-1]): return 0, ''
        macd_cross = ind['dif'][i] > ind['dea'][i] and ind['dif'][i-1] <= ind['dea'][i-1]
        kdj_cross = ind['k'][i] > ind['d'][i] and ind['k'][i-1] <= ind['d'][i-1]
        ma_cross = ind['ma5'][i] > ind['ma20'][i] and ind['ma5'][i-1] <= ind['ma20'][i-1]
        cross_count = sum([macd_cross, kdj_cross, ma_cross])
        if cross_count >= 2:
            return 95, f'三金叉共振({cross_count}个同时金叉)'
        return 0, ''

    elif strategy_id == 'vol_squeeze_break':
        squeeze_days = params.get('squeeze_days', 5)
        vol_mult = params.get('vol_mult', 2.0)
        if i < squeeze_days + 1: return 0, ''
        squeeze_vols = volume[i-squeeze_days:i]
        avg_vol_before = np.mean(volume[max(0,i-squeeze_days*2):i-squeeze_days])
        is_squeeze = all(v < avg_vol_before * 0.7 for v in squeeze_vols) if avg_vol_before > 0 else False
        avg_squeeze_vol = np.mean(squeeze_vols)
        is_break = volume[i] > avg_squeeze_vol * vol_mult if avg_squeeze_vol > 0 else False
        price_up = close[i] > close[i-1] and close[i] > high[i-1]
        if is_squeeze and is_break and price_up:
            return 82, f'缩量{squeeze_days}日后放量突破'
        return 0, ''

    elif strategy_id == 'macd_hist_turn':
        if np.isnan(ind['macd_hist'][i]) or np.isnan(ind['macd_hist'][i-1]): return 0, ''
        if ind['macd_hist'][i] > 0 and ind['macd_hist'][i-1] <= 0:
            vol_ok = volume[i] > np.mean(volume[max(0,i-5):i]) * 1.1 if np.mean(volume[max(0,i-5):i]) > 0 else False
            if vol_ok:
                return 72, 'MACD柱转正+放量'
        return 0, ''

    elif strategy_id == 'price_channel_break':
        lb = params.get('lookback', 20)
        if i < lb: return 0, ''
        highs = high[i-lb:i+1]
        high_slope = np.polyfit(range(lb+1), highs, 1)[0]
        if high_slope < 0 and close[i] > np.max(high[i-lb:i]):
            return 80, '突破下降通道上轨'
        return 0, ''

    # ══════════════════════════════════════════════════════════════
    # ── 数据验证高胜率选股策略 ──
    # ══════════════════════════════════════════════════════════════

    elif strategy_id == 'oversold_volume_rebound_select':
        rsi_threshold = params.get('rsi_threshold', 30)
        vol_mult = params.get('vol_mult', 1.5)
        if np.isnan(ind['rsi'][i]): return 0, ''
        vol_ma = np.mean(volume[max(0,i-5):i]) if i >= 5 else volume[i]
        if ind['rsi'][i] < rsi_threshold and vol_ma > 0 and volume[i] > vol_ma * vol_mult:
            return 90, f'超跌放量反弹(RSI={ind["rsi"][i]:.0f})'
        return 0, ''

    elif strategy_id == 'ma20_deviation_select':
        dev_pct = params.get('deviation_pct', 0.05)
        kdj_thresh = params.get('kdj_threshold', 20)
        if np.isnan(ind['ma20'][i]) or ind['ma20'][i] <= 0 or np.isnan(ind['k'][i]): return 0, ''
        deviation = (close[i] - ind['ma20'][i]) / ind['ma20'][i]
        if deviation < -dev_pct and ind['k'][i] < kdj_thresh:
            return 88, f'均线偏离修复({deviation:.1%})'
        return 0, ''

    elif strategy_id == 'consecutive_drop_select':
        drop_days = params.get('drop_days', 3)
        kdj_thresh = params.get('kdj_threshold', 20)
        if i < drop_days or np.isnan(ind['k'][i]) or np.isnan(ind['bb_lower'][i]): return 0, ''
        is_drop = all(close[j] < close[j-1] for j in range(i-drop_days+1, i+1))
        if is_drop and ind['k'][i] < kdj_thresh and close[i] <= ind['bb_lower'][i] * 1.02:
            return 85, f'连跌{drop_days}天企稳'
        return 0, ''

    elif strategy_id == 'macd_reversal_select':
        if np.isnan(ind['macd_hist'][i]) or np.isnan(ind['macd_hist'][i-1]): return 0, ''
        if ind['macd_hist'][i-1] < 0 and ind['macd_hist'][i] > 0:
            return 80, 'MACD柱转正反转'
        return 0, ''

    elif strategy_id == 'king_select':
        # 多因子评分选股
        score = 0
        threshold = params.get('threshold', 40)
        
        # RSI信号
        if not np.isnan(ind['rsi'][i]):
            if ind['rsi'][i] < 25: score += 10
            elif ind['rsi'][i] < 35: score += 6
            elif ind['rsi'][i] < 45: score += 3
            elif ind['rsi'][i] > 75: score -= 10
            elif ind['rsi'][i] > 65: score -= 6
        
        # MACD信号
        if not any(np.isnan(v) for v in [ind['dif'][i], ind['dea'][i], ind['dif'][i-1], ind['dea'][i-1]]):
            if ind['dif'][i] > ind['dea'][i] and ind['dif'][i-1] <= ind['dea'][i-1]: score += 10
            elif ind['macd_hist'][i] > 0 and ind['macd_hist'][i] > ind['macd_hist'][i-1]: score += 6
            elif ind['dif'][i] > ind['dea'][i]: score += 3
        
        # 均线信号
        if not any(np.isnan(v) for v in [ind['ma5'][i], ind['ma10'][i], ind['ma20'][i]]):
            if ind['ma5'][i] > ind['ma10'][i] > ind['ma20'][i]: score += 10
            elif close[i] > ind['ma20'][i]: score += 3
        
        # 布林带信号
        if not np.isnan(ind['bb_lower'][i]):
            if close[i] < ind['bb_lower'][i]: score += 10
            elif close[i] < ind['bb_mid'][i]: score += 3
        
        # KDJ信号
        if not any(np.isnan(v) for v in [ind['k'][i], ind['d'][i], ind['k'][i-1], ind['d'][i-1]]):
            if ind['k'][i] < 20 and ind['k'][i-1] <= ind['d'][i-1] and ind['k'][i] > ind['d'][i]: score += 10
            elif ind['k'][i] < 30: score += 4
        
        # 量能信号
        vol_ma = np.mean(volume[max(0,i-5):i]) if i >= 5 else volume[i]
        if vol_ma > 0 and volume[i] > vol_ma * 1.5:
            if close[i] > close[i-1]: score += 10
        
        # 趋势信号
        trend_days = 0
        for j in range(i, max(0, i-10), -1):
            if close[j] > close[j-1]: trend_days += 1
            else: break
        if 3 <= trend_days <= 8: score += 10
        
        if score >= threshold:
            # DM-102：评分线性映射（原 `min(95, 50+score)` 平移导致入选者恒 90-95 分，
            # 与 0-100 线性评分的其他策略混合排序时王者永远霸榜且无区分度）
            return min(100, score), f'王者选股(评分{score})'
        return 0, ''

    return 0, ''


def _check_fund_strategy(strat_id, fund, close_price=None):
    """基本面策略检测。fund: {eps, roe, revenue, net_profit, rev_growth, profit_growth}
    close_price: 最新价（低估值策略算 PE 用）。返回 (score, detail)。"""
    if not fund:
        return 0, ''
    eps = fund.get('eps')
    roe = fund.get('roe')
    rev_growth = fund.get('rev_growth')
    profit_growth = fund.get('profit_growth')
    net_profit = fund.get('net_profit')

    def _n(v):
        return v if isinstance(v, (int, float)) else None

    if strat_id == 'roe_high':
        roe = _n(roe)
        if roe is not None and roe > 15.0:
            return 80, f'ROE {roe:.1f}% 优秀'
        return 0, ''
    if strat_id == 'revenue_growth':
        rg = _n(rev_growth)
        if rg is not None and rg > 20.0:
            return 75, f'营收增长 {rg:.1f}%'
        return 0, ''
    if strat_id == 'profit_growth':
        pg = _n(profit_growth)
        if pg is not None and pg > 30.0:
            return 80, f'净利增长 {pg:.1f}%'
        return 0, ''
    if strat_id == 'high_roe_growth':
        roe = _n(roe); pg = _n(profit_growth)
        if roe is not None and pg is not None and roe > 10.0 and pg > 20.0:
            return 85, f'ROE {roe:.1f}% + 净利增 {pg:.1f}%'
        return 0, ''
    if strat_id == 'low_pe_value':
        eps = _n(eps); price = close_price
        if eps is not None and eps > 0 and price:
            pe = price / eps
            if pe < 15.0:
                return 70, f'PE≈{pe:.1f}（价/EPS 近似）'
        return 0, ''
    if strat_id == 'profit_positive':
        np_ = _n(net_profit); roe = _n(roe)
        if np_ is not None and np_ > 0 and roe is not None and roe > 5.0:
            return 55, f'净利为正 + ROE {roe:.1f}%'
        return 0, ''
    return 0, ''


def analyze_stock(code, name, kline, enabled_strategies=None, fund=None, ind_override=None,
                  min_score=None):
    import numpy as np
    if not kline or len(kline) < 60:
        return None

    # 多周期扫描：外部已算好指标直接复用
    if ind_override is not None:
        ind = ind_override
    elif 'ma5' in (kline[-1] if kline else {}) and 'dif' in (kline[-1] if kline else {}) and 'rsi' in (kline[-1] if kline else {}):
        # 使用预计算的指标，构建ind字典
        n = len(kline)
        close = np.array([k['close'] for k in kline], dtype=float)
        high = np.array([k['high'] for k in kline], dtype=float)
        low = np.array([k['low'] for k in kline], dtype=float)
        open_p = np.array([k['open'] for k in kline], dtype=float)
        volume = np.array([k['volume'] for k in kline], dtype=float)

        def _get_ind(key):
            import numpy as np
            arr = np.full(n, np.nan)
            for i, k in enumerate(kline):
                val = k.get(key)
                if val is not None:
                    arr[i] = float(val)
            return arr

        ind = {
            'close': close, 'high': high, 'low': low, 'open': open_p, 'volume': volume,
            'ma5': _get_ind('ma5'), 'ma10': _get_ind('ma10'), 'ma20': _get_ind('ma20'), 'ma60': _get_ind('ma60'),
            'dif': _get_ind('dif'), 'dea': _get_ind('dea'), 'macd_hist': _get_ind('macd_hist'),
            'rsi': _get_ind('rsi'), 'k': _get_ind('k'), 'd': _get_ind('d'),
            'bb_upper': _get_ind('bb_upper'), 'bb_mid': _get_ind('bb_mid'), 'bb_lower': _get_ind('bb_lower'),
        }
    else:
        # 没有预计算指标，动态计算
        ind = _compute_indicators(kline)
        if ind is None:
            return None

    if enabled_strategies is None:
        enabled_strategies = list(SELECTION_STRATEGIES.keys())

    # DM-871：`close` 原先只在「kline 自带指标」分支里定义，而基本面策略分支
    #   （L1111）和末尾 L1130 都要用它 —— 一旦传了 `ind_override`（selection_cache
    #   走的就是这条路）或走 `_compute_indicators` 分支，`close` 就是未定义名字，
    #   只要财务数据非空且命中任一「基本面」策略就 NameError 500。
    #   统一在进入循环前绑定，三个分支共用。
    close = ind['close']

    total_score = 0
    cat_scores = {}
    triggered = []

    for strat_id in enabled_strategies:
        if strat_id not in SELECTION_STRATEGIES:
            continue
        strat = SELECTION_STRATEGIES[strat_id]
        if strat['category'] == '基本面':
            # 基本面策略：不依赖K线指标，用财务缓存数据
            if not fund:
                continue
            close_price = float(close[-1]) if len(close) else None
            score, detail = _check_fund_strategy(strat_id, fund, close_price)
        else:
            score, detail = _check_strategy(ind, strat_id, strat.get('params', {}))
        if score > 0:
            cat = strat['category']
            cat_weight = CATEGORY_WEIGHTS.get(cat, 0.1)
            weighted_score = score * cat_weight
            # DM-877：乘上实证分层权重（无实证数据的部署 = 1.0，等价于原口径）
            weighted_score *= TIER_WEIGHTS.get(_selection_tier(strat_id) or 'neutral', 1.0)
            total_score += weighted_score
            cat_scores[cat] = cat_scores.get(cat, 0) + weighted_score
            triggered.append({'id': strat_id, 'name': strat['name'], 'detail': detail, 'score': score, 'category': cat})

    if not triggered:
        return None

    total_score = min(100, total_score)
    # DM-875：入选门槛做成可选参数（默认仍是 15，线上行为完全不变）。
    # 用途：实证实验需要用同一套打分拿到「未达门槛」的明细 —— 否则 <15 分的股票直接返回 None，
    # 离线侧就没法比较「不同权重方案」的横截面区分度（拿不到 triggered 就无法重算分数）。
    if total_score < (15 if min_score is None else min_score):
        return None

    close = ind['close']
    n = len(close)
    change = (close[n-1] - close[n-2]) / close[n-2] * 100 if close[n-2] > 0 else 0

    return {
        'code': code, 'name': name,
        'price': float(close[n-1]), 'change': round(change, 2),
        'score': round(total_score), 'signal': '看涨',
        'strategies': triggered,
        'category_scores': {k: round(v, 1) for k, v in cat_scores.items()},
        'fund': {
            'report_date': (fund or {}).get('report_date', ''),
            'eps': (fund or {}).get('eps'), 'roe': (fund or {}).get('roe'),
            'rev_growth': (fund or {}).get('rev_growth'),
            'profit_growth': (fund or {}).get('profit_growth'),
        } if fund else None,
    }

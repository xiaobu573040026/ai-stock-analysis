# -*- coding: utf-8 -*-
"""股票数据工具集。

每个工具封装一类本地数据获取能力，供 AI Agent 通过函数调用方式使用。
工具内部调用已有的 stock_service / chan_service 等服务函数，不重复实现数据获取。
"""
import logging
from typing import Optional

from .base import Tool, ToolResult

log = logging.getLogger('stock-app')


class GetRealtimeQuoteTool(Tool):
    """获取股票实时行情数据。"""
    name = 'get_realtime_quote'
    description = '获取股票实时行情：当前价、涨跌幅、成交量、成交额、市盈率、换手率等'
    parameters = {
        'type': 'object',
        'properties': {
            'code': {'type': 'string', 'description': '股票代码（如 sh600519、sz000001、600519）'},
            'name': {'type': 'string', 'description': '股票名称（可选，仅用于日志）'},
        },
        'required': ['code'],
    }

    def execute(self, **kwargs) -> ToolResult:
        code = kwargs.get('code', '')
        name = kwargs.get('name', '')
        if not code:
            return ToolResult(False, None, '缺少股票代码')
        try:
            from backend.services.stock_service import get_realtime_data
            rt = get_realtime_data(code)
            if not rt or not rt.get('price'):
                return ToolResult(False, None, '实时行情数据获取失败')
            text = (
                f"【实时行情】{name or rt.get('name', '')}（{code}）\n"
                f"当前价：{rt.get('price')}  涨跌额：{rt.get('change', '--')}  "
                f"涨跌幅：{rt.get('changePercent', '--')}%\n"
                f"今开：{rt.get('open', '--')}  昨收：{rt.get('prev_close', '--')}  "
                f"最高：{rt.get('high', '--')}  最低：{rt.get('low', '--')}\n"
                f"成交量：{rt.get('volume', '--')}  成交额：{rt.get('amount', '--')}"
            )
            return ToolResult(True, text)
        except Exception as e:
            log.warning(f"[Tool] get_realtime_quote 失败: {e}")
            return ToolResult(False, None, str(e)[:200])


class GetKlineDataTool(Tool):
    """获取历史 K 线数据。"""
    name = 'get_kline_data'
    description = '获取股票历史K线数据：最近约10日开高低收量明细、区间最高/最低、区间涨跌幅'
    parameters = {
        'type': 'object',
        'properties': {
            'code': {'type': 'string', 'description': '股票代码'},
            'name': {'type': 'string', 'description': '股票名称（可选）'},
        },
        'required': ['code'],
    }

    def execute(self, **kwargs) -> ToolResult:
        code = kwargs.get('code', '')
        if not code:
            return ToolResult(False, None, '缺少股票代码')
        try:
            from backend.services.stock_service import get_history_kline
            df = get_history_kline(code)
            if df is None or len(df) == 0:
                return ToolResult(False, None, 'K线数据获取失败')
            recent = df.tail(10)
            rows = []
            for _, r in recent.iterrows():
                d = str(r.get('date', ''))[:10]
                rows.append(f"{d} 开{r['open']:.2f} 高{r['high']:.2f} 低{r['low']:.2f} 收{r['close']:.2f} 量{r['volume']:.0f}")
            high = float(df['high'].max())
            low = float(df['low'].min())
            first_close = float(df['close'].iloc[0])
            last_close = float(df['close'].iloc[-1])
            chg = (last_close - first_close) / first_close * 100 if first_close else 0
            text = (
                f"【K线近况】（最近{len(df)}日数据，区间涨跌 {chg:+.2f}%）\n"
                f"区间最高：{high:.2f}  区间最低：{low:.2f}\n"
                f"最近{len(recent)}日明细：\n"
                + '\n'.join(rows)
            )
            return ToolResult(True, text)
        except Exception as e:
            log.warning(f"[Tool] get_kline_data 失败: {e}")
            return ToolResult(False, None, str(e)[:200])


class GetTechnicalIndicatorsTool(Tool):
    """计算技术指标。"""
    name = 'get_technical_indicators'
    description = '计算技术指标：MA5/20/60、MACD、RSI、CCI、KDJ、ADX、量比、支撑位/阻力位/止损位、多空信号'
    parameters = {
        'type': 'object',
        'properties': {
            'code': {'type': 'string', 'description': '股票代码'},
            'name': {'type': 'string', 'description': '股票名称'},
            'pure_code': {'type': 'string', 'description': '纯数字代码（可选，如 600519）'},
        },
        'required': ['code', 'name'],
    }

    def execute(self, **kwargs) -> ToolResult:
        code = kwargs.get('code', '')
        name = kwargs.get('name', '')
        pure = kwargs.get('pure_code', '')
        if not code:
            return ToolResult(False, None, '缺少股票代码')
        if not pure:
            pure = code.replace('sh', '').replace('sz', '').replace('bj', '').replace('.', '')
        try:
            from backend.utils.analysis_utils import prepare_analysis_params
            from backend.services.stock_service import get_history_kline
            df = get_history_kline(code)
            if df is None or len(df) == 0:
                return ToolResult(False, None, 'K线数据获取失败，无法计算技术指标')
            p = prepare_analysis_params(df, name, pure)
            text = (
                f"【技术指标】（基于最近K线计算）\n"
                f"收盘价：{p['cur']:.2f}  成交量：{p['volume']:.0f}\n"
                f"均线：MA5={p['ma5']:.2f}  MA20={p['ma20']:.2f}  MA60={p['ma60']:.2f}\n"
                f"MACD：DIF={p['macd']:.3f}  DEA={p['dea']:.3f}  柱={p['macd_hist']:.3f}\n"
                f"RSI(14)={p['rsi']:.1f}  CCI(14)={p['cci']:.1f}\n"
                f"KDJ：K={p['kdj_k']:.1f}  D={p['kdj_d']:.1f}  J={p['kdj_j']:.1f}  量比={p['vol_ratio']:.2f}\n"
                f"ADX={p['adx']:.1f}  +DI={p['plus_di']:.1f}  -DI={p['minus_di']:.1f}\n"
                f"支撑位={p['support']:.2f}  阻力位={p['resistance']:.2f}  止损位={p['stop_loss']:.2f}\n"
                f"多空信号：看涨{p['bull_count']}项 看跌{p['bear_count']}项 净得分={p['net']:.2f}（阈值{p['threshold']}）"
            )
            return ToolResult(True, text)
        except Exception as e:
            log.warning(f"[Tool] get_technical_indicators 失败: {e}")
            return ToolResult(False, None, str(e)[:200])


class GetFundamentalDataTool(Tool):
    """获取基本面数据。"""
    name = 'get_fundamental_data'
    description = '获取基本面数据：ROE、毛利率、净利率、资产负债率、营收/净利润同比、每股收益/每股净资产'
    parameters = {
        'type': 'object',
        'properties': {
            'code': {'type': 'string', 'description': '股票代码'},
        },
        'required': ['code'],
    }

    def execute(self, **kwargs) -> ToolResult:
        code = kwargs.get('code', '')
        if not code:
            return ToolResult(False, None, '缺少股票代码')
        try:
            from backend.services.stock_service import get_fundamental_snapshot
            fund = get_fundamental_snapshot(code)
            if not fund:
                return ToolResult(False, None, '基本面数据获取失败')
            text = (
                f"【基本面】（报告期 {fund.get('report_date', '--')}）\n"
                f"每股收益：{fund.get('eps', '--')}元  每股净资产：{fund.get('bvps', '--')}元\n"
                f"ROE：{fund.get('roe', '--')}%  毛利率：{fund.get('gross_margin', '--')}%  "
                f"净利率：{fund.get('net_margin', '--')}%\n"
                f"资产负债率：{fund.get('debt_ratio', '--')}%  总市值：{fund.get('market_cap', '--')}\n"
                f"营收同比：{fund.get('rev_growth', '--')}%  净利润同比：{fund.get('profit_growth', '--')}%"
            )
            return ToolResult(True, text)
        except Exception as e:
            log.warning(f"[Tool] get_fundamental_data 失败: {e}")
            return ToolResult(False, None, str(e)[:200])


class GetCapitalFlowTool(Tool):
    """获取资金流向数据。"""
    name = 'get_capital_flow'
    description = '获取资金流向：主力/超大单/大单/中单/小单净流入（当日+近5日主力合计）'
    parameters = {
        'type': 'object',
        'properties': {
            'code': {'type': 'string', 'description': '股票代码'},
        },
        'required': ['code'],
    }

    def execute(self, **kwargs) -> ToolResult:
        code = kwargs.get('code', '')
        if not code:
            return ToolResult(False, None, '缺少股票代码')
        try:
            from backend.services.stock_service import get_capital_flow
            cf = get_capital_flow(code)
            if not cf:
                return ToolResult(False, None, '资金流向数据获取失败（新浪/东财接口暂不可用）')

            def _f(v):
                return f'{v:,.0f}' if v is not None else '--'

            text = (
                f"【资金流向】（来源:{cf.get('source', '--')} {cf.get('date', '--')}）\n"
                f"主力净流入：{_f(cf.get('main_net'))} 元（占比 {cf.get('main_pct', 0):.2f}%）\n"
                f"超大单：{_f(cf.get('super_net'))}  大单：{_f(cf.get('big_net'))}\n"
                f"中单：{_f(cf.get('mid_net'))}  小单：{_f(cf.get('small_net'))}\n"
                f"近5日主力净流入合计：{_f(cf.get('main_5d'))}"
            )
            return ToolResult(True, text)
        except Exception as e:
            log.warning(f"[Tool] get_capital_flow 失败: {e}")
            return ToolResult(False, None, str(e)[:200])


class GetNewsTool(Tool):
    """获取个股新闻舆情。"""
    name = 'get_news'
    description = '获取股票相关最近新闻标题、时间、来源'
    parameters = {
        'type': 'object',
        'properties': {
            'code': {'type': 'string', 'description': '股票代码'},
            'limit': {'type': 'integer', 'description': '返回条数（默认8）'},
        },
        'required': ['code'],
    }

    def execute(self, **kwargs) -> ToolResult:
        code = kwargs.get('code', '')
        limit = kwargs.get('limit', 8)
        if not code:
            return ToolResult(False, None, '缺少股票代码')
        try:
            from backend.services.stock_service import get_stock_news
            news = get_stock_news(code, limit=limit)
            if not news:
                return ToolResult(True, '【新闻舆情】暂无近期新闻')
            lines = [f"- {n['time']} [{n['source']}] {n['title']}" for n in news]
            text = f"【新闻舆情】（最近{len(news)}条）\n" + '\n'.join(lines)
            return ToolResult(True, text)
        except Exception as e:
            log.warning(f"[Tool] get_news 失败: {e}")
            return ToolResult(False, None, str(e)[:200])


class GetLhbRecordTool(Tool):
    """获取龙虎榜记录。"""
    name = 'get_lhb_record'
    description = '获取股票历史上龙虎榜次数与最近上榜日期'
    parameters = {
        'type': 'object',
        'properties': {
            'code': {'type': 'string', 'description': '股票代码'},
        },
        'required': ['code'],
    }

    def execute(self, **kwargs) -> ToolResult:
        code = kwargs.get('code', '')
        if not code:
            return ToolResult(False, None, '缺少股票代码')
        try:
            from backend.services.stock_service import get_lhb_record
            lhb = get_lhb_record(code)
            if not lhb:
                return ToolResult(False, None, '龙虎榜数据获取失败')
            if lhb.get('count', 0) == 0:
                return ToolResult(True, '【龙虎榜】该股历史上榜次数：0 次')
            text = (
                f"【龙虎榜】历史上榜 {lhb['count']} 次，最近上榜日期：{lhb.get('latest', '--')}"
                f"（最近记录：{', '.join(lhb.get('records', []))}）"
            )
            return ToolResult(True, text)
        except Exception as e:
            log.warning(f"[Tool] get_lhb_record 失败: {e}")
            return ToolResult(False, None, str(e)[:200])


class GetMarginFlowTool(Tool):
    """获取融资融券数据。"""
    name = 'get_margin_flow'
    description = '获取融资融券数据：融资余额、融券余额、融资买入额、融资余额占流通市值比'
    parameters = {
        'type': 'object',
        'properties': {
            'code': {'type': 'string', 'description': '股票代码'},
        },
        'required': ['code'],
    }

    def execute(self, **kwargs) -> ToolResult:
        code = kwargs.get('code', '')
        if not code:
            return ToolResult(False, None, '缺少股票代码')
        try:
            from backend.services.stock_service import get_margin_flow
            m = get_margin_flow(code)
            if not m:
                return ToolResult(False, None, '融资融券数据源暂不可用')
            zbz = m.get('rzyezb')
            zb = f"{zbz:.2f}" if zbz is not None else '--'
            text = (
                f"【融资融券】（{m.get('date', '--')}）\n"
                f"融资余额：{m.get('rzye', 0):,.0f} 元  融券余额：{m.get('rqye', 0):,.0f} 元\n"
                f"融资融券余额合计：{m.get('rzrqye', 0):,.0f} 元\n"
                f"融资买入额：{m.get('rzmre', 0):,.0f}  融券余量：{m.get('rqyl', 0):,.0f} 股\n"
                f"融资余额占流通市值比：{zb}%"
            )
            return ToolResult(True, text)
        except Exception as e:
            log.warning(f"[Tool] get_margin_flow 失败: {e}")
            return ToolResult(False, None, str(e)[:200])


class GetShareholderCountTool(Tool):
    """获取股东户数数据。"""
    name = 'get_shareholder_count'
    description = '获取股东户数及环比变化，判断筹码集中度'
    parameters = {
        'type': 'object',
        'properties': {
            'code': {'type': 'string', 'description': '股票代码'},
        },
        'required': ['code'],
    }

    def execute(self, **kwargs) -> ToolResult:
        code = kwargs.get('code', '')
        if not code:
            return ToolResult(False, None, '缺少股票代码')
        try:
            from backend.services.stock_service import get_shareholder_count
            h = get_shareholder_count(code)
            if not h:
                return ToolResult(False, None, '股东户数数据源暂不可用')
            pre = h.get('pre_holder_num')
            pre_str = f"{pre:,.0f}" if pre else '--'
            chg_v = h.get('change', 0) or 0
            text = (
                f"【股东户数】（{h.get('date', '--')}）\n"
                f"股东户数：{h.get('holder_num', 0):,.0f} 户（上期 {pre_str} 户）\n"
                f"环比变化：{h.get('holder_num_ratio', 0):+.2f}%  "
                f"（{'减少' if chg_v < 0 else '增加'} {abs(chg_v):,.0f} 户，"
                f"筹码趋向{'集中' if chg_v < 0 else '分散'}）"
            )
            return ToolResult(True, text)
        except Exception as e:
            log.warning(f"[Tool] get_shareholder_count 失败: {e}")
            return ToolResult(False, None, str(e)[:200])


class GetChanStructureTool(Tool):
    """获取缠论结构分析。"""
    name = 'get_chan_structure'
    description = '获取缠论结构：中枢区间、买卖点信号、背驰判定'
    parameters = {
        'type': 'object',
        'properties': {
            'code': {'type': 'string', 'description': '股票代码'},
        },
        'required': ['code'],
    }

    def execute(self, **kwargs) -> ToolResult:
        code = kwargs.get('code', '')
        if not code:
            return ToolResult(False, None, '缺少股票代码')
        try:
            from backend.services.chan_service import analyze_chan
            from backend.services.stock_service import get_history_kline
            df = get_history_kline(code)
            ch = analyze_chan(df, code)
            if 'error' in ch:
                return ToolResult(False, None, f"缠论分析失败：{ch['error']}")

            parts = [
                f"【缠论结构】笔{len(ch.get('bi', []))} 线段{len(ch.get('segments', []))} "
                f"中枢{len(ch.get('zs', []))} 线段中枢{len(ch.get('seg_zs', []))} "
                f"买卖点{len(ch.get('bsp', []))} 线段买卖点{len(ch.get('seg_bsp', []))} "
                f"背驰{len(ch.get('beichi', []))}"
            ]
            # 笔中枢（最近 5 个）
            zs = ch.get('zs', []) or []
            if zs:
                parts.append('最近笔中枢（5）：')
                for z in zs[-5:]:
                    parts.append(f"  - {z['begin_time']} ~ {z['end_time']}  区间 {z['low']} ~ {z['high']}")
            # 线段中枢（最近 3 个）
            seg_zs = ch.get('seg_zs', []) or []
            if seg_zs:
                parts.append('最近线段中枢（3）：')
                for z in seg_zs[-3:]:
                    parts.append(f"  - {z['begin_time']} ~ {z['end_time']}  区间 {z['low']} ~ {z['high']}")
            # 笔买卖点（最近 5 个）
            bsp = ch.get('bsp', []) or []
            if bsp:
                parts.append('最近笔买卖点（5）：')
                for b in bsp[-5:]:
                    side = '买' if b['buy'] else '卖'
                    parts.append(f"  - {b['time']}  {b['label']}  @ {b['price']}（{side}）")
            else:
                parts.append('（近期无笔买卖点信号）')
            # 线段买卖点（最近 5 个）
            seg_bsp = ch.get('seg_bsp', []) or []
            if seg_bsp:
                parts.append('最近线段买卖点（5）：')
                for b in seg_bsp[-5:]:
                    side = '买' if b['buy'] else '卖'
                    parts.append(f"  - {b['time']}  线段{b['label']}  @ {b['price']}（{side}）")
            # 背驰（最近 5 个）
            beichi = ch.get('beichi', []) or []
            if beichi:
                parts.append('最近背驰（5）：')
                for b in beichi[-5:]:
                    lv = '线段' if b['level'] == 'seg' else '笔'
                    parts.append(f"  - {b['time']}  {lv}{'顶背驰' if b['type'] == 'top' else '底背驰'}  @ {b['price']}")
            return ToolResult(True, '\n'.join(parts))
        except Exception as e:
            log.warning(f"[Tool] get_chan_structure 失败: {e}")
            return ToolResult(False, None, str(e)[:200])


# ── 中文工具名 → 内部名称映射（兼容旧 [QUERY:中文名] 协议） ──
TOOL_NAME_ALIASES = {
    '技术指标': 'get_technical_indicators',
    '技术': 'get_technical_indicators',
    '指标': 'get_technical_indicators',
    '基本面': 'get_fundamental_data',
    '财务': 'get_fundamental_data',
    'K线近况': 'get_kline_data',
    'K线': 'get_kline_data',
    '走势': 'get_kline_data',
    '实时行情': 'get_realtime_quote',
    '实时': 'get_realtime_quote',
    '行情': 'get_realtime_quote',
    '资金流向': 'get_capital_flow',
    '资金': 'get_capital_flow',
    '新闻舆情': 'get_news',
    '新闻': 'get_news',
    '舆情': 'get_news',
    '龙虎榜': 'get_lhb_record',
    '融资融券': 'get_margin_flow',
    '股东户数': 'get_shareholder_count',
    '缠论结构': 'get_chan_structure',
    '缠论': 'get_chan_structure',
}

# 中文工具名全集（兼容旧协议匹配）
CN_TOOL_NAMES = [
    '技术指标', '基本面', 'K线近况', '实时行情', '资金流向',
    '新闻舆情', '龙虎榜', '融资融券', '股东户数', '缠论结构',
]

# -*- coding: utf-8 -*-
"""API 文档自动生成路由

通过 Flask 内置的 url_map 反射所有 /api 路由，返回机器可读的 JSON 文档。
无需维护额外的 OpenAPI/Swagger 配置，路由变更自动同步。
"""
from flask import Blueprint, jsonify, current_app

bp = Blueprint('docs', __name__)

# 端点 → 中文描述映射（从 docstring / 路由注释提炼）
_DESCRIPTIONS = {
    'health_check':              '健康检查，返回服务状态和构建版本',
    # ── Stock Data ──
    'stock_data.api_stock_realtime': '获取单只股票实时行情（价格/涨跌/成交量）',
    'stock_data.api_stock_info':     '获取股票基本信息（名称/行业/上市日期等）',
    'stock_data.api_stock_history':  '获取历史K线数据（日/周/月）',
    'stock_data.api_kline_chan':     '获取缠论K线数据',
    'stock_data.api_stock_intraday': '获取分时数据',
    'stock_data.api_stock_profile':  '获取股票档案（综合概览）',
    # ── Stock Kline ──
    'stock_kline.api_stock_kline':   '获取K线+40+技术指标+交易信号（日/周/月周期）',
    # ── Stock Backtest ──
    'stock_backtest.api_stock_backtest': '对K线数据运行多策略回测',
    # ── Analysis ──
    'analysis.api_ai_auto':           'AI智能分析（SSE流式，串行4步）',
    'analysis.api_ai_agent':          'AI智能体分析（SSE流式，自主规划+工具调用）',
    'analysis.api_ai_stream':         '流式AI提问（SSE）',
    'analysis.api_ai_analysis':       'AI分析（非流式，返回完整结果）',
    'analysis.api_ai_query':          'AI提问（非流式，返回完整回答）',
    'analysis.api_ai_strategies':     '获取专业策略预设列表',
    'analysis.api_analysis_feedback': '提交分析反馈（👍/👎）',
    'analysis.api_analysis_memory':   '查询股票积累记忆',
    # ── Selection ──
    'selection.api_selection_stocks':    '获取股票列表',
    'selection.api_selection_strategies': '获取选股策略列表',
    'selection.api_update_stock_list':   '从数据源更新全市场股票列表',
    'selection.api_cache_status':        '获取缓存状态（已缓存/总数）',
    'selection.api_cache_start':         '启动全市场K线缓存任务',
    'selection.api_cache_stop':          '停止缓存任务',
    'selection.api_cache_progress':      '获取缓存进度',
    'selection.api_selection_stop':      '停止选股任务',
    'selection.api_selection_run':       '运行全市场选股扫描（SSE流式）',
    # ── Favorites ──
    'favorites.api_favorites_get':     '获取自选股列表',
    'favorites.api_favorites_add':     '添加自选股',
    'favorites.api_favorites_remove':  '删除自选股',
    'favorites.api_favorites_group':   '设置自选股分组',
    'favorites.api_favorites_prices':  '批量获取自选股实时价格+指数',
    'favorites.api_stock_detail':      '获取股票详细信息（实时+基本面）',
    # ── Trading ──
    'trading.api_trading_records_get':  '获取交易记录',
    'trading.api_trading_records_save': '保存交易记录',
    # ── AI Config ──
    'ai_config.api_ai_config_models': '从提供商拉取可用模型列表',
    'ai_config.api_ai_config_get':    '获取AI配置（提供商/模型/密钥）',
    'ai_config.api_ai_config_save':   '保存AI配置',
    'ai_config.api_ai_config_presets': '获取国内平台一键预设模板',
    'ai_config.api_ai_config_test':   '测试AI连接',
    'ai_config.api_ai_config_reset':  '重置AI配置为默认',
    # ── Strategy ──
    'strategy.api_strategy_list':     '获取所有交易策略列表',
    'strategy.api_strategy_signals':  '根据K线+策略检测交易信号',
    'strategy.api_strategy_score':    '计算信号强度评分',
    'strategy.api_strategy_accuracy': '信号准确性回测（1/3/5/10日）',
    'strategy.api_multi_space_strength': '多空力量综合评分',
    # ── Market ──
    'market.api_market_indices':      '获取主要市场指数行情',
    'market.api_market_sectors':      '获取行业板块涨跌排行',
    'market.api_market_top_movers':   '获取涨跌幅/涨停/振幅/强势/弱势排行',
    'market.api_market_stock_insight': '个股深度分析+异动归因',
    # ── Sessions ──
    'ai_sessions.api_sessions_get':    '获取全部AI会话',
    'ai_sessions.api_sessions_save':   '全量保存AI会话',
    'ai_sessions.api_sessions_delete': '删除单个AI会话',
    # ── News ──
    'news.api_news_premarket':        '获取盘前资讯聚合（自选相关新闻）',
    'news.api_news_premarket_analyze': 'AI解读单股新闻（利好/利空/中性）',
    # ── Usage ──
    'usage.api_ai_usage': '获取AI调用用量统计',
    # ── Pet ──
    'pet.api_pet_chat': '交易智能体宠物对话（SSE流式）',
    # ── Monitor ──
    'monitor.api_monitor_chan_signals': '并发分析自选股缠论买卖点信号',
    # ── Backtest ──
    'backtest.api_backtest_run':       '运行策略回测（新引擎）',
    'backtest.api_backtest_history':   '查询历史回测记录',
    'backtest.api_backtest_strategies': '获取可用于回测的策略列表',
    # ── Docs ──
    'docs.api_docs': '获取API文档（本接口）',
}


@bp.route('/api/docs')
def api_docs():
    """返回所有 API 端点的机器可读 JSON 文档。

    自动遍历 Flask url_map，无需手动维护端点列表。
    """
    rules = []
    for rule in current_app.url_map.iter_rules():
        if rule.rule.startswith('/api'):
            methods = rule.methods - {'OPTIONS', 'HEAD'}
            endpoint = rule.endpoint
            rules.append({
                'path': rule.rule,
                'methods': sorted(methods),
                'endpoint': endpoint,
                'description': _DESCRIPTIONS.get(endpoint, ''),
            })
    rules.sort(key=lambda r: r['path'])
    return jsonify({
        'title': 'AI Stock Analysis API',
        'version': '5.0.0',
        'endpoints': rules,
    })

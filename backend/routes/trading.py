import sys
import os
import json
import logging
from flask import Blueprint, jsonify, request

from ..database.connection import get_db

log = logging.getLogger('stock-app')

bp = Blueprint('trading', __name__)

# 交易记录合法字段白名单（与前端 saveRecords 保存的字段一致）
# DM-853：补入 note。表里有 note 列，但白名单/SELECT/INSERT 三处都不含它 ——
# 用户填的备注被 POST 静默丢弃且仍回「保存成功」，刷新即消失。
_TRADING_RECORD_FIELDS = ('time', 'code', 'name', 'type', 'amount', 'price', 'fee', 'note')


def _row_to_dict(row):
    """将 sqlite3.Row 转为前端期望的 dict 格式（字段名与原 JSON 保持一致）"""
    return {
        'time': row['created_at'] or '',
        'code': row['symbol'] or '',
        'name': row['name'] or '',
        'type': row['direction'] or '',
        'amount': row['quantity'] if row['quantity'] is not None else 0,
        'price': row['price'] if row['price'] is not None else 0,
        'fee': row['fee'] if row['fee'] is not None else 0,
        # DM-853：note 是用户可见字段，旧记录为 NULL → 统一输出空串
        'note': row['note'] or '',
    }


def load_records():
    """从 SQLite 读取交易记录，返回与原 JSON 格式一致的 list[dict]

    DM-847：原实现用 `except Exception: return []` 把「读失败」伪装成「真的没有记录」。
    故障链（会真的丢用户数据）：DB 被锁 / 磁盘故障 → 本函数返回 [] →
    GET 回 200 {'records': []} → 前端 TradingView.loadRecords 判 `_r.error` 为空
    = 加载成功 → records 被置空 → 用户此时增删一条 → saveRecords 全量 POST
    → DELETE FROM trade_records 清空真实历史（T344 的防护依赖 error 字段，被吞异常绕过）。
    修法：异常不得吞掉，透传给路由返回 500 + error。
    """
    with get_db() as db:
        rows = db.execute(
            'SELECT symbol, name, direction, price, quantity, fee, note, created_at '
            'FROM trade_records ORDER BY id'
        ).fetchall()
        return [_row_to_dict(r) for r in rows]


def save_records(records):
    """全量替换交易记录（先清空再批量插入）"""
    with get_db() as db:
        db.execute('DELETE FROM trade_records')
        for r in records:
            db.execute(
                'INSERT INTO trade_records (symbol, name, direction, price, quantity, fee, note, created_at) '
                'VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                (
                    r.get('code', ''),
                    r.get('name', ''),
                    r.get('type', ''),
                    r.get('price', 0),
                    r.get('amount', 0),
                    r.get('fee', 0),
                    r.get('note', '') or '',
                    r.get('time', ''),
                )
            )
        db.commit()


@bp.route('/api/trading/records')
def api_trading_records_get():
    # DM-847：读失败必须显式 500 + error，绝不能回 200 + []（否则前端视为「真的没有记录」）
    try:
        records = load_records()
    except Exception as e:
        log.error(f"[TradingAPI] ✗ 读取交易记录失败: {e}")
        return jsonify({'error': f'读取交易记录失败: {e}'}), 500
    log.info(f"[TradingAPI] ── 获取交易记录 ── {len(records)} 条")
    return jsonify({'records': records})


@bp.route('/api/trading/records', methods=['POST'])
def api_trading_records_save():
    body = request.json
    # 请求体必须是 dict；若为 list，body.get 会抛 AttributeError → 显式校验
    if not isinstance(body, dict):
        log.warning(f"[TradingAPI] ✗ 参数错误：请求体类型应为 object（实际 {type(body).__name__}）")
        return jsonify({'error': '请求体格式错误'}), 400
    records = body.get('records')
    if not isinstance(records, list):
        log.warning(f"[TradingAPI] ✗ 参数错误：records 应为数组")
        return jsonify({'error': 'records 参数必须为数组'}), 400
    # 逐条白名单清洗：只保留合法字段，非法条目直接 400
    cleaned = []
    for idx, r in enumerate(records):
        if not isinstance(r, dict):
            log.warning(f"[TradingAPI] ✗ 参数错误：records[{idx}] 应为对象")
            return jsonify({'error': f'records[{idx}] 必须为对象'}), 400
        cleaned.append({k: r[k] for k in _TRADING_RECORD_FIELDS if k in r})
    # DM-115: 允许空数组 = 用户删光全部记录（全量替换语义：先 DELETE 再无 INSERT → 清空）。
    # 原"records 不能为空"400 导致前端"删除全部"永远失败（saveRecords([]) 被拒）。
    log.info(f"[TradingAPI] ── 保存交易记录 ── {len(cleaned)} 条")
    save_records(cleaned)
    log.info(f"[TradingAPI]   ↳ ✓ 保存成功")
    return jsonify({'message': '保存成功'})

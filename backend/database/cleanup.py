# -*- coding: utf-8 -*-
"""数据库清理：定期清理过期数据，防止表无限增长。"""
import logging
from .connection import get_db

log = logging.getLogger('stock-app')


def cleanup_expired_results(db=None, max_age_days=30):
    """Delete analysis_results rows older than max_age_days."""
    try:
        conn = db or get_db()
        with conn if db else get_db() as conn:
            cur = conn.execute(
                "DELETE FROM analysis_results WHERE created_at < datetime('now', 'localtime', ?)",
                (f'-{max_age_days} days',)
            )
            deleted = cur.rowcount
            conn.commit()
            if deleted:
                log.info(f"[Cleanup] 已清理 {deleted} 条过期 analysis_results（>{max_age_days}天）")
            return deleted
    except Exception as e:
        log.warning(f"[Cleanup] 清理 analysis_results 失败: {e}")
        return 0


def cleanup_old_stock_memory(keep_per_stock=100):
    """Keep only the latest `keep_per_stock` rows per stock in stock_memory."""
    try:
        with get_db() as db:
            # For each symbol, delete rows beyond the latest `keep_per_stock`
            symbols = db.execute(
                'SELECT DISTINCT symbol FROM stock_memory'
            ).fetchall()
            total_deleted = 0
            for row in symbols:
                symbol = row['symbol']
                cur = db.execute(
                    'DELETE FROM stock_memory WHERE symbol = ? AND created_at NOT IN '
                    '(SELECT created_at FROM stock_memory WHERE symbol = ? ORDER BY created_at DESC LIMIT ?)',
                    (symbol, symbol, keep_per_stock)
                )
                total_deleted += cur.rowcount
            db.commit()
            if total_deleted:
                log.info(f"[Cleanup] 已清理 {total_deleted} 条 stock_memory（每只股票保留最新{keep_per_stock}条）")
            return total_deleted
    except Exception as e:
        log.warning(f"[Cleanup] 清理 stock_memory 失败: {e}")
        return 0


def run_startup_cleanup():
    """应用启动时执行一次清理。"""
    log.info("[Cleanup] 启动清理开始...")
    n1 = cleanup_expired_results(max_age_days=30)
    n2 = cleanup_old_stock_memory(keep_per_stock=100)
    log.info(f"[Cleanup] 启动清理完成: analysis_results 清理 {n1} 条, stock_memory 清理 {n2} 条")

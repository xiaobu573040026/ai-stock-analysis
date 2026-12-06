# -*- coding: utf-8 -*-
"""恢复股票完整历史K线（修复 T300 事故：缓存任务 days=250 覆盖写盘冲掉 30 年历史）。

用法：
  python tools/recover_history.py --favs          # 只恢复自选股（31 只，约 2 分钟）
  python tools/recover_history.py --all           # 全量恢复（约 8 小时，后台跑）
  python tools/recover_history.py --codes 600036,000001
"""
import sys, time, argparse, glob, os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from backend.routes.favorites import load_favorites
from backend.services.stock_service import get_history_kline
from backend.services.selection_cache import _save_cached_kline


def get_codes(mode, codes_arg):
    if mode == 'favs':
        return [f['code'] for f in load_favorites()]
    if mode == 'codes':
        return [c.strip() for c in (codes_arg or '').split(',') if c.strip()]
    # all：股票池里本地 CSV 行数 < 500 的（短数据/缺失）
    pool = set()
    try:
        import json
        pool = set(s['code'] for s in json.load(open('stock_list.json', encoding='utf-8'))['stocks'])
    except Exception:
        pass
    have = set(os.path.basename(f)[:-4] for f in glob.glob('data/stock_cache/*.csv'))
    short = set()
    for f in glob.glob('data/stock_cache/*.csv'):
        if sum(1 for _ in open(f, 'rb')) < 500:
            short.add(os.path.basename(f)[:-4])
    return sorted((pool | short) & (set(glob.glob('data/stock_cache/*.csv')) and set() or pool | short)) if False else sorted(pool | short)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--favs', action='store_true')
    ap.add_argument('--all', action='store_true')
    ap.add_argument('--codes', default='')
    a = ap.parse_args()
    mode = 'favs' if a.favs else ('codes' if a.codes else 'all')
    codes = get_codes(mode, a.codes)
    print('恢复 %s 只股票完整历史...' % len(codes))
    ok = fail = short = 0
    for i, code in enumerate(codes):
        try:
            df = get_history_kline(code, ktype='day', no_cache=True)
            if df is not None and len(df) >= 500:
                if _save_cached_kline(code, df, precompute=True):
                    ok += 1
                    if ok % 100 == 0:
                        print('  进度 %d/%d，成功 %d' % (i + 1, len(codes), ok))
                else:
                    fail += 1
            else:
                short += 1
        except Exception:
            fail += 1
        time.sleep(0.25)
    print('完成：成功 %d，失败 %d，数据不足 %d' % (ok, fail, short))


if __name__ == '__main__':
    main()

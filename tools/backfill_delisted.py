# -*- coding: utf-8 -*-
"""补拉退市股K线数据 —— 缩小生存偏差（DM-137 后续）。

实测（2026-10-09）：股票池 153 只退市股，仅 13 只（8%）有缓存。
而 `get_history_kline` 对退市股全覆盖（连北交所 920 都拉到），
故本脚本批量补拉缺缓存的 140 只，把覆盖率从 8% 提上去。

复用 backfill_kline.backfill_one（已处理 date→time 列名坑 + 原子写 + 并发安全）。

用法: python tools/backfill_delisted.py [--dry-run] [--workers N]
"""
import sys
import os
import json

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.tools.backfill_kline import backfill_one, CACHE_DIR


def main():
    dry = '--dry-run' in sys.argv
    workers = 4
    if '--workers' in sys.argv:
        workers = int(sys.argv[sys.argv.index('--workers') + 1])

    root = os.path.dirname(os.path.dirname(CACHE_DIR))   # data/stock_cache → 项目根
    d = json.load(open(os.path.join(root, 'stock_list.json'), encoding='utf-8'))
    ret = [s for s in d['stocks'] if '退' in str(s.get('name', ''))]
    missing = [s['code'] for s in ret
               if not os.path.exists(os.path.join(CACHE_DIR, f"{s['code']}.csv"))]
    print(f'退市股 {len(ret)} 只，缺缓存 {len(missing)} 只')
    if dry:
        print('dry-run：不写盘，只统计。真实跑请去掉 --dry-run')
        return

    if not missing:
        print('无需补拉')
        return

    from concurrent.futures import ThreadPoolExecutor, as_completed
    ok = 0
    fail = 0
    failed = []
    t0 = __import__('time').time()
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(backfill_one, c): c for c in missing}
        for i, fut in enumerate(as_completed(futs), 1):
            code, old, new, err = fut.result()
            if err:
                fail += 1
                failed.append((code, err[:60]))
            elif new > old:
                ok += 1
            if i % 10 == 0 or i == len(missing):
                el = __import__('time').time() - t0
                print(f'\r  {i}/{len(missing)}  成功 {ok}  失败 {fail}  '
                      f'耗时 {el:.0f}s', end='', flush=True)
    print(f'\n完成：成功 {ok}，失败 {fail}，耗时 {__import__("time").time() - t0:.0f}s')
    if failed:
        print('失败清单：')
        for c, e in failed[:15]:
            print(f'  {c}: {e}')


if __name__ == '__main__':
    main()

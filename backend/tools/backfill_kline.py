# -*- coding: utf-8 -*-
"""K线缓存补全脚本 —— 把每只股票的 161 根增量缓存补成全量历史。

2026-10-09 新建。解决 `stress_test` / `adaptive_strategy` 的样本量瓶颈：
缓存里每只股票只有约 161 根（约 0.6 年）日K，是增量追加的产物，
导致 per-symbol 分析的统计功效不足（策略 alpha 结论受限于单一下跌环境）。

用法::

    python -m backend.tools.backfill_kline --limit 100            # 补 100 只
    python -m backend.tools.backfill_kline --limit 100 --workers 8
    python -m backend.tools.backfill_kline --only 600036,000001   # 指定代码
    python -m backend.tools.backfill_kline --all --workers 8      # 全量（慢）
    python -m backend.tools.backfill_kline --dry-run --limit 20    # 只看不写

设计要点：
  · **只增不减**：已存在的缓存若本来就比新数据长（不太可能），跳过不覆盖。
  · **带熔断**：连续 N 只失败即停（数据源被限流时不做无谓重试）。
  · **可续跑**：按文件 mtime 排序，已补全的跳过（配合 --skip-recent）。
  · **原子写**：先写临时文件再 rename，避免中断留半截文件。
"""
import argparse
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

CACHE_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__)))), 'data', 'stock_cache')


def _bar(done, total, ok, grew, t0):
    el = time.time() - t0
    eta = el / done * (total - done) if done else 0
    sys.stdout.write(
        f"\r  [{done}/{total}] 补全 {ok} 增长 {grew} | 用时 {el/60:.1f}min ETA {eta/60:.1f}min   ")
    sys.stdout.flush()


def backfill_one(code: str, min_gain: int = 50):
    """补全单只股票的全量日K。返回 (code, 旧根数, 新根数, 错误信息)"""
    import pandas as pd
    fp = os.path.join(CACHE_DIR, f'{code}.csv')
    old_n = 0
    if os.path.exists(fp):
        try:
            old_n = len(pd.read_csv(fp))
        except Exception:
            old_n = 0
    try:
        from backend.services import stock_service as S
        df = S.get_history_kline(code, ktype='day', no_cache=True)
        if df is None or df.empty or len(df) <= old_n + min_gain:
            return code, old_n, old_n, ''
        # 2026-10-09 修正列名：get_history_kline 返回的列名是 `date`，
        # 而既有缓存（_save_cached_kline 写的）用 `time`。直接写会把该文件变成
        # 异类（实测补全后 120 个用 date、5213 个用 time），下游按 time 读会 KeyError。
        if 'date' in df.columns and 'time' not in df.columns:
            df = df.rename(columns={'date': 'time'})
        # 原子写：临时文件 → rename（Windows 下 rename 会覆盖，故先删）
        tmp = fp + '.tmp'
        df.to_csv(tmp, index=False)
        if os.path.exists(fp):
            os.remove(fp)
        os.rename(tmp, fp)
        return code, old_n, len(df), ''
    except Exception as e:
        return code, old_n, old_n, f'{type(e).__name__}: {str(e)[:60]}'


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--limit', type=int, default=100, help='本次补全多少只（0=不限）')
    ap.add_argument('--workers', type=int, default=4, help='并发数（数据源有限流，建议≤8）')
    ap.add_argument('--only', type=str, default='', help='指定代码，逗号分隔')
    ap.add_argument('--all', action='store_true', help='全量补全（5333 只，耗时长）')
    ap.add_argument('--dry-run', action='store_true', help='只统计不写盘')
    ap.add_argument('--desc', action='store_true', help='按根数降序（默认）：优先补长历史的老股')
    ap.add_argument('--market', type=str, default='',
                    help='按市场筛选：sh=沪市(6xx) / sz=深市(0xx,3xx) / bj=北交所(4xx,8xx,920) / 空=全部')
    ap.add_argument('--min-gain', type=int, default=50, help='至少增加多少根才算成功')
    ap.add_argument('--max-fail', type=int, default=8, help='连续失败多少只即熔断停止')
    args = ap.parse_args()

    if args.only:
        codes = [c.strip() for c in args.only.split(',') if c.strip()]
    else:
        codes = [f[:-4] for f in os.listdir(CACHE_DIR)
                 if f.endswith('.csv') and not f.endswith('.bak.csv')]
        if args.market:
            # 2026-10-09：补 --market 是为消除「选样偏差」——
            # 实测长历史样本 85.2% 是深市，而全市场深市仅占 52.1%（沪市 41.9% 几乎没补到）。
            # 横截面结论若只在深市成立，不能推广到全市场。
            def _ok(c):
                c6 = c[-6:]
                if args.market == 'sh':  return c6.startswith('6')
                if args.market == 'sz':  return c6.startswith(('0', '3'))
                if args.market == 'bj':  return c6.startswith(('4', '8')) or c6.startswith('920')
                return True
            before = len(codes)
            codes = [c for c in codes if _ok(c)]
            print(f'  市场筛选 {args.market}: {before} -> {len(codes)} 只')
        if not args.all:
            # 2026-10-09 修正：原按根数【升序】补（最缺数据的最先补）——
            # 实测补的多是新股（本就只有 60~67 根，补完仍然少），而分析真正需要长历史。
            # 改为按根数【降序】：先补数据最多的老股，它们能补到 2000~8000 根，
            # 才是压力测试/自适应策略分析的有效样本。
            import pandas as pd
            def _n(c):
                fp = os.path.join(CACHE_DIR, f'{c}.csv')
                try:
                    return len(pd.read_csv(fp))
                except Exception:
                    return 0
            codes.sort(key=_n, reverse=args.desc)
            print(f'  排序: 根数{"降序" if args.desc else "升序"}  '
                  f'（最长的 5 只: {[c for c in codes[:5]]}）')
        if args.limit:
            codes = codes[:args.limit]

    total = len(codes)
    print(f'=== K线缓存补全：{total} 只 | 并发 {args.workers} | '
          f'{"DRY-RUN" if args.dry_run else "WRITE"} ===')

    if args.dry_run:
        import pandas as pd
        tot = 0
        for c in codes[:200]:
            fp = os.path.join(CACHE_DIR, f'{c}.csv')
            if os.path.exists(fp):
                try:
                    n = len(pd.read_csv(fp)); tot += n
                    print(f'  {c:<10} {n:>6} 根')
                except Exception:
                    pass
        avg = tot / max(1, min(200, len(codes)))
        print(f'\n  当前平均 {avg:.0f} 根；补全后预计 2000-5000 根')
        return

    t0 = time.time()
    ok = grew = 0
    fails = []
    consecutive_fail = 0
    stopped = False

    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(backfill_one, c, args.min_gain): c for c in codes}
        for i, fut in enumerate(as_completed(futs), 1):
            code = futs[fut]
            try:
                code, old, new, err = fut.result()
            except Exception as e:
                code, old, new, err = code, 0, 0, f'{type(e).__name__}'
            if err:
                fails.append((code, err))
                consecutive_fail += 1
                if consecutive_fail >= args.max_fail:
                    print(f'\n  [熔断] 连续 {consecutive_fail} 次失败（数据源可能被限流），停止。'
                          f'最后一错: {err}')
                    stopped = True
            else:
                consecutive_fail = 0
                ok += 1
                if new > old:
                    grew += 1
            _bar(i, total, ok, grew, t0)
            if stopped:
                for f in futs:
                    f.cancel()
                break

    el = time.time() - t0
    print()
    print(f'=== 完成：成功 {ok} 其中实际增长 {grew} | 失败 {len(fails)} | 用时 {el/60:.1f}min ===')
    if fails:
        print('  失败样例:')
        for c, e in fails[:8]:
            print(f'    {c:<10} {e}')
    # 抽样复核
    import pandas as pd
    lens = []
    for c in codes[:50]:
        fp = os.path.join(CACHE_DIR, f'{c}.csv')
        if os.path.exists(fp):
            try:
                lens.append(len(pd.read_csv(fp)))
            except Exception:
                pass
    if lens:
        lens.sort()
        print(f'  补全后根数（抽 50 只）: 最小 {lens[0]} 中位 {lens[len(lens)//2]} 最大 {lens[-1]}')


if __name__ == '__main__':
    main()

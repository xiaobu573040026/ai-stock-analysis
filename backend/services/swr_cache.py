# -*- coding: utf-8 -*-
"""进程级「single-flight + SWR」缓存 —— 唯一真相源（M113）。

背景
----
本仓已有多份**同构**的「过期即阻塞重建 / 并发冷调用各建一遍」缓存（`/api/market/stock_insight`
M49、`/api/market/all` M47、`/api/market/top_movers` M46、`/api/monitor` M48、`/api/stock/profile`、
`/api/stock/kline` 的指标缓存）。M49 已把 insight 的范式落成一套行内实现；本模块把该范式
**收敛为可复用的单一真相源**，供 profile / kline 复用（避免第三、第四份「另写一遍」）。

语义（与 M49 `_get_stock_insight` 逐条等价）
--------------------------------------------
  age < ttl              → 直接返回缓存值（不落构建）；
  ttl ≤ age < max_age    → **立即返回旧值** + 后台 single-flight 重建（不阻塞调用方，SWR）；
  age ≥ max_age / 全冷    → 同步 single-flight：leader 构建、其余 waiter 等同一结果；
  构建抛异常               → **不写缓存**（同批 waiter 共享该错误，之后的调用仍可重试）。

逐条 TTL（T186 / T194）
----------------------
`ttl` / `max_age` 默认是**实例级**常量，但同一 store 里不同条目其实可能需要不同的新鲜窗口
（典型：「源失败/降级 payload」不该与「富集成功 payload」共用同一长 TTL —— 否则源一恢复，
降级值仍被钉住到 TTL 到期，用户看不到自愈，见 T157/T172 家族）。故本类支持**逐条 TTL**：

    get_or_build(key, build, app=None, ttl=None)
      · ttl 为 None            → 用实例默认 `self.ttl`（**与旧行为逐字一致**）；
      · ttl 为数值            → 本次写入的条目用该 TTL（须 0 < ttl ≤ max_age）；
      · ttl 为可调用 `f(payload)` → 按**构建结果**决定 TTL（如「payload 标记为降级 ⇒ 短 TTL」）。

读路径按**条目自身 TTL** 判新鲜（`ent['ttl']`，缺省回落 `self.ttl` ⇒ 旧条目兼容）；
`max_age` 仍为实例级（降级条目过期后照常走 SWR：返旧值 + 后台重建 ⇒ 自愈且不阻塞）。

设计要点
--------
- **锁只护 in-flight 注册表与缓存 dict**：构建本体在锁外，故 waiter `event.wait()` 不会死锁。
- **失败也共享但不缓存**：并发失败的那一批只构建 1 次，且不把错误态钉进缓存。
- **`app` 可选**：若 `build` 内部需要 Flask 请求上下文（如 `jsonify`），把 app 传进来，
  后台重建线程会补一个 `app.app_context()`；纯计算型 `build`（profile / kline）不需要。
- 线程安全、零第三方依赖。

用法
----
    from ..services.swr_cache import SWRCache
    _store = SWRCache(ttl=60, max_age=120, name='profile', max_entries=64)
    payload, err = _store.get_or_build(key, lambda: _build_xxx(key))
"""
from __future__ import annotations

import threading
import time


class _Flight:
    """一次 in-flight 构建的共享槽：leader 构建、其余 waiter 等同一结果。"""

    __slots__ = ('event', 'result', 'error')

    def __init__(self):
        self.event = threading.Event()
        self.result = None
        self.error = None


class SWRCache:
    """进程级 single-flight + SWR 缓存（TTL 内直返 / stale 返旧值 + 后台重建 / 冷则单飞）。"""

    def __init__(self, ttl, max_age=None, name='swr', max_entries=None, wait_timeout=60.0):
        if max_age is None:
            max_age = ttl * 2
        if not (0 < float(ttl) <= float(max_age)):
            raise ValueError(f'SWRCache: 需 0 < ttl({ttl}) <= max_age({max_age})')
        self.ttl = float(ttl)
        self.max_age = float(max_age)
        self.name = name
        self.max_entries = int(max_entries) if max_entries else None
        self.wait_timeout = float(wait_timeout)
        self._lock = threading.Lock()
        self._cache = {}        # key -> {'d': payload, 't': ts, 'ttl': 条目自身 TTL}
        self._inflight = {}     # key -> _Flight
        self.build_count = 0    # 计数钩子：真实构建次数（诊断 / 护栏）

    # ── 只读快照（诊断 / 护栏用；不改变语义）────────────────────────────
    @property
    def store(self):
        """底层 `{key: {'d','t','ttl'}}` 字典（供兼容/清理；调用方须自行持锁或接受竞态）。"""
        return self._cache

    def entry_ttl(self, ent):
        """条目的**自身 TTL**（缺省回落实例默认 ⇒ 兼容不带 'ttl' 的旧条目）。"""
        if not ent:
            return self.ttl
        return ent.get('ttl', self.ttl)

    @property
    def lock(self):
        return self._lock

    def peek(self, key):
        """返回缓存 payload（无论是否过期），无则 None。"""
        ent = self._cache.get(key)
        return ent['d'] if ent else None

    def age(self, key):
        """返回条目年龄（秒），无则 None。"""
        ent = self._cache.get(key)
        return (time.time() - ent['t']) if ent else None

    def inflight_keys(self):
        with self._lock:
            return list(self._inflight.keys())

    # ── 写 / 失效 ──────────────────────────────────────────────────────
    def put(self, key, value, ttl=None):
        """写入（可选**逐条 TTL**；`ttl=None` ⇒ 实例默认）。"""
        with self._lock:
            self._store(key, value, ttl)

    def invalidate(self, key):
        with self._lock:
            self._cache.pop(key, None)

    def clear(self):
        with self._lock:
            self._cache.clear()
            self._inflight.clear()

    def _store(self, key, value, ttl=None):
        """写入 + 容量控制（**调用方须已持有 `self._lock`**）。

        `ttl`：条目自身 TTL；`None` ⇒ 实例默认 `self.ttl`（与旧行为一致）。须 `0 < ttl ≤ max_age`。
        """
        eff = self.norm_ttl(ttl)
        self._cache[key] = {'d': value, 't': time.time(), 'ttl': eff}
        if self.max_entries and len(self._cache) > self.max_entries:
            _items = sorted(self._cache.items(), key=lambda kv: kv[1]['t'])
            for k, _ in _items[:len(self._cache) - self.max_entries]:
                self._cache.pop(k, None)

    def norm_ttl(self, ttl):
        """校验并归一化逐条 TTL：`None` ⇒ `self.ttl`；数值须 `0 < ttl ≤ max_age`（否则 ValueError）。"""
        eff = self.ttl if ttl is None else float(ttl)
        if not (0 < eff <= self.max_age):
            raise ValueError(f'SWRCache({self.name}): 逐条 ttl({eff}) 需满足 0 < ttl <= max_age({self.max_age})')
        return eff

    # ── 核心 ───────────────────────────────────────────────────────────
    def get_or_build(self, key, build, app=None, ttl=None):
        """返回 `(payload, error)`：成功 `(值, None)` / 失败 `(None, 异常)`。

        `build` 为无参可调用（构建函数）；`app` 非 None 时后台/leader 构建包在 app 上下文内。
        `ttl` 为**逐条 TTL**（None=实例默认 / 数值 / `f(payload)` 按构建结果定档）。
        静态非法 `ttl` 在**入参处同步抛 ValueError**（而非降级成 build 失败）。
        """
        if ttl is not None and not callable(ttl):
            self.norm_ttl(ttl)          # 静态值先校验 ⇒ 编程错误立即暴露
        ent = self._cache.get(key)
        if ent:
            age = time.time() - ent['t']
            if age < self.entry_ttl(ent):
                return ent['d'], None
            if age < self.max_age:          # stale-but-servable：立即返旧值 + 后台重建
                self._kick(key, build, app, ttl)
                return ent['d'], None
        with self._lock:
            ent = self._cache.get(key)      # double-check：等锁期间可能已被 leader 填好
            if ent and (time.time() - ent['t']) < self.entry_ttl(ent):
                return ent['d'], None
            fl = self._inflight.get(key)
            if fl is None:
                fl = _Flight()
                self._inflight[key] = fl
                leader = True
            else:
                leader = False
        if not leader:
            fl.event.wait(timeout=self.wait_timeout)   # 构建在锁外，故此处不会死锁
            if fl.result is not None:
                return fl.result, None
            if fl.error is not None:
                return None, fl.error
            ent = self._cache.get(key)                 # leader 超时且无结果 → 退而用 stale（若有）
            if ent:
                return ent['d'], None
            return None, RuntimeError(f'{self.name} 构建超时: {key}')
        self._run(key, build, fl, app, ttl)            # leader：请求上下文内构建
        if fl.result is not None:
            return fl.result, None
        return None, (fl.error or RuntimeError(f'{self.name} 构建失败: {key}'))

    def _kick(self, key, build, app, ttl=None):
        """SWR：后台触发一次重建（若已有在途构建则跳过，避免重复打源）。"""
        with self._lock:
            if key in self._inflight:
                return
            fl = _Flight()
            self._inflight[key] = fl
        threading.Thread(target=self._run, args=(key, build, fl, app, ttl),
                         name=f'{self.name}-swr', daemon=True).start()

    def _run(self, key, build, fl, app=None, ttl=None):
        """构建 + 落缓存 + 唤醒 waiter。失败不写缓存（异常共享给 waiter）。

        `ttl` 为可调用时按**构建结果**定档（如降级 payload 用短 TTL）；为 None/数值时直接采用。
        """
        try:
            if app is not None:
                with app.app_context():
                    value = build()
            else:
                value = build()
            et = ttl(value) if callable(ttl) else ttl
            with self._lock:
                self._store(key, value, et)
                self.build_count += 1
            fl.result = value
        except BaseException as e:   # noqa: BLE001 —— 异常也要共享给 waiter（否则它们会各自重试）
            fl.error = e
        finally:
            with self._lock:
                self._inflight.pop(key, None)
            fl.event.set()

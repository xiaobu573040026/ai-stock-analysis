# -*- coding: utf-8 -*-
"""
TTL-based LRU in-memory cache（线程安全）
═════════════════════════════════════════
用于缓存实时行情、K线等高频访问的股票数据，
避免重复请求外部 API，降低延迟和被限流的风险。
"""
import time
import threading
from collections import OrderedDict


class TTLCache:
    """Thread-safe LRU cache with per-key TTL expiration."""

    def __init__(self, maxsize=128, default_ttl=60):
        self._cache = OrderedDict()
        self._timestamps = {}
        self._ttls = {}
        self._maxsize = maxsize
        self._default_ttl = default_ttl
        self._lock = threading.Lock()
        self._hits = 0
        self._misses = 0

    def get(self, key):
        with self._lock:
            if key in self._cache:
                ttl = self._ttls.get(key, self._default_ttl)
                if time.time() - self._timestamps[key] < ttl:
                    self._cache.move_to_end(key)
                    self._hits += 1
                    return self._cache[key]
                else:
                    del self._cache[key]
                    del self._timestamps[key]
                    self._ttls.pop(key, None)
            self._misses += 1
            return None

    def set(self, key, value, ttl=None):
        with self._lock:
            if key in self._cache:
                del self._cache[key]
            elif len(self._cache) >= self._maxsize:
                evicted_key, _ = self._cache.popitem(last=False)
                self._timestamps.pop(evicted_key, None)
                self._ttls.pop(evicted_key, None)
            self._cache[key] = value
            self._timestamps[key] = time.time()
            if ttl is not None:
                self._ttls[key] = ttl

    def delete(self, key):
        with self._lock:
            self._cache.pop(key, None)
            self._timestamps.pop(key, None)
            self._ttls.pop(key, None)

    def clear(self):
        with self._lock:
            self._cache.clear()
            self._timestamps.clear()
            self._ttls.clear()

    def __contains__(self, key):
        with self._lock:
            if key not in self._cache:
                return False
            ttl = self._ttls.get(key, self._default_ttl)
            return time.time() - self._timestamps[key] < ttl

    def __len__(self):
        with self._lock:
            return len(self._cache)

    def stats(self):
        with self._lock:
            total = self._hits + self._misses
            return {
                'size': len(self._cache),
                'maxsize': self._maxsize,
                'hits': self._hits,
                'misses': self._misses,
                'hit_rate': round(self._hits / total * 100, 1) if total > 0 else 0
            }


class CountedDict(dict):
    """带命中/未命中计数的普通 dict（M48）。

    项目里有若干「裸 dict 缓存」（无 TTL / 无 LRU）：`market._MALL_CACHE`、
    `monitor._CACHE`/`_LAST_GOOD`、`stock_service._cache`、`news._AGG_CACHE` 等。
    它们此前**没有任何可观测性**——只有 TTLCache 有 `stats()`（hit/miss/hit_rate）。

    本类只需把 `{}` 换成 `CountedDict()` 即可**零侵入**给所有 `.get()` 调用点
    自动计命中率（对现有 `d[k] = v` / `d.get(k)` / `len(d)` / `in` 完全兼容）。
    仅计数、不改变存取语义；`get(k)` 返回 None（缺键或值为 None）计入 miss。
    """
    __slots__ = ('hits', 'misses')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.hits = 0
        self.misses = 0

    def get(self, key, default=None):
        val = super().get(key, default)
        if val is None:
            self.misses += 1
        else:
            self.hits += 1
        return val

    def stats(self):
        total = self.hits + self.misses
        return {
            'size': len(self),
            'hits': self.hits,
            'misses': self.misses,
            'hit_rate': round(self.hits / total * 100, 1) if total > 0 else 0,
        }


# ── 全局缓存实例 ─────────────────────────────────────────────
stock_quote_cache = TTLCache(maxsize=200, default_ttl=60)   # 60s 实时行情
stock_kline_cache = TTLCache(maxsize=100, default_ttl=300)   # 5min K线数据

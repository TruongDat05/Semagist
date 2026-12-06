"""One RAM budget across all derived object caches; cancellable single-flight work."""
import asyncio
from collections import OrderedDict
from collections.abc import MutableMapping
import sys
import threading
import time
import numpy as np


def _size(value, seen=None):
    seen = set() if seen is None else seen
    if id(value) in seen:
        return 0
    seen.add(id(value))
    if isinstance(value,np.ndarray):
        return sys.getsizeof(value) + (value.nbytes if value.base is not None else 0)
    result = sys.getsizeof(value)
    if isinstance(value,dict):
        return result + sum(_size(k,seen)+_size(v,seen) for k,v in value.items())
    if isinstance(value,(list,tuple,set)):
        return result + sum(_size(v,seen) for v in value)
    if hasattr(value,'__dict__'):
        return result + _size(vars(value),seen)
    return result


class CachePool:
    def __init__(self, budget=2*1024**3, ttl=604800):
        self.budget, self.ttl, self.bytes = budget,ttl,0
        self.items = OrderedDict()
        self.lock = threading.RLock()
        self.hits = self.misses = 0

    def trim(self):
        now = time.monotonic()
        # ponytail: linear expiry scan; use a heap if cache entry counts become large.
        for key,(_,size,expiry) in list(self.items.items()):
            if expiry <= now:
                self.items.pop(key)
                self.bytes -= size
        while self.bytes > self.budget and self.items:
            _,(_,size,_) = self.items.popitem(last=False)
            self.bytes -= size


pool = CachePool()


class DerivedCache(MutableMapping):
    def __init__(self, namespace, *, max_bytes=None, max_entries=None, ttl=None):
        self.namespace = namespace
        self.max_bytes = max_bytes
        self.max_entries = max_entries
        self.ttl = ttl

    def __getitem__(self,key):
        with pool.lock:
            pool.trim()
            full_key = (self.namespace,key)
            if full_key not in pool.items:
                pool.misses += 1
                raise KeyError(key)
            value,_,_ = pool.items[full_key]
            pool.items.move_to_end(full_key)
            pool.hits += 1
            return value

    def __setitem__(self,key,value):
        with pool.lock:
            pool.trim()
            previous = pool.items.pop((self.namespace,key),None)
            if previous is not None:
                pool.bytes -= previous[1]
            size = _size(value) + _size((self.namespace,key)) + 128
            ns_budget = pool.budget if self.max_bytes is None else min(self.max_bytes, pool.budget)
            entry_ttl = pool.ttl if self.ttl is None else min(self.ttl, pool.ttl)
            if size <= ns_budget and (self.max_entries is None or self.max_entries > 0):
                pool.items[(self.namespace,key)] = (value,size,time.monotonic()+entry_ttl)
                pool.bytes += size
                if self.max_bytes is not None or self.max_entries is not None:
                    # ponytail: linear namespace scan; track per-namespace sizes if entry counts grow large.
                    ns_keys = [k for k in pool.items if k[0] == self.namespace]
                    ns_bytes = sum(pool.items[k][1] for k in ns_keys)
                    ns_count = len(ns_keys)
                    for k in ns_keys:
                        over_bytes = self.max_bytes is not None and ns_bytes > self.max_bytes
                        over_entries = self.max_entries is not None and ns_count > self.max_entries
                        if not (over_bytes or over_entries):
                            break
                        _, evicted_size, _ = pool.items.pop(k)
                        pool.bytes -= evicted_size
                        ns_bytes -= evicted_size
                        ns_count -= 1
            pool.trim()

    def __delitem__(self,key):
        with pool.lock:
            _,size,_ = pool.items.pop((self.namespace,key))
            pool.bytes -= size

    def __iter__(self):
        with pool.lock:
            pool.trim()
            return iter([key for namespace,key in pool.items if namespace == self.namespace])

    def __len__(self):
        return sum(1 for _ in self)

    def clear(self):
        with pool.lock:
            for full_key in [k for k in pool.items if k[0] == self.namespace]:
                _,size,_ = pool.items.pop(full_key)
                pool.bytes -= size


_flights = {}


async def singleflight(key, factory):
    """Share an index build; disconnecting one waiter cannot cancel other waiters."""
    key = (asyncio.get_running_loop(), key)
    entry = _flights.get(key)
    if entry is None or entry[0].done():
        entry = [asyncio.create_task(factory()),0]
        _flights[key] = entry
    entry[1] += 1
    try:
        return await asyncio.shield(entry[0])
    finally:
        entry[1] -= 1
        if not entry[1]:
            if _flights.get(key) is entry:
                _flights.pop(key,None)
            if not entry[0].done():
                entry[0].cancel()
                entry[0].add_done_callback(lambda t: None if t.cancelled() else t.exception())
                await asyncio.gather(entry[0], return_exceptions=True)
            elif not entry[0].cancelled():
                entry[0].exception()


async def shutdown_cache():
    tasks = [entry[0] for entry in _flights.values()]
    for task in tasks:
        task.cancel()
    if tasks:
        await asyncio.gather(*tasks,return_exceptions=True)
    _flights.clear()
    with pool.lock:
        pool.items.clear()
        pool.bytes = 0

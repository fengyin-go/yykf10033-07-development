"""领域操作锁。

内存仓库下所有写操作都在同一进程内完成，使用一把可重入锁把
"读状态 -> 校验 -> 改状态 -> 联动生成待办" 串成原子区间，
避免两位经办同时提交时产生两份有效待办或跨轮评估被继续复核。
"""
from __future__ import annotations

import threading
from contextlib import contextmanager
from typing import Iterator

# 进程级可重入锁：同一线程内服务间相互调用（如受理联动风评）不会自死锁。
DOMAIN_LOCK = threading.RLock()


@contextmanager
def domain_lock() -> Iterator[None]:
    DOMAIN_LOCK.acquire()
    try:
        yield
    finally:
        DOMAIN_LOCK.release()

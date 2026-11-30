"""API 与 worker 共享的 PostgreSQL 会话级锁，不依赖进程内锁。"""
import hashlib
from contextlib import asynccontextmanager
from sqlalchemy import text
from backend.models.database import engine


class OperationBusy(RuntimeError):
    pass


def lock_key(kind: str, identity: str) -> int:
    return int.from_bytes(hashlib.sha256(f"{kind}:{identity}".encode()).digest()[:8], "big", signed=True)


@asynccontextmanager
async def operation_lock(kind: str, identity: str, shared: bool = False):
    key = lock_key(kind, identity)
    async with engine.connect() as connection:
        suffix = "_shared" if shared else ""
        acquired = (await connection.execute(text(f"SELECT pg_try_advisory_lock{suffix}(:key)"), {"key": key})).scalar()
        await connection.commit()
        if not acquired:
            raise OperationBusy("当前操作尚未完成，请稍后重试")
        try:
            yield
        finally:
            await connection.execute(text(f"SELECT pg_advisory_unlock{suffix}(:key)"), {"key": key})
            await connection.commit()

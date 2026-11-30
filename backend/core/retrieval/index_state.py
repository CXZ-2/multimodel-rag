"""索引读版本持久化：旧集合在迁移核验完成前继续提供检索。"""
from sqlalchemy.orm import Session
from backend.models.database import sync_engine, async_session
from backend.models.documents import IndexState, Document
from sqlalchemy import update, select


def state() -> dict:
    with Session(sync_engine) as db:
        row = db.get(IndexState, "collections")
        return dict(row.value) if row else {}


async def initialize_index_state():
    from backend.core.retrieval import vectorstore
    from pymilvus import utility, Collection
    async with async_session() as db:
        row = await db.get(IndexState, "collections")
        if row is None:
            text_legacy = utility.has_collection("text_collection") and Collection("text_collection").num_entities > 0
            image_legacy = utility.has_collection("image_collection") and Collection("image_collection").num_entities > 0
            row = IndexState(key="collections", value={
                "text": "text_collection" if text_legacy else vectorstore.TEXT_COLLECTION,
                "image": "image_collection" if image_legacy else vectorstore.IMAGE_COLLECTION,
                "migrating": False, "needs_migration": text_legacy or image_legacy,
            })
            db.add(row)
        if row.value.get("needs_migration") or row.value.get("text") == "text_collection":
            await db.execute(update(Document).where(Document.status == "done", Document.active_generation == 0).values(active_generation=-1))
        await db.commit()


async def set_state(value: dict):
    async with async_session() as db:
        row = await db.get(IndexState, "collections")
        if row:
            row.value = value
        else:
            db.add(IndexState(key="collections", value=value))
        await db.commit()


def same_embedding(first: dict, second: dict) -> bool:
    return all(first.get(k) == second.get(k) for k in ("model", "revision", "dimension", "normalization", "query_prefix", "text_template"))


async def register_embedding(manifest: dict):
    async with async_session() as db:
        row = (await db.execute(select(IndexState).where(IndexState.key == "collections").with_for_update())).scalar_one_or_none()
        if row is None:
            raise ValueError("索引状态未初始化")
        previous = row.value.get("embedding")
        if previous and not same_embedding(previous, manifest):
            raise ValueError("本地编码模型版本变化，请先在维护窗口重建索引")
        row.value = {**row.value, "embedding": manifest}
        await db.commit()

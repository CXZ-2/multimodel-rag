"""维护窗口重建索引：保留旧集合，全部成功才切换读取。"""
import argparse
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
from sqlalchemy import select
from backend.config import settings
from backend.models.database import async_session, init_db
from backend.models.documents import Document
from backend.core.infrastructure.operation_lock import operation_lock
from backend.core.retrieval.index_state import initialize_index_state, state, set_state
from backend.core.jobs import tasks
from backend.core.retrieval import vectorstore, embedder
from backend.core.infrastructure import redis_client


def cached_text(doc) -> str:
    if doc.source_type == "crawled":
        return (doc.index_metadata or {}).get("raw_text", "")
    if Path(doc.file_path).suffix.lower() in {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".wmv"}:
        report = doc.cleaning_report or {}
        return (report.get("summary", "") + "\n" + report.get("transcript", "")).strip()
    return ""


def migration_candidates(docs):
    """从未形成有效索引的失败资料保留原记录，不阻塞已有索引升级。"""
    return [doc for doc in docs if doc.status != "failed" or doc.active_generation != 0]


def preflight(docs) -> list[dict]:
    problems = []
    for doc in docs:
        from backend.core.documents.file_utils import is_business_document
        if not is_business_document(doc):
            problems.append({"doc_id": str(doc.id), "filename": doc.filename, "error": "历史停用类型不再重建；资料及索引保留，需单独制定归档方案"})
        elif not doc.file_path or not Path(doc.file_path).is_file():
            problems.append({"doc_id": str(doc.id), "filename": doc.filename, "error": "原文件不存在"})
    return problems


def snapshot(doc):
    return {"id": str(doc.id), "filename": doc.filename, "generation": doc.generation,
            "active_generation": doc.active_generation, "status": doc.status, "index_metadata": doc.index_metadata,
            "cleaning_report": doc.cleaning_report, "text_chunks": doc.text_chunks, "image_count": doc.image_count, "error_message": doc.error_message}


async def rebuild_cached(doc_id, generation, body):
    raise ValueError("网页及视频缓存重建已停用，原资料及旧索引保留")


async def run(apply: bool, restore: str | None = None):
    await init_db()
    vectorstore.create_collections()
    await initialize_index_state()
    async with operation_lock("index", "migration"):
        original_state = state()
        async with async_session() as db:
            docs = list((await db.execute(select(Document).where(Document.status.notin_(["deleting", "delete_failed"])))).scalars().all())
        if restore:
            backup = json.loads(Path(restore).read_text(encoding="utf-8"))
            saved = {d["id"]: d for d in backup["documents"]}
            if set(saved) != {str(d.id) for d in docs} or any(d.generation > saved[str(d.id)]["generation"] + 1 for d in docs):
                raise ValueError("备份之后存在新增资料或后续改动，不能自动回退；所有数据仍保留")
            async with async_session() as db:
                for identifier, values in saved.items():
                    doc = await db.get(Document, identifier)
                    for key, value in values.items():
                        if key not in ("id", "filename"):
                            setattr(doc, key, value)
                await db.commit()
            await set_state(backup["state"])
            redis_client.mark_text_index_changed()
            return {"status": "已恢复读取版本及文档状态，未删除新集合"}
        candidates = migration_candidates(docs)
        skipped = [{"doc_id": str(d.id), "filename": d.filename,
                    "reason": "失败且无有效索引，保留原文件与失败记录，可手动重试"}
                   for d in docs if d.status == "failed" and d.active_generation == 0]
        problems = preflight(candidates)
        if problems or not apply:
            return {"status": "检查失败，未重建或切换" if problems else "原文件检查通过，尚未重建", "documents": len(candidates), "skipped": skipped, "failures": problems}
        # 模型先冷加载，缺少本地模型时不改文档状态。
        manifest = await asyncio.to_thread(embedder.embedding_manifest)
        folder = Path(settings.UPLOAD_DIR) / "index-backups"
        folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        backup_path = folder / f"{stamp}-before.json"
        backup_path.write_text(json.dumps({"state": original_state, "documents": [snapshot(d) for d in docs]}, ensure_ascii=False, indent=2), encoding="utf-8")
        await set_state({**original_state, "migrating": True})
        failures = []
        completed = []
        switched = False
        try:
            for previous in candidates:
                identifier = str(previous.id)
                try:
                    async with async_session() as db:
                        doc = await db.get(Document, previous.id)
                        doc.generation += 1
                        doc.status = "pending"
                        doc.error_message = None
                        await db.commit()
                        generation = doc.generation
                    body = cached_text(previous)
                    if body:
                        await rebuild_cached(identifier, generation, body)
                    else:
                        await asyncio.to_thread(tasks.process_document.run, identifier, previous.file_path, generation, True)
                    updated = await tasks._task_document(identifier)
                    if updated.status != "done" or updated.active_generation != generation:
                        raise ValueError("处理未成功完成，未切换")
                    completed.append(identifier)
                except Exception as exc:
                    failures.append({"doc_id": identifier, "filename": previous.filename, "error": str(exc)})
            if not failures:
                await set_state({"text": vectorstore.TEXT_COLLECTION, "image": vectorstore.IMAGE_COLLECTION,
                                 "migrating": False, "embedding": manifest})
                switched = True
            report = {"status": "核验完成，已切换" if switched else "存在失败，仍使用原索引", "completed": completed,
                      "failures": failures, "skipped": skipped, "backup": str(backup_path), "embedding": manifest}
            (folder / f"{stamp}-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            return report
        finally:
            if not switched:
                await set_state(original_state)
            redis_client.mark_text_index_changed()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="原文件检查、维护窗口重建及回退；不调用云端模型")
    parser.add_argument("--apply", action="store_true", help="实际重建，默认只初始化兼容结构并检查原文件")
    parser.add_argument("--restore", help="恢复指定 before.json 的文档状态和读取版本")
    args = parser.parse_args()
    result = asyncio.run(run(args.apply, args.restore))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("failures"):
        raise SystemExit(1)

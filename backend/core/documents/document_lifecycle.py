"""文档派发与删除：失败可见、可重试，不提前报告最终成功。"""
import asyncio
import shutil
from pathlib import Path
from sqlalchemy import delete
from backend.config import settings
from backend.core.infrastructure.operation_lock import operation_lock
from backend.models.database import async_session
from backend.models.documents import Document


async def dispatch_document(doc, db):
    from backend.core.jobs.tasks import process_document
    from backend.core.documents.file_utils import is_business_document
    try:
        if not is_business_document(doc):
            doc.status = "dispatch_failed"
            doc.error_message = "该历史资料类型已停用，原文与历史记录保留，不再派发处理任务"
            await db.commit()
            return False
        await asyncio.to_thread(process_document.delay, str(doc.id), doc.file_path, doc.generation or 1)
    except Exception:
        doc.status = "dispatch_failed"
        doc.error_message = "任务派发失败，请检查队列连接并点击重试；原文件已保留"
        await db.commit()
        return False
    return True


async def delete_document_data(doc_id):
    from backend.core.retrieval import vectorstore
    from backend.core.infrastructure import redis_client
    from contextlib import AsyncExitStack
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(operation_lock("index", "migration", shared=True))
        await stack.enter_async_context(operation_lock("document", doc_id))
        async with async_session() as db:
            doc = await db.get(Document, doc_id)
            try:
                await asyncio.to_thread(vectorstore.delete_collection, doc_id)
                if doc and doc.file_path:
                    directory = Path(doc.file_path).resolve().parent
                    root = Path(settings.UPLOAD_DIR).resolve()
                    if root not in directory.parents or directory.name != doc_id:
                        raise ValueError("文档文件目录不符合上传目录规则，未删除文件")
                    if directory.exists():
                        await asyncio.to_thread(shutil.rmtree, directory)
                if doc:
                    await db.delete(doc)
                    await db.commit()
                redis_client.mark_text_index_changed()
                return {"ok": True, "status": "deleted", "doc_id": doc_id}
            except Exception:
                if doc:
                    doc.status = "delete_failed"
                    doc.error_message = "向量或文件清理失败，请检查服务连接并重试删除"
                    await db.commit()
                raise

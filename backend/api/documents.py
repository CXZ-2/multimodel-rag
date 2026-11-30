import os
import uuid
import shutil
from pydantic import BaseModel
from fastapi import APIRouter, UploadFile, File, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from backend.config import settings
from backend.models.database import get_db
from backend.models.documents import Document
from backend.models.schemas import DocumentOut, DocumentListOut, DocumentStatusOut
from backend.core.jobs.tasks import process_document
from backend.core.infrastructure.redis_client import clear_cache
from backend.core.documents.file_utils import document_filename, is_business_document
from backend.core.documents.document_lifecycle import dispatch_document, delete_document_data
from backend.core.infrastructure.operation_lock import operation_lock, OperationBusy
from datetime import date
from pydantic import Field
from typing import Literal


class BatchDeleteRequest(BaseModel):
    ids: list[str]

router = APIRouter()
MAX_SIZE = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024


@router.post("/documents/upload", response_model=list[DocumentOut])
async def upload_documents(files: list[UploadFile] = File(...), db: AsyncSession = Depends(get_db)):
    # 整批预检，避免前半批写入后才发现后半批包含停用类型。
    names = [document_filename(file.filename) for file in files]
    results = []
    for file, name in zip(files, names):
        file.filename = name
        doc_id = uuid.uuid4()
        upload_dir = os.path.join(settings.UPLOAD_DIR, str(doc_id))
        os.makedirs(upload_dir, exist_ok=True)

        contents = await file.read(MAX_SIZE + 1)
        if len(contents) > MAX_SIZE:
            raise HTTPException(413, f"{file.filename} 超过大小限制")

        pdf_path = os.path.join(upload_dir, file.filename)
        with open(pdf_path, "wb") as f:
            f.write(contents)

        doc = Document(
            id=doc_id,
            filename=file.filename,
            file_size=len(contents),
            file_path=pdf_path,
            status="pending",
        )
        db.add(doc)
        await db.commit()
        await db.refresh(doc)

        await dispatch_document(doc, db)

        results.append(doc)

    return results


@router.get("/documents", response_model=DocumentListOut)
async def list_documents(
    status: str | None = Query(None),
    source_type: str | None = Query(None),
    status_group: Literal["failed"] | None = Query(None),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    q = select(Document).order_by(Document.uploaded_at.desc())
    count_q = select(func.count(Document.id))
    if status:
        q = q.where(Document.status == status)
        count_q = count_q.where(Document.status == status)
    if status_group == "failed":
        failed = ["failed", "dispatch_failed", "delete_failed"]
        q = q.where(Document.status.in_(failed))
        count_q = count_q.where(Document.status.in_(failed))
    if source_type:
        q = q.where(Document.source_type == source_type)
        count_q = count_q.where(Document.source_type == source_type)

    total = (await db.execute(count_q)).scalar()
    offset = (page - 1) * page_size
    rows = (await db.execute(q.offset(offset).limit(page_size))).scalars().all()
    return DocumentListOut(items=list(rows), total=total)


@router.get("/documents/{doc_id}", response_model=DocumentOut)
async def get_document(doc_id: str, db: AsyncSession = Depends(get_db)):
    doc = await db.get(Document, doc_id)
    if not doc:
        raise HTTPException(404, "文档不存在")
    return DocumentOut.model_validate(doc)


@router.get("/documents/{doc_id}/status", response_model=DocumentStatusOut)
async def get_document_status(doc_id: str, db: AsyncSession = Depends(get_db)):
    doc = await db.get(Document, doc_id)
    if not doc:
        raise HTTPException(404, "文档不存在")
    return DocumentStatusOut(
        id=str(doc.id),
        status=doc.status,
        text_chunks=doc.text_chunks,
        image_count=doc.image_count,
        error_message=doc.error_message,
    )


@router.delete("/documents/{doc_id}")
async def delete_document(doc_id: str, db: AsyncSession = Depends(get_db)):
    try:
        doc_id = str(uuid.UUID(doc_id))
    except ValueError:
        raise HTTPException(422, "文档编号无效")
    doc = await db.get(Document, doc_id)
    if doc:
        doc.status = "deleting"
        doc.error_message = None
        await db.commit()
        from backend.core.infrastructure.redis_client import mark_text_index_changed
        mark_text_index_changed()
    try:
        return await delete_document_data(doc_id)
    except OperationBusy:
        from backend.core.jobs.tasks import delete_document_task
        try:
            import asyncio
            await asyncio.to_thread(delete_document_task.delay, doc_id)
            return {"ok": True, "status": "deleting", "doc_id": doc_id}
        except Exception:
            if doc:
                doc.status = "delete_failed"
                doc.error_message = "删除任务派发失败，请检查队列连接后重试删除"
                await db.commit()
            raise HTTPException(503, "删除任务派发失败，未完成删除，请重试")
    except Exception:
        raise HTTPException(503, "向量或文件清理失败，未完成删除，请重试")


@router.post("/documents/batch-delete")
async def batch_delete_documents(req: BatchDeleteRequest, db: AsyncSession = Depends(get_db)):
    results = []
    errors = []
    for doc_id in dict.fromkeys(req.ids):
        try:
            results.append(await delete_document(doc_id, db))
        except HTTPException as exc:
            errors.append(f"{doc_id}: {exc.detail}")
    return {"ok": not errors, "deleted": sum(r["status"] == "deleted" for r in results),
            "deleting": sum(r["status"] == "deleting" for r in results), "errors": errors, "results": results}


class DocumentMetadata(BaseModel):
    document_title: str = Field(min_length=1, max_length=256)
    document_version: str = Field(default="未确认", max_length=128)
    published_at: date | None = None
    effective_at: date | None = None


@router.patch("/documents/{doc_id}/metadata", response_model=DocumentOut)
async def update_metadata(doc_id: str, req: DocumentMetadata, db: AsyncSession = Depends(get_db)):
    return await _reprocess(doc_id, db, req.model_dump(mode="json"))


@router.post("/documents/{doc_id}/retry", response_model=DocumentOut)
async def retry_document(doc_id: str, db: AsyncSession = Depends(get_db)):
    return await _reprocess(doc_id, db)


async def _reprocess(doc_id, db, metadata=None):
    try:
        doc_id = str(uuid.UUID(doc_id))
    except ValueError:
        raise HTTPException(422, "文档编号无效")
    try:
        async with operation_lock("document", doc_id):
            doc = await db.get(Document, doc_id)
            if doc is None:
                raise HTTPException(404, "文档不存在")
            if not is_business_document(doc):
                raise HTTPException(415, "该历史资料类型已停用，保留查看和删除，不再重新入库")
            if doc.status in ("deleting", "delete_failed"):
                raise HTTPException(409, "文档正在删除，请重试删除，不能重新入库")
            if metadata is not None:
                metadata["document_title"] = metadata["document_title"].strip()
                if not metadata["document_title"]:
                    raise HTTPException(422, "条例名称不能为空")
                doc.index_metadata = {**(doc.index_metadata or {}), **metadata, "confirmed": True}
            doc.generation = (doc.generation or 1) + 1
            doc.status = "pending"
            doc.error_message = None
            await db.commit()
            await dispatch_document(doc, db)
            from backend.core.infrastructure.redis_client import mark_text_index_changed
            mark_text_index_changed()
            await db.refresh(doc)
            return doc
    except OperationBusy as exc:
        raise HTTPException(409, str(exc))

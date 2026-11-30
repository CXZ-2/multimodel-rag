import asyncio
import uuid
from pathlib import Path
from fastapi import APIRouter, Depends, File, UploadFile, HTTPException
from fastapi.responses import FileResponse, Response
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from backend.api.conversations import conversation_guard
from backend.models.database import get_db
from backend.models.conversations import Conversation
from backend.models.attachments import ConversationAttachment
from backend.core.conversations.conversation_attachments import (
    MAX_ATTACHMENTS, MAX_ATTACHMENT_BYTES, attachment_directory, remove_attachment_files,
)

router = APIRouter()


def attachment_out(row):
    from backend.core.documents.document_errors import public_document_error
    from backend.core.infrastructure.timestamps import utc_timestamp
    return {"id": str(row.id), "filename": row.filename, "file_size": row.file_size,
            "status": row.status, "error_message": public_document_error(row.error_message),
            "text_chunks": len(row.chunks or []), "created_at": utc_timestamp(row.created_at)}


async def get_attachment(db, conv_id, attachment_id):
    try:
        identity, conversation = uuid.UUID(attachment_id), uuid.UUID(conv_id)
    except ValueError:
        raise HTTPException(422, "附件或会话编号无效")
    row = await db.get(ConversationAttachment, identity)
    if row is None or row.conversation_id != conversation:
        raise HTTPException(404, "附件不存在于当前会话")
    return row


def _attachment_original(row):
    directory = attachment_directory(row.conversation_id, row.id)
    path = Path(row.file_path).resolve() if row.file_path else None
    if (path is None or directory.resolve() != directory or path.parent != directory
            or not path.is_file()):
        raise HTTPException(404, "附件原文件不存在或已移走，请重新上传")
    if path.suffix.lower() not in ('.pdf', '.docx'):
        raise HTTPException(415, "附件格式不支持在线查看")
    return path


@router.get('/conversations/{conv_id}/attachments/{attachment_id}/file')
async def attachment_file(conv_id: str, attachment_id: str, db: AsyncSession = Depends(get_db)):
    row = await get_attachment(db, conv_id, attachment_id)
    path = _attachment_original(row)
    media = ('application/pdf' if path.suffix.lower() == '.pdf' else
             'application/vnd.openxmlformats-officedocument.wordprocessingml.document')
    return FileResponse(path, media_type=media, filename=row.filename,
        content_disposition_type='attachment',
        headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.get('/conversations/{conv_id}/attachments/{attachment_id}/preview')
async def attachment_preview(conv_id: str, attachment_id: str, db: AsyncSession = Depends(get_db)):
    from backend.api.document_view import _pdf_executor, _pdf_pages, _word_blocks
    row = await get_attachment(db, conv_id, attachment_id)
    path = _attachment_original(row)
    if path.suffix.lower() == '.pdf':
        pages = await asyncio.get_running_loop().run_in_executor(_pdf_executor, _pdf_pages, path)
        return {'kind': 'pdf', 'pages': pages,
                'url': f'/api/conversations/{conv_id}/attachments/{attachment_id}/file'}
    return {'kind': 'word', 'blocks': await asyncio.to_thread(_word_blocks, path)}


@router.get('/conversations/{conv_id}/attachments/{attachment_id}/pages/{page}')
async def attachment_page(conv_id: str, attachment_id: str, page: int, db: AsyncSession = Depends(get_db)):
    from backend.api.document_view import _pdf_executor, _render_page
    row = await get_attachment(db, conv_id, attachment_id)
    path = _attachment_original(row)
    if path.suffix.lower() != '.pdf':
        raise HTTPException(415, '只有 PDF 支持逐页原文预览')
    image = await asyncio.get_running_loop().run_in_executor(_pdf_executor, _render_page, path, page)
    return Response(image, media_type='image/png',
        headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})


@router.get("/conversations/{conv_id}/attachments")
async def list_attachments(conv_id: str, db: AsyncSession = Depends(get_db)):
    try:
        identity = uuid.UUID(conv_id)
    except ValueError:
        raise HTTPException(422, "会话编号无效")
    if not await db.get(Conversation, identity):
        raise HTTPException(404, "会话不存在")
    rows = (await db.execute(select(ConversationAttachment).where(
        ConversationAttachment.conversation_id == identity
    ).order_by(ConversationAttachment.created_at, ConversationAttachment.id))).scalars().all()
    return [attachment_out(row) for row in rows]


@router.post("/conversations/{conv_id}/attachments")
@conversation_guard
async def upload_attachments(conv_id: str, files: list[UploadFile] = File(...), db: AsyncSession = Depends(get_db)):
    if not await db.get(Conversation, uuid.UUID(conv_id)):
        raise HTTPException(404, "会话不存在")
    count = (await db.execute(select(func.count(ConversationAttachment.id)).where(
        ConversationAttachment.conversation_id == uuid.UUID(conv_id)
    ))).scalar() or 0
    if not files or count + len(files) > MAX_ATTACHMENTS:
        raise HTTPException(422, f"每个会话最多上传 {MAX_ATTACHMENTS} 份补充资料")
    for file in files:
        name = (file.filename or "").replace("\\", "/").split("/")[-1]
        if Path(name).suffix.lower() not in (".pdf", ".docx") or len(name) > 240:
            raise HTTPException(422, "附件仅支持 PDF、Word .docx，请检查格式及文件名长度")
    saved = []
    try:
        for file in files:
            name = (file.filename or "").replace("\\", "/").split("/")[-1]
            identity = uuid.uuid4()
            directory = attachment_directory(conv_id, identity)
            directory.mkdir(parents=True, exist_ok=False)
            row = ConversationAttachment(id=identity, conversation_id=uuid.UUID(conv_id), filename=name,
                file_path=str(directory / name), file_size=0, status="queued", chunks=[], embedding={})
            saved.append(row)
            with open(row.file_path, "wb") as output:
                while data := await file.read(1024 * 1024):
                    row.file_size += len(data)
                    if row.file_size > MAX_ATTACHMENT_BYTES:
                        raise HTTPException(413, "单个会话附件不能超过 50 MB")
                    output.write(data)
            if row.file_size == 0:
                raise HTTPException(422, "附件为空，请选择有内容的文件")
            db.add(row)
        await db.commit()
    except BaseException:
        await db.rollback()
        for row in saved:
            remove_attachment_files(row)
        raise
    from backend.core.jobs.attachment_tasks import process_attachment
    for row in saved:
        await db.refresh(row)
        try:
            process_attachment.delay(conv_id, str(row.id))
        except Exception:
            row.status, row.error_message = "failed", "附件任务未能派发，请检查后台服务，移除后重新上传"
            await db.commit()
    return [attachment_out(row) for row in saved]


@router.delete("/conversations/{conv_id}/attachments/{attachment_id}")
@conversation_guard
async def delete_attachment(conv_id: str, attachment_id: str, db: AsyncSession = Depends(get_db)):
    row = await get_attachment(db, conv_id, attachment_id)
    remove_attachment_files(row)
    await db.delete(row)
    await db.commit()
    return {"ok": True}

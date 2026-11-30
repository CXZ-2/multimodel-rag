import uuid
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, update
from backend.models.database import get_db
from backend.models.conversations import Conversation, Message
from backend.models.schemas import ConversationOut, ConversationDetailOut, MessageOut
from backend.core.infrastructure.operation_lock import operation_lock, OperationBusy
from functools import wraps

router = APIRouter()


def conversation_guard(function):
    @wraps(function)
    async def guarded(conv_id: str, *args, **kwargs):
        try:
            conv_id = str(uuid.UUID(conv_id))
        except ValueError:
            raise HTTPException(422, "会话编号无效")
        try:
            async with operation_lock("conversation", conv_id):
                return await function(conv_id, *args, **kwargs)
        except OperationBusy as exc:
            raise HTTPException(409, str(exc))
    return guarded


@router.get("/conversations", response_model=list[ConversationOut])
async def list_conversations(db: AsyncSession = Depends(get_db)):
    q = select(Conversation).order_by(Conversation.updated_at.desc()).limit(50)
    rows = (await db.execute(q)).scalars().all()
    result = []
    for c in rows:
        count_q = select(func.count(Message.id)).where(Message.conversation_id == c.id)
        msg_count = (await db.execute(count_q)).scalar()
        result.append(ConversationOut(
            id=str(c.id), title=c.title, created_at=c.created_at,
            updated_at=c.updated_at, message_count=msg_count,
        ))
    return result


@router.post("/conversations", response_model=ConversationOut)
async def create_conversation(db: AsyncSession = Depends(get_db)):
    conv = Conversation(id=uuid.uuid4(), title="新的会话")
    db.add(conv)
    await db.commit()
    await db.refresh(conv)
    return ConversationOut(
        id=str(conv.id), title=conv.title,
        created_at=conv.created_at, updated_at=conv.updated_at,
        message_count=0,
    )


@router.get("/conversations/{conv_id}", response_model=ConversationDetailOut)
async def get_conversation(conv_id: str, db: AsyncSession = Depends(get_db)):
    conv = await db.get(Conversation, conv_id)
    if not conv:
        raise HTTPException(404, "会话不存在")
    msg_q = select(Message).where(
        Message.conversation_id == conv.id
    ).order_by(Message.sequence_no)
    messages = (await db.execute(msg_q)).scalars().all()
    return ConversationDetailOut(
        id=str(conv.id), title=conv.title, created_at=conv.created_at,
        messages=[MessageOut(
            id=str(m.id), role=m.role, content=m.content,
            image_base64=m.image_base64, sources=m.sources,
            rewrite_record=m.rewrite_record or {},
            created_at=m.created_at,
        ) for m in messages],
    )


@router.get("/conversations/{conv_id}/activity")
async def conversation_activity(conv_id: str):
    try:
        identity = str(uuid.UUID(conv_id))
    except ValueError:
        raise HTTPException(422, "会话编号无效")
    try:
        async with operation_lock("conversation", identity):
            return {"busy": False}
    except OperationBusy:
        return {"busy": True}


@router.delete("/conversations/{conv_id}")
@conversation_guard
async def delete_conversation(conv_id: str, db: AsyncSession = Depends(get_db)):
    conv = await db.get(Conversation, conv_id)
    if not conv:
        raise HTTPException(404, "会话不存在")
    from backend.core.conversations.conversation_attachments import cleanup_conversation_attachments
    await cleanup_conversation_attachments(db, conv_id)
    await db.delete(conv)
    await db.commit()
    return {"ok": True}


class AppendMessageRequest(BaseModel):
    role: str = "assistant"
    content: str
    sources: list | None = None
    image_base64: str | None = None


@router.post("/conversations/{conv_id}/messages", response_model=MessageOut)
@conversation_guard
async def append_message(conv_id: str, req: AppendMessageRequest, db: AsyncSession = Depends(get_db)):
    conv = await db.get(Conversation, conv_id)
    if not conv:
        raise HTTPException(404, "会话不存在")

    sequence = (await db.execute(select(func.max(Message.sequence_no)).where(Message.conversation_id == conv.id))).scalar() or 0
    msg = Message(
        id=uuid.uuid4(),
        conversation_id=conv.id,
        role=req.role,
        sequence_no=sequence + 1,
        turn_no=0,
        content=req.content,
        image_base64=req.image_base64,
        sources=req.sources,
    )
    db.add(msg)

    # 更新会话标题（取第一条用户消息前20字）
    if conv.title == "新的会话":
        title = req.content[:40].replace("\n", " ").strip()
        stmt = update(Conversation).where(Conversation.id == conv.id).values(title=title, updated_at=func.now())
        await db.execute(stmt)

    await db.commit()
    await db.refresh(msg)

    return MessageOut(
        id=str(msg.id), role=msg.role, content=msg.content,
        image_base64=msg.image_base64, sources=msg.sources,
        created_at=msg.created_at,
    )

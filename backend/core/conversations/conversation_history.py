"""统一最近十轮完整问答，保留原文，不包含孤立状态消息。"""
import re


def recent_complete_turns(rows, rounds: int = 10) -> list[dict]:
    def value(row, key, default=None):
        return row.get(key, default) if isinstance(row, dict) else getattr(row, key, default)
    ordered = sorted(rows, key=lambda r: value(r, "sequence_no", 0) or 0)
    pairs = []
    pending = None
    scope_state = {}
    for row in ordered:
        role = value(row, "role")
        turn = value(row, "turn_no")
        if turn is None or turn < 1:
            pending = None
            scope_state = {}
            continue
        if role == "user":
            if pending is not None:
                scope_state = {}
            pending = row
        elif role == "assistant" and pending is not None:
            if value(pending, "turn_no") == turn:
                context = (value(row, "rewrite_record") or {}).get("target_document")
                contexts = (value(row, "rewrite_record") or {}).get("target_documents")
                record = value(row, "rewrite_record") or {}
                state = record.get('dialogue_state')
                short = value(pending, 'content', '').strip().strip('。！!？?，, ')
                empty_confirmation = state is None or (state.get('status') == 'pending'
                    and not state.get('candidates') and not state.get('documents')
                    and state.get('original_question') == short)
                # 只续接已知循环提示，不能越过换题、取消、已回答或无关澄清。
                if (empty_confirmation and record.get('needs_clarification')
                        and re.fullmatch(r'是的|是|对|对的|没错|就是这份|就这个|确认|确定', short)
                        and value(row, 'content', '').strip() in {
                            '上一轮提到的法规名称尚未确认，请补充完整文件名称后继续。',
                            '当前没有待确认的文件，请提出具体问题或重新选择文件。'}
                        and scope_state.get('status') == 'pending' and scope_state.get('candidates')
                        and not record.get('document_candidates') and not context and not contexts):
                    state = {**scope_state, 'candidates': [dict(doc) for doc in scope_state['candidates']]}
                if state is None:
                    # 旧候选可承接确认；普通模型澄清不伪装成文件选择。
                    options = record.get('document_candidates') or []
                    state = {'status': 'pending' if record.get('needs_clarification') and options else
                             'confirmed' if context or contexts else 'cleared',
                             'original_question': record.get('effective_question') or record.get('original_question') or value(pending, 'content'),
                             'candidates': options, 'documents': contexts or ([context] if context else [])}
                pairs.append([{"role": "user", "content": value(pending, "content")},
                              {"role": "assistant", "content": value(row, "content"),
                               '_scope_state': state,
                               **({"_document": context} if context else {}),
                               **({"_documents": contexts} if contexts else {})}])
                scope_state = state
            else:
                scope_state = {}
            pending = None
        else:
            pending = None
            scope_state = {}
    return [message for pair in pairs[-rounds:] for message in pair]


async def load_history(db, conversation_id):
    from sqlalchemy import select
    from backend.models.conversations import Message
    rows = (await db.execute(select(Message).where(Message.conversation_id == conversation_id)
                            .order_by(Message.sequence_no.desc()))).scalars().all()
    return recent_complete_turns(rows)


async def save_turn(db, conv, question, answer, sources, image_base64=None, rewrite=None):
    import uuid
    from sqlalchemy import select, func
    from backend.models.conversations import Message
    sequence = (await db.execute(select(func.max(Message.sequence_no)).where(Message.conversation_id == conv.id))).scalar() or 0
    turn = sequence + 1
    for offset, role, content in [(1, "user", question), (2, "assistant", answer)]:
        db.add(Message(id=uuid.uuid4(), conversation_id=conv.id, role=role, content=content,
                       sequence_no=sequence + offset, turn_no=turn,
                       image_base64=image_base64 if role == "user" else None,
                       rewrite_record=(rewrite or {}) if role == "assistant" else {},
                       sources=sources if role == "assistant" else None))
    if sequence == 0:
        conv.title = question[:50]
    conv.updated_at = func.now()
    await db.commit()
    from backend.core.infrastructure.redis_client import set_conversation_window
    history = await load_history(db, conv.id)
    set_conversation_window(str(conv.id), history)

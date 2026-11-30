from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.pool import NullPool
from sqlalchemy.orm import DeclarativeBase
from backend.config import settings
from sqlalchemy import text, create_engine

engine = create_async_engine(settings.DATABASE_URL, echo=False, poolclass=NullPool)
async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
sync_engine = create_engine(settings.DATABASE_URL.replace("+asyncpg", "+psycopg2"), poolclass=NullPool)


class Base(DeclarativeBase):
    pass


async def get_db():
    async with async_session() as session:
        try:
            yield session
        finally:
            await session.close()


async def init_db():
    import backend.models.documents  # noqa: F401
    import backend.models.conversations  # noqa: F401
    import backend.models.attachments  # noqa: F401
    import backend.models.cleaning_rules  # noqa: F401
    import backend.models.memory  # noqa: F401
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # create_all 不会升级已有表，以下升级可重复执行。
        for sql in [
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS generation INTEGER NOT NULL DEFAULT 1",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS active_generation INTEGER NOT NULL DEFAULT 0",
            "ALTER TABLE documents ADD COLUMN IF NOT EXISTS index_metadata JSONB NOT NULL DEFAULT '{}'::jsonb",
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS sequence_no INTEGER",
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS turn_no INTEGER",
            "ALTER TABLE messages ADD COLUMN IF NOT EXISTS rewrite_record JSONB NOT NULL DEFAULT '{}'::jsonb",
            "WITH ordered AS (SELECT id, row_number() OVER (PARTITION BY conversation_id ORDER BY created_at, CASE WHEN role='user' THEN 0 ELSE 1 END, id) AS n FROM messages) UPDATE messages m SET sequence_no=o.n FROM ordered o WHERE m.id=o.id AND m.sequence_no IS NULL",
            "WITH pairs AS (SELECT u.id AS uid, a.id AS aid, u.sequence_no AS n FROM messages u JOIN messages a ON a.conversation_id=u.conversation_id AND a.sequence_no=u.sequence_no+1 WHERE u.role='user' AND a.role='assistant' AND u.turn_no IS NULL AND a.turn_no IS NULL AND u.created_at=a.created_at) UPDATE messages m SET turn_no=p.n FROM pairs p WHERE m.id=p.uid OR m.id=p.aid",
            "UPDATE messages SET turn_no=0 WHERE turn_no IS NULL",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_message_sequence ON messages(conversation_id, sequence_no)",
        ]:
            await conn.execute(text(sql))

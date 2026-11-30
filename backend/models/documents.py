import uuid
from datetime import datetime
from sqlalchemy import String, Integer, BigInteger, Text, DateTime, func
from sqlalchemy.dialects.postgresql import UUID, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from backend.models.database import Base


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    filename: Mapped[str] = mapped_column(String(512))
    file_size: Mapped[int] = mapped_column(BigInteger)
    file_path: Mapped[str] = mapped_column(String(1024))
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    generation: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    active_generation: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    index_metadata: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    text_chunks: Mapped[int] = mapped_column(Integer, default=0)
    image_count: Mapped[int] = mapped_column(Integer, default=0)
    duration: Mapped[float | None] = mapped_column(nullable=True)  # 视频时长(秒)
    cleaning_report: Mapped[dict] = mapped_column(JSONB, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    source_type: Mapped[str] = mapped_column(String(32), default="uploaded")
    uploaded_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())


class DocumentChunk(Base):
    """片段正文与业务 metadata 的唯一主记录。"""
    __tablename__ = "document_chunks"

    chunk_id: Mapped[str] = mapped_column(String(160), primary_key=True)
    doc_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    generation: Mapped[int] = mapped_column(Integer)
    article_id: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)
    article_text: Mapped[str] = mapped_column(Text)
    page: Mapped[int] = mapped_column(Integer)
    chunk_metadata: Mapped[dict] = mapped_column(JSONB, default=dict)


class IndexState(Base):
    __tablename__ = "rag_index_state"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, default=dict)


class DocumentParse(Base):
    """每个处理版本的完整解析；目录保留，但不写成检索向量。"""
    __tablename__ = "document_parses"

    doc_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    generation: Mapped[int] = mapped_column(Integer, primary_key=True)
    full_text: Mapped[str] = mapped_column(Text)
    structure: Mapped[dict] = mapped_column(JSONB)
    quality: Mapped[dict] = mapped_column(JSONB)

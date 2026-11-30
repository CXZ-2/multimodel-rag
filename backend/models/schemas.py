from pydantic import BaseModel, field_validator, Field
from typing import Optional
from datetime import datetime
from typing import Annotated
from pydantic import AfterValidator
from backend.core.infrastructure.timestamps import utc_timestamp
from backend.core.documents.document_errors import public_document_error

UtcTimestamp = Annotated[datetime, AfterValidator(utc_timestamp)]
PublicDocumentError = Annotated[Optional[str], AfterValidator(public_document_error)]
from uuid import UUID


class QueryRequest(BaseModel):
    question: str
    conversation_id: Optional[str] = None
    image_base64: Optional[str] = None
    collection_id: str = "default"
    top_k: int = 5

    @field_validator("image_base64")
    @classmethod
    def reject_visual_query(cls, value):
        if value is not None:
            raise ValueError("当前仅支持文字问答；请通过 PDF 或 Word 上传资料，图片文字由本地 OCR 提取")
        return value


class SourceItem(BaseModel):
    type: str  # "text" or "image"
    index: int  # 来源编号，对应 LLM 回答中的 [来源N]
    content: Optional[str] = None
    image_url: Optional[str] = None
    page: int
    score: float  # 余弦相似度 0-1
    doc_name: str = ""  # 所属文档名
    chunk_id: Optional[str] = None
    metadata: dict = Field(default_factory=dict)


class QueryResponse(BaseModel):
    answer: str
    sources: list[SourceItem]
    rewrite: dict = Field(default_factory=dict)
    citation_check: dict = Field(default_factory=dict)


class UploadResponse(BaseModel):
    message: str
    doc_id: str
    collection_id: str
    text_chunks: int
    images: int


class CollectionInfo(BaseModel):
    id: str
    name: str
    doc_count: int
    created_at: str


# --- 文档管理 ---

class DocumentOut(BaseModel):
    id: str
    filename: str
    file_size: int
    status: str
    generation: int = 1
    active_generation: int = 0
    index_metadata: dict = Field(default_factory=dict)
    error_message: PublicDocumentError = None
    text_chunks: int
    image_count: int
    cleaning_report: dict
    source_url: Optional[str] = None
    source_type: str = "uploaded"
    uploaded_at: UtcTimestamp

    @field_validator("index_metadata", mode="before")
    @classmethod
    def public_metadata(cls, value):
        return {k: v for k, v in (value or {}).items() if k != "raw_text"}

    @field_validator("id", mode="before")
    @classmethod
    def coerce_id(cls, v: object) -> str:
        return str(v)

    class Config:
        from_attributes = True


class DocumentListOut(BaseModel):
    items: list[DocumentOut]
    total: int


class DocumentStatusOut(BaseModel):
    id: str
    status: str
    text_chunks: int
    image_count: int
    error_message: PublicDocumentError = None

    @field_validator("id", mode="before")
    @classmethod
    def coerce_id(cls, v: object) -> str:
        return str(v)


# --- 对话管理 ---

class ConversationOut(BaseModel):
    id: str
    title: str
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
    message_count: int = 0

    @field_validator("id", mode="before")
    @classmethod
    def coerce_id(cls, v: object) -> str:
        return str(v)

    class Config:
        from_attributes = True


class MessageOut(BaseModel):
    id: str
    role: str
    content: str
    image_base64: Optional[str] = None
    sources: Optional[list] = None
    rewrite_record: dict = Field(default_factory=dict)
    created_at: UtcTimestamp

    @field_validator("id", mode="before")
    @classmethod
    def coerce_id(cls, v: object) -> str:
        return str(v)

    class Config:
        from_attributes = True


class ConversationDetailOut(BaseModel):
    id: str
    title: str
    messages: list[MessageOut]
    created_at: UtcTimestamp

    @field_validator("id", mode="before")
    @classmethod
    def coerce_id(cls, v: object) -> str:
        return str(v)

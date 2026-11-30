from pydantic_settings import BaseSettings
from pydantic import model_validator


class Settings(BaseSettings):
    # 候选验证开关；默认不把额外模型核对强加给所有已有部署。
    ANSWER_GROUNDING_ENABLED: bool = False
    # Milvus
    MILVUS_HOST: str = "localhost"
    MILVUS_PORT: int = 19530

    # PostgreSQL + Redis
    DATABASE_URL: str = "postgresql+asyncpg://rag:rag123@localhost:5432/rag_platform"
    REDIS_URL: str = "redis://localhost:6379/0"

    # DashScope (通义千问)
    DASHSCOPE_API_KEY: str = ""
    DASHSCOPE_MODEL: str = "qwen-turbo-latest"
    DASHSCOPE_VL_MODEL: str = "qwen-vl-plus"      # 多模态视觉模型

    # Chinese-CLIP
    CLIP_MODEL_NAME: str = "OFA-Sys/chinese-clip-vit-base-patch16"
    CLIP_MODEL_REVISION: str = "main"
    EMBEDDING_LOCAL_ONLY: bool = True
    TEXT_COLLECTION_NAME: str = "text_collection_v2"
    LLM_INPUT_MAX_BYTES: int = 48000
    LLM_MAX_OUTPUT_TOKENS: int = 2048
    LLM_CONTEXT_TOKENS: int = 32768
    VL_CONTEXT_TOKENS: int = 16384
    VL_IMAGE_RESERVE_TOKENS: int = 8192

    # PaddleOCR
    OCR_LANG: str = "ch"

    # 应用
    UPLOAD_DIR: str = "uploads"
    MAX_UPLOAD_SIZE_MB: int = 500
    CHUNK_SIZE: int = 500
    CHUNK_OVERLAP: int = 50
    TOP_K: int = 5

    @model_validator(mode="before")
    @classmethod
    def ignore_retired_video_options(cls, values):
        """兼容旧 .env，仅忽略六个已退役的视频参数，不放宽其他配置校验。"""
        retired = {"MAX_VIDEO_SIZE_MB", "VIDEO_FPS", "VIDEO_KEY_FRAMES", "VIDEO_UNDERSTAND_MODEL", "T2V_MODEL", "FRAMES_DIR"}
        return {key: value for key, value in values.items() if key.upper() not in retired}

    class Config:
        env_file = ".env"


settings = Settings()

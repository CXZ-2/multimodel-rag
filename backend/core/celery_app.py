"""兼容既有 Celery 启动命令；实现位于 jobs 包。"""
from backend.core.jobs.celery_app import app

__all__ = ["app"]

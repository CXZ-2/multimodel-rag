from celery import Celery
from backend.config import settings

app = Celery(
    "rag_platform",
    broker=settings.REDIS_URL,
    backend=None,
    include=["backend.core.jobs.tasks", "backend.core.jobs.attachment_tasks"],
)

app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    broker_connection_timeout=3,
    task_publish_retry=False,
    broker_transport_options={"socket_connect_timeout": 3, "socket_timeout": 3},
    beat_schedule={},
)

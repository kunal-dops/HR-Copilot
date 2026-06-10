from celery import Celery

from backend.core.config import settings


celery_app = Celery(
    "hr_platform",
    broker=settings.celery_broker,
    backend=settings.celery_backend,
    include=[],
)

celery_app.conf.update(
    accept_content=["json"],
    task_serializer="json",
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
)

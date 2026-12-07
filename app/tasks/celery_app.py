from datetime import timedelta

from celery import Celery
from celery.signals import worker_process_init
from kombu import Queue

from app.tasks.constants import (
    BROKER_SOCKET_TIMEOUT_SECONDS, DEFAULT_QUEUE,
    TASKS_HARD_LIMIT_SECONDS, TASKS_SOFT_LIMIT_SECONDS,
)
from app.core.config import settings
from app.core.database import engine


celery_app = Celery(
    'perga_api', broker=settings.CELERY_BROKER_URL,
    include=['app.tasks.starters', 'app.tasks.notifications'],
)
celery_app.conf.update(
    accept_content=['json'],
    task_serializer='json',
    result_serializer='json',
    result_backend=None,
    task_ignore_result=True,
    enable_utc=True,
    timezone='UTC',
    task_default_queue=DEFAULT_QUEUE,
    task_queues=(Queue(DEFAULT_QUEUE),),
    task_create_missing_queues=False,
    task_soft_time_limit=TASKS_SOFT_LIMIT_SECONDS,
    task_time_limit=TASKS_HARD_LIMIT_SECONDS,
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    task_acks_on_failure_or_timeout=True,
    worker_prefetch_multiplier=1,
    worker_cancel_long_running_tasks_on_connection_loss=True,
    broker_connection_retry_on_startup=True,
    broker_connection_timeout=BROKER_SOCKET_TIMEOUT_SECONDS,
    broker_transport_options={
        'socket_connect_timeout': BROKER_SOCKET_TIMEOUT_SECONDS,
        'socket_timeout': BROKER_SOCKET_TIMEOUT_SECONDS,
        'retry_on_timeout': False,
    },
    beat_schedule={
        'app.tasks.starters.send_notifications_starter': {
            'task': 'app.tasks.starters.send_notifications_starter',
            'schedule': timedelta(minutes=1),
        },
        'app.tasks.starters.create_planner_digest_notifications': {
            'task': 'app.tasks.starters.create_planner_digest_notifications',
            'schedule': timedelta(hours=6),
        },
    },
)


@worker_process_init.connect
def reset_database_pool(**kwargs):
    """Do not share parent process database connections with prefork children."""
    engine.dispose(close=False)

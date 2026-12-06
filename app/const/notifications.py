import datetime as dt
from enum import Enum
from pathlib import Path


class NotificationType(str, Enum):
    PLANNER_DIGEST = 'planner_digest'


class NotificationStatus(str, Enum):
    PENDING = 'pending'
    SENT = 'sent'
    FAILED = 'failed'


NOTIFICATION_TEMPLATES_DIR = Path(__file__).resolve().parents[1] / 'templates' / 'notifications'
NOTIFICATION_SEND_ATTEMPTS_LIMIT = 3

PLANNER_DIGEST_ITEMS_LIMIT = 20
PLANNER_DIGEST_SEND_TIME_LIMIT = dt.timedelta(minutes=15)


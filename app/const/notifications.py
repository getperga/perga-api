import datetime as dt
from enum import Enum
from pathlib import Path


class NotificationType(str, Enum):
    PLANNER_DIGEST = 'planner_digest'


NOTIFICATION_TEMPLATES_DIR = Path(__file__).resolve().parents[1] / 'templates' / 'notifications'

PLANNER_DIGEST_ITEMS_LIMIT = 20
PLANNER_DIGEST_SEND_WINDOW = dt.timedelta(minutes=15)


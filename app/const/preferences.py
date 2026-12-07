from datetime import time
from enum import Enum


class WeekStartDay(str, Enum):
    MONDAY = "monday"
    SUNDAY = "sunday"


PLANNER_DIGEST_TIME_DEFAULT = time(8, 0)
PLANNER_DIGEST_TIME_SERVER_DEFAULT = '08:00:00'

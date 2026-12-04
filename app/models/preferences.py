from sqlalchemy import Boolean, Column, ForeignKey, Integer, String, Time, false
from sqlalchemy.orm import relationship

from app.const.preferences import PLANNER_DIGEST_TIME_DEFAULT, PLANNER_DIGEST_TIME_SERVER_DEFAULT
from app.const.planner import WeekStartDay
from app.core.database import Base


__all__ = (
    'UserPreferences',
)


class UserPreferences(Base):
    __tablename__ = 'user_preferences'

    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), primary_key=True)
    timezone = Column(String(64), nullable=True)

    # planner
    week_start_day = Column(
        String(32), nullable=False, default=WeekStartDay.MONDAY, server_default=WeekStartDay.MONDAY.value,
    )
    merge_weekends = Column(Boolean, nullable=False, default=False, server_default=false())

    # notifications
    is_planner_digest_enabled = Column(Boolean, nullable=False, default=False, server_default=false())
    planner_digest_time = Column(
        Time, nullable=False, default=PLANNER_DIGEST_TIME_DEFAULT, server_default=PLANNER_DIGEST_TIME_SERVER_DEFAULT
    )

    user = relationship('User', back_populates='preferences')

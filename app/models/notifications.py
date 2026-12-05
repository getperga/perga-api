from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, false
from sqlalchemy.orm import relationship

from app.const.notifications import NotificationType
from app.models.base import BaseModel


__all__ = (
    'Notification',
)


class Notification(BaseModel):
    __tablename__ = 'notifications'

    user_id = Column(Integer, ForeignKey('users.id', ondelete='CASCADE'), nullable=False, index=True)
    notification_type = Column(String(32), nullable=False, default=NotificationType.PLANNER_DIGEST)
    context = Column(JSON, nullable=False)

    send_dt = Column(DateTime(timezone=True), nullable=False)
    is_sent = Column(Boolean, nullable=False, default=False, server_default=false())

    user = relationship('User', back_populates='notifications')

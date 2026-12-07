from sqlalchemy import Boolean, CheckConstraint, Column, DateTime, ForeignKey, Index, Integer, JSON, String, false, text
from sqlalchemy.orm import relationship

from app.const.notifications import NotificationStatus, NotificationType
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
    status = Column(String(16), nullable=False, default=NotificationStatus.PENDING, server_default='pending')
    attempts = Column(Integer, nullable=False, default=0, server_default='0')
    last_attempt_dt = Column(DateTime(timezone=True), nullable=True)

    user = relationship('User', back_populates='notifications')

    __table_args__ = (
        CheckConstraint("status IN ('pending', 'sent', 'failed')", name='ck_notifications_status'),
        Index(
            'ix_notifications_pending_send_dt', 'send_dt',
            postgresql_where=text("status = 'pending' AND is_sent = false AND is_deleted = false"),
        ),
    )

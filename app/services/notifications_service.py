import datetime as dt
from typing import Any

from sqlalchemy.orm import Session

from app.const.notifications import NotificationType
from app.models import Notification, User
from app.services.base_service import BaseService


class NotificationsService(BaseService[Notification]):
    model = Notification

    @classmethod
    def create_notification(
        cls,
        db: Session,
        user: User,
        notification_type: NotificationType | str,
        context: dict[str, Any],
        send_dt: dt.datetime,
    ) -> Notification:
        notification_type = NotificationType(notification_type)

        notification = cls.model(
            user=user,
            notification_type=notification_type,
            context=context,
            send_dt=send_dt,
        )
        db.add(notification)
        db.commit()

        db.refresh(notification)
        return notification

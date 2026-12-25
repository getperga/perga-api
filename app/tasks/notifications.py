import datetime as dt

from app.const.notifications import DEFAULT_NOTIFICATION_SEND_TIME_LIMIT, NotificationStatus, NotificationType
from app.core.database import SessionLocal
from app.models import Notification
from app.services.notifications_service import NotificationsService
from app.tasks.celery_app import celery_app


@celery_app.task
def send_notification_task(notification_id: int) -> None:
    with SessionLocal() as db:
        notification = db.query(Notification).filter(
            Notification.id == notification_id,
            Notification.is_deleted.is_(False),
            Notification.is_sent.is_(False),
            Notification.status == NotificationStatus.PENDING,
        ).with_for_update(skip_locked=True).first()
        if notification is None:
            return
        now = dt.datetime.now(dt.timezone.utc)
        if notification.send_dt > now:
            return
        if now - notification.send_dt > DEFAULT_NOTIFICATION_SEND_TIME_LIMIT:
            NotificationsService.complete(db, notification, NotificationStatus.FAILED)
            return

        if (
            notification.notification_type == NotificationType.PLANNER_DIGEST
            and {'today_items', 'items'}.isdisjoint(notification.context)
        ):
            try:
                day = dt.date.fromisoformat(notification.context['day'])
                snapshot = NotificationsService.build_planner_digest(db, notification.user_id, day)
            except (KeyError, TypeError, ValueError, OverflowError):
                NotificationsService.complete(db, notification, NotificationStatus.FAILED)
                return

            notification.context = snapshot.model_dump(mode='json')
            db.commit()

        NotificationsService.send_notification(db, notification.id)

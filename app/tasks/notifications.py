import datetime as dt

from app.const.notifications import PLANNER_DIGEST_SEND_WINDOW, NotificationType
from app.const.planner import PlannerItemState
from app.core.database import SessionLocal
from app.models import Notification, PlannerDayItem
from app.services.notifications_service import NotificationsService
from app.tasks.celery_app import celery_app


@celery_app.task
def send_notification_task(notification_id: int) -> None:
    """Send an existing notification while holding its database lock."""
    with SessionLocal() as db:
        notification = db.query(Notification).filter(
            Notification.id == notification_id,
            Notification.is_deleted.is_(False),
            Notification.is_sent.is_(False),
        ).with_for_update(skip_locked=True).first()
        if notification is None:
            return
        now = dt.datetime.now(dt.timezone.utc)
        if notification.send_dt > now or now - notification.send_dt > PLANNER_DIGEST_SEND_WINDOW:
            return

        if notification.notification_type == NotificationType.PLANNER_DIGEST and 'items' not in notification.context:
            day = dt.date.fromisoformat(notification.context['day'])
            items = db.query(PlannerDayItem).filter(
                PlannerDayItem.user_id == notification.user_id,
                PlannerDayItem.day == day,
                PlannerDayItem.state == PlannerItemState.TODO,
                PlannerDayItem.is_deleted.is_(False),
            ).order_by(PlannerDayItem.index, PlannerDayItem.id).all()
            notification.context = {**notification.context, 'items': [item.text for item in items]}
            # keep the first context even when SMTP fails
            db.commit()

        NotificationsService.send_notification(db, notification.id)

import datetime as dt
from zoneinfo import ZoneInfo

from app.const.notifications import PLANNER_DIGEST_SEND_WINDOW, NotificationType
from app.core.config import settings
from app.core.database import SessionLocal
from app.models import Notification, User, UserPreferences
from app.services.notifications_service import NotificationsService
from app.tasks.celery_app import celery_app
from app.tasks.notifications import send_notification_task


@celery_app.task
def send_notifications_starter() -> None:
    if not settings.IS_EMAIL_ENABLED or not settings.WEB_BASE_URL:
        return

    with SessionLocal() as db:
        now = dt.datetime.now(dt.timezone.utc)
        notifications = db.query(Notification.id).filter(
            Notification.is_deleted.is_(False),
            Notification.is_sent.is_(False),
            Notification.send_dt <= now,
            Notification.send_dt >= now - PLANNER_DIGEST_SEND_WINDOW,
        ).all()
        for (notification_id,) in notifications:
            send_notification_task.delay(notification_id)


@celery_app.task
def create_planner_digest_notifications() -> None:
    now = dt.datetime.now(dt.timezone.utc)
    with SessionLocal() as db:
        users = db.query(User.id).join(UserPreferences).filter(
            User.is_active.is_(True),
            User.is_deleted.is_(False),
            UserPreferences.is_planner_digest_enabled.is_(True),
            UserPreferences.timezone.isnot(None),
        ).all()
        for (user_id,) in users:
            user = db.query(User).filter(
                User.id == user_id,
                User.is_active.is_(True),
                User.is_deleted.is_(False),
            ).populate_existing().first()
            if user is None:
                db.rollback()
                continue

            preferences = user.preferences
            if not preferences or not preferences.is_planner_digest_enabled or not preferences.timezone:
                db.rollback()
                continue

            timezone = ZoneInfo(preferences.timezone)
            day = now.astimezone(timezone).date() + dt.timedelta(days=1)
            existing_notification = db.query(Notification.id).filter(
                Notification.user_id == user.id,
                Notification.notification_type == NotificationType.PLANNER_DIGEST,
                Notification.is_deleted.is_(False),
                Notification.context['day'].as_string() == day.isoformat(),
            ).first()
            if existing_notification is not None:
                db.rollback()
                continue

            send_dt = dt.datetime.combine(day, preferences.planner_digest_time, tzinfo=timezone)
            NotificationsService.create_notification(
                db, user, NotificationType.PLANNER_DIGEST,
                context={'day': day.isoformat()},
                send_dt=send_dt.astimezone(dt.timezone.utc),
            )

import datetime as dt
import logging
from zoneinfo import ZoneInfo

from app.const.notifications import DEFAULT_NOTIFICATION_SEND_TIME_LIMIT, NotificationStatus, NotificationType
from app.core.config import settings
from app.core.database import SessionLocal
from app.models import Notification, User, UserPreferences
from app.services.notifications_service import NotificationsService
from app.tasks.celery_app import celery_app
from app.tasks.notifications import send_notification_task


logger = logging.getLogger(__name__)


@celery_app.task
def send_notifications_starter() -> None:
    with SessionLocal() as db:
        now = dt.datetime.now(dt.timezone.utc)
        earliest_send_dt = now - DEFAULT_NOTIFICATION_SEND_TIME_LIMIT
        pending_notifications = db.query(Notification).filter(
            Notification.is_sent.is_(False),
            Notification.is_deleted.is_(False),
            Notification.status == NotificationStatus.PENDING,
        )

        # mark expired notifications as failed so they don't stuck in pending
        expired_ids = pending_notifications.with_entities(Notification.id).filter(
            Notification.send_dt < earliest_send_dt,
        ).with_for_update(skip_locked=True)
        expired_count = db.query(Notification).filter(Notification.id.in_(expired_ids)).update(
            {Notification.status: NotificationStatus.FAILED}, synchronize_session=False,
        )
        if expired_count:
            db.commit()
            logger.warning(f'Expired notifications: {expired_count}')

        if not settings.IS_EMAIL_ENABLED or not settings.WEB_BASE_URL:
            return

        notifications = pending_notifications.with_entities(Notification.id, Notification.send_dt).filter(
            Notification.send_dt.between(earliest_send_dt, now),
        ).all()
        if notifications:
            oldest_age = (now - min(send_dt for _, send_dt in notifications)).total_seconds()
            logger.info(f'Due notifications={len(notifications)} oldest_seconds={oldest_age:.0f}')
        for notification_id, _ in notifications:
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

            send_dt = dt.datetime.combine(
                day, preferences.planner_digest_time, tzinfo=timezone,
            ).astimezone(dt.timezone.utc)
            NotificationsService.create_notification(
                db, user, NotificationType.PLANNER_DIGEST,
                context={'day': day.isoformat()}, send_dt=send_dt,
            )

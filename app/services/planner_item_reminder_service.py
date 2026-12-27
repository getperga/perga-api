import datetime as dt
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Query, Session, contains_eager

from app.const.notifications import NotificationStatus, NotificationType
from app.const.planner import PlannerItemState
from app.core.config import settings
from app.models import Notification, PlannerDayItem, PlannerItemReminder, User
from app.services.notifications_service import NotificationsService


class ReminderError(ValueError):
    pass


class PlannerItemReminderService:
    @staticmethod
    def get_reminder_send_dt(day: dt.date, local_time: str, timezone: str) -> dt.datetime:
        zone = ZoneInfo(timezone)
        local_dt = dt.datetime.combine(day, dt.time.fromisoformat(local_time), tzinfo=zone)

        try:
            send_dt = local_dt.astimezone(dt.timezone.utc)
        except OverflowError as exc:
            raise ReminderError('Choose a supported date') from exc

        if send_dt.astimezone(zone) != local_dt:
            raise ReminderError('This time does not exist in your timezone')
        if send_dt <= dt.datetime.now(dt.timezone.utc):
            raise ReminderError('Reminder time is in the past')

        return send_dt

    @staticmethod
    def lock_planner_item_owner(db: Session, user_id: int) -> User | None:
        return db.query(User).filter_by(id=user_id).populate_existing().with_for_update(key_share=True).first()

    @staticmethod
    def _lock_reminders(db: Session, user_id: int) -> Query[PlannerItemReminder]:
        return db.query(PlannerItemReminder).join(PlannerItemReminder.notification).filter(
            Notification.user_id == user_id,
            Notification.notification_type == NotificationType.PLANNER_ITEM_REMINDER,
            Notification.is_deleted.is_(False),
        ).options(contains_eager(PlannerItemReminder.notification)).populate_existing().with_for_update()

    @staticmethod
    def _reschedule_pending_notification(notification: Notification, send_dt: dt.datetime) -> None:
        notification.send_dt = send_dt
        notification.attempts = 0
        notification.last_attempt_dt = None

    @classmethod
    def _schedule_reminder(
        cls, db: Session, user: User, item: PlannerDayItem, local_time: str, reminder: PlannerItemReminder | None,
    ) -> None:
        send_dt = cls.get_reminder_send_dt(item.day, local_time, user.preferences.timezone)
        if reminder is None:
            reminder = PlannerItemReminder()
            db.add(reminder)

        reminder.planner_item = item
        reminder.local_time = local_time
        if reminder.notification and reminder.notification.status == NotificationStatus.PENDING:
            cls._reschedule_pending_notification(reminder.notification, send_dt)
            return

        reminder.notification = NotificationsService.add_notification(
            db, user, NotificationType.PLANNER_ITEM_REMINDER, context={}, send_dt=send_dt,
        )

    @staticmethod
    def can_item_have_reminder(item: PlannerDayItem) -> bool:
        return not item.is_deleted and item.state == PlannerItemState.TODO

    @staticmethod
    def validate_reminder(user: User, can_item_have_reminder: bool) -> None:
        if not can_item_have_reminder:
            raise ReminderError("This item can't have reminder")
        if not settings.IS_EMAIL_ENABLED or not settings.WEB_BASE_URL:
            raise ReminderError('Email reminders are unavailable')
        if not user.preferences.timezone:
            raise ReminderError('Timezone is not set')

    @classmethod
    def update_reminder(
        cls, db: Session, user: User, item: PlannerDayItem, *, previous_day: dt.date | None = None,
        changes: dict | None = None, snoozed_item: PlannerDayItem | None = None,
    ) -> None:
        changes = changes or {}
        has_reminder_time_field = 'reminder_time' in changes
        is_snoozed = snoozed_item is not None
        is_moved = previous_day is not None and previous_day != item.day
        can_item_have_reminder = cls.can_item_have_reminder(item)
        if not has_reminder_time_field and not is_snoozed and not is_moved and can_item_have_reminder:
            return

        reminder = cls._lock_reminders(db, user.id).filter(PlannerItemReminder.planner_item_id == item.id).first()
        notification = reminder.notification if reminder else None
        target_item = snoozed_item if is_snoozed else item
        local_time = changes.get('reminder_time')
        if local_time:
            cls.validate_reminder(user, can_item_have_reminder)
            if (
                notification and not is_snoozed and not is_moved and notification.status == NotificationStatus.PENDING
                and reminder.local_time == local_time
            ):
                return
        elif not has_reminder_time_field and notification and notification.status == NotificationStatus.PENDING:
            if is_snoozed or (is_moved and can_item_have_reminder):
                local_time = reminder.local_time

        if local_time:
            try:
                cls._schedule_reminder(db, user, target_item, local_time, reminder)
                return
            except ReminderError:
                if has_reminder_time_field:
                    raise

        if reminder:
            notification.mark_as_deleted()
            db.delete(reminder)

    @classmethod
    def reschedule_reminders(cls, db: Session, user: User, timezone: str | None) -> None:
        reminders = cls._lock_reminders(db, user.id).join(PlannerItemReminder.planner_item).filter(
            Notification.status == NotificationStatus.PENDING,
            PlannerDayItem.user_id == user.id,
        ).options(contains_eager(PlannerItemReminder.planner_item)).all()
        if not reminders:
            return

        if not timezone:
            raise ValueError('Remove pending planner item reminders before clearing your timezone')

        for reminder in reminders:
            item = reminder.planner_item
            notification = reminder.notification

            try:
                send_dt = cls.get_reminder_send_dt(item.day, reminder.local_time, timezone)
            except ReminderError:
                notification.status = NotificationStatus.FAILED
                continue

            cls._reschedule_pending_notification(notification, send_dt)

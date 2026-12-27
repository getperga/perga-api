import datetime as dt
import logging
from email.utils import make_msgid
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.const.notifications import (
    DEFAULT_ATTEMPTS_LIMIT, DEFAULT_NOTIFICATION_SEND_TIME_LIMIT, NOTIFICATION_TEMPLATES_DIR,
    PLANNER_DIGEST_ITEMS_LIMIT, NotificationStatus, NotificationType,
)
from app.const.planner import PlannerItemState
from app.core.config import settings
from app.core.email import EmailError, SMTPEmailTransport
from app.models import Notification, PlannerDayItem, PlannerItemReminder, User
from app.schemas.notifications import NotificationEmail, PlannerDigestContext, PlannerDigestItem
from app.services.base_service import BaseService
from app.services.planner_note_link_service import PlannerNoteLinkService


logger = logging.getLogger(__name__)

STATUS_SYMBOLS = {
    PlannerItemState.COMPLETED: '☑',
    PlannerItemState.TODO: '☐',
    PlannerItemState.SNOOZED: '◷',
    PlannerItemState.DROPPED: '⊟',
}
PLANNER_DIGEST_DIR = NOTIFICATION_TEMPLATES_DIR / 'planner_digest'
STATUS_ICONS_DIR = PLANNER_DIGEST_DIR / 'icons'
PERGA_LOGO_PATH = NOTIFICATION_TEMPLATES_DIR / 'perga.png'


class NotificationsService(BaseService[Notification]):
    model = Notification
    _templates = Environment(
        loader=FileSystemLoader(NOTIFICATION_TEMPLATES_DIR),
        autoescape=select_autoescape(enabled_extensions=('html',), default_for_string=True),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )

    @classmethod
    def create_notification(
        cls, db: Session, user: User, notification_type: NotificationType | str,
        context: dict[str, Any], send_dt: dt.datetime,
    ) -> Notification:
        notification = cls.add_notification(db, user, notification_type, context, send_dt)
        db.commit()
        db.refresh(notification)
        return notification

    @classmethod
    def add_notification(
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
        return notification

    @classmethod
    def send_notification(
        cls, db: Session, notification_id: int, *,
        attempts_limit: int = DEFAULT_ATTEMPTS_LIMIT,
        send_time_limit: dt.timedelta = DEFAULT_NOTIFICATION_SEND_TIME_LIMIT,
    ) -> None:
        notification = db.query(cls.model).filter(
            cls.model.id == notification_id,
            cls.model.is_deleted.is_(False),
        ).populate_existing().with_for_update(skip_locked=True).first()
        if notification is None:
            return

        if notification.status != NotificationStatus.PENDING:
            return

        now = dt.datetime.now(dt.timezone.utc)
        if notification.send_dt > now:
            return
        if now - notification.send_dt > send_time_limit:
            cls.complete(db, notification, NotificationStatus.FAILED)
            return
        if notification.attempts >= attempts_limit:
            cls.complete(db, notification, NotificationStatus.FAILED)
            return
        if not settings.IS_EMAIL_ENABLED or not settings.WEB_BASE_URL:
            cls.complete(db, notification, NotificationStatus.FAILED)
            return

        user = notification.user
        if not user or not user.is_active or user.is_deleted or not user.preferences:
            cls.complete(db, notification, NotificationStatus.FAILED)
            return

        try:
            if notification.notification_type == NotificationType.PLANNER_ITEM_REMINDER:
                message = cls.render_planner_item_reminder(db, notification, user)
            elif (notification.notification_type == NotificationType.PLANNER_DIGEST
                  and user.preferences.is_planner_digest_enabled):
                message = cls.render_planner_digest(notification.context)
            else:
                message = None
        except (ValidationError, KeyError, ValueError):
            message = None

        if message is None:
            cls.complete(db, notification, NotificationStatus.FAILED)
            return

        now = dt.datetime.now(dt.timezone.utc)
        if now - notification.send_dt > send_time_limit:
            cls.complete(db, notification, NotificationStatus.FAILED)
            return

        notification.attempts += 1
        notification.last_attempt_dt = now

        try:
            SMTPEmailTransport().send(
                recipient=user.email, subject=message.subject, text=message.text, html=message.html,
                inline_pngs=message.inline_pngs, reply_to=settings.EMAIL_REPLY_TO,
            )
        except EmailError:
            status = (
                NotificationStatus.FAILED
                if notification.attempts >= attempts_limit
                else NotificationStatus.PENDING
            )
            cls.complete(db, notification, status)
            return

        cls.complete(db, notification, NotificationStatus.SENT)

    @classmethod
    def complete(cls, db: Session, notification: Notification, status: NotificationStatus) -> None:
        notification.status = status
        db.commit()

        delay_seconds = (dt.datetime.now(dt.timezone.utc) - notification.send_dt).total_seconds()
        logger.info(
            f'notification id={notification.id} status={status.value} '
            f'attempts={notification.attempts} delay_seconds={delay_seconds:.0f}',
        )

    @staticmethod
    def build_planner_digest(db: Session, user_id: int, day: dt.date) -> PlannerDigestContext:
        yesterday = day - dt.timedelta(days=1)
        digest_items = db.query(
            PlannerDayItem.day, PlannerDayItem.text, PlannerDayItem.state, PlannerDayItem.note_links,
        ).filter(
            PlannerDayItem.user_id == user_id,
            PlannerDayItem.is_deleted.is_(False),
            PlannerDayItem.text.is_not(None),
            PlannerDayItem.day.in_((yesterday, day)),
            (PlannerDayItem.day == yesterday) | (PlannerDayItem.state == PlannerItemState.TODO),
        ).order_by(PlannerDayItem.day, PlannerDayItem.index, PlannerDayItem.id).all()

        linked_note_ids = {link['note_id'] for item in digest_items for link in item.note_links}
        note_titles_by_id = PlannerNoteLinkService.get_note_titles_by_id(db, user_id, linked_note_ids)
        digest_context = PlannerDigestContext(day=day, today_items=[])
        for item in digest_items:
            item_text = PlannerNoteLinkService.replace_note_markers_with_titles(
                item.text, item.note_links, note_titles_by_id,
            )
            if item.day == day:
                digest_context.today_items.append(item_text)
            else:
                digest_context.yesterday_items.append(PlannerDigestItem(text=item_text, state=item.state))
        return digest_context

    @staticmethod
    def _format_email_date(day: dt.date) -> str:
        return f'{day:%A, %B} {day.day}'

    @classmethod
    def _render_email(
        cls, *, template_name: str, subject: str,
        template_context: dict[str, Any], inline_pngs: dict[str, bytes] | None = None,
    ) -> NotificationEmail:
        web_base_url = str(settings.WEB_BASE_URL).rstrip('/')
        logo_content_id = make_msgid()[1:-1]
        context = {
            **template_context,
            'subject': subject,
            'logo_content_id': logo_content_id,
            'planner_url': f'{web_base_url}/planner/',
            'settings_url': f'{web_base_url}/settings/planner/',
        }
        return NotificationEmail(
            subject=subject,
            text=cls._templates.get_template(f'{template_name}.txt').render(**context).strip(),
            html=cls._templates.get_template(f'{template_name}.html').render(**context).strip(),
            inline_pngs={logo_content_id: PERGA_LOGO_PATH.read_bytes(), **(inline_pngs or {})},
        )

    @classmethod
    def render_planner_digest(cls, context: dict[str, Any]) -> NotificationEmail:
        snapshot = PlannerDigestContext.model_validate(context)
        today_items = [
            PlannerDigestItem(text=text, state=PlannerItemState.TODO)
            for text in snapshot.today_items[:PLANNER_DIGEST_ITEMS_LIMIT]
        ]
        yesterday_items = snapshot.yesterday_items[:PLANNER_DIGEST_ITEMS_LIMIT]
        states = {item.state for item in today_items + yesterday_items}
        icon_ids = {state: make_msgid()[1:-1] for state in states}
        inline_pngs = {
            content_id: (STATUS_ICONS_DIR / f'{state.value}.png').read_bytes()
            for state, content_id in icon_ids.items()
        }
        template_context = {
            'today_items': today_items,
            'remaining_count': len(snapshot.today_items) - len(today_items),
            'yesterday_items': yesterday_items,
            'icon_ids': icon_ids,
            'status_symbols': STATUS_SYMBOLS,
            'yesterday_remaining_count': len(snapshot.yesterday_items) - len(yesterday_items),
        }

        return cls._render_email(
            template_name='planner_digest/planner_digest',
            subject=f'Your plan for {cls._format_email_date(snapshot.day)}',
            template_context=template_context,
            inline_pngs=inline_pngs,
        )

    @classmethod
    def render_planner_item_reminder(
        cls, db: Session, notification: Notification, user: User,
    ) -> NotificationEmail | None:
        timezone = user.preferences.timezone
        if not timezone:
            return None

        result = db.query(PlannerDayItem, PlannerItemReminder.local_time).join(PlannerItemReminder).filter(
            PlannerItemReminder.notification_id == notification.id,
            PlannerDayItem.user_id == user.id,
            PlannerDayItem.is_deleted.is_(False),
            PlannerDayItem.state == PlannerItemState.TODO,
        ).populate_existing().first()
        if not result:
            return None

        item, local_time = result
        if not item.text:
            return None

        linked_note_ids = {link['note_id'] for link in item.note_links}
        note_titles_by_id = PlannerNoteLinkService.get_note_titles_by_id(db, user.id, linked_note_ids)
        template_context = {
            'day': cls._format_email_date(item.day),
            'time': local_time,
            'timezone': timezone,
            'item_text': PlannerNoteLinkService.replace_note_markers_with_titles(
                item.text, item.note_links, note_titles_by_id,
            ),
        }

        return cls._render_email(
            template_name='planner_item_reminder/planner_item_reminder',
            subject=f'Reminder for {local_time}',
            template_context=template_context,
        )

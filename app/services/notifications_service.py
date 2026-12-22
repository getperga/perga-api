import datetime as dt
import logging
from email.utils import make_msgid
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.const.notifications import (
    PLANNER_DIGEST_SEND_TIME_LIMIT, NOTIFICATION_TEMPLATES_DIR, NotificationStatus, NotificationType,
    PLANNER_DIGEST_ITEMS_LIMIT, NOTIFICATION_SEND_ATTEMPTS_LIMIT,
)
from app.const.planner import PlannerItemState
from app.core.config import settings
from app.core.email import EmailError, SMTPEmailTransport
from app.models import Notification, PlannerDayItem, User
from app.schemas.notifications import PlannerDigestContext, PlannerDigestEmail, PlannerDigestItem
from app.services.base_service import BaseService
from app.services.planner_note_links import get_note_titles_by_id, replace_note_markers_with_titles


logger = logging.getLogger(__name__)

STATUS_SYMBOLS = {
    PlannerItemState.COMPLETED: '☑',
    PlannerItemState.TODO: '☐',
    PlannerItemState.SNOOZED: '◷',
    PlannerItemState.DROPPED: '⊟',
}
PLANNER_DIGEST_DIR = NOTIFICATION_TEMPLATES_DIR / 'planner_digest'
STATUS_ICONS_DIR = PLANNER_DIGEST_DIR / 'icons'
PERGA_LOGO_PATH = PLANNER_DIGEST_DIR / 'perga.png'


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

    @classmethod
    def send_notification(cls, db: Session, notification_id: int) -> None:
        notification = db.query(cls.model).filter(
            cls.model.id == notification_id,
            cls.model.is_deleted.is_(False),
        ).populate_existing().with_for_update(skip_locked=True).first()
        if notification is None:
            return

        if notification.is_sent or notification.status != NotificationStatus.PENDING:
            return

        now = dt.datetime.now(dt.timezone.utc)
        if notification.send_dt > now:
            return
        if now - notification.send_dt > PLANNER_DIGEST_SEND_TIME_LIMIT:
            cls.complete(db, notification, NotificationStatus.FAILED)
            return
        if notification.attempts >= NOTIFICATION_SEND_ATTEMPTS_LIMIT:
            cls.complete(db, notification, NotificationStatus.FAILED)
            return
        if not settings.IS_EMAIL_ENABLED or not settings.WEB_BASE_URL:
            cls.complete(db, notification, NotificationStatus.FAILED)
            return

        try:
            message = cls.render_planner_digest(notification.context, str(settings.WEB_BASE_URL))
        except ValidationError:
            cls.complete(db, notification, NotificationStatus.FAILED)
            return

        now = dt.datetime.now(dt.timezone.utc)
        if now - notification.send_dt > PLANNER_DIGEST_SEND_TIME_LIMIT:
            cls.complete(db, notification, NotificationStatus.FAILED)
            return

        user = notification.user
        if not user.preferences.is_planner_digest_enabled:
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
                if notification.attempts >= NOTIFICATION_SEND_ATTEMPTS_LIMIT
                else NotificationStatus.PENDING
            )
            cls.complete(db, notification, status)
            return

        cls.complete(db, notification, NotificationStatus.SENT)

    @classmethod
    def complete(cls, db: Session, notification: Notification, status: NotificationStatus) -> None:
        notification.status = status
        notification.is_sent = status == NotificationStatus.SENT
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
        note_titles_by_id = get_note_titles_by_id(db, user_id, linked_note_ids)
        digest_context = PlannerDigestContext(day=day, today_items=[])
        for item in digest_items:
            item_text = replace_note_markers_with_titles(item.text, item.note_links, note_titles_by_id)
            if item.day == day:
                digest_context.today_items.append(item_text)
            else:
                digest_context.yesterday_items.append(PlannerDigestItem(text=item_text, state=item.state))
        return digest_context

    @classmethod
    def render_planner_digest(cls, context: dict[str, Any], web_base_url: str) -> PlannerDigestEmail:
        snapshot = PlannerDigestContext.model_validate(context)
        today_items = [
            PlannerDigestItem(text=text, state=PlannerItemState.TODO)
            for text in snapshot.today_items[:PLANNER_DIGEST_ITEMS_LIMIT]
        ]
        yesterday_items = snapshot.yesterday_items[:PLANNER_DIGEST_ITEMS_LIMIT]
        states = {item.state for item in today_items + yesterday_items}
        icon_ids = {state: make_msgid()[1:-1] for state in states}
        logo_content_id = make_msgid()[1:-1]
        inline_pngs = {logo_content_id: PERGA_LOGO_PATH.read_bytes()}
        for state, content_id in icon_ids.items():
            inline_pngs[content_id] = (STATUS_ICONS_DIR / f'{state.value}.png').read_bytes()

        subject = f'Your plan for {snapshot.day:%A, %Y-%m-%d}'
        template_context = {
            'subject': subject,
            'logo_content_id': logo_content_id,
            'today_items': today_items,
            'remaining_count': len(snapshot.today_items) - len(today_items),
            'yesterday_items': yesterday_items,
            'icon_ids': icon_ids,
            'status_symbols': STATUS_SYMBOLS,
            'yesterday_remaining_count': len(snapshot.yesterday_items) - len(yesterday_items),
            'planner_url': f"{web_base_url.rstrip('/')}/planner/",
            'settings_url': f"{web_base_url.rstrip('/')}/settings/planner/",
        }

        return PlannerDigestEmail(
            subject=subject,
            text=cls._templates.get_template('planner_digest/planner_digest.txt').render(**template_context).strip(),
            html=cls._templates.get_template('planner_digest/planner_digest.html').render(**template_context).strip(),
            inline_pngs=inline_pngs,
        )

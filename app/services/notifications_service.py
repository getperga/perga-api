import datetime as dt
import logging
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from pydantic import ValidationError
from sqlalchemy.orm import Session

from app.const.notifications import (
    PLANNER_DIGEST_SEND_TIME_LIMIT, NOTIFICATION_TEMPLATES_DIR, NotificationStatus, NotificationType,
    PLANNER_DIGEST_ITEMS_LIMIT, NOTIFICATION_SEND_ATTEMPTS_LIMIT,
)
from app.core.config import settings
from app.core.email import EmailError, SMTPEmailTransport
from app.models import Notification, User
from app.schemas.notifications import PlannerDigestContext, PlannerDigestEmail
from app.services.base_service import BaseService


logger = logging.getLogger(__name__)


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

    @classmethod
    def render_planner_digest(cls, context: dict[str, Any], web_base_url: str) -> PlannerDigestEmail:
        snapshot = PlannerDigestContext.model_validate(context)
        items = snapshot.items[:PLANNER_DIGEST_ITEMS_LIMIT]

        subject = f'Your plan for {snapshot.day.isoformat()}'
        template_context = {
            'subject': subject,
            'count': len(snapshot.items),
            'items': items,
            'text_items': [' '.join(item.split()) for item in items],
            'remaining_count': len(snapshot.items) - len(items),
            'planner_url': f"{web_base_url.rstrip('/')}/planner/",
            'settings_url': f"{web_base_url.rstrip('/')}/settings/planner/",
        }

        return PlannerDigestEmail(
            subject=subject,
            text=cls._templates.get_template('planner_digest/planner_digest.txt').render(**template_context).strip(),
            html=cls._templates.get_template('planner_digest/planner_digest.html').render(**template_context).strip(),
        )

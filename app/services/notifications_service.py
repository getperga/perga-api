import datetime as dt
from typing import Any

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape
from sqlalchemy.orm import Session

from app.const.notifications import (
    PLANNER_DIGEST_SEND_WINDOW, NOTIFICATION_TEMPLATES_DIR, NotificationType, PLANNER_DIGEST_ITEMS_LIMIT,
)
from app.core.config import settings
from app.core.email import EmailDisabledError, SMTPEmailTransport
from app.models import Notification, User
from app.schemas.notifications import PlannerDigestContext, PlannerDigestEmail
from app.services.base_service import BaseService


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
    def send_notification(cls, db: Session, notification_id: int) -> Notification:
        if not settings.IS_EMAIL_ENABLED or not settings.WEB_BASE_URL:
            raise EmailDisabledError('Email and WEB_BASE_URL must be configured')

        notification = db.query(cls.model).filter(
            cls.model.id == notification_id,
            cls.model.is_deleted.is_(False),
        ).populate_existing().with_for_update().first()
        if notification is None:
            raise ValueError('Notification not found')

        if notification.is_sent:
            return notification
        if notification.send_dt > dt.datetime.now(dt.timezone.utc):
            raise ValueError('Notification is not due')

        user = db.query(User).filter(User.id == notification.user_id).populate_existing().with_for_update().first()
        if user is None or user.is_deleted or not user.is_active:
            raise ValueError('Notification recipient is unavailable')
        if not user.preferences or not user.preferences.is_planner_digest_enabled:
            raise ValueError('Planner digest is disabled')

        if NotificationType(notification.notification_type) != NotificationType.PLANNER_DIGEST:
            raise ValueError('Unsupported notification type')
        if dt.datetime.now(dt.timezone.utc) - notification.send_dt > PLANNER_DIGEST_SEND_WINDOW:
            raise ValueError('Notification delivery window has expired')

        message = cls.render_planner_digest(notification.context, str(settings.WEB_BASE_URL))

        SMTPEmailTransport().send(
            recipient=user.email, subject=message.subject, text=message.text, html=message.html,
        )
        notification.is_sent = True
        db.commit()

        db.refresh(notification)
        return notification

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

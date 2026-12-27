import datetime as dt
from email import policy
from email.parser import BytesParser
from unittest.mock import Mock, patch

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.const.notifications import PLANNER_DIGEST_ITEMS_LIMIT, NotificationStatus, NotificationType
from app.const.planner import PlannerItemState
from app.core.config import settings
from app.core.email import SMTPEmailTransport
from app.models import Notification, PlannerDayItem
from app.services.notifications_service import NotificationsService
from app.tasks.notifications import send_notification_task


DAY = dt.date(2026, 1, 1)
YESTERDAY = dt.date(2025, 12, 31)
WEB_URL = 'https://example.com'


@pytest.fixture(autouse=True)
def configure_web_base_url(monkeypatch):
    monkeypatch.setattr(settings, 'WEB_BASE_URL', f'{WEB_URL}/')


def test_digest_includes_yesterday_in_planner_order():
    engine = create_engine('sqlite://')
    PlannerDayItem.__table__.create(engine)
    with Session(engine) as db:
        db.add_all([
            PlannerDayItem(user_id=1, day=DAY, text='Today only'),
            PlannerDayItem(user_id=1, day=DAY, text='Hidden today', state=PlannerItemState.COMPLETED),
            PlannerDayItem(user_id=1, day=YESTERDAY, index=3, text='Cancel', state=PlannerItemState.DROPPED),
            PlannerDayItem(user_id=1, day=YESTERDAY, index=1, text='Send', state=PlannerItemState.COMPLETED),
            PlannerDayItem(user_id=1, day=YESTERDAY, index=2, text='Call', state=PlannerItemState.SNOOZED),
            PlannerDayItem(user_id=1, day=YESTERDAY, index=0, text='Read\n<draft>'),
            PlannerDayItem(user_id=1, day=YESTERDAY, text='Hidden deleted', is_deleted=True),
            PlannerDayItem(user_id=2, day=YESTERDAY, text='Hidden private'),
            PlannerDayItem(user_id=1, day=YESTERDAY - dt.timedelta(days=1), text='Hidden older'),
        ])
        snapshot = NotificationsService.build_planner_digest(db, 1, DAY)

    context = snapshot.model_dump(mode='json')
    assert context['today_items'] == ['Today only']
    assert 'items' not in context
    message = NotificationsService.render_planner_digest(context)
    assert message.subject == 'Your plan for Thursday, January 1'
    for body in (message.text, message.html):
        assert message.subject in body
        assert f'{WEB_URL}/planner/' in body
        assert f'{WEB_URL}/settings/planner/' in body
        assert 'Hidden' not in body
        assert body.index('Today only') < body.index('Yesterday review') < body.index('Read')
        assert ' — ' not in body
    assert '<ol>' not in message.html
    assert message.html.count('list-style:none') == 2
    assert '☐ Today only' in message.text.splitlines()
    assert '☐ Read <draft>\n☑ Send\n◷ Call\n⊟ Cancel' in message.text
    assert len(message.inline_pngs) == 5
    rows = message.html.split('<li ')[1:]
    expected = [
        ('Todo', 'Today only'), ('Todo', 'Read\n&lt;draft&gt;'),
        ('Completed', 'Send'), ('Snoozed', 'Call'), ('Dropped', 'Cancel'),
    ]
    for row, (label, task) in zip(rows, expected, strict=True):
        assert f'alt="{label}" title="{label}"' in row
        assert row.index('<img') < row.index(f'>{task}</li>')


def test_today_only_digest_has_empty_checkboxes():
    context = {'day': DAY.isoformat(), 'today_items': ['First', 'Second']}
    message = NotificationsService.render_planner_digest(context)
    image_reference_counts = [message.html.count(f'src="cid:{content_id}"') for content_id in message.inline_pngs]
    assert sorted(image_reference_counts) == [1, 2]
    assert message.html.count('title="Todo"') == 2
    assert '☐ First\n☐ Second' in message.text


def test_digest_embeds_logo_and_each_visible_checkbox_once(monkeypatch):
    monkeypatch.setattr(settings, 'EMAIL_FROM', 'planner@example.com')
    context = {
        'day': DAY.isoformat(),
        'today_items': [],
        'yesterday_items': [
            {'text': 'First', 'state': 'completed'},
            {'text': 'Second', 'state': 'completed'},
            {'text': 'Third', 'state': 'snoozed'},
        ],
    }
    digest = NotificationsService.render_planner_digest(context)
    message, _ = SMTPEmailTransport()._build_message(
        'reader@example.com', digest.subject, digest.text, digest.html, digest.inline_pngs,
    )
    parsed = BytesParser(policy=policy.default).parsebytes(message.as_bytes())
    assert parsed.get_body(('plain',)).get_content().strip() == digest.text
    html = parsed.get_body(('html',)).get_content()
    assert html.count('src="cid:') == 4
    images = [part for part in parsed.walk() if part.get_content_type() == 'image/png']
    assert len(images) == 3
    for image in images:
        content_id = image['Content-ID'].strip('<>')
        assert f'src="cid:{content_id}"' in html
        assert image.get_content_disposition() == 'inline'
        assert image.get_content() == digest.inline_pngs[content_id]


@pytest.mark.parametrize('reply_to', ['support@example.test', None])
def test_digest_uses_configured_reply_to_without_changing_delivery(monkeypatch, reply_to):
    monkeypatch.setattr(settings, 'IS_EMAIL_ENABLED', True)
    monkeypatch.setattr(settings, 'EMAIL_FROM', 'notifications@mail.example.test')
    monkeypatch.setattr(settings, 'EMAIL_REPLY_TO', reply_to)
    monkeypatch.setattr(settings, 'SMTP_USERNAME', None)
    notification = Mock(
        notification_type="planner_digest",
        id=1, status=NotificationStatus.PENDING, attempts=0,
        send_dt=dt.datetime.now(dt.timezone.utc), context={'day': DAY.isoformat(), 'today_items': []},
    )
    notification.user.is_deleted = False
    notification.user.email = 'reader@example.test'
    notification.user.preferences.is_planner_digest_enabled = True
    db = Mock(spec=Session)
    notification_query = db.query.return_value.filter.return_value.populate_existing.return_value
    notification_query.with_for_update.return_value.first.return_value = notification

    with patch('app.core.email.smtplib.SMTP') as smtp:
        smtp.return_value.send_message.return_value = {}
        NotificationsService.send_notification(db, notification.id)

    delivery = smtp.return_value.send_message.call_args
    message = BytesParser(policy=policy.default).parsebytes(delivery.args[0].as_bytes())
    assert message.get('Reply-To') == reply_to
    assert message['From'].addresses[0].addr_spec == settings.EMAIL_FROM
    assert delivery.kwargs == {'from_addr': settings.EMAIL_FROM, 'to_addrs': [notification.user.email]}


def test_yesterday_has_its_own_limit():
    context = {
        'day': DAY.isoformat(),
        'today_items': ['Today only'] * PLANNER_DIGEST_ITEMS_LIMIT,
        'yesterday_items': [{'text': 'Earlier', 'state': 'todo'}] * (PLANNER_DIGEST_ITEMS_LIMIT + 2),
    }
    message = NotificationsService.render_planner_digest(context)
    assert len(message.inline_pngs) == 2
    for body in (message.text, message.html):
        assert body.count('Today only') == PLANNER_DIGEST_ITEMS_LIMIT
        assert body.count('Earlier') == PLANNER_DIGEST_ITEMS_LIMIT
        assert '2 more tasks' in body


def test_empty_today():
    context = {'day': DAY.isoformat(), 'today_items': []}
    empty = NotificationsService.render_planner_digest(context)
    assert 'Yesterday' not in empty.text
    assert 'Yesterday' not in empty.html
    logo_content_id, = empty.inline_pngs
    assert empty.inline_pngs[logo_content_id].startswith(b'\x89PNG\r\n\x1a\n')
    assert empty.html.index(f'src="cid:{logo_content_id}"') < empty.html.index('Perga') < empty.html.index('<h1')

    context['yesterday_items'] = [{'text': 'Yesterday only', 'state': 'completed'}]
    message = NotificationsService.render_planner_digest(context)
    for body in (message.text, message.html):
        assert 'No tasks planned for today.' in body
        assert 'Yesterday only' in body


@pytest.mark.parametrize('key', ['today_items', 'items'])
def test_retry_reuses_saved_digest(key):
    notification = Notification(
        id=1, notification_type=NotificationType.PLANNER_DIGEST,
        context={'day': DAY.isoformat(), key: ['Saved task']}, send_dt=dt.datetime.now(dt.timezone.utc),
    )
    with patch('app.tasks.notifications.SessionLocal') as session, patch.object(
        NotificationsService, 'build_planner_digest',
    ) as build, patch.object(NotificationsService, 'send_notification') as send:
        db = session.return_value.__enter__.return_value
        db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = notification
        send_notification_task.run(notification.id)
        build.assert_not_called()
        send.assert_called_once_with(db, notification.id)
    message = NotificationsService.render_planner_digest(notification.context)
    assert '☐ Saved task' in message.text


def test_invalid_digest_date_fails_before_sending():
    notification = Notification(
        id=1, notification_type=NotificationType.PLANNER_DIGEST,
        context={'day': '0001-01-01'}, send_dt=dt.datetime.now(dt.timezone.utc),
    )
    with patch('app.tasks.notifications.SessionLocal') as session, patch.object(
        NotificationsService, 'send_notification',
    ) as send:
        db = session.return_value.__enter__.return_value
        db.query.return_value.filter.return_value.with_for_update.return_value.first.return_value = notification
        send_notification_task.run(notification.id)
        assert notification.status == NotificationStatus.FAILED
        send.assert_not_called()

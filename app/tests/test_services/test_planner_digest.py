import datetime as dt
from email import policy
from email.parser import BytesParser
from unittest.mock import patch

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
    message = NotificationsService.render_planner_digest(context, WEB_URL)
    for body in (message.text, message.html):
        assert 'Hidden' not in body
        assert body.index('Today only') < body.index('Yesterday review') < body.index('Read')
        assert ' — ' not in body
    assert '<ol>' not in message.html
    assert message.html.count('list-style:none') == 2
    assert '☐ Today only' in message.text.splitlines()
    assert '☐ Read <draft>\n☑ Send\n◷ Call\n⊟ Cancel' in message.text
    assert len(message.inline_pngs) == 4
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
    message = NotificationsService.render_planner_digest(context, WEB_URL)
    assert len(message.inline_pngs) == 1
    icon_id = next(iter(message.inline_pngs))
    assert message.html.count(f'src="cid:{icon_id}"') == 2
    assert message.html.count('title="Todo"') == 2
    assert '☐ First\n☐ Second' in message.text


def test_digest_embeds_each_visible_checkbox_once(monkeypatch):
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
    digest = NotificationsService.render_planner_digest(context, WEB_URL)
    message, _ = SMTPEmailTransport()._build_message(
        'reader@example.com', digest.subject, digest.text, digest.html, digest.inline_pngs,
    )
    parsed = BytesParser(policy=policy.default).parsebytes(message.as_bytes())
    assert parsed.get_body(('plain',)).get_content().strip() == digest.text
    html = parsed.get_body(('html',)).get_content()
    assert html.count('src="cid:') == 3
    images = [part for part in parsed.walk() if part.get_content_type() == 'image/png']
    assert len(images) == 2
    for image in images:
        content_id = image['Content-ID'].strip('<>')
        assert f'src="cid:{content_id}"' in html
        assert image.get_content_disposition() == 'inline'
        assert image.get_content() == digest.inline_pngs[content_id]


def test_yesterday_has_its_own_limit():
    context = {
        'day': DAY.isoformat(),
        'today_items': ['Today only'] * PLANNER_DIGEST_ITEMS_LIMIT,
        'yesterday_items': [{'text': 'Earlier', 'state': 'todo'}] * (PLANNER_DIGEST_ITEMS_LIMIT + 2),
    }
    message = NotificationsService.render_planner_digest(context, WEB_URL)
    assert len(message.inline_pngs) == 1
    for body in (message.text, message.html):
        assert body.count('Today only') == PLANNER_DIGEST_ITEMS_LIMIT
        assert body.count('Earlier') == PLANNER_DIGEST_ITEMS_LIMIT
        assert '2 more tasks' in body


def test_empty_today():
    context = {'day': DAY.isoformat(), 'today_items': []}
    empty = NotificationsService.render_planner_digest(context, WEB_URL)
    assert 'Yesterday' not in empty.text
    assert 'Yesterday' not in empty.html
    assert not empty.inline_pngs

    context['yesterday_items'] = [{'text': 'Yesterday only', 'state': 'completed'}]
    message = NotificationsService.render_planner_digest(context, WEB_URL)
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
    message = NotificationsService.render_planner_digest(notification.context, WEB_URL)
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

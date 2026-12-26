import datetime as dt
from contextlib import nullcontext
from unittest.mock import call, patch

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.const.notifications import DEFAULT_NOTIFICATION_SEND_TIME_LIMIT, NotificationStatus, NotificationType
from app.core.config import settings
from app.models import Notification, User
from app.tasks.starters import send_notifications_starter


@pytest.mark.parametrize('is_email_enabled', [False, True])
def test_starter_handles_all_notification_types(test_db, test_user, monkeypatch, is_email_enabled):
    monkeypatch.setattr(settings, 'IS_EMAIL_ENABLED', is_email_enabled)
    monkeypatch.setattr(settings, 'WEB_BASE_URL', 'https://example.test')
    now = dt.datetime.now(dt.timezone.utc)
    expired_dt = now - DEFAULT_NOTIFICATION_SEND_TIME_LIMIT - dt.timedelta(minutes=1)
    expired = [
        Notification(user=test_user, notification_type=kind, context={}, send_dt=expired_dt)
        for kind in NotificationType
    ]
    due = [
        Notification(user=test_user, notification_type=kind, context={}, send_dt=now)
        for kind in NotificationType
    ]
    deleted = Notification(
        user=test_user, notification_type=NotificationType.PLANNER_DIGEST, context={}, send_dt=expired_dt,
        is_deleted=True,
    )
    sent = Notification(
        user=test_user, notification_type=NotificationType.PLANNER_DIGEST, context={}, send_dt=expired_dt,
        status=NotificationStatus.SENT,
    )
    future = Notification(
        user=test_user, notification_type=NotificationType.PLANNER_DIGEST, context={},
        send_dt=now + dt.timedelta(days=1),
    )
    test_db.add_all([*expired, *due, deleted, sent, future])
    test_db.commit()

    with patch('app.tasks.starters.SessionLocal', return_value=nullcontext(test_db)), \
            patch('app.tasks.starters.send_notification_task.delay') as enqueue:
        send_notifications_starter()

    assert all(notification.status == NotificationStatus.FAILED for notification in expired)
    assert all(notification.status == NotificationStatus.PENDING for notification in [*due, deleted, future])
    assert sent.status == NotificationStatus.SENT
    expected_calls = [call(notification.id) for notification in due] if is_email_enabled else []
    assert enqueue.call_count == len(expected_calls)
    enqueue.assert_has_calls(expected_calls, any_order=True)


def test_starter_skips_locked_expired_notification_until_next_run(test_engine, monkeypatch):
    monkeypatch.setattr(settings, 'IS_EMAIL_ENABLED', True)
    monkeypatch.setattr(settings, 'WEB_BASE_URL', 'https://example.test')
    with Session(test_engine) as worker, Session(test_engine) as starter:
        user = User(username='starter-test', email='starter@example.test')
        notification = Notification(
            user=user, notification_type=NotificationType.PLANNER_DIGEST, context={},
            send_dt=dt.datetime.now(dt.timezone.utc) - DEFAULT_NOTIFICATION_SEND_TIME_LIMIT - dt.timedelta(minutes=1),
        )
        worker.add(notification)
        worker.commit()
        try:
            worker.query(Notification).filter_by(id=notification.id).with_for_update().one()
            starter.execute(text("SET LOCAL lock_timeout = '1s'"))
            with patch('app.tasks.starters.SessionLocal', return_value=nullcontext(starter)), \
                    patch('app.tasks.starters.send_notification_task.delay') as enqueue:
                send_notifications_starter()
                worker.rollback()
                assert notification.status == NotificationStatus.PENDING
                send_notifications_starter()
                worker.refresh(notification)
                assert notification.status == NotificationStatus.FAILED
                enqueue.assert_not_called()
        finally:
            starter.rollback()
            worker.rollback()
            worker.delete(user)
            worker.commit()

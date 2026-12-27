import datetime as dt
from contextlib import nullcontext
from unittest.mock import patch

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.email import EmailError
from app.models import Notification, PlannerDayItem, PlannerItemReminder, User
from app.schemas.preferences import PreferencesUpdateSchema
from app.services.notifications_service import NotificationsService
from app.services.planner_item_reminder_service import PlannerItemReminderService, ReminderError
from app.services.preferences_service import PreferencesService
from app.tasks.notifications import send_notification_task
from app.tasks.starters import send_notifications_starter

ITEMS = '/api/v1/planner/days/items/'
DAY = '2099-01-01'


@pytest.fixture
def planner_item_url(client, test_db, auth_headers, test_user, monkeypatch):
    monkeypatch.setattr(settings, 'IS_EMAIL_ENABLED', True)
    monkeypatch.setattr(settings, 'WEB_BASE_URL', 'https://example.test')
    test_user.preferences.timezone = 'UTC'
    test_db.commit()
    client.headers.update(auth_headers)
    response = client.post(ITEMS, json={'day': DAY, 'text': 'Dinner at 19:00'}).json()
    assert response['reminder_time'] is None
    assert response['is_reminder_sent'] is False
    return f"{ITEMS}{response['id']}/"


def test_edit_move_copy_snooze_remove(client, planner_item_url, test_db):
    def update(**changes):
        response = client.put(planner_item_url, json=changes)
        assert response.status_code == 200, response.text
        return response.json()

    updated_item = update(reminder_time='18:15')
    assert {key: value for key, value in updated_item.items() if key.startswith('reminder_')} == {
        'reminder_time': '18:15',
    }
    assert test_db.query(Notification).one().status == 'pending'
    update(reminder_time='18:15')
    assert update(text='New title')['reminder_time'] == '18:15'
    notification_id = test_db.query(Notification.id).scalar()
    update(reminder_time='17:15')
    assert test_db.query(PlannerItemReminder).one().notification_id == notification_id
    assert update(day='2099-01-02')['reminder_time'] == '17:15'
    notification = test_db.query(PlannerItemReminder).one().notification
    assert notification.id == notification_id
    assert notification.send_dt == dt.datetime(2099, 1, 2, 17, 15, tzinfo=dt.timezone.utc)
    assert client.post(planner_item_url + 'copy/', json={'day': DAY}).json()['reminder_time'] is None
    moved = client.post(planner_item_url + 'snooze/', json={'day': DAY}).json()
    assert moved['reminder_time'] == '17:15'
    reminder = test_db.query(PlannerItemReminder).one()
    assert reminder.planner_item_id == moved['id']
    assert reminder.notification_id == notification_id
    assert test_db.query(Notification).one().send_dt == dt.datetime(2099, 1, 1, 17, 15, tzinfo=dt.timezone.utc)
    assert update(state='todo')['reminder_time'] is None
    url = f"{ITEMS}{moved['id']}/"
    assert client.put(url, json={'reminder_time': None}).json()['reminder_time'] is None
    update(reminder_time='18:15')
    assert update(day='2000-01-01')['reminder_time'] is None
    assert test_db.query(Notification).filter_by(is_deleted=False).count() == 0


@pytest.mark.parametrize('action', ['completed', 'dropped', 'delete'])
def test_cancel(client, planner_item_url, action, test_db):
    client.put(planner_item_url, json={'reminder_time': '18:15'})
    if action == 'delete':
        client.delete(planner_item_url)
    else:
        client.put(planner_item_url, json={'state': action})
        assert client.put(planner_item_url, json={'reminder_time': '18:15'}).status_code == 422
        assert client.put(planner_item_url, json={'state': 'todo'}).json()['reminder_time'] is None
    assert test_db.query(Notification).one().is_deleted
    assert test_db.query(PlannerItemReminder).count() == 0


def test_validation_and_timezone(client, planner_item_url, test_db, test_user, monkeypatch):
    other = User(username='another', email='another@example.test')
    foreign = PlannerDayItem(user=other, day=dt.date.fromisoformat(DAY), text='Private')
    test_db.add(foreign)
    test_db.commit()
    assert client.put(f'{ITEMS}{foreign.id}/', json={'reminder_time': '18:15'}).status_code == 404
    for time in ['18:15:00', '9:00', '25:00', '00:60', '']:
        assert client.put(planner_item_url, json={'reminder_time': time}).status_code == 422
    assert client.put(planner_item_url, json={'day': '2000-01-01', 'reminder_time': '09:00'}).status_code == 422
    assert client.put(planner_item_url, json={'reminder_time': '09:00'}).status_code == 200
    notification_id = test_db.query(Notification.id).scalar()
    with pytest.raises(ValueError):
        PreferencesService.update_preferences(test_db, test_user.id, PreferencesUpdateSchema(timezone=None))
    PreferencesService.update_preferences(test_db, test_user.id, PreferencesUpdateSchema(timezone='Asia/Tokyo'))
    current = test_db.query(Notification).one()
    assert current.id == notification_id
    reminder = test_db.query(PlannerItemReminder).one()
    assert reminder.notification_id == current.id
    assert reminder.local_time == '09:00'
    assert current.send_dt == dt.datetime(2099, 1, 1, 0, 0, tzinfo=dt.timezone.utc)
    message = NotificationsService.render_planner_item_reminder(test_db, current, test_user)
    assert 'Thursday, January 1 · 09:00 (Asia/Tokyo)' in message.text
    monkeypatch.setattr(settings, 'IS_EMAIL_ENABLED', False)
    assert client.put(planner_item_url, json={'reminder_time': '09:30'}).status_code == 422
    assert client.put(planner_item_url, json={'reminder_time': None}).status_code == 200


def test_clock_changes():
    with pytest.raises(ReminderError, match='does not exist'):
        PlannerItemReminderService.get_reminder_send_dt(dt.date(2099, 3, 29), '02:30', 'Europe/Berlin')
    send_dt = PlannerItemReminderService.get_reminder_send_dt(dt.date(2099, 10, 25), '02:30', 'Europe/Berlin')
    assert send_dt.hour == 0


@pytest.fixture
def due(client, planner_item_url, test_db):
    client.put(planner_item_url, json={'reminder_time': '18:15'})
    client.put(planner_item_url, json={'text': '<New title>'})
    reminder = test_db.query(Notification).one()
    reminder.send_dt = dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=2)
    test_db.commit()
    return reminder


def test_reschedule_pending_reminder(client, planner_item_url, test_db, due):
    notification_id = due.id
    due.attempts = 1
    due.last_attempt_dt = due.send_dt
    test_db.commit()

    response = client.put(planner_item_url, json={'reminder_time': '19:30'})
    assert response.json()['reminder_time'] == '19:30'
    notification = test_db.query(Notification).one()
    assert notification.id == notification_id
    assert notification.status == 'pending'
    assert notification.send_dt == dt.datetime(2099, 1, 1, 19, 30, tzinfo=dt.timezone.utc)
    assert notification.attempts == 0
    assert notification.last_attempt_dt is None
    with patch('app.tasks.notifications.SessionLocal', return_value=nullcontext(test_db)), \
            patch('app.core.email.SMTPEmailTransport.send') as send:
        send_notification_task(notification_id)
        send.assert_not_called()


@pytest.mark.parametrize('status', ['sent', 'failed'])
def test_replace_finished_notification(client, planner_item_url, test_db, due, status):
    due.status = status
    due.attempts = 1
    due.last_attempt_dt = due.send_dt
    original_send_dt = due.send_dt
    test_db.commit()

    items = client.get(ITEMS + 'range/', params={'start_date': DAY, 'days_count': 1}).json()
    assert items[DAY][0]['is_reminder_sent'] == (status == 'sent')
    assert items[DAY][0]['reminder_time'] == ('18:15' if status == 'sent' else None)

    response = client.put(planner_item_url, json={'reminder_time': '19:30'})
    assert response.json()['reminder_time'] == '19:30'
    assert response.json()['is_reminder_sent'] is False
    assert test_db.query(Notification).count() == 2
    notification = test_db.query(PlannerItemReminder).one().notification
    assert notification.id != due.id
    assert notification.status == 'pending'
    assert notification.attempts == 0
    assert notification.send_dt == dt.datetime(2099, 1, 1, 19, 30, tzinfo=dt.timezone.utc)
    test_db.refresh(due)
    assert not due.is_deleted
    assert due.last_attempt_dt == original_send_dt
    assert due.status == status
    assert due.send_dt == original_send_dt
    assert due.attempts == 1


def test_send_once_without_digest(test_db, due, test_user):
    with patch('app.tasks.notifications.SessionLocal', return_value=nullcontext(test_db)), \
            patch('app.core.email.SMTPEmailTransport.send') as send:
        send_notification_task(due.id)
        send_notification_task(due.id)
    send.assert_called_once()
    mail = send.call_args.kwargs
    assert due.context == {}
    assert mail['recipient'] == test_user.email
    assert mail['subject'] == 'Reminder for 18:15'
    logo_content_id, = mail['inline_pngs']
    assert mail['inline_pngs'][logo_content_id].startswith(b'\x89PNG\r\n\x1a\n')
    assert f'src="cid:{logo_content_id}"' in mail['html']
    assert 'Reminder for 18:15</h1>' in mail['html']
    assert 'Thursday, January 1 · UTC' in mail['html'] and 'https://example.test/planner/"' in mail['html']
    assert '<New title>' in mail['text'] and '&lt;New title&gt;' in mail['html']
    assert 'Thursday, January 1 · 18:15 (UTC)' in mail['text'] and 'https://example.test/planner/' in mail['text']
    assert due.status == 'sent'


def test_failed_attempts(client, test_db, due):
    with patch('app.core.email.SMTPEmailTransport.send', side_effect=EmailError('unavailable')) as send:
        for _ in range(4):
            NotificationsService.send_notification(test_db, due.id)
    assert send.call_count == 3
    assert due.status == 'failed'
    item = client.get(ITEMS, params={'days': DAY}).json()[DAY][0]
    assert item['reminder_time'] is None
    assert item['is_reminder_sent'] is False


@pytest.mark.parametrize('delay_minutes, expected_status', [(14, 'sent'), (16, 'failed')])
def test_default_send_time_limit(test_db, due, delay_minutes, expected_status):
    due.send_dt -= dt.timedelta(minutes=delay_minutes)
    test_db.commit()
    with patch('app.tasks.notifications.SessionLocal', return_value=nullcontext(test_db)), \
            patch('app.core.email.SMTPEmailTransport.send') as send:
        send_notification_task(due.id)
    assert due.status == expected_status
    assert send.called == (expected_status == 'sent')


def test_custom_send_time_limit(test_db, due):
    due.send_dt -= dt.timedelta(minutes=6)
    test_db.commit()
    with patch('app.core.email.SMTPEmailTransport.send') as send:
        NotificationsService.send_notification(test_db, due.id, send_time_limit=dt.timedelta(minutes=5))
    send.assert_not_called()
    assert due.status == 'failed'


def test_expire_without_email(test_db, due, monkeypatch):
    monkeypatch.setattr(settings, 'IS_EMAIL_ENABLED', False)
    due.send_dt -= dt.timedelta(minutes=16)
    test_db.commit()
    with patch('app.tasks.starters.SessionLocal', return_value=nullcontext(test_db)):
        send_notifications_starter()
    assert due.status == 'failed'


def test_gap_after_timezone_change(client, planner_item_url, test_db, test_user):
    response = client.put(planner_item_url, json={'day': '2099-03-29', 'reminder_time': '02:30'})
    assert response.status_code == 200
    PreferencesService.update_preferences(test_db, test_user.id, PreferencesUpdateSchema(timezone='Europe/Berlin'))
    item = client.get(ITEMS, params={'days': '2099-03-29'}).json()['2099-03-29'][0]
    assert item['reminder_time'] is None
    assert item['is_reminder_sent'] is False
    notification = test_db.query(PlannerItemReminder).one().notification
    assert notification.status == 'failed'
    assert notification.context == {}
    assert client.put(planner_item_url, json={'reminder_time': '02:30'}).status_code == 422


def test_reminder_uses_current_profile_email(test_db, test_user, due):
    test_user.email = 'updated@example.test'
    test_db.commit()
    with patch('app.core.email.SMTPEmailTransport.send') as send:
        NotificationsService.send_notification(test_db, due.id)
    send.assert_called_once()
    assert send.call_args.kwargs['recipient'] == 'updated@example.test'


def test_smtp_accepted_before_commit_failure(test_db, due):
    notification_id = due.id
    with patch('app.core.email.SMTPEmailTransport.send') as send:
        with patch.object(test_db, 'commit', side_effect=RuntimeError('lost connection')), pytest.raises(RuntimeError):
            NotificationsService.send_notification(test_db, notification_id)
        test_db.rollback()
        NotificationsService.send_notification(test_db, notification_id)
    # smtp and postgres cannot commit atomically
    assert send.call_count == 2
    assert due.status == 'sent'


def test_competing_workers_and_cancellation(test_engine, monkeypatch):
    monkeypatch.setattr(settings, 'IS_EMAIL_ENABLED', True)
    monkeypatch.setattr(settings, 'WEB_BASE_URL', 'https://example.test')
    with Session(test_engine) as db, Session(test_engine) as worker:
        user = User(username='worker-test', email='worker@example.test')
        item = PlannerDayItem(user=user, day=dt.date.fromisoformat(DAY), text='Dinner')
        db.add(item)
        db.flush()
        user.preferences.timezone = 'UTC'
        reminder = Notification(
            user=user, notification_type='planner_item_reminder',
            context={},
            send_dt=dt.datetime.now(dt.timezone.utc) - dt.timedelta(seconds=1),
        )
        db.add(PlannerItemReminder(planner_item=item, notification=reminder, local_time='18:15'))
        db.commit()
        notification_id = reminder.id
        try:
            with patch('app.core.email.SMTPEmailTransport.send') as send:
                db.query(Notification).filter_by(id=notification_id).with_for_update().one()
                reminder.mark_as_deleted()
                db.flush()
                NotificationsService.send_notification(worker, notification_id)
                send.assert_not_called()
                db.rollback()
                send.side_effect = lambda **kwargs: NotificationsService.send_notification(worker, notification_id)
                NotificationsService.send_notification(db, notification_id)
                send.assert_called_once()
                assert reminder.status == 'sent'
        finally:
            worker.rollback()
            db.rollback()
            db.delete(item)
            db.flush()
            db.delete(user)
            db.commit()


def test_current_note_title_and_range(client, planner_item_url, test_db, note, due):
    updated = client.put(planner_item_url, json={'text': 'Read @', 'note_links': [{'offset': 5, 'note_id': note.id}]})
    assert updated.json()['reminder_time'] == '18:15'
    note.title = 'Revised title'
    test_db.commit()
    with patch('app.core.email.SMTPEmailTransport.send') as send:
        NotificationsService.send_notification(test_db, due.id)
    assert 'Read Revised title' in send.call_args.kwargs['text']
    day = client.get(ITEMS + 'range/', params={'start_date': DAY}).json()[DAY]
    assert day[0]['reminder_time'] == '18:15'
    assert due.status == 'sent'


def test_no_timezone(client, planner_item_url, test_db, test_user):
    test_user.preferences.timezone = None
    test_db.commit()
    assert client.put(planner_item_url, json={'reminder_time': '12:00'}).status_code == 422
    assert not test_db.query(Notification).count()


def test_reminder_links_are_one_to_one(test_db, test_user, due):
    item_id = test_db.query(PlannerItemReminder.planner_item_id).scalar()
    other = PlannerDayItem(user=test_user, day=dt.date.fromisoformat(DAY), text='Other item')
    test_db.add(other)
    test_db.flush()
    with pytest.raises(IntegrityError), test_db.begin_nested():
        test_db.add(PlannerItemReminder(planner_item=other, notification=due, local_time='18:15'))
        test_db.flush()

    with pytest.raises(IntegrityError), test_db.begin_nested():
        replacement = Notification(
            user=test_user, notification_type=due.notification_type, context=due.context, send_dt=due.send_dt,
        )
        test_db.add(PlannerItemReminder(planner_item_id=item_id, notification=replacement, local_time='18:15'))
        test_db.flush()


@pytest.mark.parametrize('deleted_model', [PlannerDayItem, Notification])
def test_reminder_link_cascades_on_delete(test_db, due, deleted_model):
    item_id = test_db.query(PlannerItemReminder.planner_item_id).scalar()
    notification_id = due.id
    deleted_id = item_id if deleted_model is PlannerDayItem else notification_id
    test_db.query(deleted_model).filter_by(id=deleted_id).delete()

    assert test_db.query(PlannerItemReminder).count() == 0
    if deleted_model is PlannerDayItem:
        assert test_db.query(Notification).filter_by(id=notification_id).count() == 1
    else:
        assert test_db.query(PlannerDayItem).filter_by(id=item_id).count() == 1


def test_unlinked_notification_cannot_send(test_db, due):
    test_db.delete(test_db.query(PlannerItemReminder).one())
    test_db.commit()
    with patch('app.core.email.SMTPEmailTransport.send') as send:
        NotificationsService.send_notification(test_db, due.id)
    send.assert_not_called()
    assert due.status == 'failed'

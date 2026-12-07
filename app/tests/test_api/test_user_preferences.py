import pytest

from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.models import User, UserPreferences
from app.schemas.preferences import PreferencesUpdateSchema


PROFILE_URL = '/api/v1/auth/user/'
PREFERENCES_URL = '/api/v1/preferences/'


def test_preferences_have_separate_endpoints(client, auth_headers, test_user, test_db):
    response = client.get(PROFILE_URL, headers=auth_headers)
    assert response.status_code == 200
    assert not {'timezone', 'week_start_day', 'merge_weekends', 'preferences'} & response.json().keys()

    response = client.get(PREFERENCES_URL, headers=auth_headers)
    assert response.status_code == 200
    assert response.json() == {
        'is_email_available': settings.IS_EMAIL_ENABLED and bool(settings.WEB_BASE_URL),
        'timezone': None, 'week_start_day': 'monday', 'merge_weekends': False,
        'is_planner_digest_enabled': False, 'planner_digest_time': '08:00:00',
    }
    assert response.headers['cache-control'] == 'no-store'

    response = client.put(PREFERENCES_URL, headers=auth_headers, json={
        'week_start_day': 'sunday', 'merge_weekends': True, 'timezone': 'Asia/Kathmandu',
    })
    assert response.status_code == 200
    assert response.json() == {
        'is_email_available': settings.IS_EMAIL_ENABLED and bool(settings.WEB_BASE_URL),
        'timezone': 'Asia/Kathmandu', 'week_start_day': 'sunday', 'merge_weekends': True,
        'is_planner_digest_enabled': False, 'planner_digest_time': '08:00:00',
    }
    assert response.headers['cache-control'] == 'no-store'
    test_db.expire_all()
    preferences = test_db.get(UserPreferences, test_user.id)
    assert preferences.week_start_day == 'sunday'
    assert preferences.merge_weekends is True
    assert preferences.timezone == 'Asia/Kathmandu'
    assert not {'timezone', 'week_start_day', 'merge_weekends'} & set(User.__table__.columns.keys())

    response = client.put(PROFILE_URL, headers=auth_headers, json={'username': 'updated-user'})
    assert response.status_code == 200
    assert response.json()['username'] == 'updated-user'
    response = client.get(PREFERENCES_URL, headers=auth_headers)
    assert response.json()['week_start_day'] == 'sunday'
    assert response.json()['merge_weekends'] is True

    response = client.put(PREFERENCES_URL, headers=auth_headers, json={'timezone': None})
    assert response.status_code == 200
    assert response.json()['timezone'] is None
    assert response.json()['week_start_day'] == 'sunday'
    assert response.json()['merge_weekends'] is True


def test_mixed_updates_are_rejected(client, auth_headers, test_user, test_db):
    original_username = test_user.username
    response = client.put(PROFILE_URL, headers=auth_headers, json={
        'username': 'mixed-update', 'week_start_day': 'sunday',
    })
    assert response.status_code == 422
    response = client.put(PREFERENCES_URL, headers=auth_headers, json={
        'username': 'mixed-update', 'week_start_day': 'sunday',
    })
    assert response.status_code == 422
    test_db.refresh(test_user)
    assert test_user.username == original_username
    assert test_user.preferences.week_start_day == 'monday'


def test_preferences_require_authentication(client):
    assert client.get(PREFERENCES_URL).status_code == 401
    assert client.put(PREFERENCES_URL, json={'timezone': 'UTC'}).status_code == 401


@pytest.mark.parametrize('zone', ['', 'No/Such_Zone'])
def test_preferences_validate_timezone(client, auth_headers, zone):
    assert client.put(PREFERENCES_URL, headers=auth_headers, json={'timezone': zone}).status_code == 422


def test_signup_creates_default_preferences(client, test_db):
    response = client.post('/api/v1/auth/signup/', json={
        'username': 'signup-preferences', 'email': 'signup-preferences@example.com',
        'password': 'password123',
    })
    assert response.status_code == 200
    preferences = test_db.get(UserPreferences, response.json()['id'])
    assert preferences.week_start_day == 'monday'
    assert preferences.merge_weekends is False
    assert preferences.timezone is None


def test_direct_user_insert_creates_preferences(test_db):
    user_id = test_db.execute(text('''
        INSERT INTO users (username, email, is_active, is_deleted)
        VALUES ('cloud-user', 'cloud@example.com', TRUE, FALSE) RETURNING id
    ''')).scalar_one()
    preferences = test_db.get(UserPreferences, user_id)
    assert preferences is not None
    assert preferences.week_start_day == 'monday'
    assert preferences.merge_weekends is False
    assert preferences.timezone is None


def test_preferences_are_one_to_one_and_deleted_with_user(test_db, test_user):
    user_id = test_user.id
    with pytest.raises(IntegrityError), test_db.begin_nested():
        test_db.execute(text('INSERT INTO user_preferences (user_id) VALUES (:id)'), {'id': user_id})
    test_db.execute(text('DELETE FROM users WHERE id = :id'), {'id': user_id})
    assert test_db.query(UserPreferences).filter_by(user_id=user_id).first() is None


@pytest.mark.parametrize('zone', ['', 'No/Such_Zone', '/etc/passwd', '../UTC'])
def test_invalid_timezone(zone):
    with pytest.raises(ValidationError):
        PreferencesUpdateSchema(timezone=zone)


@pytest.mark.parametrize('local_time', ['08:00:01', '08:00:00.001', '08:00+01:00', '25:00'])
def test_invalid_digest_time(local_time):
    with pytest.raises(ValidationError):
        PreferencesUpdateSchema(planner_digest_time=local_time)

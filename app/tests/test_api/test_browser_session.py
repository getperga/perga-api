import pytest

from app.core.config import settings
from app.services.auth_service import AuthService
from app.tests.const import TEST_PASSWORD


AUTH_URL = 'https://testserver/api/v1/auth'
APP_ORIGIN = 'https://app.example.test'
DEMO_ORIGIN = 'https://demo.example.test'


def browser_headers(origin):
    return {'Origin': origin, 'X-Perga-Session': 'browser'}


def sign_in(client, origin, username):
    response = client.post(
        f'{AUTH_URL}/access_token_json/', headers=browser_headers(origin),
        json={'username': username, 'password': TEST_PASSWORD},
    )
    assert response.status_code == 200
    return response


def restored_username(client, origin):
    response = client.post(f'{AUTH_URL}/refresh_token/', headers=browser_headers(origin))
    assert response.status_code == 200
    headers = {'Authorization': f"Bearer {response.json()['access_token']}"}
    user = client.get(f'{AUTH_URL}/user/', headers=headers)
    assert user.status_code == 200
    return user.json()['username']


@pytest.mark.parametrize('first_origin, second_origin', [
    (APP_ORIGIN, DEMO_ORIGIN),
    (DEMO_ORIGIN, APP_ORIGIN),
    ('http://localhost:5173', 'http://localhost:3000'),
])
def test_browser_sessions_are_isolated_by_origin(client, test_user, monkeypatch, first_origin, second_origin):
    monkeypatch.setattr(settings, 'CORS_ORIGINS', [first_origin, second_origin])
    second_user = {'username': 'second', 'email': 'second@example.test', 'password': TEST_PASSWORD}
    assert client.post(f'{AUTH_URL}/signup/', json=second_user).status_code == 200

    sign_in(client, first_origin, test_user.username)
    other_headers = browser_headers(second_origin)
    assert client.post(f'{AUTH_URL}/refresh_token/', headers=other_headers).status_code == 401

    sign_in(client, second_origin, second_user['username'])
    assert restored_username(client, first_origin) == test_user.username
    assert restored_username(client, second_origin) == second_user['username']

    assert client.post(f'{AUTH_URL}/logout/', headers=other_headers).status_code == 204
    assert client.post(f'{AUTH_URL}/refresh_token/', headers=other_headers).status_code == 401
    assert restored_username(client, first_origin) == test_user.username


def test_legacy_shared_cookie_cannot_restore_a_browser_session(client, test_db, test_user, monkeypatch):
    monkeypatch.setattr(settings, 'CORS_ORIGINS', [APP_ORIGIN, DEMO_ORIGIN])
    tokens = AuthService.create_user_tokens(test_db, test_user)
    client.cookies.set('__Host-perga_refresh', tokens['refresh_token'])
    for origin in (APP_ORIGIN, DEMO_ORIGIN):
        assert client.post(f'{AUTH_URL}/refresh_token/', headers=browser_headers(origin)).status_code == 401


def test_browser_session_uses_secure_cookie_and_revokes_on_logout(client, test_user, monkeypatch):
    monkeypatch.setattr(settings, 'CORS_ORIGINS', [APP_ORIGIN])
    headers = browser_headers(APP_ORIGIN)
    response = sign_in(client, APP_ORIGIN, test_user.username)
    assert response.json()['refresh_token'] is None
    cookie = response.headers['set-cookie']
    assert cookie.startswith('__Host-perga_refresh_')
    assert all(flag in cookie for flag in ['HttpOnly', 'Secure', 'SameSite=lax', 'Path=/'])
    assert 'Domain=' not in cookie
    assert response.headers['cache-control'] == 'no-store'

    refresh = client.post(f'{AUTH_URL}/refresh_token/', headers=headers)
    assert refresh.status_code == 200
    assert refresh.json()['refresh_token'] is None
    authorization = {'Authorization': f"Bearer {refresh.json()['access_token']}"}
    assert client.get(f'{AUTH_URL}/user/', headers=authorization).status_code == 200

    assert client.post(f'{AUTH_URL}/logout/', headers=headers).status_code == 204
    assert not client.cookies
    assert client.get(f'{AUTH_URL}/user/', headers=authorization).status_code == 401
    assert client.post(f'{AUTH_URL}/refresh_token/', headers=headers).status_code == 401

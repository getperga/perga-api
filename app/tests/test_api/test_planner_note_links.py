import datetime as dt

import pytest

from app.core.config import settings
from app.models import PlannerAgenda
from app.services.notifications_service import NotificationsService


PLANNER_URL = f'{settings.API_V1_STR}/planner'
DAY_ITEMS_URL = f'{PLANNER_URL}/days/items/'
AGENDA_ITEMS_URL = f'{PLANNER_URL}/agendas/items/'
PLANNER_DAY = dt.date(2026, 4, 16)


def test_day_item_preserves_note_links_and_digest_uses_current_titles(
    client,
    auth_headers,
    note,
    test_db,
    test_user,
):
    note_links = [{'offset': offset, 'note_id': note.id} for offset in (2, 6)]
    create_payload = {'day': PLANNER_DAY.isoformat(), 'text': '📌 @ + @ a@b.co', 'note_links': note_links}
    create_response = client.post(DAY_ITEMS_URL, json=create_payload, headers=auth_headers)
    assert create_response.status_code == 200
    assert create_response.json()['note_links'] == note_links
    day_item_url = f"{DAY_ITEMS_URL}{create_response.json()['id']}/"
    update_response = client.put(day_item_url, json={'state': 'todo'}, headers=auth_headers)
    assert update_response.json()['note_links'] == note_links
    note.title = 'New title'
    test_db.commit()
    digest_context = NotificationsService.build_planner_digest(test_db, test_user.id, PLANNER_DAY)
    assert digest_context.today_items == ['📌 New title + New title a@b.co']

    for action in ('copy', 'snooze'):
        target_day_payload = {'day': (PLANNER_DAY + dt.timedelta(days=1)).isoformat()}
        action_response = client.post(f'{day_item_url}{action}/', json=target_day_payload, headers=auth_headers)
        assert action_response.json()['note_links'] == note_links

    plain_text_response = client.put(day_item_url, json={'text': 'Just @'}, headers=auth_headers)
    assert plain_text_response.json()['note_links'] == []
    assert client.put(day_item_url, json={'note_links': note_links}, headers=auth_headers).status_code == 422


def test_agenda_item_keeps_updated_note_links_on_copy_and_move(
    client,
    auth_headers,
    note,
    test_db,
    test_user,
):
    source_agenda, target_agenda = [PlannerAgenda(user_id=test_user.id, name=name) for name in ('A', 'B')]
    test_db.add_all([source_agenda, target_agenda])
    test_db.commit()
    create_payload = {'agenda_id': source_agenda.id, 'text': '@', 'note_links': [{'offset': 0, 'note_id': note.id}]}
    create_response = client.post(AGENDA_ITEMS_URL, json=create_payload, headers=auth_headers)
    assert create_response.status_code == 200
    assert create_response.json()['note_links'] == create_payload['note_links']
    agenda_item_url = f"{AGENDA_ITEMS_URL}{create_response.json()['id']}/"
    updated_note_links = [{'offset': 4, 'note_id': note.id}]
    update_response = client.put(
        agenda_item_url, json={'text': 'See @', 'note_links': updated_note_links}, headers=auth_headers
    )
    assert update_response.json()['note_links'] == updated_note_links
    for action in ('copy', 'move'):
        action_response = client.post(
            f'{agenda_item_url}{action}/', json={'agenda_id': target_agenda.id}, headers=auth_headers
        )
        assert action_response.json()['note_links'] == updated_note_links


@pytest.mark.parametrize('offsets', [[-1], [1], [3], [0, 0], [2, 0]])
def test_reject_invalid_note_link_offsets(client, auth_headers, note, offsets):
    create_payload = {
        'day': PLANNER_DAY.isoformat(),
        'text': '@ @',
        'note_links': [{'offset': offset, 'note_id': note.id} for offset in offsets],
    }
    assert client.post(DAY_ITEMS_URL, json=create_payload, headers=auth_headers).status_code == 422


def test_cannot_link_other_users_notes(client, auth_headers, committed_note):
    _, other_user_note_id = committed_note
    create_payload = {
        'day': PLANNER_DAY.isoformat(),
        'text': '@',
        'note_links': [{'offset': 0, 'note_id': other_user_note_id}],
    }
    assert client.post(DAY_ITEMS_URL, json=create_payload, headers=auth_headers).status_code == 422


def test_deleted_note_does_not_block_task_edits(client, auth_headers, note, test_db, test_user):
    note_id = note.id
    create_payload = {'day': PLANNER_DAY.isoformat(), 'text': '@', 'note_links': [{'offset': 0, 'note_id': note_id}]}
    create_response = client.post(DAY_ITEMS_URL, json=create_payload, headers=auth_headers)
    note.mark_as_deleted()
    test_db.commit()
    assert client.post(DAY_ITEMS_URL, json=create_payload, headers=auth_headers).status_code == 422
    update_payload = {'text': 'Read @', 'note_links': [{'offset': 5, 'note_id': note_id}]}
    update_response = client.put(
        f"{DAY_ITEMS_URL}{create_response.json()['id']}/", json=update_payload, headers=auth_headers
    )
    assert update_response.status_code == 200
    digest_context = NotificationsService.build_planner_digest(test_db, test_user.id, PLANNER_DAY)
    assert digest_context.today_items == ['Read Unavailable note']

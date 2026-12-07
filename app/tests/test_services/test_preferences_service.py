import datetime as dt

from app.core.config import settings
from app.schemas.preferences import PreferencesSchema, PreferencesUpdateSchema
from app.services.preferences_service import PreferencesService


def test_get_and_update_preferences(test_db, test_user):
    preferences = PreferencesService.get_preferences(test_db, test_user.id)
    assert PreferencesSchema.model_validate(preferences).model_dump() == {
        'is_email_available': settings.IS_EMAIL_ENABLED and bool(settings.WEB_BASE_URL),
        'timezone': None, 'week_start_day': 'monday', 'merge_weekends': False,
        'is_planner_digest_enabled': False,
        'planner_digest_time': dt.time(8),
    }

    updated = PreferencesService.update_preferences(test_db, test_user.id, PreferencesUpdateSchema(
        timezone='Asia/Kathmandu', week_start_day='sunday', merge_weekends=True,
    ))
    assert updated.user_id == test_user.id
    assert updated.timezone == 'Asia/Kathmandu'
    assert updated.week_start_day == 'sunday'
    assert updated.merge_weekends is True
    assert updated.is_planner_digest_enabled is False

    updated = PreferencesService.update_preferences(
        test_db, test_user.id, PreferencesUpdateSchema(timezone=None),
    )
    assert updated.timezone is None
    assert updated.week_start_day == 'sunday'
    assert updated.merge_weekends is True


def test_missing_user_preferences(test_db):
    assert PreferencesService.get_preferences(test_db, -1) is None
    assert PreferencesService.update_preferences(test_db, -1, PreferencesUpdateSchema(timezone='UTC')) is None


def test_deleted_user_preferences_are_unavailable(test_db, test_user):
    test_user.is_deleted = True
    test_db.commit()

    assert PreferencesService.get_preferences(test_db, test_user.id) is None
    assert PreferencesService.update_preferences(
        test_db, test_user.id, PreferencesUpdateSchema(timezone='UTC'),
    ) is None

from sqlalchemy.orm import Session

from app.models import User, UserPreferences
from app.schemas.preferences import PreferencesUpdateSchema
from app.services.planner_item_reminder_service import PlannerItemReminderService


class PreferencesService:
    @staticmethod
    def get_preferences(db: Session, user_id: int) -> UserPreferences | None:
        return db.query(UserPreferences).join(User).filter(
            User.id == user_id,
            User.is_active.is_(True),
            User.is_deleted.is_(False),
        ).first()

    @classmethod
    def update_preferences(
        cls, db: Session, user_id: int, update_data: PreferencesUpdateSchema,
    ) -> UserPreferences | None:
        changes = update_data.model_dump(exclude_unset=True)
        user = db.query(User).filter(
            User.id == user_id, User.is_active.is_(True), User.is_deleted.is_(False),
        ).populate_existing().with_for_update(key_share=True).first()
        if not user:
            return None

        preferences = user.preferences
        is_digest_enabled = changes.get('is_planner_digest_enabled', preferences.is_planner_digest_enabled)
        timezone = changes.get('timezone', preferences.timezone)
        if is_digest_enabled and not timezone:
            raise ValueError('Choose a timezone before enabling the daily digest')

        if timezone != preferences.timezone:
            PlannerItemReminderService.reschedule_reminders(db, user, timezone)

        for field, new_value in changes.items():
            setattr(preferences, field, new_value)
        db.commit()

        db.refresh(preferences)
        return preferences

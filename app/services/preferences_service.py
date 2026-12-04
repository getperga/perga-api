from sqlalchemy.orm import Session

from app.models import User, UserPreferences
from app.schemas.preferences import PreferencesUpdateSchema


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
        user = db.query(User).filter(
            User.id == user_id, User.is_active.is_(True), User.is_deleted.is_(False),
        ).populate_existing().with_for_update().first()
        if not user:
            return None

        preferences = user.preferences
        for field, new_value in update_data.model_dump(exclude_unset=True).items():
            setattr(preferences, field, new_value)
        db.commit()

        db.refresh(preferences)
        return preferences

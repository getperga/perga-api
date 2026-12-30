import datetime as dt

from sqlalchemy.orm import Session

from app.const.planner import PlannerItemState
from app.models import PlannerDayItem, User
from app.models.base import BaseModel


class TestBaseModel:
    def test_generated_id_and_timestamps(self, test_db: Session, test_user: User):
        assert test_user.id is not None
        assert test_user.created_dt is not None
        assert test_user.updated_dt is not None
        created_dt = test_user.created_dt
        previous_updated_dt = created_dt - dt.timedelta(days=1)
        test_user.updated_dt = previous_updated_dt
        test_db.flush()

        test_user.username = 'updated-user'
        test_db.flush()
        test_db.refresh(test_user)

        assert test_user.created_dt == created_dt
        assert test_user.updated_dt > previous_updated_dt

    def test_mark_as_deleted(self, test_db: Session, test_user: BaseModel):
        # use a persisted instance because BaseModel is abstract
        assert test_user.is_deleted is False
        assert test_user.deleted_dt is None

        test_user.mark_as_deleted()
        test_db.commit()
        test_db.refresh(test_user)

        assert test_user.is_deleted is True
        assert test_user.deleted_dt is not None


class TestBasePlannerItem:
    def test_defaults(self, test_db: Session, test_user: User):
        item = PlannerDayItem(user_id=test_user.id, day=dt.date.today(), text='Example')
        test_db.add(item)
        test_db.flush()
        test_db.refresh(item)

        assert item.state == PlannerItemState.TODO
        assert item.index == 0
        assert item.note_links == []

import datetime as dt
import logging
from collections import defaultdict
from sqlalchemy.orm import Session, selectinload

from app.const.planner import PlannerItemState
from app.core.db_utils import atomic_transaction, TransactionRollback
from app.core.index_utils import set_sequential_indexes
from app.models.planner import PlannerDayItem
from app.schemas.planner_day import PlannerDayItemCreateSchema, PlannerDayItemUpdateSchema
from app.services.base_service import BaseService
from app.services.planner_item_reminder_service import PlannerItemReminderService
from app.services.planner_note_link_service import PlannerNoteLinkService


logger = logging.getLogger(__name__)


class PlannerDayItemService(BaseService[PlannerDayItem]):
    model = PlannerDayItem

    @classmethod
    def get_new_item_index(cls, db: Session, day: dt.date, user_id: int) -> int:
        query = cls.get_base_query(db, user_id=user_id).filter(PlannerDayItem.day == day)
        max_index_item: PlannerDayItem | None = query.order_by(PlannerDayItem.index.desc()).first()
        return max_index_item.index + 1 if max_index_item else 0

    @classmethod
    def get_day_item(cls, db: Session, item_id: int, user_id: int) -> PlannerDayItem | None:
        query = cls.get_base_query(db, user_id=user_id).filter(PlannerDayItem.id == item_id)
        return query.populate_existing().first()

    @classmethod
    def get_items_by_day(cls, db: Session, day: dt.date, user_id: int) -> list[PlannerDayItem]:
        return cls.get_items_by_days(db, [day], user_id)[day]

    @classmethod
    def get_items_by_days(
        cls, db: Session, days: list[dt.date], user_id: int,
    ) -> dict[dt.date, list[PlannerDayItem]]:
        items = cls.get_base_query(db, user_id=user_id).filter(
            PlannerDayItem.day.in_(days),
        ).options(selectinload(PlannerDayItem.reminder)).order_by(PlannerDayItem.index).all()
        items_by_day = {day: [] for day in days}
        for item in items:
            items_by_day[item.day].append(item)
        return items_by_day

    @classmethod
    def get_items_by_range(
        cls, db: Session, start_date: dt.date, days_count: int, user_id: int
    ) -> dict[dt.date, list[PlannerDayItem]]:
        """ Get items for a range of days starting from start_date """
        end_date = start_date + dt.timedelta(days=days_count - 1)
        items = cls.get_base_query(db, user_id=user_id).filter(
            PlannerDayItem.day >= start_date,
            PlannerDayItem.day <= end_date
        ).options(selectinload(PlannerDayItem.reminder)).order_by(PlannerDayItem.day, PlannerDayItem.index).all()

        result = defaultdict(list)
        for item in items:
            result[item.day].append(item)

        return result

    @classmethod
    def create_day_item(cls, db: Session, item: PlannerDayItemCreateSchema, user_id: int) -> PlannerDayItem:
        PlannerNoteLinkService.validate_new_note_links(db, user_id, item.note_links)
        new_index = cls.get_new_item_index(db, item.day, user_id)

        db_item = PlannerDayItem(**item.model_dump(), index=new_index, user_id=user_id)
        db.add(db_item)
        db.commit()

        db.refresh(db_item)
        return db_item

    @classmethod
    def update_day_item(
        cls, db: Session, item_id: int, item: PlannerDayItemUpdateSchema, user_id: int
    ) -> PlannerDayItem | None:
        user = PlannerItemReminderService.lock_planner_item_owner(db, user_id)
        db_item = cls.get_day_item(db, item_id, user_id)
        if not db_item:
            return None

        previous_day = db_item.day
        PlannerNoteLinkService.validate_new_note_links(
            db, user_id, item.note_links, existing_note_links=db_item.note_links,
        )
        update_data = item.model_dump(exclude_unset=True)
        for field, new_value in update_data.items():
            if field != 'reminder_time':
                setattr(db_item, field, new_value)
        PlannerItemReminderService.update_reminder(
            db, user, db_item, previous_day=previous_day, changes=update_data,
        )
        db.commit()

        db.refresh(db_item)
        return db_item

    @classmethod
    def delete_day_item(cls, db: Session, item_id: int, user_id: int) -> bool:
        user = PlannerItemReminderService.lock_planner_item_owner(db, user_id)
        db_item = cls.get_day_item(db, item_id, user_id)
        if not db_item:
            return False

        db_item.mark_as_deleted()
        PlannerItemReminderService.update_reminder(db, user, db_item)
        db.commit()

        return True

    @classmethod
    def reorder_day_items(cls, db: Session, ordered_item_ids: list[int], user_id: int) -> bool:
        """ Update day items indexes accordingly to provided ordered list """
        try:
            with atomic_transaction(db):
                ordered_items = [
                    db_item for item_id in ordered_item_ids
                    if (db_item := cls.get_day_item(db, item_id, user_id)) is not None
                ]
                set_sequential_indexes(ordered_items)
        except TransactionRollback as e:
            logger.warning(f'reorder_day_items: {str(e)}')
            return False

        return True

    @classmethod
    def copy_day_item(cls, db: Session, item_id: int, day: dt.date, user_id: int) -> PlannerDayItem | None:
        """ Create new item on specified date """
        db_item = cls.get_day_item(db, item_id, user_id)
        if not db_item:
            return None

        new_index = cls.get_new_item_index(db, day, user_id)
        new_db_item = PlannerDayItem(
            user_id=user_id,
            day=day,
            text=db_item.text,
            note_links=db_item.note_links,
            index=new_index
        )
        db.add(new_db_item)
        db.commit()

        return new_db_item

    @classmethod
    def snooze_day_item(cls, db: Session, item_id: int, day: dt.date, user_id: int) -> PlannerDayItem | None:
        """ Mark original item as snoozed and create new one on specified date """
        user = PlannerItemReminderService.lock_planner_item_owner(db, user_id)
        db_item = cls.get_day_item(db, item_id, user_id)
        if not db_item:
            return None

        try:
            with atomic_transaction(db):
                db_item.state = PlannerItemState.SNOOZED

                new_index = cls.get_new_item_index(db, day, user_id)
                new_db_item = PlannerDayItem(
                    user_id=user_id,
                    day=day,
                    text=db_item.text,
                    note_links=db_item.note_links,
                    index=new_index,
                )
                db.add(new_db_item)
                db.flush()
                PlannerItemReminderService.update_reminder(db, user, db_item, snoozed_item=new_db_item)
        except TransactionRollback as e:
            logger.warning(f'snooze_day_item: {str(e)}')
            return None

        return new_db_item

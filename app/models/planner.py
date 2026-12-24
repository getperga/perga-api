import datetime as dt

from sqlalchemy import JSON, Column, String, Integer, Date, ForeignKey, Index, UniqueConstraint, text as sql_text
from sqlalchemy.orm import relationship

from app.const.planner import PLANNER_ITEM_TEXT_LIMIT, PlannerAgendaType, PlannerItemState
from app.core.database import Base
from app.models.base import BaseModel


__all__ = (
    'PlannerAgenda',
    'PlannerAgendaItem',
    'PlannerDayItem',
    'PlannerItemReminder',
)


class PlannerAgenda(BaseModel):
    __tablename__ = "planner_agendas"
    __table_args__ = (
        # constraint creates index as well
        UniqueConstraint(
            'user_id', 'agenda_type', 'name',
            name='uix_user_agenda_type_name'
        ),
    )

    name = Column(String(length=64), nullable=False)
    index = Column(Integer, default=0)
    agenda_type = Column(String(length=32), nullable=False, default=PlannerAgendaType.CUSTOM)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    # Relationships
    user = relationship("User", back_populates="planner_agendas")
    items = relationship("PlannerAgendaItem", back_populates="agenda")

    def __repr__(self):
        return f"<PlannerAgenda(id={self.id}, type={self.agenda_type}, name={self.name})>"


class BasePlannerItem(BaseModel):
    __abstract__ = True

    text = Column(String(length=PLANNER_ITEM_TEXT_LIMIT))
    note_links = Column(JSON, nullable=False, default=list, server_default='[]')
    index = Column(Integer, default=0)
    state = Column(String(length=32), nullable=False, default=PlannerItemState.TODO)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)


class PlannerDayItem(BasePlannerItem):
    __tablename__ = "planner_day_items"
    __table_args__ = (
        Index(
            'idx_planner_day_items_active_user_day_index',
            'user_id', 'day', 'index',
            postgresql_where=sql_text('is_deleted IS FALSE'),
        ),
    )

    day = Column(Date, index=True)

    # Relationships
    user = relationship("User", back_populates="planner_day_items")
    reminder = relationship('PlannerItemReminder', uselist=False, viewonly=True)

    def __repr__(self):
        return f"<PlannerDayItem(id={self.id}, day={self.day}, state={self.state})>"

    @property
    def reminder_notification(self):
        if not self.reminder:
            return None

        notification = self.reminder.notification
        if notification.is_deleted or notification.user_id != self.user_id:
            return None

        return notification

    @property
    def reminder_time(self):
        return self.reminder_notification.context['time'] if self.reminder_notification else None

    @property
    def reminder_status(self):
        return self.reminder_notification.status if self.reminder_notification else None

    @property
    def reminder_error(self):
        if self.reminder_status != 'failed':
            return None
        return self.reminder_notification.context.get('error', 'delivery_failed')

    @property
    def reminder_send_dt(self):
        if not self.reminder_notification or self.reminder_error == 'invalid_local_time':
            return None
        return self.reminder_notification.send_dt.astimezone(dt.timezone.utc)


class PlannerAgendaItem(BasePlannerItem):
    __tablename__ = "planner_agenda_items"
    __table_args__ = (
        Index(
            'idx_planner_agenda_items_active_agenda_index',
            'agenda_id', 'index',
            postgresql_where=sql_text('is_deleted IS FALSE'),
        ),
    )

    agenda_id = Column(Integer, ForeignKey("planner_agendas.id"), nullable=False)

    # Relationships
    agenda = relationship("PlannerAgenda", back_populates="items")
    user = relationship("User", back_populates="planner_agenda_items")

    def __repr__(self):
        return f"<PlannerAgendaItem(id={self.id}, agenda_id={self.agenda_id}, state={self.state})>"


class PlannerItemReminder(Base):
    __tablename__ = 'planner_item_reminders'

    planner_item_id = Column(Integer, ForeignKey('planner_day_items.id', ondelete='CASCADE'), primary_key=True)
    notification_id = Column(Integer, ForeignKey('notifications.id', ondelete='CASCADE'), nullable=False, unique=True)

    planner_item = relationship('PlannerDayItem')
    notification = relationship('Notification', lazy='joined', innerjoin=True)

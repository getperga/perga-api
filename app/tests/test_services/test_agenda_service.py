from sqlalchemy.orm import Session

from app.const.planner import PlannerAgendaType, PlannerItemState, PLANNER_CUSTOM_AGENDA_INDEX_MIN
from app.models.planner import PlannerAgenda, PlannerAgendaItem
from app.schemas.planner_agenda import PlannerAgendaCreateSchema, PlannerAgendaUpdateSchema
from app.services.planner_agenda_service import PlannerAgendaService


class TestPlannerAgendaService:
    def test_archive_and_unarchive_agenda(self, test_db: Session, test_user):
        # Create a CUSTOM agenda
        agenda = PlannerAgenda(
            name='To Archive',
            index=PLANNER_CUSTOM_AGENDA_INDEX_MIN,
            agenda_type=PlannerAgendaType.CUSTOM,
            user_id=test_user.id
        )
        test_db.add(agenda)
        test_db.commit()
        test_db.refresh(agenda)

        # Archive it (CUSTOM -> ARCHIVED)
        update = PlannerAgendaUpdateSchema(agenda_type=PlannerAgendaType.ARCHIVED)
        archived_agenda = PlannerAgendaService.update_planner_agenda(test_db, agenda.id, update, test_user.id)
        assert archived_agenda is not None
        assert archived_agenda.agenda_type == PlannerAgendaType.ARCHIVED

        # Unarchive it back (ARCHIVED -> CUSTOM)
        update_back = PlannerAgendaUpdateSchema(agenda_type=PlannerAgendaType.CUSTOM)
        unarchived_agenda = PlannerAgendaService.update_planner_agenda(test_db, agenda.id, update_back, test_user.id)
        assert unarchived_agenda is not None
        assert unarchived_agenda.agenda_type == PlannerAgendaType.CUSTOM

    def test_get_new_agenda_index(self, test_db: Session, test_user):
        # When there are no agendas, index should be 1
        index = PlannerAgendaService.get_new_agenda_index(test_db, test_user.id)
        assert index == PLANNER_CUSTOM_AGENDA_INDEX_MIN

        # Create an agenda with index 1
        agenda = PlannerAgenda(
            name='Test Agenda',
            index=index,
            agenda_type=PlannerAgendaType.CUSTOM,
            user_id=test_user.id
        )
        test_db.add(agenda)
        test_db.commit()

        # Now index should be 2
        index = PlannerAgendaService.get_new_agenda_index(test_db, test_user.id)
        assert index == 2

    def test_get_planner_agenda(self, test_db: Session, test_user, other_user):
        # Create an agenda
        agenda = PlannerAgenda(
            name='Test Agenda',
            index=PLANNER_CUSTOM_AGENDA_INDEX_MIN,
            agenda_type=PlannerAgendaType.CUSTOM,
            user_id=test_user.id
        )
        test_db.add(agenda)
        test_db.commit()
        test_db.refresh(agenda)

        # Get the agenda
        db_agenda = PlannerAgendaService.get_planner_agenda(test_db, agenda.id, test_user.id)
        assert db_agenda is not None
        assert db_agenda.id == agenda.id
        assert db_agenda.name == 'Test Agenda'
        assert db_agenda.agenda_type == PlannerAgendaType.CUSTOM

        # Try to get a non-existent agenda
        db_agenda = PlannerAgendaService.get_planner_agenda(test_db, 999, test_user.id)
        assert db_agenda is None

        # Try to get an agenda with a different user_id
        db_agenda = PlannerAgendaService.get_planner_agenda(test_db, agenda.id, other_user.id)
        assert db_agenda is None

    def test_create_planner_agenda(self, test_db: Session, test_user):
        # Create an agenda
        agenda_create = PlannerAgendaCreateSchema(
            name='Test Agenda',
            agenda_type=PlannerAgendaType.CUSTOM,
            index=None  # Should be set automatically
        )
        db_agenda = PlannerAgendaService.create_planner_agenda(test_db, agenda_create, test_user.id)
        
        test_db.refresh(db_agenda)
        assert db_agenda.name == agenda_create.name
        assert db_agenda.agenda_type == PlannerAgendaType.CUSTOM
        assert db_agenda.index == PLANNER_CUSTOM_AGENDA_INDEX_MIN
        assert db_agenda.user_id == test_user.id

    def test_update_planner_agenda(self, test_db: Session, test_user, other_user):
        # Create an agenda
        agenda = PlannerAgenda(
            name='Test Agenda',
            index=PLANNER_CUSTOM_AGENDA_INDEX_MIN,
            agenda_type=PlannerAgendaType.CUSTOM,
            user_id=test_user.id
        )
        test_db.add(agenda)
        test_db.commit()
        test_db.refresh(agenda)
        
        # Update the agenda
        agenda_update = PlannerAgendaUpdateSchema(
            name='Updated Agenda'
        )
        db_agenda = PlannerAgendaService.update_planner_agenda(test_db, agenda.id, agenda_update, test_user.id)
        
        # Check that the agenda was updated correctly
        assert db_agenda.id == agenda.id
        assert db_agenda.name == 'Updated Agenda'
        assert db_agenda.agenda_type == PlannerAgendaType.CUSTOM  # Unchanged
        
        # Try to update a non-existent agenda
        db_agenda = PlannerAgendaService.update_planner_agenda(test_db, 999, agenda_update, test_user.id)
        assert db_agenda is None
        
        # Try to update an agenda with a different user_id
        db_agenda = PlannerAgendaService.update_planner_agenda(test_db, agenda.id, agenda_update, other_user.id)
        assert db_agenda is None

    def test_delete_planner_agenda(self, test_db: Session, test_user, other_user):
        agenda = PlannerAgenda(name='Test Agenda', user_id=test_user.id)
        test_db.add(agenda)
        test_db.flush()
        item = PlannerAgendaItem(text='Test Item', user_id=test_user.id, agenda_id=agenda.id)
        test_db.add(item)
        test_db.flush()
        agenda_id = agenda.id

        assert PlannerAgendaService.delete_planner_agenda(test_db, agenda_id, other_user.id) is False
        assert PlannerAgendaService.delete_planner_agenda(test_db, -1, test_user.id) is False
        assert PlannerAgendaService.delete_planner_agenda(test_db, agenda_id, test_user.id) is True
        test_db.refresh(agenda)
        assert PlannerAgendaService.get_planner_agenda(test_db, agenda_id, test_user.id) is None
        test_db.refresh(item)
        assert item.is_deleted

    def test_update_planner_agenda_with_counts(self, test_db: Session, test_user):
        # Create an agenda
        agenda = PlannerAgenda(
            name='Test Agenda',
            index=PLANNER_CUSTOM_AGENDA_INDEX_MIN,
            agenda_type=PlannerAgendaType.CUSTOM,
            user_id=test_user.id
        )
        test_db.add(agenda)
        test_db.commit()
        test_db.refresh(agenda)

        # Add some items to the agenda
        item1 = PlannerAgendaItem(
            text='Item 1',
            state=PlannerItemState.TODO,
            agenda_id=agenda.id,
            user_id=test_user.id
        )
        item2 = PlannerAgendaItem(
            text='Item 2',
            state=PlannerItemState.COMPLETED,
            agenda_id=agenda.id,
            user_id=test_user.id
        )
        test_db.add_all([item1, item2])
        test_db.commit()

        # Update the agenda
        agenda_update = PlannerAgendaUpdateSchema(name='Updated Agenda')
        db_agenda = PlannerAgendaService.update_planner_agenda(test_db, agenda.id, agenda_update, test_user.id)

        assert db_agenda.name == 'Updated Agenda'
        assert getattr(db_agenda, 'todo_items_cnt', 0) == 1
        assert getattr(db_agenda, 'completed_items_cnt', 0) == 1

    def test_reorder_agendas(self, test_db: Session, test_user):
        """Test that reorder_agendas reorders agendas correctly"""
        # Create some agendas
        agenda1 = PlannerAgenda(
            name="Agenda 1",
            index=PLANNER_CUSTOM_AGENDA_INDEX_MIN,
            agenda_type=PlannerAgendaType.CUSTOM,
            user_id=test_user.id
        )
        agenda2 = PlannerAgenda(
            name="Agenda 2",
            index=PLANNER_CUSTOM_AGENDA_INDEX_MIN + 1,
            agenda_type=PlannerAgendaType.CUSTOM,
            user_id=test_user.id
        )
        agenda3 = PlannerAgenda(
            name="Agenda 3",
            index=PLANNER_CUSTOM_AGENDA_INDEX_MIN + 2,
            agenda_type=PlannerAgendaType.CUSTOM,
            user_id=test_user.id
        )
        test_db.add_all([agenda1, agenda2, agenda3])
        test_db.commit()
        test_db.refresh(agenda1)
        test_db.refresh(agenda2)
        test_db.refresh(agenda3)
        
        # Reorder the agendas (3, 1, 2)
        reorder_result = PlannerAgendaService.reorder_agendas(
            test_db,
            [agenda3.id, agenda1.id, agenda2.id],
            test_user.id
        )
        assert reorder_result is True
        
        # Check that the agendas were reordered correctly
        db_agenda1 = test_db.query(PlannerAgenda).filter(PlannerAgenda.id == agenda1.id).first()
        db_agenda2 = test_db.query(PlannerAgenda).filter(PlannerAgenda.id == agenda2.id).first()
        db_agenda3 = test_db.query(PlannerAgenda).filter(PlannerAgenda.id == agenda3.id).first()
        assert db_agenda3.index == 1
        assert db_agenda1.index == 2
        assert db_agenda2.index == 3

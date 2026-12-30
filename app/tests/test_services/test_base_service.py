from sqlalchemy.orm import Session

from app.models import PlannerAgenda, User
from app.services.base_service import BaseService


class UserTestService(BaseService[User]):
    model = User


class AgendaTestService(BaseService[PlannerAgenda]):
    model = PlannerAgenda


class TestBaseServiceFunctionality:
    def test_get_base_query_excludes_deleted_rows(self, test_db: Session, test_user, other_user):
        other_user.mark_as_deleted()
        test_db.flush()

        users = UserTestService.get_base_query(test_db).all()
        assert test_user in users
        assert other_user not in users

    def test_get_base_query_filters_by_owner(self, test_db: Session, test_user, other_user):
        agenda = PlannerAgenda(name='Own', user_id=test_user.id)
        other_agenda = PlannerAgenda(name='Other', user_id=other_user.id)
        test_db.add_all([agenda, other_agenda])
        test_db.flush()

        assert AgendaTestService.get_base_query(test_db, user_id=test_user.id).all() == [agenda]

    def test_get_scalars_for_single_column(self, test_db: Session, test_user, other_user):
        deleted_user = User(
            username='deleteduser',
            email='deleted@example.com',
            hashed_password='hashed2',
        )
        deleted_user.mark_as_deleted()
        test_db.add(deleted_user)
        test_db.flush()

        user_ids = UserTestService.get_scalars_for_single_column(
            test_db,
            User.id,
            filters=(User.id != other_user.id,),
        ).all()
        assert test_user.id in user_ids
        assert deleted_user.id not in user_ids
        assert other_user.id not in user_ids

    def test_get_or_create_existing(self, test_db: Session):
        username = 'existing_user'
        email = 'existing@example.com'
        user = User(username=username, email=email, hashed_password="hashed")
        test_db.add(user)
        test_db.commit()

        result, created = UserTestService.get_or_create(test_db, username=username)
        assert not created
        assert result.id == user.id
        assert result.email == email

    def test_get_or_create_new(self, test_db: Session):
        username = 'new_user'
        email = 'new@example.com'
        
        result, created = UserTestService.get_or_create(
            test_db,
            username=username,
            defaults={'email': email, 'hashed_password': 'hashed'}
        )
        assert created
        assert result.username == username
        assert result.email == email

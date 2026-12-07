from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models import User
from app.schemas.preferences import PreferencesSchema, PreferencesUpdateSchema
from app.services.auth_service import AuthService
from app.services.preferences_service import PreferencesService


router = APIRouter()


@router.get('/', response_model=PreferencesSchema)
def get_preferences(
    response: Response, current_user: User = Depends(AuthService.get_current_user),
    db: Session = Depends(get_db),
):
    preferences = PreferencesService.get_preferences(db, current_user.id)
    if preferences is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Preferences not found')

    response.headers['Cache-Control'] = 'no-store'
    return preferences


@router.put('/', response_model=PreferencesSchema)
def update_preferences(
    request_data: PreferencesUpdateSchema, response: Response,
    current_user: User = Depends(AuthService.get_current_user), db: Session = Depends(get_db),
):
    try:
        preferences = PreferencesService.update_preferences(db, current_user.id, request_data)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    if preferences is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Preferences not found')

    response.headers['Cache-Control'] = 'no-store'
    return preferences

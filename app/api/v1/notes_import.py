from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.auth import User
from app.models.notes import NotesImport
from app.schemas.notes_import import NotesImportHistorySchema, NotesImportResponseSchema
from app.services.auth_service import AuthService
from app.services.notes_import import NotesImportService

router = APIRouter()


@router.get('/', response_model=list[NotesImportHistorySchema])
def list_notes_imports(
    before_id: int | None = Query(None, gt=0),
    limit: int = Query(10, ge=1, le=50),
    db: Session = Depends(get_db),
    current_user: User = Depends(AuthService.get_current_user),
):
    history = NotesImportService.get_base_query(db, user_id=current_user.id)
    if before_id is not None:
        history = history.filter(NotesImport.id < before_id)
    return history.order_by(NotesImport.id.desc()).limit(limit).all()


@router.post('/', response_model=NotesImportResponseSchema)
def import_notes(
    files: list[UploadFile] = File(...),
    folder_id: int | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(AuthService.get_current_user),
):
    batch = NotesImportService(db, current_user.id, folder_id)
    notes = batch.import_uploads([(file.filename or '', file.file) for file in files])
    if not notes:
        raise HTTPException(400, 'No valid notes found in the uploaded files.')
    return NotesImportResponseSchema(imported_count=len(notes), error_count=batch.error_count)

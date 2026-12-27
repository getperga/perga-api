from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import Note
from app.schemas.planner_item import PlannerNoteLink


class PlannerNoteLinkService:
    @staticmethod
    def validate_new_note_links(
        db: Session,
        user_id: int,
        note_links: list[PlannerNoteLink],
        existing_note_links: list[dict] | None = None,
    ) -> None:
        if not note_links:
            return

        note_ids_to_validate = {link.note_id for link in note_links}
        # allow editing an existing planner item even after a linked note has been deleted
        if existing_note_links:
            note_ids_to_validate.difference_update(link['note_id'] for link in existing_note_links)
        if not note_ids_to_validate:
            return

        available_notes_count = db.query(Note.id).filter(
            Note.user_id == user_id, Note.is_deleted.is_(False), Note.id.in_(note_ids_to_validate),
        ).count()
        if available_notes_count != len(note_ids_to_validate):
            raise HTTPException(status_code=422, detail='Unavailable planner note')

    @staticmethod
    def get_note_titles_by_id(db: Session, user_id: int, note_ids: set[int]) -> dict[int, str]:
        if not note_ids:
            return {}

        note_title_rows = db.query(Note.id, Note.title).filter(
            Note.user_id == user_id, Note.is_deleted.is_(False), Note.id.in_(note_ids),
        ).all()
        return {note_id: title or 'Untitled Note' for note_id, title in note_title_rows}

    @staticmethod
    def replace_note_markers_with_titles(
        item_text: str, note_links: list[dict], note_titles_by_id: dict[int, str],
    ) -> str:
        for link in reversed(note_links):
            offset = link['offset']
            note_title = note_titles_by_id.get(link['note_id'], 'Unavailable note')
            item_text = item_text[:offset] + note_title + item_text[offset + 1:]
        return item_text

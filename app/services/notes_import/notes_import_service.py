import io
import logging
import posixpath
from bs4 import BeautifulSoup
from contextlib import contextmanager
from dataclasses import dataclass
from typing import BinaryIO

from fastapi import HTTPException
from sqlalchemy.exc import DataError
from sqlalchemy.orm import Session

from app.const.notes import FILE_EXTENSIONS, IMPORT_SIZE_LIMIT, IMPORT_SIZE_LIMIT_MB
from app.core.file_storage import FileStorage, StorageError, get_file_storage
from app.models.notes import Note, NotesImport
from app.schemas.notes import NoteCreateSchema, NoteUpdateSchema
from app.schemas.notes_folders import NotesFolderCreateSchema
from app.services.base_service import BaseService
from app.services.notes_attachments_service import NotesAttachmentsService
from app.services.notes_folders_service import NotesFolderService
from app.services.notes_service import NoteService

from .notes_import_archive_service import ImportArchive, NotesImportArchiveService
from .notes_import_duplicates_service import NotesImportDuplicatesService
from .notes_import_links_service import NotesImportLinksService
from .notes_import_parser_service import ImportDocument, NotesImportParserService


logger = logging.getLogger(__name__)


@dataclass
class ImportAttempt:
    is_successful: bool = False
    duplicate_id: int | None = None


class DuplicateNote(Exception):
    def __init__(self, note_id: int):
        self.note_id = note_id


class NotesImportService(BaseService[NotesImport]):
    """Keep valid notes and record one result per upload request."""

    model = NotesImport

    MISSING_ATTACHMENT_ERROR = 'Attachment is missing. Check the original files.'
    DUPLICATE_ERROR = 'Duplicate note'
    MAX_ERROR_DETAILS = 100
    MAX_ERROR_PATH_LENGTH = 512
    MAX_FILENAME_LENGTH = 256

    def __init__(self, db: Session, user_id: int, folder_id: int | None):
        self.db = db
        self.user_id = user_id
        self.folder_id = folder_id
        self.storage: FileStorage | None = None
        self.duplicates = NotesImportDuplicatesService(db, user_id, self._get_storage)
        self.pending_storage_keys: list[str] = []
        self.error_count = 0
        self.errors: list[dict[str, str]] = []
        self.archives = NotesImportArchiveService(self._record_error)

    @classmethod
    def import_file(cls, db: Session, user_id: int, filename: str, content: bytes, folder_id: int) -> Note | None:
        notes = cls(db, user_id, folder_id).import_uploads([(filename, io.BytesIO(content))])
        return notes[0] if notes else None

    @classmethod
    def import_zip(cls, db: Session, user_id: int, zip_content: bytes, folder_id: int) -> list[Note]:
        return cls(db, user_id, folder_id).import_uploads([('notes.zip', io.BytesIO(zip_content))])

    def import_uploads(self, uploads: list[tuple[str, BinaryIO]]) -> list[Note]:
        first_filename = uploads[0][0]
        current_filename = first_filename
        imported_notes = []
        try:
            if self.folder_id is None:
                self.folder_id = NotesFolderService.get_root_folder(self.db, self.user_id).id
            else:
                NotesFolderService.require_destination(self.db, self.folder_id, self.user_id)
            NotesFolderService.lock_tree(self.db, self.user_id)
            remaining_size = IMPORT_SIZE_LIMIT
            for current_filename, stream in uploads:
                content = stream.read(remaining_size + 1)
                remaining_size -= len(content)
                if remaining_size < 0:
                    raise HTTPException(413, f'Import is too large. Limit is {IMPORT_SIZE_LIMIT_MB} MiB')
                imported_notes.extend(self._import_upload(current_filename, content))
            self._save_result(first_filename, len(uploads), len(imported_notes))
        except Exception as exc:
            self.db.rollback()
            self._remove_uploaded_files()
            message = str(exc.detail) if isinstance(exc, HTTPException) else 'Import failed. Please try again.'
            self._record_error(current_filename, message)
            self._save_result(first_filename, len(uploads), 0)
            raise
        return imported_notes

    def _import_upload(self, filename: str, content: bytes) -> list[Note]:
        if not filename.lower().endswith('.zip'):
            with self._recover_file_error(filename):
                text = NotesImportParserService.decode_note(filename, content)
                document = NotesImportParserService.parse_document(filename, text, {})
                return [self._create_note(document, self.folder_id)]
            return []

        previous_errors = self.error_count
        with self._recover_file_error(filename, is_archive=True):
            with self.archives.open_archive(content) as archive:
                notes = self._save_documents(archive)
            if not notes and self.error_count == previous_errors:
                self._record_error(filename, 'No supported notes in archive')
            return notes
        return []

    def _record_error(self, path: str, message: str) -> None:
        self.error_count += 1
        if len(self.errors) < self.MAX_ERROR_DETAILS:
            self.errors.append({
                'path': path.replace('\x00', '')[:self.MAX_ERROR_PATH_LENGTH],
                'message': message,
            })

    def _save_result(self, filename: str, file_count: int, imported_count: int) -> None:
        self.db.add(NotesImport(
            user_id=self.user_id,
            filename=posixpath.basename(filename.replace('\\', '/')).replace('\x00', '')[:self.MAX_FILENAME_LENGTH],
            file_count=file_count, imported_count=imported_count, error_count=self.error_count, errors=self.errors,
        ))
        self.db.commit()

    @contextmanager
    def _recover_file_error(self, path: str, *, is_archive: bool = False):
        """Roll back only this note or attachment on a recoverable input error."""
        attempt = ImportAttempt()
        start = len(self.pending_storage_keys)
        try:
            with self.db.begin_nested():
                yield attempt
        except DuplicateNote as exc:
            attempt.duplicate_id = exc.note_id
            message = self.DUPLICATE_ERROR
        except HTTPException as exc:
            if is_archive or exc.status_code not in (400, 413, 415, 422):
                raise
            message = str(exc.detail)
        except DataError:
            message = 'Invalid note data'
        except NotesImportArchiveService.ZIP_ERRORS:
            message = 'Invalid ZIP archive' if is_archive else 'Cannot read file from ZIP archive'
        else:
            attempt.is_successful = True
            return
        self._remove_uploaded_files(start)
        self._record_error(path, message)

    def _get_storage(self) -> FileStorage:
        if self.storage is None:
            self.storage = get_file_storage()
        return self.storage

    def _remove_uploaded_files(self, start: int = 0) -> None:
        if self.storage is None:
            return
        for key in self.pending_storage_keys[start:]:
            try:
                self.storage.delete(key)
            except StorageError:
                logger.exception(f'Failed to remove imported attachment {key}')
        del self.pending_storage_keys[start:]

    def _save_documents(self, archive: ImportArchive) -> list[Note]:
        duplicates = self.duplicates.find_duplicates(archive)
        folders_by_path = {}
        notes_by_id = {}
        target_ids = {}
        for entry_id, document in archive.documents_by_id.items():
            match = duplicates.get(entry_id)
            if match and (match.original_id > 0 or match.original_id in target_ids):
                original_id = match.original_id
                for path in match.missing_paths:
                    self._record_error(f'{document.path} → {path}', self.MISSING_ATTACHMENT_ERROR)
                target_ids[entry_id] = target_ids.get(original_id, original_id)
                self._record_error(document.path, self.DUPLICATE_ERROR)
                continue
            resolved_folders = folders_by_path.copy()
            with self._recover_file_error(document.path) as attempt:
                folder_id = self._ensure_archive_folder(posixpath.dirname(document.path), resolved_folders)
                note = self._create_note(document, folder_id, archive)
            if attempt.duplicate_id is not None:
                target_ids[entry_id] = attempt.duplicate_id
            if attempt.is_successful:
                folders_by_path = resolved_folders
                notes_by_id[entry_id] = note
                target_ids[entry_id] = note.id

        targets = {
            info: target_ids[entry_id] for info, entry_id in archive.entry_ids.items() if entry_id in target_ids
        }
        for entry_id, note in notes_by_id.items():
            if '<a ' not in note.body:
                continue
            soup = BeautifulSoup(note.body, 'html.parser')
            document = archive.documents_by_id[entry_id]
            if NotesImportLinksService.resolve_note_links(soup, document.path, document.files, targets):
                NoteService.update_note(
                    self.db, note.id, self.user_id, NoteUpdateSchema(body=str(soup)), should_commit=False,
                )
        return list(notes_by_id.values())

    def _ensure_archive_folder(self, folder_path: str, folders_by_path: dict[str, int]) -> int:
        """Create missing folders along the path and return the final folder ID."""
        current_path = ''
        current_parent_id = self.folder_id

        for part in folder_path.strip('/').split('/'):
            if not part:
                continue
            full_part_path = f'{current_path}/{part}'.strip('/')
            if full_part_path not in folders_by_path:
                new_folder = NotesFolderService.create_folder(
                    self.db, self.user_id,
                    NotesFolderCreateSchema(parent_id=current_parent_id, name=part), should_commit=False,
                )
                folders_by_path[full_part_path] = new_folder.id
            current_path = full_part_path
            current_parent_id = folders_by_path[full_part_path]

        return current_parent_id

    def _create_note(
        self, document: ImportDocument, folder_id: int, archive: ImportArchive | None = None,
    ) -> Note:
        filename, title = document.path, document.title
        soup = BeautifulSoup(document.body, 'html.parser')
        references = NotesImportLinksService.collect_attachments(soup, filename, document.files)
        if not references:
            body = str(soup)
            if archive is None:
                duplicate_id = self.duplicates.find_identical_note_id(title, NoteService._clean_html(body))
                if duplicate_id is not None:
                    raise DuplicateNote(duplicate_id)
            return NoteService.create_note(
                self.db, self.user_id, NoteCreateSchema(folder_id=folder_id, title=title, body=body),
                should_commit=False,
            )

        note = NoteService.create_note(
            self.db, self.user_id, NoteCreateSchema(folder_id=folder_id, title=title), should_commit=False,
        )
        previous_error_count = self.error_count
        for path, elements in references.items():
            with self._recover_file_error(f'{filename} → {path}') as attempt:
                info = document.files.get(path)
                if archive is None or info is None:
                    raise HTTPException(422, self.MISSING_ATTACHMENT_ERROR)
                data = archive.read_attachment(info)
                is_file = posixpath.splitext(path)[1].lower().lstrip('.') in FILE_EXTENSIONS
                if any((element.name == 'a') != is_file for element in elements):
                    raise HTTPException(422, 'Attachment type does not match its reference')
                attachment = NotesAttachmentsService.upload(
                    self.db, self._get_storage(), note.id, self.user_id, io.BytesIO(data), posixpath.basename(path),
                    pending_storage_keys=self.pending_storage_keys,
                )
            for element in elements:
                if not attempt.is_successful:
                    NotesImportLinksService.replace_failed_attachment(path, element)
                    continue
                element['data-attachment-id'] = str(attachment.id)
                attribute = 'href' if is_file else 'src'
                element[attribute] = NotesAttachmentsService.build_attachment_url(note.id, attachment.id)
        note = NoteService.update_note(
            self.db, note.id, self.user_id, NoteUpdateSchema(body=str(soup)), should_commit=False,
        )
        if self.error_count > previous_error_count:
            duplicate_id = self.duplicates.find_partial_duplicate(note)
            if duplicate_id is not None:
                raise DuplicateNote(duplicate_id)
        return note

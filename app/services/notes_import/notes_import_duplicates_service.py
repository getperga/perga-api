import re
import zipfile
from bs4 import BeautifulSoup
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from hashlib import sha256

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.const.notes import NotesFolderType
from app.core.file_storage import FileStorage
from app.models.notes import Note, NotesAttachment, NotesFolder
from app.services.notes_service import NoteService

from .notes_import_archive_service import ImportArchive
from .notes_import_links_service import NotesImportLinksService
from .notes_import_parser_service import ImportDocument


@dataclass(frozen=True)
class NoteContent:
    title: str
    body: str
    linked_ids: tuple[int, ...]


class NotesImportDuplicatesService:
    """Compare imported notes with active notes and earlier entries in the same archive."""

    NOTE_URL = re.compile(r'/notes/(-?[0-9]{1,19})/(#.*)?')
    READ_SIZE = 64 * 1024

    def __init__(self, db: Session, user_id: int, get_storage: Callable[[], FileStorage]):
        self.db = db
        self.user_id = user_id
        self.get_storage = get_storage

    def _active_notes(self):
        folders = select(NotesFolder.id).where(
            NotesFolder.user_id == self.user_id,
            NotesFolder.is_deleted.is_(False),
            NotesFolder.folder_type == NotesFolderType.ROOT,
        ).cte(recursive=True)
        folders = folders.union_all(select(NotesFolder.id).where(
            NotesFolder.parent_id == folders.c.id,
            NotesFolder.user_id == self.user_id,
            NotesFolder.is_deleted.is_(False),
            NotesFolder.folder_type != NotesFolderType.TRASH,
        ))
        return NoteService.get_base_query(self.db, self.user_id).filter(Note.folder_id.in_(select(folders.c.id)))

    def find_identical_note_id(self, title: str, body: str) -> int | None:
        return self._active_notes().with_entities(Note.id).filter(
            Note.title == title, Note.body == body,
        ).order_by(Note.id).limit(1).scalar()

    def find_partial_duplicate(self, note: Note) -> int | None:
        """Compare the actual saved content when only some attachments were valid."""
        if 'data-attachment-id' not in note.body:
            first_id = self.find_identical_note_id(note.title, note.body)
            return first_id if first_id != note.id else None
        candidates = self._active_notes().filter(Note.title == note.title, Note.id != note.id)
        content = self._stored_content(note)
        for candidate in candidates.order_by(Note.id):
            if content == self._stored_content(candidate):
                return candidate.id
        return None

    def find_duplicates(self, archive: ImportArchive) -> dict[int, int]:
        """Match archive entries to existing note IDs or earlier entries in this archive."""
        if not archive.documents_by_id:
            return {}
        candidates = self._active_notes()
        title_counts = Counter(document.title for document in archive.documents_by_id.values())
        existing_titles = candidates.with_entities(Note.title).filter(Note.title.in_(list(title_counts))).distinct()
        title_counts.update(title for title, in existing_titles)

        imported_by_id = {}
        digests_by_entry = {}
        for entry_id, document in archive.documents_by_id.items():
            if title_counts[document.title] < 2:
                continue
            content = self._archive_content(document, archive, digests_by_entry)
            if content is not None:
                imported_by_id[entry_id] = content

        if not imported_by_id:
            return {}
        candidate_titles = {content.title for content in imported_by_id.values()}
        attachment_titles = {
            content.title for content in imported_by_id.values() if 'data-attachment-id' in content.body
        }
        contents = {}
        for note in candidates.filter(Note.title.in_(candidate_titles)).order_by(Note.id).yield_per(100):
            if 'data-attachment-id' in note.body and note.title not in attachment_titles:
                continue
            contents[note.id] = self._stored_content(note)
        contents.update(imported_by_id)
        return self._match_links(contents, imported_by_id)

    @staticmethod
    def _match_links(contents: dict[int, NoteContent], imported_by_id: dict[int, NoteContent]) -> dict[int, int]:
        # first compare link positions and fragments. Split groups by destination
        # until even cyclic links agree. Keep literal links to existing IDs exact.
        groups = dict.fromkeys(contents)
        while True:
            first_by_content = {}
            updated_groups = {}
            for note_id, content in contents.items():
                targets = tuple(groups.get(target, target) for target in content.linked_ids)
                key = (groups[note_id], content.title, content.body, targets)
                first_id = first_by_content.setdefault(key, note_id)
                updated_groups[note_id] = first_id
            if updated_groups == groups:
                break
            groups = updated_groups

        # an account can already contain identical notes with distinct IDs
        duplicates = {key: groups[key] for key in imported_by_id if groups[key] != key}
        while True:
            mismatches = []
            for entry_id, original_id in duplicates.items():
                targets = tuple(duplicates.get(key, key) for key in contents[entry_id].linked_ids)
                original_targets = tuple(duplicates.get(key, key) for key in contents[original_id].linked_ids)
                if targets != original_targets:
                    mismatches.append(entry_id)
            if not mismatches:
                return duplicates
            for entry_id in mismatches:
                del duplicates[entry_id]

    @classmethod
    def _comparison_content(cls, title: str, soup: BeautifulSoup) -> NoteContent:
        linked_ids = []
        for link in soup.select('a[href]:not([data-attachment-id])'):
            match = cls.NOTE_URL.fullmatch(link['href'])
            if match:
                linked_ids.append(int(match[1]))
                link['href'] = match[2] or ''
        return NoteContent(title, str(soup), tuple(linked_ids))

    def _stored_content(self, note: Note) -> NoteContent:
        soup = BeautifulSoup(note.body, 'html.parser')
        if 'data-attachment-id' in note.body:
            attachments = self.db.query(NotesAttachment).filter_by(
                note_id=note.id, is_deleted=False, status='ready',
            )
            for attachment in attachments:
                digest = sha256()
                with self.get_storage().open(attachment.storage_key) as stream:
                    while chunk := stream.read(self.READ_SIZE):
                        digest.update(chunk)
                for element in soup.select(f'[data-attachment-id="{attachment.id}"]'):
                    element['data-attachment-id'] = digest.hexdigest()
                    del element['src' if element.name == 'img' else 'href']
        return self._comparison_content(note.title, soup)

    def _archive_content(
        self, document: ImportDocument, archive: ImportArchive, digests_by_entry: dict[zipfile.ZipInfo, str],
    ) -> NoteContent | None:
        soup = BeautifulSoup(document.body, 'html.parser')
        if soup.select_one('[data-attachment-id]') or soup.select_one('a[href^="/notes/-"]'):
            return None
        try:
            references = NotesImportLinksService.collect_attachments(soup, document.path, document.files)
        except HTTPException:
            return None
        for path, elements in references.items():
            info = document.files.get(path)
            if info is None:
                return None
            if info not in digests_by_entry:
                try:
                    data = archive.read_attachment(info)
                except HTTPException:
                    # let the normal import report the attachment error and preserve the text
                    return None
                digests_by_entry[info] = sha256(data).hexdigest()
            for element in elements:
                element['data-attachment-id'] = digests_by_entry[info]
                del element['src' if element.name == 'img' else 'href']
        NotesImportLinksService.resolve_note_links(soup, document.path, document.files, archive.entry_ids)
        cleaned = NoteService._clean_html(str(soup))
        return self._comparison_content(document.title, BeautifulSoup(cleaned, 'html.parser'))

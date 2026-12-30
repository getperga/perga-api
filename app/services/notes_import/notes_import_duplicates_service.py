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


@dataclass(frozen=True)
class DuplicateMatch:
    original_id: int
    missing_paths: tuple[str, ...]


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

    def find_duplicates(self, archive: ImportArchive) -> dict[int, DuplicateMatch]:
        """Find copies and preserve missing attachment errors for entries that will be skipped."""
        if not archive.documents_by_id:
            return {}
        candidates = self._active_notes()
        title_counts = Counter(document.title for document in archive.documents_by_id.values())
        existing_titles = candidates.with_entities(Note.title).filter(Note.title.in_(list(title_counts))).distinct()
        title_counts.update(title for title, in existing_titles)

        imported_by_id = {}
        digests_by_entry = {}
        missing_by_id = {}
        for entry_id, document in archive.documents_by_id.items():
            if title_counts[document.title] < 2:
                continue
            missing_paths = []
            content = self._archive_content(document, archive, digests_by_entry, missing_paths)
            missing_by_id[entry_id] = tuple(missing_paths)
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
        duplicates = self._match_links(contents, imported_by_id)
        return {
            entry_id: DuplicateMatch(original_id, missing_by_id[entry_id])
            for entry_id, original_id in duplicates.items()
        }

    @classmethod
    def _match_links(cls, stored: dict[int, NoteContent], imported: dict[int, NoteContent]) -> dict[int, int]:
        # merge only proven copies. Starting with distinct IDs keeps mutual links distinct.
        originals = {entry_id: entry_id for entry_id in imported}
        while True:
            first_by_content = {}
            updated = {}
            for entry_id, content in imported.items():
                targets = tuple(originals.get(target, target) for target in content.linked_ids)
                key = (content.title, content.body, targets)
                updated[entry_id] = first_by_content.setdefault(key, entry_id)
            if updated == originals:
                break
            originals = updated

        candidates = {}
        for note_id, content in stored.items():
            candidates.setdefault((content.title, content.body), []).append(note_id)
        matched = {}
        for entry_id, content in imported.items():
            if originals[entry_id] != entry_id or entry_id in matched:
                continue
            for note_id in candidates.get((content.title, content.body), []):
                mapping = cls._match_destinations(entry_id, note_id, imported, stored, originals, matched)
                if mapping:
                    matched.update(mapping)
                    break
        return {
            entry_id: matched.get(original, original) for entry_id, original in originals.items()
            if entry_id != original or original in matched
        }

    @staticmethod
    def _match_destinations(
        entry_id: int, note_id: int, imported: dict[int, NoteContent], stored: dict[int, NoteContent],
        originals: dict[int, int], matched: dict[int, int],
    ) -> dict[int, int]:
        """Follow each link to verify a consistent mapping, including cycles of identical titles."""
        pending = [(entry_id, note_id)]
        mapping = {}
        used_ids = set()
        while pending:
            source, target = pending.pop()
            source = originals.get(source, source)
            if source not in imported or source in matched or source in mapping:
                if mapping.get(source, matched.get(source, source)) != target:
                    return {}
                continue
            if target not in stored or target in used_ids:
                return {}
            incoming, existing = imported[source], stored[target]
            if (incoming.title, incoming.body) != (existing.title, existing.body):
                return {}
            if len(incoming.linked_ids) != len(existing.linked_ids):
                return {}
            mapping[source] = target
            used_ids.add(target)
            pending.extend(zip(incoming.linked_ids, existing.linked_ids))
        return mapping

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
        missing_paths: list[str],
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
                missing_paths.append(path)
                for element in elements:
                    NotesImportLinksService.replace_failed_attachment(path, element)
                continue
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

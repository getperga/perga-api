import io
import json
import posixpath
import zipfile
import zlib
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass

from bs4 import BeautifulSoup
from fastapi import HTTPException

from app.const.notes import IMPORT_SIZE_LIMIT, NOTES_IMPORT_EXTENSIONS
from app.core.config import settings

from .notes_import_links_service import NotesImportLinksService
from .notes_import_parser_service import ImportDocument, NotesImportParserService


@dataclass
class ImportArchive:
    """Parsed documents and their source ZIPs, valid only inside open_archive."""

    documents_by_id: dict[int, ImportDocument]
    entry_ids: dict[zipfile.ZipInfo, int]
    archives_by_entry: dict[zipfile.ZipInfo, zipfile.ZipFile]

    def read_attachment(self, info: zipfile.ZipInfo) -> bytes:
        if info.file_size > settings.ATTACHMENTS_MAX_FILE_SIZE_MB * 1024 * 1024:
            raise HTTPException(413, 'Imported attachment exceeds file size limit')

        try:
            return self.archives_by_entry[info].read(info)
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, EOFError) as exc:
            raise HTTPException(422, 'Cannot read attachment from ZIP archive') from exc


class NotesImportArchiveService:
    """Read ZIP exports and enforce shared limits across all archives in one request."""

    MAX_ZIP_DEPTH = 2
    MAX_FOLDER_LENGTH = 256
    ZIP_ERRORS = (zipfile.BadZipFile, NotImplementedError, EOFError, zlib.error, zipfile.LargeZipFile)
    IGNORE_FOLDER_NAMES = ('__macosx', '.ds_store', 'thumbs.db', 'desktop.ini')
    ARCHIVE_ASSETS_FOLDER_NAME = 'assets'
    MAX_ARCHIVE_ENTRIES = 1000
    MAX_ARCHIVE_EXPANDED_SIZE = IMPORT_SIZE_LIMIT * 10
    ZIP_ENCRYPTED_FLAG = 1

    def __init__(self, record_error: Callable[[str, str], None]):
        self._record_error = record_error
        self.entry_count = 0
        self.expanded_size = 0

    @contextmanager
    def open_archive(self, content: bytes) -> Iterator[ImportArchive]:
        """Keep all archive parts open until the caller finishes reading attachments."""
        with ExitStack() as stack:
            archives_by_entry = {}
            parts = self._open_archive_parts(content, stack, archives_by_entry)
            documents = self._read_documents(parts, archives_by_entry)
            # use temporary IDs for links before creating any database records
            entry_ids = {info: -index for index, info in enumerate(documents, start=1)}
            documents_by_id = {entry_ids[info]: document for info, document in documents.items()}
            yield ImportArchive(documents_by_id, entry_ids, archives_by_entry)

    def _open_archive_parts(
        self, content: bytes, stack: ExitStack, archives_by_entry: dict[zipfile.ZipInfo, zipfile.ZipFile],
        depth: int = 1,
    ) -> list[dict[str, zipfile.ZipInfo]]:
        if depth > self.MAX_ZIP_DEPTH:
            raise HTTPException(422, 'Too many nested ZIP archives')
        archive = stack.enter_context(zipfile.ZipFile(io.BytesIO(content)))
        entries = self._validate_archive(archive.infolist())
        files = {
            path: info for path, info in entries.items()
            if not info.is_dir() and not self._is_special_path(path)
        }
        if files and all(path.lower().endswith('.zip') for path in files):
            parts = []
            for path, info in files.items():
                try:
                    parts.extend(self._open_archive_parts(archive.read(info), stack, archives_by_entry, depth + 1))
                except self.ZIP_ERRORS:
                    self._record_error(path, 'Invalid ZIP archive')
            return parts
        archives_by_entry.update(dict.fromkeys(files.values(), archive))
        return [files]

    def _validate_archive(self, entries: list[zipfile.ZipInfo]) -> dict[str, zipfile.ZipInfo]:
        """ Checks archive limits, encryption and unique safe entry paths. """
        self.entry_count += len(entries)
        self.expanded_size += sum(item.file_size for item in entries)
        if self.entry_count > self.MAX_ARCHIVE_ENTRIES or self.expanded_size > self.MAX_ARCHIVE_EXPANDED_SIZE:
            raise HTTPException(413, 'ZIP exceeds expanded size or entry count limit')

        entries_by_path = {}
        for item in entries:
            if item.flag_bits & self.ZIP_ENCRYPTED_FLAG:
                raise HTTPException(422, 'Encrypted ZIP archives are not supported')

            path = self._check_zipped_filename(item.filename, item)
            if (
                path.startswith('/')
                or '\\' in path
                or '..' in path.split('/')
                or ':' in path.split('/')[0]
                or path in entries_by_path
                or path.rstrip('/') != posixpath.normpath(path)
            ):
                raise HTTPException(422, 'Invalid or duplicate ZIP path')

            entries_by_path[path] = item
        return entries_by_path

    @classmethod
    def _is_special_path(cls, path: str) -> bool:
        """ Check if the path should be ignored (special folders/files). """
        return any(part in cls.IGNORE_FOLDER_NAMES or part.startswith('._') for part in path.lower().split('/'))

    @staticmethod
    def _check_zipped_filename(filename: str, file_info: zipfile.ZipInfo) -> str:
        """Recover UTF-8 filenames from archives missing the UTF-8 flag."""
        if file_info.flag_bits & 0x800:
            return filename

        try:
            filename = filename.encode('cp437').decode('utf-8')
        except (UnicodeEncodeError, UnicodeDecodeError):
            pass

        return filename

    def _read_documents(
        self, parts: list[dict[str, zipfile.ZipInfo]], archives_by_entry: dict[zipfile.ZipInfo, zipfile.ZipFile],
    ) -> dict[zipfile.ZipInfo, ImportDocument]:
        # resolve duplicate paths only inside the part that owns them
        shared_files = {}
        duplicate_paths = set()
        for files in parts:
            duplicate_paths.update(shared_files.keys() & files.keys())
            shared_files.update(files)
        for path in duplicate_paths:
            del shared_files[path]

        documents = {}
        for files in parts:
            visible_files = shared_files | files
            ignored_trash_paths = self._find_backup_trash_paths(archives_by_entry, files)
            for path, info in files.items():
                if posixpath.splitext(path)[1].lower() not in NOTES_IMPORT_EXTENSIONS:
                    continue
                if self.ARCHIVE_ASSETS_FOLDER_NAME in path.split('/')[:-1] or path.startswith(ignored_trash_paths):
                    continue
                try:
                    text = NotesImportParserService.decode_note(path, archives_by_entry[info].read(info))
                    if self._is_generated_index(path, text, visible_files):
                        continue
                    folder_path = posixpath.dirname(path)
                    if any(len(part) > self.MAX_FOLDER_LENGTH for part in folder_path.split('/')):
                        raise HTTPException(422, 'Folder name is too long')
                    document = NotesImportParserService.parse_document(path, text, visible_files)
                except HTTPException as exc:
                    if exc.status_code != 422:
                        raise
                    self._record_error(path, str(exc.detail))
                except self.ZIP_ERRORS:
                    self._record_error(path, 'Cannot read file from ZIP archive')
                else:
                    documents[info] = document

        return documents

    @staticmethod
    def _find_backup_trash_paths(
        archives_by_entry: dict[zipfile.ZipInfo, zipfile.ZipFile], files: dict[str, zipfile.ZipInfo],
    ) -> tuple[str, ...]:
        """Ignore deleted notes only when a sibling manifest identifies a note backup."""
        trash_paths = []
        for path, info in files.items():
            if not (path == 'source/notes.json' or path.endswith('/source/notes.json')):
                continue
            try:
                manifest = json.loads(archives_by_entry[info].read(info))
            except (ValueError, RecursionError):
                continue
            if isinstance(manifest, dict) and all(
                isinstance(manifest.get(key), list) for key in ('activeNotes', 'trashedNotes')
            ):
                trash_paths.append(path.removesuffix('source/notes.json') + 'trash/')
        return tuple(trash_paths)

    @staticmethod
    def _is_generated_index(path: str, text: str, files: dict[str, zipfile.ZipInfo]) -> bool:
        if posixpath.basename(path).lower() not in ('index.html', 'index.htm'):
            return False
        soup = BeautifulSoup(text, 'html.parser')
        links = soup.select('a[href]')
        if not links or not any(NotesImportLinksService.local_link_path(link['href'], path) in files for link in links):
            return False
        if soup.select_one('ul[id^="id::"]') and soup.title and soup.title.get_text().startswith('Export-'):
            return True
        if soup.find(['img', 'title', 'input']):
            return False
        for link in links:
            target = NotesImportLinksService.local_link_path(link['href'], path)
            if target not in files or posixpath.splitext(target)[1].lower() not in NOTES_IMPORT_EXTENSIONS:
                return False
            if link.get_text(strip=True) != posixpath.splitext(posixpath.basename(target))[0]:
                return False
            link.decompose()
        return not (soup.body or soup).get_text(strip=True)

import posixpath
import re
import zipfile
from bs4 import BeautifulSoup, Tag
from urllib.parse import quote, unquote, urlsplit

from fastapi import HTTPException

from app.const.notes import FILE_EXTENSIONS, NOTES_IMPORT_EXTENSIONS


class NotesImportLinksService:
    """Resolve links and collect attachment references relative to the source document."""

    IMAGE_EXTENSIONS = {'.png', '.jpg', '.jpeg', '.webp'}
    WIKI_LINK = re.compile(r'(!?)\[\[([^\[\]\n]+)\]\]')

    @classmethod
    def resolve_wiki_links(cls, soup: BeautifulSoup, filename: str, files: dict[str, zipfile.ZipInfo]) -> None:
        """Resolve unambiguous Markdown wiki references without rewriting examples in code."""
        paths_by_name = {}
        paths_by_relative_path = {}
        for path in files:
            stem, extension = posixpath.splitext(path)
            candidates = (path, stem) if extension.lower() in ('.md', '.markdown') else (path,)
            for candidate in candidates:
                name = posixpath.basename(candidate)
                paths_by_name[name] = None if name in paths_by_name else path
                paths_by_relative_path[candidate] = None if candidate in paths_by_relative_path else path

        for text in soup.find_all(string=cls.WIKI_LINK):
            if text.find_parent(['a', 'code', 'pre', 'script', 'style']):
                continue
            offset = 0
            for match in cls.WIKI_LINK.finditer(text):
                embed, reference = match.groups()
                target, _, alias = reference.partition('|')
                name, separator, fragment = target.partition('#')
                if not name or name.startswith('/') or '..' in name.split('/'):
                    continue
                local = posixpath.join(posixpath.dirname(filename), name)
                path = paths_by_relative_path.get(local, paths_by_name.get(name))
                if '/' in name and name in paths_by_relative_path:
                    path = paths_by_relative_path[name]
                if not path:
                    continue
                href = quote(posixpath.relpath(path, posixpath.dirname(filename) or '.'))
                if embed and posixpath.splitext(path)[1].lower() in cls.IMAGE_EXTENSIONS:
                    element = soup.new_tag('img', src=href, alt=alias or name)
                else:
                    element = soup.new_tag('a', href=href + separator + fragment)
                    element.string = alias or target
                text.insert_before(text[offset:match.start()], element)
                offset = match.end()
            if offset:
                text.replace_with(text[offset:])

    @staticmethod
    def replace_failed_attachment(path: str, element: Tag) -> None:
        if element.name == 'img':
            element.replace_with(element.get('alt') or posixpath.basename(path))
        else:
            element.unwrap()

    @classmethod
    def collect_attachments(
        cls, soup: BeautifulSoup, filename: str, entries_by_path: dict[str, zipfile.ZipInfo],
    ) -> dict[str, list[Tag]]:
        references = {}
        for image in soup.find_all('img'):
            source = image.get('src', '').strip()
            if source.lower().startswith(('https://', 'http://', '//')):
                # preserve the source without requesting it on the server or in the editor
                label = image.get('alt') or source
                if image.find_parent('a'):
                    image.replace_with(label)
                else:
                    link = soup.new_tag('a', href=source)
                    link.string = label
                    image.replace_with(link)
                continue
            path = cls._resolve_archive_asset_path(source, filename)
            references.setdefault(path, []).append(image)

        for link in soup.select('a[href]'):
            href = link['href']
            if href.startswith('assets/files/'):
                path = cls._resolve_archive_asset_path(href, filename)
            else:
                path = cls.local_link_path(href, filename)
                if not path:
                    continue
                extension = posixpath.splitext(path)[1].lower()
                if path not in entries_by_path and extension not in cls.IMAGE_EXTENSIONS and extension != '.pdf':
                    continue
                if extension in cls.IMAGE_EXTENSIONS:
                    # some exports use download links for local images
                    image = soup.new_tag('img', src=href, alt=link.get_text(strip=True))
                    if link.find('img'):
                        # image attachments cannot be link targets in the editor
                        link.insert_after(image)
                        link.unwrap()
                    else:
                        link.replace_with(image)
                    references.setdefault(path, []).append(image)
                    continue
                if extension in NOTES_IMPORT_EXTENSIONS or extension[1:] not in FILE_EXTENSIONS:
                    continue
            references.setdefault(path, []).append(link)
        return references

    @classmethod
    def local_link_path(cls, href: str, filename: str) -> str | None:
        try:
            return cls._resolve_archive_asset_path(href, filename)
        except HTTPException:
            # ordinary links can be external or point outside the archive
            return None

    @staticmethod
    def _resolve_archive_asset_path(source_url: str, archive_path: str) -> str:
        """ Resolves a relative attachment path within the ZIP root. """
        try:
            source = urlsplit(source_url)
        except ValueError as exc:
            raise HTTPException(422, 'Invalid attachment URL') from exc

        if source.scheme or source.netloc or not source.path or source.query or source.fragment:
            raise HTTPException(422, 'Only relative attachment paths inside the ZIP are supported')

        decoded_path = unquote(source.path)
        if decoded_path.startswith('/') or '\\' in decoded_path:
            raise HTTPException(422, 'Invalid attachment path')

        path = posixpath.normpath(posixpath.join(posixpath.dirname(archive_path), decoded_path))
        if path == '..' or path.startswith('../'):
            raise HTTPException(422, 'Attachment path escapes ZIP root')

        return path

    @classmethod
    def resolve_note_links(
        cls, soup: BeautifulSoup, filename: str, files: dict[str, zipfile.ZipInfo], targets: dict[zipfile.ZipInfo, int],
    ) -> bool:
        """Resolve forward and cyclic links, including links to skipped duplicates."""
        has_changes = False
        for link in soup.select('a[href]:not([data-attachment-id])'):
            href, separator, fragment = link['href'].partition('#')
            path = cls.local_link_path(href, filename)
            if path not in files or files[path] not in targets:
                continue
            target_id = targets[files[path]]
            link['href'] = f'/notes/{target_id}/{separator}{fragment}'
            has_changes = True
        return has_changes

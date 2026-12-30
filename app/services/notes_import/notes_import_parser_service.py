import codecs
import html
import markdown
import posixpath
import re
import zipfile
from bs4 import BeautifulSoup, NavigableString, Tag
from bs4.dammit import EncodingDetector
from charset_normalizer import from_bytes
from dataclasses import dataclass

from fastapi import HTTPException

from app.const.notes import NOTES_IMPORT_EXTENSIONS

from .notes_import_links_service import NotesImportLinksService


@dataclass
class ImportDocument:
    path: str
    title: str
    body: str
    files: dict[str, zipfile.ZipInfo]


class NotesImportParserService:
    """Decode note files and convert Markdown, HTML and plain text to editor HTML."""

    MAX_TITLE_LENGTH = 256
    ENCODING_ERROR = 'Cannot read this file. Save it as UTF-8 and try again.'
    LEGACY_ENCODINGS = ('cp1251', 'cp1252')
    HTML_ENCODINGS = (*LEGACY_ENCODINGS, 'iso8859-1', 'koi8-r', 'koi8-u')
    CONTROL_CHARACTERS = re.compile(r'[\x00-\x08\x0b\x0e-\x1f\x7f-\x9f]')
    # standalone accented words like Äà can be short Cyrillic words decoded as Western text
    AMBIGUOUS_WESTERN_TEXT = re.compile(r'[À-ÿ]{3,}|(?<![A-Za-zÀ-ÿ])[À-ÿ]+(?![A-Za-zÀ-ÿ])')
    CYRILLIC_WORD = re.compile(r'[а-яёіїєґ]{3,}', re.IGNORECASE)
    CYRILLIC_VOWEL = re.compile(r'[аеёиоуыэюяіїє]', re.IGNORECASE)

    @classmethod
    def decode_note(cls, filename: str, content: bytes) -> str:
        extension = posixpath.splitext(filename)[1].lower()
        if extension not in NOTES_IMPORT_EXTENSIONS:
            raise HTTPException(422, 'Unsupported note format')
        # UTF-32 LE starts with the same two bytes as UTF-16 LE
        encoding = 'utf-8-sig'
        if content.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
            encoding = 'utf-32'
        elif content.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
            encoding = 'utf-16'
        try:
            text = content.decode(encoding)
        except UnicodeDecodeError as exc:
            if encoding != 'utf-8-sig' or content.startswith(codecs.BOM_UTF8):
                raise HTTPException(422, cls.ENCODING_ERROR) from exc
            text = cls._decode_legacy_note(content, is_html=extension in ('.html', '.htm'))
        if cls.CONTROL_CHARACTERS.search(text):
            raise HTTPException(422, cls.ENCODING_ERROR)
        return text.replace('\r\n', '\n').replace('\r', '\n')

    @classmethod
    def _decode_legacy_note(cls, content: bytes, *, is_html: bool) -> str:
        if is_html and (declared := EncodingDetector.find_declared_encoding(content, is_html=True)):
            try:
                encoding = codecs.lookup(declared).name
                if encoding in cls.HTML_ENCODINGS:
                    return content.decode(encoding)
            except (LookupError, ValueError) as exc:
                raise HTTPException(422, cls.ENCODING_ERROR) from exc
            raise HTTPException(422, cls.ENCODING_ERROR)

        # short inputs can score equally well in both code pages, e.g. Café and Cafй
        matches = from_bytes(
            content, cp_isolation=list(cls.LEGACY_ENCODINGS), enable_fallback=False, preemptive_behaviour=False,
        )
        for match in matches:
            text = str(match)
            if match.encoding == 'cp1251':
                if any(
                    cls.CYRILLIC_VOWEL.search(word[0]) and len(set(word[0])) > 1
                    for word in cls.CYRILLIC_WORD.finditer(text)
                ):
                    return text
            if 'cp1252' in match.could_be_from_charset and re.search(r'[A-Za-z]{2}', text):
                if not cls.AMBIGUOUS_WESTERN_TEXT.search(text):
                    return text
        raise HTTPException(422, cls.ENCODING_ERROR)

    @classmethod
    def parse_document(
        cls, filename: str, text: str, entries_by_path: dict[str, zipfile.ZipInfo],
    ) -> ImportDocument:
        default_title, extension = posixpath.splitext(posixpath.basename(filename))
        extension = extension.lower()
        if extension in ('.md', '.markdown'):
            title, body = cls.parse_markdown(text, default_title)
        elif extension == '.txt':
            title, body = cls.parse_txt(text, default_title)
        else:
            title, body = cls.parse_html(text, default_title)

        if len(title) > cls.MAX_TITLE_LENGTH:
            body = f'<h1>{html.escape(title)}</h1>{body}'
            title = title[:cls.MAX_TITLE_LENGTH]
        soup = BeautifulSoup(body, 'html.parser')
        if entries_by_path and extension in ('.md', '.markdown') and '[[' in body:
            NotesImportLinksService.resolve_wiki_links(soup, filename, entries_by_path)
        return ImportDocument(filename, title, str(soup), entries_by_path)

    @classmethod
    def parse_html(cls, content: str, default_title: str) -> tuple[str, str]:
        soup = BeautifulSoup(content, 'html.parser')
        title = soup.title.get_text(strip=True) if soup.title else ''
        heading = soup.find('h1')
        if heading and (not title or heading.get_text(strip=True) == title) and not heading.find('img'):
            title = heading.get_text(strip=True)
            heading.decompose()
        if soup.head:
            soup.head.decompose()
        cls._post_process_task_lists(soup)
        return title or default_title or 'Untitled Note', (soup.body or soup).decode_contents()

    @staticmethod
    def _post_process_task_lists(soup: BeautifulSoup) -> None:
        """Preserve checkbox state in HTML and Markdown, including nested lists."""
        for marker in soup.select('li > .checkbox-on, li > .checkbox-off'):
            checkbox = soup.new_tag('input', type='checkbox')
            if 'checkbox-on' in marker['class']:
                checkbox['checked'] = ''
            marker.insert_before(checkbox)
            marker.unwrap()
        for checkbox in soup.select('input[type="checkbox"]'):
            item = checkbox.find_parent('li')
            if not item or item.parent.name not in ('ul', 'ol') or item.has_attr('data-checked'):
                checkbox.replace_with('[x] ' if checkbox.has_attr('checked') else '[ ] ')
                continue
            item.parent.name = 'ul'
            item.parent['data-type'] = 'taskList'
            item['data-type'] = 'taskItem'
            item['data-checked'] = 'true' if checkbox.has_attr('checked') else 'false'
            checkbox.decompose()

    @classmethod
    def parse_markdown(cls, content: str, default_title: str) -> tuple[str, str]:
        # only a leading title can be removed without losing introductory text or code
        body_md = content.lstrip('\r\n')
        first_line, _, rest = body_md.partition('\n')
        title = default_title or 'Untitled Note'
        if first_line.startswith('# ') and first_line[2:].strip():
            title = first_line[2:].strip()
            body_md = rest
        body_html = markdown.markdown(
            body_md,
            extensions=[
                'nl2br',  # converts newlines to <br> tags
                'sane_lists',  # handles ul and ol lists
                'tables',
                'fenced_code',  # handles ```code_blocks```
                'pymdownx.tasklist',  # handles [x] task list
                'pymdownx.tilde',  # handles ~~strikethrough~~
            ],
            extension_configs={
                'pymdownx.tilde': {
                    'subscript': False,
                }
            }
        )

        soup = BeautifulSoup(body_html, 'html.parser')
        cls._post_process_task_lists(soup)

        # preserve spacing between top-level blocks without inserting paragraphs inside them
        for child in list(soup.children):
            if (
                isinstance(child, NavigableString)
                and child == '\n'
                and isinstance(child.previous_sibling, Tag)
                and isinstance(child.next_sibling, Tag)
            ):
                child.replace_with(soup.new_tag('p'))

        return title, str(soup)

    @staticmethod
    def parse_txt(content: str, default_title: str) -> tuple[str, str]:
        escaped = html.escape(content).replace('\r\n', '\n').replace('\r', '\n').replace('\n', '<br>')
        return default_title, f'<p>{escaped}</p>'

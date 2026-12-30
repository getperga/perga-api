import pytest
from bs4 import BeautifulSoup
from fastapi import HTTPException

from app.services.notes_import.notes_import_parser_service import NotesImportParserService


class TestNotesImportParserService:
    def test_parse_txt(self):
        title, body = NotesImportParserService.parse_txt('Hello World', 'test')
        assert title == 'test'
        assert body == '<p>Hello World</p>'

    def test_parse_markdown(self):
        content = '# My Title\n\nThis is a test note.'
        title, body = NotesImportParserService.parse_markdown(content, 'test')
        assert title == 'My Title'
        assert body == '<p>This is a test note.</p>'

    def test_parse_markdown_no_h1(self):
        content = 'This is a test note without H1.'
        title, body = NotesImportParserService.parse_markdown(content, '')
        assert title == 'Untitled Note'
        assert body == '<p>This is a test note without H1.</p>'

    def test_parse_markdown_task_list_with_separate_paragraphs(self):
        content = 'Before\n\n- [x] Done\n\n    Details\n    continued\n\n- [ ] To do\n\nAfter'
        _, body = NotesImportParserService.parse_markdown(content, 'test')
        soup = BeautifulSoup(body, 'html.parser')
        assert [tag.name for tag in soup.find_all(recursive=False)] == ['p', 'p', 'ul', 'p', 'p']
        tasks = soup.select('ul[data-type="taskList"] > li[data-type="taskItem"]')
        assert [task['data-checked'] for task in tasks] == ['true', 'false']
        assert [[p.get_text(' ', strip=True) for p in task.find_all('p')] for task in tasks] == [
            ['Done', 'Details continued'],
            ['To do'],
        ]
        assert len(tasks[0].select('p > br')) == 1

    def test_parse_markdown_nested_task_list(self):
        content = '- [x] Parent\n    - [ ] Child\n- [ ] Next'
        _, body = NotesImportParserService.parse_markdown(content, 'test')
        soup = BeautifulSoup(body, 'html.parser')
        child = soup.select_one('li[data-checked="true"] > ul[data-type="taskList"] > li[data-checked="false"]')
        assert child.get_text(strip=True) == 'Child'
        assert not soup.select('li p')

    def test_parse_html_no_title_with_h1(self):
        content = '<html><body><h1>H1 Only</h1><p>Content</p></body></html>'
        title, body = NotesImportParserService.parse_html(content, 'test')
        assert title == 'H1 Only'
        assert '<h1>H1 Only</h1>' not in body
        assert '<p>Content</p>' in body

    def test_parse_html_with_title_and_h1(self):
        content = '<html><head><title>Page Title</title></head><body><h1>H1 Title</h1><p>Content</p></body></html>'
        title, body = NotesImportParserService.parse_html(content, 'test')
        assert title == 'Page Title'
        assert '<h1>H1 Title</h1>' in body
        assert '<p>Content</p>' in body

    def test_heading_after_intro_is_part_of_body(self):
        title, body = NotesImportParserService.parse_markdown('Intro\n\n# Section\n\nDetails', 'File')
        assert title == 'File'
        assert 'Intro' in body and '<h1>Section</h1>' in body

    def test_fenced_heading_does_not_replace_title(self):
        title, body = NotesImportParserService.parse_markdown('```md\n# Sample\n```\n\nEnd', 'Code')
        assert title == 'Code'
        assert '# Sample' in BeautifulSoup(body, 'html.parser').code.text
        assert 'End' in body

    def test_text_line_breaks_and_escaping(self):
        _, body = NotesImportParserService.parse_txt('A\r\n\r\n<b>B</b>\rC', 'Lines')
        assert body == '<p>A<br><br>&lt;b&gt;B&lt;/b&gt;<br>C</p>'

    def test_html_checkboxes(self):
        _, body = NotesImportParserService.parse_html(
            '<ul><li><input type="checkbox" checked>A</li><li><input type="checkbox">B</li></ul>', 'List',
        )
        soup = BeautifulSoup(body, 'html.parser')
        assert [item['data-checked'] for item in soup.select('ul[data-type=taskList] > li')] == ['true', 'false']
        assert not soup.input

    def test_html_checkbox_classes(self):
        _, body = NotesImportParserService.parse_html(
            '<ul><li><div class="checkbox checkbox-off"></div>A</li>'
            '<li><div class="checkbox checkbox-on"></div>B</li></ul>', 'List',
        )
        soup = BeautifulSoup(body, 'html.parser')
        assert [item['data-checked'] for item in soup.select('ul[data-type=taskList] > li')] == ['false', 'true']

    @pytest.mark.parametrize('encoding', ['utf-8', 'utf-8-sig', 'utf-16-le', 'utf-16-be', 'utf-32-le', 'utf-32-be'])
    def test_decode_unicode_note(self, encoding):
        text = 'Заметка 📌\r\nCafé\r東京'
        prefix = '\ufeff' if encoding.endswith(('-le', '-be')) else ''
        content = (prefix + text).encode(encoding)
        assert NotesImportParserService.decode_note('note.md', content) == 'Заметка 📌\nCafé\n東京'

    @pytest.mark.parametrize(('encoding', 'text'), [
        ('cp1251', 'Привет, мир!'),
        ('cp1251', 'Тест'),
        ('cp1251', 'Привіт, світ!'),
        ('cp1252', 'Café'),
        ('cp1252', 'Résumé – déjà vu'),
        ('cp1252', '“Hello” — it’s a test'),
    ])
    def test_decode_legacy_note(self, encoding, text):
        assert NotesImportParserService.decode_note('note.txt', text.encode(encoding)) == text

    @pytest.mark.parametrize('content', [
        b'\xff', b'\xff\xff\xff', b'\x80\x81\x82', b'\x89PNG\r\n\x1a\n',
        b'\xef\xbb\xbfCaf\xe9', b'\xff\xfeA', b'\xff\xfe\x00\x00A\x00',
        b'\x00\x00\xfe\xff\x00\x11\x00\x00', b'\xfe\xff\x00\x00',
        b'<meta charset="utf-8"><p>Caf\xe9</p>',
    ])
    def test_unreadable_note_has_actionable_error(self, content):
        with pytest.raises(HTTPException) as error:
            NotesImportParserService.decode_note('note.html', content)
        assert error.value.status_code == 422
        assert error.value.detail == 'Cannot read this file. Save it as UTF-8 and try again.'

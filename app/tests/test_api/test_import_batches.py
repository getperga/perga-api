import io
import pytest
import zipfile
from bs4 import BeautifulSoup
from PIL import Image

from app.core.file_storage import LocalFileStorage, StorageError
from app.models.auth import User
from app.models.notes import Note, NotesAttachment, NotesFolder, NotesImport
from app.services.notes_folders_service import NotesFolderService
from app.services.notes_import import NotesImportService
from app.services.notes_import.notes_import_archive_service import NotesImportArchiveService


class TestImportBatches:
    URL = '/api/v1/notes/import/'

    @staticmethod
    def make_zip(entries):
        output = io.BytesIO()
        with zipfile.ZipFile(output, 'w') as archive:
            for path, content in entries.items():
                archive.writestr(path, content)
        return output.getvalue()

    @pytest.fixture
    def storage(self, monkeypatch, tmp_path):
        storage = LocalFileStorage(str(tmp_path))
        monkeypatch.setattr('app.services.notes_import.notes_import_service.get_file_storage', lambda: storage)
        return storage

    def test_missing_image_keeps_notes_folders_and_other_images(self, client, test_db, note, auth_headers, storage):
        image = io.BytesIO()
        Image.new('RGB', (1700, 10)).save(image, 'PNG')
        archive = self.make_zip({'Work/one.md': '![photo](pic.png)', 'Work/pic.png': image.getvalue(),
                                 'Work/two.md': '![missing](missing.png)'})
        response = client.post(self.URL, headers=auth_headers, files=[
            ('files', ('before.txt', b'Before')), ('files', ('work.zip', archive)),
        ])
        assert response.json() == {'imported_count': 3, 'error_count': 1}
        assert test_db.query(Note).count() == 4
        assert 'missing' in test_db.query(Note).filter_by(title='two').one().body
        assert test_db.query(NotesFolder).filter_by(name='Work').count() == 1
        attachment = test_db.query(NotesAttachment).filter_by(is_deleted=False).one()
        assert (storage.root / attachment.storage_key).exists()
        assert (storage.root / attachment.preview_storage_key).exists()
        history = client.get(self.URL, headers=auth_headers).json()
        assert len(history) == 1
        assert history[0]['file_count'] == 2
        assert history[0]['imported_count'] == 3
        assert history[0]['error_count'] == 1
        assert 'Work/two.md' in history[0]['errors'][0]['path']
        assert 'missing.png' in history[0]['errors'][0]['path']

    def test_remote_images_become_links(self, client, auth_headers, test_db):
        response = client.post(self.URL, headers=auth_headers, files=[
            ('files', ('image.md', b'![Map](https://example.org/map.png)')),
            ('files', ('index.html', b'<p>Intro</p><img src="https://example.org/pic.jpg">')),
        ])
        assert response.status_code == 200
        for note in test_db.query(Note):
            soup = BeautifulSoup(note.body, 'html.parser')
            assert not soup.img
            assert soup.a['href'].startswith('https://example.org/')
            assert soup.a.get_text()

    def test_nested_export_and_links(self, client, test_db, auth_headers, storage):
        archive = self.make_zip({
            'Project/index.html': '<ul><li><a href="Plan.md">Plan</a></li></ul>',
            'Project/Plan.md': '[Next](Sub/Next%20step.md) [File](../media/plan.pdf)',
            'Project/Sub/Next step.md': '[Back](../Plan.md)',
            'media/plan.pdf': b'PDF', 'data.csv': 'name,value',
        })
        response = client.post(self.URL, headers=auth_headers, files={
            'files': ('outer.zip', self.make_zip({'Export-Part-1.zip': archive})),
        })
        assert response.json() == {'imported_count': 2, 'error_count': 0}
        plan = test_db.query(Note).filter_by(title='Plan').one()
        step = test_db.query(Note).filter_by(title='Next step').one()
        assert f'/notes/{step.id}/' in plan.body
        assert f'/notes/{plan.id}/' in step.body
        attachment = test_db.query(NotesAttachment).one()
        assert attachment.note_id == plan.id
        assert str(attachment.id) == BeautifulSoup(plan.body, 'html.parser').select('a')[1]['data-attachment-id']

    def test_skip_exported_trash_only_in_recognized_backup(self, client, test_db, auth_headers):
        archive = self.make_zip({'source/': '', 'source/notes.json': '{"activeNotes":[],"trashedNotes":[]}',
                                 'live.txt': 'hello', 'trash/deleted.txt': 'deleted'})
        other = self.make_zip({'trash/real.txt': 'keep', 'index.html': '<p>My home page</p>'})
        response = client.post(self.URL, headers=auth_headers, files=[
            ('files', ('backup.zip', archive)), ('files', ('other.zip', other)),
        ])
        assert response.status_code == 200
        assert {note.title for note in test_db.query(Note)} == {'live', 'real', 'index'}
        assert not test_db.query(NotesFolder).filter_by(name='source').count()

    def test_reject_unsafe_nested_zip(self, client, test_db, test_user, auth_headers):
        NotesFolderService.get_root_folder(test_db, test_user.id)
        inner = self.make_zip({'../bad.md': 'bad'})
        response = client.post(self.URL, headers=auth_headers, files={
            'files': ('outer.zip', self.make_zip({'part.zip': inner})),
        })
        assert response.status_code == 422
        assert not test_db.query(Note).count()

    def test_wiki_references_and_linked_images(self, client, test_db, auth_headers, storage):
        photo = io.BytesIO()
        Image.new('RGB', (8, 6)).save(photo, 'JPEG')
        archive = self.make_zip({
            'Project/first.md': '[[second|Next]] ![[photo.jpg]] `[[second]]` [[missing]] [[ambiguous]]',
            'Project/second.md': '[Photo](../Media/photo.jpg)',
            'Media/photo.jpg': photo.getvalue(), 'a/ambiguous.md': 'one', 'b/ambiguous.md': 'two',
        })
        response = client.post(self.URL, headers=auth_headers, files={'files': ('wiki.zip', archive)})
        assert response.json() == {'imported_count': 4, 'error_count': 0}
        first = test_db.query(Note).filter_by(title='first').one()
        second = test_db.query(Note).filter_by(title='second').one()
        soup = BeautifulSoup(first.body, 'html.parser')
        assert soup.a['href'] == f'/notes/{second.id}/'
        assert soup.a.text == 'Next'
        assert soup.code.text == '[[second]]'
        assert '[[missing]] [[ambiguous]]' in soup.text
        assert soup.img['data-attachment-id']
        assert BeautifulSoup(second.body, 'html.parser').img['data-attachment-id']
        assert test_db.query(NotesAttachment).filter_by(is_deleted=False).count() == 2

    def test_limits_apply_across_archives(self, client, test_db, auth_headers, monkeypatch):
        monkeypatch.setattr(NotesImportArchiveService, 'MAX_ARCHIVE_ENTRIES', 2)
        inner = self.make_zip({'doc.md': 'I', 'doc2.md': 'II'})
        outer = self.make_zip({'part.zip': inner})
        response = client.post(self.URL, headers=auth_headers, files={'files': ('outer.zip', outer)})
        assert response.status_code == 413
        assert not test_db.query(Note).count()

    def test_separate_zip_uploads_share_the_request_limit(self, client, test_db, auth_headers, monkeypatch):
        monkeypatch.setattr(NotesImportArchiveService, 'MAX_ARCHIVE_ENTRIES', 1)
        response = client.post(self.URL, headers=auth_headers, files=[
            ('files', ('first.zip', self.make_zip({'first.md': 'One'}))),
            ('files', ('second.zip', self.make_zip({'second.md': 'Two'}))),
        ])
        assert response.status_code == 413
        assert not test_db.query(Note).count()
        result = test_db.query(NotesImport).one()
        assert result.imported_count == 0
        assert result.errors[0]['path'] == 'second.zip'

    def test_storage_failure_removes_partially_written_file(self, client, test_db, auth_headers, storage, monkeypatch):
        original_put = storage.put

        def fail_after_write(key, stream, content_type):
            original_put(key, stream, content_type)
            raise StorageError('Write failed')

        monkeypatch.setattr(storage, 'put', fail_after_write)
        archive = self.make_zip({'Work/note.md': '[File](plan.pdf)', 'Work/plan.pdf': b'PDF'})
        response = client.post(self.URL, headers=auth_headers, files={'files': ('work.zip', archive)})
        assert response.status_code == 503
        result = test_db.query(NotesImport).one()
        assert result.imported_count == 0
        assert result.error_count == 1
        assert 'Write failed' not in str(result.errors)
        assert not test_db.query(Note).count()
        assert not test_db.query(NotesAttachment).count()
        assert not any(path.is_file() for path in storage.root.rglob('*'))

    def test_broken_later_archive_keeps_earlier_archive(self, client, test_db, auth_headers):
        first = self.make_zip({'Folder/Keep.md': 'Text'})
        response = client.post(self.URL, headers=auth_headers, files=[
            ('files', ('first.zip', first)), ('files', ('broken.zip', b'broken')),
        ])
        assert response.json() == {'imported_count': 1, 'error_count': 1}
        assert test_db.query(Note).one().title == 'Keep'
        assert test_db.query(NotesFolder).filter_by(name='Folder').count() == 1
        assert test_db.query(NotesImport).one().errors[0]['path'] == 'broken.zip'

    def test_unrelated_json_and_personal_index_are_preserved(self, client, test_db, auth_headers):
        archive = self.make_zip({
            'source/notes.json': '{}', 'trash/personal.txt': 'Personal',
            'index.html': '<p>Important</p><a href="trash/personal.txt">Link</a>',
        })
        response = client.post(self.URL, headers=auth_headers, files={'files': ('notes.zip', archive)})
        assert response.json() == {'imported_count': 2, 'error_count': 0}
        assert 'Important' in test_db.query(Note).filter_by(title='index').one().body

    def test_depth_limit(self, client, auth_headers):
        archive = self.make_zip({'note.txt': 'Text'})
        for _ in range(NotesImportArchiveService.MAX_ZIP_DEPTH):
            archive = self.make_zip({'bundle.zip': archive})
        response = client.post(self.URL, headers=auth_headers, files={'files': ('deep.zip', archive)})
        assert response.status_code == 422

    def test_unsupported_files_do_not_leave_folders(self, client, test_db, auth_headers):
        archive = self.make_zip({'empty/': '', 'folder/binary.txt': b'\xff', 'data.csv': 'a,b'})
        response = client.post(self.URL, headers=auth_headers, files={'files': ('empty.zip', archive)})
        assert response.status_code == 400
        assert not test_db.query(NotesFolder).filter(NotesFolder.name.in_(['empty', 'folder'])).count()

    def test_index_with_only_pdf_is_a_note(self, client, test_db, auth_headers, storage):
        archive = self.make_zip({
            'index.html': '<title>Contracts</title><body><a href="contract.pdf">Signed copy</a></body>',
            'contract.pdf': b'PDF', 'Other.txt': 'Hello',
        })
        response = client.post(self.URL, headers=auth_headers, files={'files': ('notes.zip', archive)})
        assert response.json() == {'imported_count': 2, 'error_count': 0}
        note = test_db.query(Note).filter_by(title='Contracts').one()
        assert 'Signed copy' in note.body
        assert test_db.query(NotesAttachment).filter_by(is_deleted=False).one().note_id == note.id

    def test_checkbox_labels_keep_markup(self, client, test_db, auth_headers):
        body = '<ul><li><span class="checkbox-on">Call <b>Ann</b></span></li>' \
               '<li><div class="checkbox-off">Email Bob</div></li></ul>'
        response = client.post(self.URL, headers=auth_headers, files={'files': ('list.html', body)})
        assert response.json() == {'imported_count': 1, 'error_count': 0}
        items = BeautifulSoup(test_db.query(Note).one().body, 'html.parser').select('li')
        assert [(item['data-checked'], item.text) for item in items] == [('true', 'Call Ann'), ('false', 'Email Bob')]
        assert items[0].b.text == 'Ann'

    def test_thumbnail_and_original_are_both_retained(self, client, test_db, auth_headers, storage):
        image = io.BytesIO()
        Image.new('RGB', (8, 6)).save(image, 'PNG')
        archive = self.make_zip({
            'photo.md': '[![Photo](thumb.png)](full.png)',
            'thumb.png': image.getvalue(), 'full.png': image.getvalue(),
        })
        response = client.post(self.URL, headers=auth_headers, files={'files': ('photos.zip', archive)})
        assert response.json() == {'imported_count': 1, 'error_count': 0}
        images = BeautifulSoup(test_db.query(Note).one().body, 'html.parser').select('img')
        attachments = test_db.query(NotesAttachment).filter_by(is_deleted=False).all()
        assert len(attachments) == 2
        assert images[0]['alt'] == 'Photo'
        assert {image['data-attachment-id'] for image in images} == {str(item.id) for item in attachments}

    def test_links_across_export_parts(self, client, test_db, auth_headers):
        archive = self.make_zip({
            'one.zip': self.make_zip({'Docs/First.md': '[Second](Second.md#topic)'}),
            'two.zip': self.make_zip({'Docs/Second.md': '[[First]]'}),
        })
        response = client.post(self.URL, headers=auth_headers, files={'files': ('bundle.zip', archive)})
        assert response.json() == {'imported_count': 2, 'error_count': 0}
        first = test_db.query(Note).filter_by(title='First').one()
        second = test_db.query(Note).filter_by(title='Second').one()
        assert first.folder_id == second.folder_id
        assert f'/notes/{second.id}/#topic' in first.body
        assert f'/notes/{first.id}/' in second.body

    def test_wiki_dotted_names_and_markdown_extensions(self, client, test_db, auth_headers):
        archive = self.make_zip({
            'Notes.md': '[[Project.v2]] [[Other]] [[Both]] [[Both.md]]',
            'Project.v2.md': 'A', 'Folder/Other.markdown': 'B', 'Both.md': 'C', 'Both.markdown': 'D',
        })
        response = client.post(self.URL, headers=auth_headers, files={'files': ('notes.zip', archive)})
        assert response.json() == {'imported_count': 5, 'error_count': 0}
        note = test_db.query(Note).filter_by(title='Notes').one()
        soup = BeautifulSoup(note.body, 'html.parser')
        assert [link.text for link in soup.select('a')] == ['Project.v2', 'Other', 'Both.md']
        assert all(link['href'].startswith('/notes/') for link in soup.select('a'))
        assert '[[Both]]' in soup.text

    def test_skipped_file_creates_no_folder_in_successful_batch(self, client, test_db, auth_headers):
        archive = self.make_zip({'good.md': 'Hello', 'drafts/sub/bad.txt': b'\xff'})
        response = client.post(self.URL, headers=auth_headers, files={'files': ('notes.zip', archive)})
        assert response.json() == {'imported_count': 1, 'error_count': 1}
        assert not test_db.query(NotesFolder).filter(NotesFolder.name.in_(['drafts', 'sub'])).count()

    def test_duplicate_paths_resolve_only_inside_own_part(self, client, test_db, auth_headers):
        archive = self.make_zip({
            'one.zip': self.make_zip({'A.md': '[[Target]]', 'Target.md': '# One'}),
            'two.zip': self.make_zip({'B.md': '[[Target]]', 'Target.md': '# Two'}),
            'three.zip': self.make_zip({'C.md': '[[Target]]'}),
        })
        response = client.post(self.URL, headers=auth_headers, files={'files': ('bundle.zip', archive)})
        assert response.json() == {'imported_count': 5, 'error_count': 0}
        notes_by_title = {note.title: note for note in test_db.query(Note)}
        assert f'/notes/{notes_by_title["One"].id}/' in notes_by_title['A'].body
        assert f'/notes/{notes_by_title["Two"].id}/' in notes_by_title['B'].body
        assert '[[Target]]' in notes_by_title['C'].body

    def test_attachment_from_another_export_part(self, client, test_db, auth_headers, storage):
        archive = self.make_zip({
            'one.zip': self.make_zip({'Docs/First.md': '[File](../media/file.pdf)'}),
            'two.zip': self.make_zip({'media/file.pdf': b'PDF'}),
        })
        response = client.post(self.URL, headers=auth_headers, files={'files': ('bundle.zip', archive)})
        assert response.json() == {'imported_count': 1, 'error_count': 0}
        attachment = test_db.query(NotesAttachment).filter_by(is_deleted=False).one()
        assert attachment.note_id == test_db.query(Note).one().id
        assert (storage.root / attachment.storage_key).read_bytes() == b'PDF'

    def test_import_history_includes_failures_and_is_private(self, client, test_db, test_user, auth_headers):
        response = client.post(self.URL, headers=auth_headers, files={'files': ('bad.txt', b'\xff')})
        assert response.status_code == 400
        failed = test_db.query(NotesImport).one()
        assert failed.imported_count == 0
        assert failed.error_count == 1
        assert 'UTF-8' in failed.errors[0]['message']
        assert client.get(self.URL).status_code in (401, 403)
        response = client.post(self.URL, headers=auth_headers, files={'files': ('ok.md', b'Hello')})
        assert response.json() == {'imported_count': 1, 'error_count': 0}
        latest, = client.get(self.URL, headers=auth_headers, params={'limit': 1}).json()
        assert latest['filename'] == 'ok.md'
        assert latest['created_dt']
        previous, = client.get(self.URL, headers=auth_headers, params={'before_id': latest['id']}).json()
        assert previous['id'] == failed.id
        assert previous['filename'] == 'bad.txt'
        assert failed.user_id == test_user.id
        other = User(username='another', email='another@example.com')
        test_db.add(other)
        test_db.flush()
        test_db.add(NotesImport(user_id=other.id, filename='private.md', file_count=1,
                                imported_count=1, error_count=0, errors=[]))
        test_db.commit()
        assert client.get(self.URL, headers=auth_headers).json() == [latest, previous]

    def test_invalid_attachment_keeps_other_files_and_links(self, client, test_db, auth_headers, storage):
        archive = self.make_zip({
            'Main.md': '[File](ok.pdf) ![Photo](bad.png) [Other](Other.md) [Plan](missing.pdf)',
            'bad.png': b'bad image', 'ok.pdf': b'PDF', 'Other.md': 'Body',
        })
        response = client.post(self.URL, headers=auth_headers, files={'files': ('work.zip', archive)})
        assert response.json() == {'imported_count': 2, 'error_count': 2}
        main = test_db.query(Note).filter_by(title='Main').one()
        other = test_db.query(Note).filter_by(title='Other').one()
        assert f'/notes/{other.id}/' in main.body
        assert 'Photo' in main.body and 'Plan' in main.body
        assert '<img' not in main.body
        assert test_db.query(NotesAttachment).filter_by(is_deleted=False).one().note_id == main.id

    def test_mixed_files_keep_valid_notes_and_bound_details(self, client, auth_headers, monkeypatch):
        monkeypatch.setattr(NotesImportService, 'MAX_ERROR_DETAILS', 2)
        response = client.post(self.URL, headers=auth_headers, files=[
            ('files', ('first.md', b'First')), ('files', ('broken.md', b'\xff')),
            ('files', ('invalid.txt', b'\x00')), ('files', ('data.csv', b'data')), ('files', ('last.txt', b'Last')),
        ])
        assert response.json() == {'imported_count': 2, 'error_count': 3}
        result, = client.get(self.URL, headers=auth_headers).json()
        assert result['error_count'] == 3
        assert [error['path'] for error in result['errors']] == ['broken.md', 'invalid.txt']

    def test_invalid_note_after_upload_only_cleans_its_own_files(self, client, test_db, auth_headers, storage):
        archive = self.make_zip({
            'good.md': '[Keep](good.pdf)', 'good.pdf': b'keep',
            'Bad/note.html': '<a href="bad.pdf">Bad</a><a data-attachment-id="invalid">Invalid</a>',
            'Bad/bad.pdf': b'remove', 'Next.md': '[Saved](good.md)',
        })
        response = client.post(self.URL, headers=auth_headers, files={'files': ('notes.zip', archive)})
        assert response.json() == {'imported_count': 2, 'error_count': 1}
        assert not test_db.query(NotesFolder).filter_by(name='Bad').count()
        assert test_db.query(NotesAttachment).one().original_filename == 'good.pdf'
        assert [path.read_bytes() for path in storage.root.rglob('*') if path.is_file()] == [b'keep']

    def test_unsafe_archive_aborts_whole_request_and_records_failure(self, client, test_db, auth_headers, storage):
        first = self.make_zip({'Folder/note.md': '[File](plan.pdf)', 'Folder/plan.pdf': b'PDF'})
        unsafe = self.make_zip({'../bad.md': 'Unsafe'})
        response = client.post(self.URL, headers=auth_headers, files=[
            ('files', ('first.zip', first)), ('files', ('unsafe.zip', unsafe)),
        ])
        assert response.status_code == 422
        assert not test_db.query(Note).count()
        assert not test_db.query(NotesFolder).filter_by(name='Folder').count()
        assert not test_db.query(NotesAttachment).count()
        assert not any(path.is_file() for path in storage.root.rglob('*'))
        history, = client.get(self.URL, headers=auth_headers).json()
        assert history['imported_count'] == 0
        assert history['errors'][0]['path'] == 'unsafe.zip'

    def test_duplicates_across_formats_and_folders(self, client, auth_headers, test_db, test_user, note):
        destination = NotesFolderService.get_root_folder(test_db, test_user.id)
        folder = NotesFolder(name='Destination', parent_id=destination.id, user_id=test_user.id)
        test_db.add(folder)
        test_db.commit()
        original = (note.id, note.folder_id, note.updated_dt, note.is_pinned)
        response = client.post(self.URL, headers=auth_headers, params={'folder_id': folder.id}, files=[
            ('files', ('copy.md', '# Collected material\nOriginal')),
            ('files', ('Book.txt', 'Chapter')),
            ('files', ('other.html', '<h1>Book</h1><p onclick="x()">Chapter</p>')),
            ('files', ('Book.md', '**Chapter**')),
            ('files', ('Another.txt', 'Chapter')),
        ])
        assert response.json() == {'imported_count': 3, 'error_count': 2}
        history, = client.get(self.URL, headers=auth_headers).json()
        assert history['errors'] == [
            {'path': 'copy.md', 'message': 'Duplicate note'},
            {'path': 'other.html', 'message': 'Duplicate note'},
        ]
        assert test_db.query(Note).filter_by(folder_id=folder.id).count() == 3
        test_db.refresh(note)
        assert (note.id, note.folder_id, note.updated_dt, note.is_pinned) == original

    @pytest.mark.parametrize('location', ['deleted', 'trash', 'nested_trash', 'deleted_parent'])
    def test_excludes_unavailable_notes_from_duplicates(self, client, auth_headers, test_db, test_user, note, location):
        if location == 'deleted':
            note.mark_as_deleted()
        elif location == 'trash':
            note.folder_id = NotesFolderService.get_trash_folder(test_db, test_user.id).id
        else:
            parent_id = note.folder_id
            if location == 'nested_trash':
                parent_id = NotesFolderService.get_trash_folder(test_db, test_user.id).id
            parent = NotesFolder(name='Parent', user_id=test_user.id, parent_id=parent_id)
            if location == 'deleted_parent':
                parent.mark_as_deleted()
            test_db.add(parent)
            test_db.flush()
            note.folder_id = parent.id
        test_db.commit()
        response = client.post(self.URL, headers=auth_headers, files={
            'files': ('copy.md', '# Collected material\nOriginal'),
        })
        assert response.json() == {'imported_count': 1, 'error_count': 0}

    def test_duplicate_only_records_error_without_creating_folder(self, client, auth_headers, test_db):
        files = {'files': ('Book.txt', 'Chapter')}
        assert client.post(self.URL, headers=auth_headers, files=files).status_code == 200
        assert client.post(self.URL, headers=auth_headers, files=files).status_code == 400
        archive = self.make_zip({'New/Book.md': 'Chapter'})
        response = client.post(self.URL, headers=auth_headers, files={'files': ('backup.zip', archive)})
        assert response.status_code == 400
        latest, previous, first = client.get(self.URL, headers=auth_headers).json()
        assert first['imported_count'] == 1
        for result, path in [(latest, 'New/Book.md'), (previous, 'Book.txt')]:
            assert result['imported_count'] == 0
            assert result['error_count'] == 1
            assert result['errors'] == [{'path': path, 'message': 'Duplicate note'}]
        assert test_db.query(Note).count() == 1
        assert not test_db.query(NotesFolder).filter_by(name='New').count()

    def test_repeated_archive_preserves_links_to_duplicates(self, client, test_db, auth_headers):
        entries = {'A.md': '[See B](B.md#topic)', 'B.md': '[[A]]', 'Copy/A.md': '[See B](../B.md#topic)'}
        first = client.post(self.URL, headers=auth_headers, files={'files': ('one.zip', self.make_zip(entries))})
        assert first.json() == {'imported_count': 2, 'error_count': 1}
        target = test_db.query(Note).filter_by(title='A').one()
        original = target.body
        entries['New.md'] = '[Copy](Copy/A.md)'
        second = client.post(self.URL, headers=auth_headers, files={'files': ('two.zip', self.make_zip(entries))})
        assert second.json() == {'imported_count': 1, 'error_count': 3}
        assert f'/notes/{target.id}/' in test_db.query(Note).filter_by(title='New').one().body
        assert target.body == original
        assert not test_db.query(NotesFolder).filter_by(name='Copy').count()

    def test_same_label_different_link_targets(self, client, test_db, auth_headers):
        archive = self.make_zip({
            'one/Index.md': '[Go](Page.md)', 'one/Page.md': 'First',
            'two/Index.md': '[Go](Page.md)', 'two/Page.md': 'Second',
        })
        response = client.post(self.URL, headers=auth_headers, files={'files': ('bundle.zip', archive)})
        assert response.json() == {'imported_count': 4, 'error_count': 0}
        assert len({note.body for note in test_db.query(Note).filter_by(title='Index')}) == 2
        repeated = client.post(self.URL, headers=auth_headers, files={'files': ('bundle.zip', archive)})
        assert repeated.status_code == 400
        assert client.get(self.URL, headers=auth_headers).json()[0]['error_count'] == 4

    def test_failed_attachment_does_not_duplicate_saved_text(self, client, test_db, auth_headers):
        archive = self.make_zip({'Folder/Page.md': '![Map](missing.png)'})
        files = {'files': ('notes.zip', archive)}
        first = client.post(self.URL, headers=auth_headers, files=files)
        assert first.json() == {'imported_count': 1, 'error_count': 1}
        assert client.post(self.URL, headers=auth_headers, files=files).status_code == 400
        latest = client.get(self.URL, headers=auth_headers).json()[0]
        assert latest['error_count'] == 2
        assert latest['errors'][-1] == {'path': 'Folder/Page.md', 'message': 'Duplicate note'}
        assert test_db.query(Note).count() == 1
        assert test_db.query(NotesFolder).filter_by(name='Folder').count() == 1

    def test_malformed_attachment_in_duplicate_candidate_keeps_valid_notes(self, client, auth_headers):
        archive = self.make_zip({'Page.md': '![Map](../outside.png)', 'Other/Page.md': 'Valid'})
        result = client.post(self.URL, headers=auth_headers, files={'files': ('notes.zip', archive)})
        assert result.json() == {'imported_count': 1, 'error_count': 1}

    def test_duplicate_attachments_compare_bytes(self, client, test_db, auth_headers, storage, monkeypatch):
        image = io.BytesIO()
        Image.new('RGB', (1700, 10)).save(image, 'PNG')
        entries = {'Page.md': '![Map](map.png) [File](a.pdf)', 'map.png': image.getvalue(), 'a.pdf': b'first'}
        first = client.post(self.URL, headers=auth_headers, files={'files': ('one.zip', self.make_zip(entries))})
        assert first.json() == {'imported_count': 1, 'error_count': 0}
        entries['Page.md'] = '![Map](map.png) [File](b.pdf)'
        entries['b.pdf'] = entries.pop('a.pdf')
        with monkeypatch.context() as patch:
            patch.setattr(storage, 'put', lambda *_: pytest.fail('Duplicate file uploaded'))
            second = client.post(self.URL, headers=auth_headers, files={'files': ('two.zip', self.make_zip(entries))})
        assert second.status_code == 400
        assert client.get(self.URL, headers=auth_headers).json()[0]['errors'] == [
            {'path': 'Page.md', 'message': 'Duplicate note'},
        ]
        assert test_db.query(NotesAttachment).count() == 2
        entries['b.pdf'] = b'other'
        third = client.post(self.URL, headers=auth_headers, files={'files': ('three.zip', self.make_zip(entries))})
        assert third.json() == {'imported_count': 1, 'error_count': 0}
        assert test_db.query(Note).count() == 2

    def test_partial_duplicate_cleans_only_new_files(self, client, test_db, auth_headers, storage):
        archive = self.make_zip({'Page.md': '[File](keep.pdf) ![Photo](missing.jpg)', 'keep.pdf': b'file'})
        files = {'files': ('partial.zip', archive)}
        first = client.post(self.URL, headers=auth_headers, files=files)
        assert first.json() == {'imported_count': 1, 'error_count': 1}
        original_key = test_db.query(NotesAttachment).one().storage_key
        repeated = client.post(self.URL, headers=auth_headers, files=files)
        assert repeated.status_code == 400
        latest = client.get(self.URL, headers=auth_headers).json()[0]
        assert latest['errors'][-1] == {'path': 'Page.md', 'message': 'Duplicate note'}
        assert test_db.query(Note).count() == 1
        assert test_db.query(NotesAttachment).one().storage_key == original_key
        assert [path for path in storage.root.rglob('*') if path.is_file()] == [storage.root / original_key]

    def test_mixed_encodings_preserve_links_and_duplicate_detection(self, client, auth_headers, test_db):
        archive = self.make_zip({
            'Folder/First.md': '# План\n[Далее](Second.html)'.encode('utf-32'),
            'Folder/Second.html': '<meta charset="koi8-r"><h1>Идеи</h1><p>Книга</p>'.encode('koi8-r'),
            'Folder/Copy.md': '# Дневник\nЗапись'.encode('utf-16'),
            'Folder/Broken.txt': b'\xff\xfeA',
            'Folder/Coffee.txt': 'Café'.encode('cp1252'),
        })
        response = client.post(self.URL, headers=auth_headers, files=[
            ('files', ('Diary.md', '# Дневник\r\nЗапись'.encode('cp1251'))),
            ('files', ('notes.zip', archive)),
        ])
        assert response.json() == {'imported_count': 4, 'error_count': 2}
        notes_by_title = {note.title: note for note in test_db.query(Note)}
        assert notes_by_title['Дневник'].body == '<p>Запись</p>'
        assert notes_by_title['Coffee'].body == '<p>Café</p>'
        assert notes_by_title['Идеи'].body == '<p>Книга</p>'
        assert f'/notes/{notes_by_title["Идеи"].id}/' in notes_by_title['План'].body
        history, = client.get(self.URL, headers=auth_headers).json()
        assert {error['path']: error['message'] for error in history['errors']} == {
            'Folder/Copy.md': 'Duplicate note',
            'Folder/Broken.txt': 'Cannot read this file. Save it as UTF-8 and try again.',
        }

    def test_ambiguous_short_cyrillic_is_not_saved_as_western_text(self, client, test_db, auth_headers):
        archive = self.make_zip({
            'Work.md': '# Work\nДа'.encode('cp1251'),
            'Short.html': '<html><body>Я и ты</body></html>'.encode('cp1251'),
            'Known.html': '<meta charset="windows-1251"><p>Да</p>'.encode('cp1251'),
        })
        result = client.post(self.URL, headers=auth_headers, files={'files': ('notes.zip', archive)})
        assert result.json() == {'imported_count': 1, 'error_count': 2}
        assert test_db.query(Note).one().body == '<p>Да</p>'
        history, = client.get(self.URL, headers=auth_headers).json()
        assert {error['path'] for error in history['errors']} == {'Work.md', 'Short.html'}
        assert all('UTF-8' in error['message'] for error in history['errors'])

    def test_same_title_cycle_preserves_both_notes_on_replay(self, client, test_db, auth_headers):
        archive = self.make_zip({'A.md': '# Index\n[Go](B.md)', 'B.md': '# Index\n[Go](A.md)'})
        files = {'files': ('cycle.zip', archive)}
        first = client.post(self.URL, headers=auth_headers, files=files)
        assert first.json() == {'imported_count': 2, 'error_count': 0}
        left, right = test_db.query(Note).all()
        assert f'/notes/{right.id}/' in left.body
        assert f'/notes/{left.id}/' in right.body
        assert client.post(self.URL, headers=auth_headers, files=files).status_code == 400
        assert test_db.query(Note).count() == 2

    def test_missing_image_with_forward_link_on_replay(self, client, test_db, auth_headers):
        archive = self.make_zip({'Report.md': '[Plan](Plan.md) ![Photo](missing.png)', 'Plan.md': 'Buy milk'})
        files = {'files': ('partial.zip', archive)}
        first = client.post(self.URL, headers=auth_headers, files=files)
        assert first.json() == {'imported_count': 2, 'error_count': 1}
        assert client.post(self.URL, headers=auth_headers, files=files).status_code == 400
        history = client.get(self.URL, headers=auth_headers).json()[0]
        assert history['error_count'] == 3
        assert sum(error['message'] == 'Duplicate note' for error in history['errors']) == 2
        plan = test_db.query(Note).filter_by(title='Plan').one()
        report = test_db.query(Note).filter_by(title='Report').one()
        assert f'/notes/{plan.id}/' in report.body and 'Photo' in report.body

    def test_self_link_is_not_a_match_for_a_two_note_cycle(self, client, test_db, auth_headers):
        single = self.make_zip({'Index.md': '[Go](Index.md)'})
        first = client.post(self.URL, headers=auth_headers, files={'files': ('single.zip', single)})
        assert first.json() == {'imported_count': 1, 'error_count': 0}
        original = test_db.query(Note).one()
        cycle = self.make_zip({'A.md': '# Index\n[Go](B.md)', 'B.md': '# Index\n[Go](A.md)'})
        files = {'files': ('cycle.zip', cycle)}
        result = client.post(self.URL, headers=auth_headers, files=files)
        assert result.json() == {'imported_count': 2, 'error_count': 0}
        assert client.post(self.URL, headers=auth_headers, files=files).status_code == 400
        assert test_db.query(Note).count() == 3
        assert f'/notes/{original.id}/' in original.body

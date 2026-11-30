import asyncio
import logging

from app.core.file_storage import StorageError
from app.main import storage_error_handler
from app.services.notes_attachments_service import NotesAttachmentsService


PRIVATE_STORAGE_DETAILS = '/private/customer-note?token=storage-secret'


def test_storage_error_response_and_log_omit_exception_details(caplog):
    try:
        raise OSError(PRIVATE_STORAGE_DETAILS)
    except OSError as cause:
        error = StorageError('Cannot read attachment')
        error.__cause__ = cause

    with caplog.at_level(logging.ERROR):
        response = asyncio.run(storage_error_handler(None, error))

    assert response.status_code == 503
    assert PRIVATE_STORAGE_DETAILS not in response.body.decode()
    assert 'Attachment storage operation failed' in caplog.text
    assert PRIVATE_STORAGE_DETAILS not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)


def test_preview_failure_log_omits_storage_exception(caplog):
    class FailingStorageStream:
        def read(self, size):
            raise OSError(PRIVATE_STORAGE_DETAILS)

        def seek(self, offset):
            pass

    with caplog.at_level(logging.WARNING):
        result = NotesAttachmentsService.generate_preview_image(FailingStorageStream())

    assert result is None
    assert 'Cannot generate attachment preview' in caplog.text
    assert PRIVATE_STORAGE_DETAILS not in caplog.text
    assert all(record.exc_info is None for record in caplog.records)

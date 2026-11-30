import asyncio
import json
import pytest

from app.core.middlewares import attachment_upload_limit


def run_upload(monkeypatch, path, chunks, headers=(), method='POST'):
    """ Exercises the ASGI boundary without a multipart parser or database. """
    monkeypatch.setattr(attachment_upload_limit, 'IMPORT_SIZE_LIMIT', 8)
    monkeypatch.setattr(attachment_upload_limit, 'MULTIPART_OVERHEAD_BYTES', 2)
    monkeypatch.setattr(attachment_upload_limit, 'READ_CHUNK_SIZE_BYTES', 3)
    monkeypatch.setattr(attachment_upload_limit, 'SPOOL_MEMORY_LIMIT_BYTES', 4)
    requests = [
        {'type': 'http.request', 'body': chunk, 'more_body': index < len(chunks) - 1}
        for index, chunk in enumerate(chunks)
    ]
    output = []
    received = bytearray()
    called = []

    async def receive():
        if not requests:
            return {'type': 'http.disconnect'}
        return requests.pop(0)

    async def send(message):
        output.append(message)

    async def app(scope, receive, send):
        called.append(True)
        while True:
            message = await receive()
            if message['type'] == 'http.disconnect':
                return
            received.extend(message['body'])
            if not message.get('more_body', False):
                break
        await send({'type': 'http.response.start', 'status': 204, 'headers': []})

    scope = {'type': 'http', 'path': path, 'method': method, 'headers': list(headers)}
    asyncio.run(attachment_upload_limit.AttachmentUploadLimitMiddleware(app)(scope, receive, send))
    return output, bytes(received), called, requests


@pytest.mark.parametrize('path', ['/api/v1/notes/import', '/api/v1/notes/import/'])
@pytest.mark.parametrize('headers', [(), ((b'content-length', b'1'),), ((b'content-length', b'invalid'),)])
def test_import_rejects_oversized_stream_before_parser(monkeypatch, path, headers):
    output, received, called, _ = run_upload(monkeypatch, path, [b'12345', b'678901'], headers)
    assert output[0]['status'] == 413
    assert 'Import request is too large' == json.loads(output[1]['body'])['detail']
    assert received == b''
    assert not called


def test_import_rejects_declared_size_without_reading_body(monkeypatch):
    output, _, called, pending = run_upload(
        monkeypatch, '/api/v1/notes/import/', [b'not read'], ((b'content-length', b'11'),),
    )
    assert output[0]['status'] == 413
    assert not called
    assert len(pending) == 1


@pytest.mark.parametrize('chunks', [[b''], [b'12345', b'67890']])
def test_import_replays_allowed_body_through_spooled_file(monkeypatch, chunks):
    output, received, called, _ = run_upload(monkeypatch, '/api/v1/notes/import/', chunks)
    assert output[0]['status'] == 204
    assert received == b''.join(chunks)
    assert called


def test_attachment_keeps_its_own_limit(monkeypatch):
    monkeypatch.setattr(attachment_upload_limit.settings, 'ATTACHMENTS_MAX_FILE_SIZE_MB', 1)
    output, received, called, _ = run_upload(
        monkeypatch, '/api/v1/notes/1/attachments/', [b'12345678901'],
    )
    assert output[0]['status'] == 204
    assert received == b'12345678901'
    assert called


def test_attachment_rejects_large_declared_body(monkeypatch):
    monkeypatch.setattr(attachment_upload_limit.settings, 'ATTACHMENTS_MAX_FILE_SIZE_MB', 1)
    output, _, called, pending = run_upload(
        monkeypatch,
        '/api/v1/notes/1/attachments/',
        [b'not read'],
        ((b'content-length', b'2000000'),),
    )
    assert output[0]['status'] == 413
    assert json.loads(output[1]['body'])['detail'] == 'Attachment request is too large'
    assert not called
    assert len(pending) == 1


@pytest.mark.parametrize('path,method', [
    ('/api/v1/notes/', 'POST'),
    ('/api/v1/notes/import/', 'GET'),
])
def test_other_routes_are_forwarded(monkeypatch, path, method):
    output, received, _, _ = run_upload(monkeypatch, path, [b'12345678901'], method=method)
    assert output[0]['status'] == 204
    assert received == b'12345678901'

from __future__ import annotations

import io
import tempfile
import typing

import pytest

import httpx


def echo_request_content(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, content=request.content)


@pytest.mark.parametrize(("value,output"), (("abc", b"abc"), (b"abc", b"abc")))
def test_multipart(value, output):
    client = httpx.Client(transport=httpx.MockTransport(echo_request_content))

    # Test with a single-value 'data' argument, and a plain file 'files' argument.
    data = {"text": value}
    files = {"file": io.BytesIO(b"<file content>")}
    response = client.post("http://127.0.0.1:8000/", data=data, files=files)
    boundary = response.request.headers["Content-Type"].split("boundary=")[-1]
    boundary_bytes = boundary.encode("ascii")

    assert response.status_code == 200
    assert response.content == b"".join(
        [
            b"--" + boundary_bytes + b"\r\n",
            b'Content-Disposition: form-data; name="text"\r\n',
            b"\r\n",
            b"abc\r\n",
            b"--" + boundary_bytes + b"\r\n",
            b'Content-Disposition: form-data; name="file"; filename="upload"\r\n',
            b"Content-Type: application/octet-stream\r\n",
            b"\r\n",
            b"<file content>\r\n",
            b"--" + boundary_bytes + b"--\r\n",
        ]
    )


@pytest.mark.parametrize(
    "header",
    [
        "multipart/form-data; boundary=+++; charset=utf-8",
        "multipart/form-data; charset=utf-8; boundary=+++",
        "multipart/form-data; boundary=+++",
        "multipart/form-data; boundary=+++ ;",
        'multipart/form-data; boundary="+++"; charset=utf-8',
        'multipart/form-data; charset=utf-8; boundary="+++"',
        'multipart/form-data; boundary="+++"',
        'multipart/form-data; boundary="+++" ;',
    ],
)
def test_multipart_explicit_boundary(header: str) -> None:
    client = httpx.Client(transport=httpx.MockTransport(echo_request_content))

    files = {"file": io.BytesIO(b"<file content>")}
    headers = {"content-type": header}
    response = client.post("http://127.0.0.1:8000/", files=files, headers=headers)
    boundary_bytes = b"+++"

    assert response.status_code == 200
    assert response.request.headers["Content-Type"] == header
    assert response.content == b"".join(
        [
            b"--" + boundary_bytes + b"\r\n",
            b'Content-Disposition: form-data; name="file"; filename="upload"\r\n',
            b"Content-Type: application/octet-stream\r\n",
            b"\r\n",
            b"<file content>\r\n",
            b"--" + boundary_bytes + b"--\r\n",
        ]
    )


@pytest.mark.parametrize(
    "header",
    [
        "multipart/form-data; charset=utf-8",
        "multipart/form-data; charset=utf-8; ",
    ],
)
def test_multipart_header_without_boundary(header: str) -> None:
    client = httpx.Client(transport=httpx.MockTransport(echo_request_content))

    files = {"file": io.BytesIO(b"<file content>")}
    headers = {"content-type": header}
    response = client.post("http://127.0.0.1:8000/", files=files, headers=headers)

    assert response.status_code == 200
    assert response.request.headers["Content-Type"] == header


@pytest.mark.parametrize(("key"), (b"abc", 1, 2.3, None))
def test_multipart_invalid_key(key):
    client = httpx.Client(transport=httpx.MockTransport(echo_request_content))

    data = {key: "abc"}
    files = {"file": io.BytesIO(b"<file content>")}
    with pytest.raises(TypeError) as e:
        client.post(
            "http://127.0.0.1:8000/",
            data=data,
            files=files,
        )
    assert "Invalid type for name" in str(e.value)
    assert repr(key) in str(e.value)


@pytest.mark.parametrize(("value"), (object(), {"key": "value"}))
def test_multipart_invalid_value(value):
    client = httpx.Client(transport=httpx.MockTransport(echo_request_content))

    data = {"text": value}
    files = {"file": io.BytesIO(b"<file content>")}
    with pytest.raises(TypeError) as e:
        client.post("http://127.0.0.1:8000/", data=data, files=files)
    assert "Invalid type for value" in str(e.value)


def test_multipart_file_tuple():
    client = httpx.Client(transport=httpx.MockTransport(echo_request_content))

    # Test with a list of values 'data' argument,
    #     and a tuple style 'files' argument.
    data = {"text": ["abc"]}
    files = {"file": ("name.txt", io.BytesIO(b"<file content>"))}
    response = client.post("http://127.0.0.1:8000/", data=data, files=files)
    boundary = response.request.headers["Content-Type"].split("boundary=")[-1]
    boundary_bytes = boundary.encode("ascii")

    assert response.status_code == 200
    assert response.content == b"".join(
        [
            b"--" + boundary_bytes + b"\r\n",
            b'Content-Disposition: form-data; name="text"\r\n',
            b"\r\n",
            b"abc\r\n",
            b"--" + boundary_bytes + b"\r\n",
            b'Content-Disposition: form-data; name="file"; filename="name.txt"\r\n',
            b"Content-Type: text/plain\r\n",
            b"\r\n",
            b"<file content>\r\n",
            b"--" + boundary_bytes + b"--\r\n",
        ]
    )


@pytest.mark.parametrize("file_content_type", [None, "text/plain"])
def test_multipart_file_tuple_headers(file_content_type: str | None) -> None:
    file_name = "test.txt"
    file_content = io.BytesIO(b"<file content>")
    file_headers = {"Expires": "0"}

    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    files = {"file": (file_name, file_content, file_content_type, file_headers)}

    request = httpx.Request("POST", url, headers=headers, files=files)
    request.read()

    assert request.headers == {
        "Host": "www.example.com",
        "Content-Type": "multipart/form-data; boundary=BOUNDARY",
        "Content-Length": str(len(request.content)),
    }
    assert request.content == (
        f'--BOUNDARY\r\nContent-Disposition: form-data; name="file"; '
        f'filename="{file_name}"\r\nExpires: 0\r\nContent-Type: '
        f"text/plain\r\n\r\n<file content>\r\n--BOUNDARY--\r\n"
        "".encode("ascii")
    )


def test_multipart_headers_include_content_type() -> None:
    """
    Content-Type from 4th tuple parameter (headers) should
    override the 3rd parameter (content_type)
    """
    file_name = "test.txt"
    file_content = io.BytesIO(b"<file content>")
    file_content_type = "text/plain"
    file_headers = {"Content-Type": "image/png"}

    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    files = {"file": (file_name, file_content, file_content_type, file_headers)}

    request = httpx.Request("POST", url, headers=headers, files=files)
    request.read()

    assert request.headers == {
        "Host": "www.example.com",
        "Content-Type": "multipart/form-data; boundary=BOUNDARY",
        "Content-Length": str(len(request.content)),
    }
    assert request.content == (
        f'--BOUNDARY\r\nContent-Disposition: form-data; name="file"; '
        f'filename="{file_name}"\r\nContent-Type: '
        f"image/png\r\n\r\n<file content>\r\n--BOUNDARY--\r\n"
        "".encode("ascii")
    )


def test_multipart_encode(tmp_path: typing.Any) -> None:
    path = str(tmp_path / "name.txt")
    with open(path, "wb") as f:
        f.write(b"<file content>")

    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    data = {
        "a": "1",
        "b": b"C",
        "c": ["11", "22", "33"],
        "d": "",
        "e": True,
        "f": "",
    }
    with open(path, "rb") as input_file:
        files = {"file": ("name.txt", input_file)}

        request = httpx.Request("POST", url, headers=headers, data=data, files=files)
        request.read()

        assert request.headers == {
            "Host": "www.example.com",
            "Content-Type": "multipart/form-data; boundary=BOUNDARY",
            "Content-Length": str(len(request.content)),
        }
        assert request.content == (
            '--BOUNDARY\r\nContent-Disposition: form-data; name="a"\r\n\r\n1\r\n'
            '--BOUNDARY\r\nContent-Disposition: form-data; name="b"\r\n\r\nC\r\n'
            '--BOUNDARY\r\nContent-Disposition: form-data; name="c"\r\n\r\n11\r\n'
            '--BOUNDARY\r\nContent-Disposition: form-data; name="c"\r\n\r\n22\r\n'
            '--BOUNDARY\r\nContent-Disposition: form-data; name="c"\r\n\r\n33\r\n'
            '--BOUNDARY\r\nContent-Disposition: form-data; name="d"\r\n\r\n\r\n'
            '--BOUNDARY\r\nContent-Disposition: form-data; name="e"\r\n\r\ntrue\r\n'
            '--BOUNDARY\r\nContent-Disposition: form-data; name="f"\r\n\r\n\r\n'
            '--BOUNDARY\r\nContent-Disposition: form-data; name="file";'
            ' filename="name.txt"\r\n'
            "Content-Type: text/plain\r\n\r\n<file content>\r\n"
            "--BOUNDARY--\r\n"
            "".encode("ascii")
        )


def test_multipart_encode_unicode_file_contents() -> None:
    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    files = {"file": ("name.txt", b"<bytes content>")}

    request = httpx.Request("POST", url, headers=headers, files=files)
    request.read()

    assert request.headers == {
        "Host": "www.example.com",
        "Content-Type": "multipart/form-data; boundary=BOUNDARY",
        "Content-Length": str(len(request.content)),
    }
    assert request.content == (
        b'--BOUNDARY\r\nContent-Disposition: form-data; name="file";'
        b' filename="name.txt"\r\n'
        b"Content-Type: text/plain\r\n\r\n<bytes content>\r\n"
        b"--BOUNDARY--\r\n"
    )


def test_multipart_encode_files_allows_filenames_as_none() -> None:
    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    files = {"file": (None, io.BytesIO(b"<file content>"))}

    request = httpx.Request("POST", url, headers=headers, data={}, files=files)
    request.read()

    assert request.headers == {
        "Host": "www.example.com",
        "Content-Type": "multipart/form-data; boundary=BOUNDARY",
        "Content-Length": str(len(request.content)),
    }
    assert request.content == (
        '--BOUNDARY\r\nContent-Disposition: form-data; name="file"\r\n\r\n'
        "<file content>\r\n--BOUNDARY--\r\n"
        "".encode("ascii")
    )


@pytest.mark.parametrize(
    "file_name,expected_content_type",
    [
        ("example.json", "application/json"),
        ("example.txt", "text/plain"),
        ("no-extension", "application/octet-stream"),
    ],
)
def test_multipart_encode_files_guesses_correct_content_type(
    file_name: str, expected_content_type: str
) -> None:
    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    files = {"file": (file_name, io.BytesIO(b"<file content>"))}

    request = httpx.Request("POST", url, headers=headers, data={}, files=files)
    request.read()

    assert request.headers == {
        "Host": "www.example.com",
        "Content-Type": "multipart/form-data; boundary=BOUNDARY",
        "Content-Length": str(len(request.content)),
    }
    assert request.content == (
        f'--BOUNDARY\r\nContent-Disposition: form-data; name="file"; '
        f'filename="{file_name}"\r\nContent-Type: '
        f"{expected_content_type}\r\n\r\n<file content>\r\n--BOUNDARY--\r\n"
        "".encode("ascii")
    )


def test_multipart_encode_files_allows_bytes_content() -> None:
    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    files = {"file": ("test.txt", b"<bytes content>", "text/plain")}

    request = httpx.Request("POST", url, headers=headers, data={}, files=files)
    request.read()

    assert request.headers == {
        "Host": "www.example.com",
        "Content-Type": "multipart/form-data; boundary=BOUNDARY",
        "Content-Length": str(len(request.content)),
    }
    assert request.content == (
        '--BOUNDARY\r\nContent-Disposition: form-data; name="file"; '
        'filename="test.txt"\r\n'
        "Content-Type: text/plain\r\n\r\n<bytes content>\r\n"
        "--BOUNDARY--\r\n"
        "".encode("ascii")
    )


def test_multipart_encode_files_allows_str_content() -> None:
    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    files = {"file": ("test.txt", "<str content>", "text/plain")}

    request = httpx.Request("POST", url, headers=headers, data={}, files=files)
    request.read()

    assert request.headers == {
        "Host": "www.example.com",
        "Content-Type": "multipart/form-data; boundary=BOUNDARY",
        "Content-Length": str(len(request.content)),
    }
    assert request.content == (
        '--BOUNDARY\r\nContent-Disposition: form-data; name="file"; '
        'filename="test.txt"\r\n'
        "Content-Type: text/plain\r\n\r\n<str content>\r\n"
        "--BOUNDARY--\r\n"
        "".encode("ascii")
    )


def test_multipart_encode_files_raises_exception_with_StringIO_content() -> None:
    url = "https://www.example.com"
    files = {"file": ("test.txt", io.StringIO("content"), "text/plain")}
    with pytest.raises(TypeError):
        httpx.Request("POST", url, data={}, files=files)  # type: ignore


def test_multipart_encode_files_raises_exception_with_text_mode_file() -> None:
    url = "https://www.example.com"
    with tempfile.TemporaryFile(mode="w") as upload:
        files = {"file": ("test.txt", upload, "text/plain")}
        with pytest.raises(TypeError):
            httpx.Request("POST", url, data={}, files=files)  # type: ignore


def test_multipart_encode_non_seekable_filelike() -> None:
    """
    Test that special readable but non-seekable filelike objects are supported.
    In this case uploads with use 'Transfer-Encoding: chunked', instead of
    a 'Content-Length' header.
    """

    class IteratorIO(io.IOBase):
        def __init__(self, iterator: typing.Iterator[bytes]) -> None:
            self._iterator = iterator

        def read(self, *args: typing.Any) -> bytes:
            return b"".join(self._iterator)

    def data() -> typing.Iterator[bytes]:
        yield b"Hello"
        yield b"World"

    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    fileobj: typing.Any = IteratorIO(data())
    files = {"file": fileobj}

    request = httpx.Request("POST", url, headers=headers, files=files)
    request.read()

    assert request.headers == {
        "Host": "www.example.com",
        "Content-Type": "multipart/form-data; boundary=BOUNDARY",
        "Transfer-Encoding": "chunked",
    }
    assert request.content == (
        b"--BOUNDARY\r\n"
        b'Content-Disposition: form-data; name="file"; filename="upload"\r\n'
        b"Content-Type: application/octet-stream\r\n"
        b"\r\n"
        b"HelloWorld\r\n"
        b"--BOUNDARY--\r\n"
    )


def test_multipart_rewinds_files():
    with tempfile.TemporaryFile() as upload:
        upload.write(b"Hello, world!")

        transport = httpx.MockTransport(echo_request_content)
        client = httpx.Client(transport=transport)

        files = {"file": upload}
        response = client.post("http://127.0.0.1:8000/", files=files)
        assert response.status_code == 200
        assert b"\r\nHello, world!\r\n" in response.content

        # POSTing the same file instance a second time should have the same content.
        files = {"file": upload}
        response = client.post("http://127.0.0.1:8000/", files=files)
        assert response.status_code == 200
        assert b"\r\nHello, world!\r\n" in response.content


class NonSeekableIO(io.IOBase):
    def __init__(self, data: bytes) -> None:
        self._buffer = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._buffer.read(size)


class ReadOnlyStream:
    def __init__(self, data: bytes) -> None:
        self._buffer = io.BytesIO(data)

    def read(self, size: int = -1) -> bytes:
        return self._buffer.read(size)


class PipeLikeStream(io.IOBase):
    def __init__(self, data: bytes) -> None:
        self._buffer = io.BytesIO(data)

    def seek(self, offset: int, whence: int = io.SEEK_SET) -> int:
        raise OSError("Illegal seek")

    def read(self, size: int = -1) -> bytes:
        return self._buffer.read(size)


def _non_seekable_file(data: bytes) -> typing.IO[bytes]:
    return typing.cast(typing.IO[bytes], NonSeekableIO(data))


@pytest.mark.parametrize(
    "file_factory",
    [
        lambda: NonSeekableIO(b"ABCDEF"),
        lambda: ReadOnlyStream(b"ABCDEF"),
        lambda: PipeLikeStream(b"ABCDEF"),
    ],
)
@pytest.mark.anyio
async def test_multipart_non_seekable_file_raises_stream_consumed(
    file_factory: typing.Callable[[], typing.Any],
) -> None:
    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}

    sync_request = httpx.Request(
        "POST", url, headers=headers, files={"file": ("data.bin", file_factory())}
    )
    assert isinstance(sync_request.stream, httpx.SyncByteStream)
    first_body = b"".join(sync_request.stream)
    assert b"\r\nABCDEF\r\n" in first_body
    with pytest.raises(httpx.StreamConsumed):
        next(iter(sync_request.stream))

    async_request = httpx.Request(
        "POST", url, headers=headers, files={"file": ("data.bin", file_factory())}
    )
    assert isinstance(async_request.stream, httpx.AsyncByteStream)
    async_first_body = b"".join([chunk async for chunk in async_request.stream])
    assert b"\r\nABCDEF\r\n" in async_first_body
    with pytest.raises(httpx.StreamConsumed):
        await async_request.stream.__aiter__().__anext__()


def test_multipart_non_seekable_file_partial_consumption() -> None:
    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}

    # Stopping before the file is read still allows a full subsequent iteration.
    upload_unread = _non_seekable_file(b"ABCDEF")
    request_unread = httpx.Request(
        "POST",
        url,
        headers=headers,
        data={"field": "value"},
        files={"file": ("data.bin", upload_unread)},
    )
    assert isinstance(request_unread.stream, httpx.SyncByteStream)
    partial_iter = iter(request_unread.stream)
    assert next(partial_iter) == b"--BOUNDARY\r\n"
    full_body = b"".join(request_unread.stream)
    assert b"\r\nABCDEF\r\n" in full_body
    with pytest.raises(httpx.StreamConsumed):
        next(iter(request_unread.stream))

    # Partially reading the file marks it consumed so replay fails immediately.
    upload_partial = _non_seekable_file(b"A" * (128 * 1024))
    request_partial = httpx.Request(
        "POST",
        url,
        headers=headers,
        files={"file": ("large.bin", upload_partial)},
    )
    assert isinstance(request_partial.stream, httpx.SyncByteStream)
    stream_iter = iter(request_partial.stream)
    next(stream_iter)  # boundary
    next(stream_iter)  # headers
    first_chunk = next(stream_iter)
    assert len(first_chunk) == 64 * 1024
    with pytest.raises(httpx.StreamConsumed):
        next(iter(request_partial.stream))


def test_multipart_mixed_seekable_and_non_seekable_fails_before_yielding() -> None:
    url = "https://www.example.com/"
    headers = {"Content-Type": "multipart/form-data; boundary=BOUNDARY"}
    seekable = io.BytesIO(b"seekable-data")
    non_seekable = _non_seekable_file(b"streamed-data")
    request = httpx.Request(
        "POST",
        url,
        headers=headers,
        data={"text": "hello"},
        files=[
            ("first", ("first.bin", seekable)),
            ("second", ("second.bin", non_seekable)),
        ],
    )
    assert isinstance(request.stream, httpx.SyncByteStream)
    body = b"".join(request.stream)
    assert b"\r\nseekable-data\r\n" in body
    assert b"\r\nstreamed-data\r\n" in body

    # Replay must fail immediately without re-yielding earlier fields.
    with pytest.raises(httpx.StreamConsumed):
        next(iter(request.stream))


class _MultipartRedirectTransport(httpx.BaseTransport, httpx.AsyncBaseTransport):
    def __init__(self, redirect_status: int) -> None:
        self.redirect_status = redirect_status
        self.payloads: list[bytes] = []

    def _record_and_respond(self, body: bytes) -> httpx.Response:
        if body:
            payload = body.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--", 1)[0]
            self.payloads.append(payload)
        if len(self.payloads) == 1 and self.redirect_status:
            status = self.redirect_status
            self.redirect_status = 0
            return httpx.Response(status, headers={"location": "/second"})
        return httpx.Response(200, content=b"ok")

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        assert isinstance(request.stream, httpx.SyncByteStream)
        body = b"".join(request.stream)
        return self._record_and_respond(body)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        assert isinstance(request.stream, httpx.AsyncByteStream)
        body = b"".join([chunk async for chunk in request.stream])
        return self._record_and_respond(body)


@pytest.mark.parametrize("redirect_status", [307, 308])
@pytest.mark.anyio
async def test_multipart_non_seekable_file_redirect_raises_stream_consumed(
    redirect_status: int,
) -> None:
    sync_transport = _MultipartRedirectTransport(redirect_status)
    with httpx.Client(transport=sync_transport, follow_redirects=True) as client:
        with pytest.raises(httpx.StreamConsumed):
            client.post(
                "https://example.org/first",
                files={"file": ("data.txt", _non_seekable_file(b"ABCDEF"))},
            )
    assert sync_transport.payloads == [b"ABCDEF"]

    async_transport = _MultipartRedirectTransport(redirect_status)
    async with httpx.AsyncClient(
        transport=async_transport, follow_redirects=True
    ) as async_client:
        with pytest.raises(httpx.StreamConsumed):
            await async_client.post(
                "https://example.org/first",
                files={"file": ("data.txt", _non_seekable_file(b"ABCDEF"))},
            )
    assert async_transport.payloads == [b"ABCDEF"]


@pytest.mark.parametrize("redirect_status", [307, 308])
@pytest.mark.anyio
async def test_multipart_seekable_file_replays_on_redirect(
    redirect_status: int,
) -> None:
    seekable_sync = io.BytesIO(b"ABCDEF")
    seekable_sync.seek(0, io.SEEK_END)
    sync_transport = _MultipartRedirectTransport(redirect_status)
    with httpx.Client(transport=sync_transport, follow_redirects=True) as client:
        response = client.post(
            "https://example.org/first",
            files={"file": ("data.txt", seekable_sync)},
        )
    assert response.status_code == 200
    assert sync_transport.payloads == [b"ABCDEF", b"ABCDEF"]

    seekable_async = io.BytesIO(b"ABCDEF")
    seekable_async.seek(0, io.SEEK_END)
    async_transport = _MultipartRedirectTransport(redirect_status)
    async with httpx.AsyncClient(
        transport=async_transport, follow_redirects=True
    ) as async_client:
        response = await async_client.post(
            "https://example.org/first",
            files={"file": ("data.txt", seekable_async)},
        )
    assert response.status_code == 200
    assert async_transport.payloads == [b"ABCDEF", b"ABCDEF"]


def test_multipart_non_seekable_file_303_redirect_drops_body() -> None:
    transport = _MultipartRedirectTransport(303)
    with httpx.Client(transport=transport, follow_redirects=True) as client:
        response = client.post(
            "https://example.org/first",
            files={"file": ("data.txt", _non_seekable_file(b"ABCDEF"))},
        )
    assert response.status_code == 200
    assert transport.payloads == [b"ABCDEF"]


class _RetryAuth(httpx.Auth):
    def __init__(self, requires_request_body: bool) -> None:
        self.requires_request_body = requires_request_body

    def auth_flow(
        self, request: httpx.Request
    ) -> typing.Generator[httpx.Request, httpx.Response, None]:
        response = yield request
        if response.status_code == 401:
            request.headers["X-Retry"] = "1"
            yield request


class _AuthChallengeTransport(httpx.BaseTransport, httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.payloads: list[bytes] = []

    def _record_and_respond(
        self, request: httpx.Request, body: bytes
    ) -> httpx.Response:
        payload = body.split(b"\r\n\r\n", 1)[1].rsplit(b"\r\n--", 1)[0]
        self.payloads.append(payload)
        if "X-Retry" not in request.headers:
            return httpx.Response(401)
        return httpx.Response(200, content=b"ok")

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        assert isinstance(request.stream, httpx.SyncByteStream)
        body = b"".join(request.stream)
        return self._record_and_respond(request, body)

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        assert isinstance(request.stream, httpx.AsyncByteStream)
        body = b"".join([chunk async for chunk in request.stream])
        return self._record_and_respond(request, body)


@pytest.mark.anyio
async def test_multipart_non_seekable_file_auth_retry() -> None:
    # Without buffering, replaying a non-seekable upload on 401 raises StreamConsumed.
    sync_transport = _AuthChallengeTransport()
    with httpx.Client(transport=sync_transport) as client:
        with pytest.raises(httpx.StreamConsumed):
            client.post(
                "https://example.org/upload",
                files={"file": ("data.txt", _non_seekable_file(b"ABCDEF"))},
                auth=_RetryAuth(requires_request_body=False),
            )
    assert sync_transport.payloads == [b"ABCDEF"]

    async_transport = _AuthChallengeTransport()
    async with httpx.AsyncClient(transport=async_transport) as async_client:
        with pytest.raises(httpx.StreamConsumed):
            await async_client.post(
                "https://example.org/upload",
                files={"file": ("data.txt", _non_seekable_file(b"ABCDEF"))},
                auth=_RetryAuth(requires_request_body=False),
            )
    assert async_transport.payloads == [b"ABCDEF"]

    # With requires_request_body=True, the request is buffered upfront and replays.
    buffered_sync_transport = _AuthChallengeTransport()
    with httpx.Client(transport=buffered_sync_transport) as client:
        response = client.post(
            "https://example.org/upload",
            files={"file": ("data.txt", _non_seekable_file(b"ABCDEF"))},
            auth=_RetryAuth(requires_request_body=True),
        )
    assert response.status_code == 200
    assert buffered_sync_transport.payloads == [b"ABCDEF", b"ABCDEF"]

    buffered_async_transport = _AuthChallengeTransport()
    async with httpx.AsyncClient(transport=buffered_async_transport) as async_client:
        response = await async_client.post(
            "https://example.org/upload",
            files={"file": ("data.txt", _non_seekable_file(b"ABCDEF"))},
            auth=_RetryAuth(requires_request_body=True),
        )
    assert response.status_code == 200
    assert buffered_async_transport.payloads == [b"ABCDEF", b"ABCDEF"]


class TestHeaderParamHTML5Formatting:
    def test_unicode(self):
        filename = "n\u00e4me"
        expected = b'filename="n\xc3\xa4me"'
        files = {"upload": (filename, b"<file content>")}
        request = httpx.Request("GET", "https://www.example.com", files=files)
        assert expected in request.read()

    def test_ascii(self):
        filename = "name"
        expected = b'filename="name"'
        files = {"upload": (filename, b"<file content>")}
        request = httpx.Request("GET", "https://www.example.com", files=files)
        assert expected in request.read()

    def test_unicode_escape(self):
        filename = "hello\\world\u0022"
        expected = b'filename="hello\\\\world%22"'
        files = {"upload": (filename, b"<file content>")}
        request = httpx.Request("GET", "https://www.example.com", files=files)
        assert expected in request.read()

    def test_unicode_with_control_character(self):
        filename = "hello\x1a\x1b\x1c"
        expected = b'filename="hello%1A\x1b%1C"'
        files = {"upload": (filename, b"<file content>")}
        request = httpx.Request("GET", "https://www.example.com", files=files)
        assert expected in request.read()

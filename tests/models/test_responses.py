import email.message
import json
import pickle
import typing
import zlib

import chardet
import pytest

import httpx
import httpx._models
from httpx._content import ByteStream
from httpx._decoders import ByteChunker, TextChunker, TextDecoder


class StreamingBody:
    def __iter__(self):
        yield b"Hello, "
        yield b"world!"


def streaming_body() -> typing.Iterator[bytes]:
    yield b"Hello, "
    yield b"world!"


async def async_streaming_body() -> typing.AsyncIterator[bytes]:
    yield b"Hello, "
    yield b"world!"


def autodetect(content):
    return chardet.detect(content).get("encoding")


def test_response():
    response = httpx.Response(
        200,
        content=b"Hello, world!",
        request=httpx.Request("GET", "https://example.org"),
    )

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Hello, world!"
    assert response.request.method == "GET"
    assert response.request.url == "https://example.org"
    assert not response.is_error


def test_response_content():
    response = httpx.Response(200, content="Hello, world!")

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Hello, world!"
    assert response.headers == {"Content-Length": "13"}


def test_response_text():
    response = httpx.Response(200, text="Hello, world!")

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Hello, world!"
    assert response.headers == {
        "Content-Length": "13",
        "Content-Type": "text/plain; charset=utf-8",
    }


def test_response_html():
    response = httpx.Response(200, html="<html><body>Hello, world!</html></body>")

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "<html><body>Hello, world!</html></body>"
    assert response.headers == {
        "Content-Length": "39",
        "Content-Type": "text/html; charset=utf-8",
    }


def test_response_json():
    response = httpx.Response(200, json={"hello": "world"})

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert str(response.json()) == "{'hello': 'world'}"
    assert response.headers == {
        "Content-Length": "17",
        "Content-Type": "application/json",
    }


def test_raise_for_status():
    request = httpx.Request("GET", "https://example.org")

    # 2xx status codes are not an error.
    response = httpx.Response(200, request=request)
    response.raise_for_status()

    # 1xx status codes are informational responses.
    response = httpx.Response(101, request=request)
    assert response.is_informational
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        response.raise_for_status()
    assert str(exc_info.value) == (
        "Informational response '101 Switching Protocols' for url 'https://example.org'\n"
        "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/101"
    )

    # 3xx status codes are redirections.
    headers = {"location": "https://other.org"}
    response = httpx.Response(303, headers=headers, request=request)
    assert response.is_redirect
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        response.raise_for_status()
    assert str(exc_info.value) == (
        "Redirect response '303 See Other' for url 'https://example.org'\n"
        "Redirect location: 'https://other.org'\n"
        "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/303"
    )

    # 4xx status codes are a client error.
    response = httpx.Response(403, request=request)
    assert response.is_client_error
    assert response.is_error
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        response.raise_for_status()
    assert str(exc_info.value) == (
        "Client error '403 Forbidden' for url 'https://example.org'\n"
        "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/403"
    )

    # 5xx status codes are a server error.
    response = httpx.Response(500, request=request)
    assert response.is_server_error
    assert response.is_error
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        response.raise_for_status()
    assert str(exc_info.value) == (
        "Server error '500 Internal Server Error' for url 'https://example.org'\n"
        "For more information check: https://developer.mozilla.org/en-US/docs/Web/HTTP/Status/500"
    )

    # Calling .raise_for_status without setting a request instance is
    # not valid. Should raise a runtime error.
    response = httpx.Response(200)
    with pytest.raises(RuntimeError):
        response.raise_for_status()


def test_response_repr():
    response = httpx.Response(
        200,
        content=b"Hello, world!",
    )
    assert repr(response) == "<Response [200 OK]>"


def test_response_content_type_encoding():
    """
    Use the charset encoding in the Content-Type header if possible.
    """
    headers = {"Content-Type": "text-plain; charset=latin-1"}
    content = "Latin 1: ÿ".encode("latin-1")
    response = httpx.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.text == "Latin 1: ÿ"
    assert response.encoding == "latin-1"


def test_response_default_to_utf8_encoding():
    """
    Default to utf-8 encoding if there is no Content-Type header.
    """
    content = "おはようございます。".encode("utf-8")
    response = httpx.Response(
        200,
        content=content,
    )
    assert response.text == "おはようございます。"
    assert response.encoding == "utf-8"


def test_response_fallback_to_utf8_encoding():
    """
    Fallback to utf-8 if we get an invalid charset in the Content-Type header.
    """
    headers = {"Content-Type": "text-plain; charset=invalid-codec-name"}
    content = "おはようございます。".encode("utf-8")
    response = httpx.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.text == "おはようございます。"
    assert response.encoding == "utf-8"


def test_response_no_charset_with_ascii_content():
    """
    A response with ascii encoded content should decode correctly,
    even with no charset specified.
    """
    content = b"Hello, world!"
    headers = {"Content-Type": "text/plain"}
    response = httpx.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.status_code == 200
    assert response.encoding == "utf-8"
    assert response.text == "Hello, world!"


def test_response_no_charset_with_utf8_content():
    """
    A response with UTF-8 encoded content should decode correctly,
    even with no charset specified.
    """
    content = "Unicode Snowman: ☃".encode("utf-8")
    headers = {"Content-Type": "text/plain"}
    response = httpx.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.text == "Unicode Snowman: ☃"
    assert response.encoding == "utf-8"


def test_response_no_charset_with_iso_8859_1_content():
    """
    A response with ISO 8859-1 encoded content should decode correctly,
    even with no charset specified, if autodetect is enabled.
    """
    content = "Accented: Österreich abcdefghijklmnopqrstuzwxyz".encode("iso-8859-1")
    headers = {"Content-Type": "text/plain"}
    response = httpx.Response(
        200, content=content, headers=headers, default_encoding=autodetect
    )
    assert response.text == "Accented: Österreich abcdefghijklmnopqrstuzwxyz"
    assert response.charset_encoding is None


def test_response_no_charset_with_cp_1252_content():
    """
    A response with Windows 1252 encoded content should decode correctly,
    even with no charset specified, if autodetect is enabled.
    """
    content = "Euro Currency: € abcdefghijklmnopqrstuzwxyz".encode("cp1252")
    headers = {"Content-Type": "text/plain"}
    response = httpx.Response(
        200, content=content, headers=headers, default_encoding=autodetect
    )
    assert response.text == "Euro Currency: € abcdefghijklmnopqrstuzwxyz"
    assert response.charset_encoding is None


def test_response_non_text_encoding():
    """
    Default to attempting utf-8 encoding for non-text content-type headers.
    """
    headers = {"Content-Type": "image/png"}
    response = httpx.Response(
        200,
        content=b"xyz",
        headers=headers,
    )
    assert response.text == "xyz"
    assert response.encoding == "utf-8"


def test_response_set_explicit_encoding():
    headers = {
        "Content-Type": "text-plain; charset=utf-8"
    }  # Deliberately incorrect charset
    response = httpx.Response(
        200,
        content="Latin 1: ÿ".encode("latin-1"),
        headers=headers,
    )
    response.encoding = "latin-1"
    assert response.text == "Latin 1: ÿ"
    assert response.encoding == "latin-1"


def test_response_force_encoding():
    response = httpx.Response(
        200,
        content="Snowman: ☃".encode("utf-8"),
    )
    response.encoding = "iso-8859-1"
    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Snowman: â\x98\x83"
    assert response.encoding == "iso-8859-1"


def test_response_force_encoding_after_text_accessed():
    response = httpx.Response(
        200,
        content=b"Hello, world!",
    )
    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Hello, world!"
    assert response.encoding == "utf-8"

    with pytest.raises(ValueError):
        response.encoding = "UTF8"

    with pytest.raises(ValueError):
        response.encoding = "iso-8859-1"


def test_read():
    response = httpx.Response(
        200,
        content=b"Hello, world!",
    )

    assert response.status_code == 200
    assert response.text == "Hello, world!"
    assert response.encoding == "utf-8"
    assert response.is_closed

    content = response.read()

    assert content == b"Hello, world!"
    assert response.content == b"Hello, world!"
    assert response.is_closed


def test_empty_read():
    response = httpx.Response(200)

    assert response.status_code == 200
    assert response.text == ""
    assert response.encoding == "utf-8"
    assert response.is_closed

    content = response.read()

    assert content == b""
    assert response.content == b""
    assert response.is_closed


@pytest.mark.anyio
async def test_aread():
    response = httpx.Response(
        200,
        content=b"Hello, world!",
    )

    assert response.status_code == 200
    assert response.text == "Hello, world!"
    assert response.encoding == "utf-8"
    assert response.is_closed

    content = await response.aread()

    assert content == b"Hello, world!"
    assert response.content == b"Hello, world!"
    assert response.is_closed


@pytest.mark.anyio
async def test_empty_aread():
    response = httpx.Response(200)

    assert response.status_code == 200
    assert response.text == ""
    assert response.encoding == "utf-8"
    assert response.is_closed

    content = await response.aread()

    assert content == b""
    assert response.content == b""
    assert response.is_closed


def test_iter_raw():
    response = httpx.Response(
        200,
        content=streaming_body(),
    )

    raw = b""
    for part in response.iter_raw():
        raw += part
    assert raw == b"Hello, world!"


def test_iter_raw_with_chunksize():
    response = httpx.Response(200, content=streaming_body())
    parts = list(response.iter_raw(chunk_size=5))
    assert parts == [b"Hello", b", wor", b"ld!"]

    response = httpx.Response(200, content=streaming_body())
    parts = list(response.iter_raw(chunk_size=7))
    assert parts == [b"Hello, ", b"world!"]

    response = httpx.Response(200, content=streaming_body())
    parts = list(response.iter_raw(chunk_size=13))
    assert parts == [b"Hello, world!"]

    response = httpx.Response(200, content=streaming_body())
    parts = list(response.iter_raw(chunk_size=20))
    assert parts == [b"Hello, world!"]


def test_iter_raw_doesnt_return_empty_chunks():
    def streaming_body_with_empty_chunks() -> typing.Iterator[bytes]:
        yield b"Hello, "
        yield b""
        yield b"world!"
        yield b""

    response = httpx.Response(200, content=streaming_body_with_empty_chunks())

    parts = list(response.iter_raw())
    assert parts == [b"Hello, ", b"world!"]


def test_iter_raw_on_iterable():
    response = httpx.Response(
        200,
        content=StreamingBody(),
    )

    raw = b""
    for part in response.iter_raw():
        raw += part
    assert raw == b"Hello, world!"


def test_iter_raw_on_async():
    response = httpx.Response(
        200,
        content=async_streaming_body(),
    )

    with pytest.raises(RuntimeError):
        list(response.iter_raw())


def test_close_on_async():
    response = httpx.Response(
        200,
        content=async_streaming_body(),
    )

    with pytest.raises(RuntimeError):
        response.close()


def test_iter_raw_increments_updates_counter():
    response = httpx.Response(200, content=streaming_body())

    num_downloaded = response.num_bytes_downloaded
    for part in response.iter_raw():
        assert len(part) == (response.num_bytes_downloaded - num_downloaded)
        num_downloaded = response.num_bytes_downloaded


@pytest.mark.anyio
async def test_aiter_raw():
    response = httpx.Response(200, content=async_streaming_body())

    raw = b""
    async for part in response.aiter_raw():
        raw += part
    assert raw == b"Hello, world!"


@pytest.mark.anyio
async def test_aiter_raw_with_chunksize():
    response = httpx.Response(200, content=async_streaming_body())

    parts = [part async for part in response.aiter_raw(chunk_size=5)]
    assert parts == [b"Hello", b", wor", b"ld!"]

    response = httpx.Response(200, content=async_streaming_body())

    parts = [part async for part in response.aiter_raw(chunk_size=13)]
    assert parts == [b"Hello, world!"]

    response = httpx.Response(200, content=async_streaming_body())

    parts = [part async for part in response.aiter_raw(chunk_size=20)]
    assert parts == [b"Hello, world!"]


@pytest.mark.anyio
async def test_aiter_raw_on_sync():
    response = httpx.Response(
        200,
        content=streaming_body(),
    )

    with pytest.raises(RuntimeError):
        [part async for part in response.aiter_raw()]


@pytest.mark.anyio
async def test_aclose_on_sync():
    response = httpx.Response(
        200,
        content=streaming_body(),
    )

    with pytest.raises(RuntimeError):
        await response.aclose()


@pytest.mark.anyio
async def test_aiter_raw_increments_updates_counter():
    response = httpx.Response(200, content=async_streaming_body())

    num_downloaded = response.num_bytes_downloaded
    async for part in response.aiter_raw():
        assert len(part) == (response.num_bytes_downloaded - num_downloaded)
        num_downloaded = response.num_bytes_downloaded


def test_iter_bytes():
    response = httpx.Response(200, content=b"Hello, world!")

    content = b""
    for part in response.iter_bytes():
        content += part
    assert content == b"Hello, world!"


def test_iter_bytes_with_chunk_size():
    response = httpx.Response(200, content=streaming_body())
    parts = list(response.iter_bytes(chunk_size=5))
    assert parts == [b"Hello", b", wor", b"ld!"]

    response = httpx.Response(200, content=streaming_body())
    parts = list(response.iter_bytes(chunk_size=13))
    assert parts == [b"Hello, world!"]

    response = httpx.Response(200, content=streaming_body())
    parts = list(response.iter_bytes(chunk_size=20))
    assert parts == [b"Hello, world!"]


def test_iter_bytes_with_empty_response():
    response = httpx.Response(200, content=b"")
    parts = list(response.iter_bytes())
    assert parts == []


def test_iter_bytes_doesnt_return_empty_chunks():
    def streaming_body_with_empty_chunks() -> typing.Iterator[bytes]:
        yield b"Hello, "
        yield b""
        yield b"world!"
        yield b""

    response = httpx.Response(200, content=streaming_body_with_empty_chunks())

    parts = list(response.iter_bytes())
    assert parts == [b"Hello, ", b"world!"]


@pytest.mark.anyio
async def test_aiter_bytes():
    response = httpx.Response(
        200,
        content=b"Hello, world!",
    )

    content = b""
    async for part in response.aiter_bytes():
        content += part
    assert content == b"Hello, world!"


@pytest.mark.anyio
async def test_aiter_bytes_with_chunk_size():
    response = httpx.Response(200, content=async_streaming_body())
    parts = [part async for part in response.aiter_bytes(chunk_size=5)]
    assert parts == [b"Hello", b", wor", b"ld!"]

    response = httpx.Response(200, content=async_streaming_body())
    parts = [part async for part in response.aiter_bytes(chunk_size=13)]
    assert parts == [b"Hello, world!"]

    response = httpx.Response(200, content=async_streaming_body())
    parts = [part async for part in response.aiter_bytes(chunk_size=20)]
    assert parts == [b"Hello, world!"]


def test_iter_text():
    response = httpx.Response(
        200,
        content=b"Hello, world!",
    )

    content = ""
    for part in response.iter_text():
        content += part
    assert content == "Hello, world!"


def test_iter_text_with_chunk_size():
    response = httpx.Response(200, content=b"Hello, world!")
    parts = list(response.iter_text(chunk_size=5))
    assert parts == ["Hello", ", wor", "ld!"]

    response = httpx.Response(200, content=b"Hello, world!!")
    parts = list(response.iter_text(chunk_size=7))
    assert parts == ["Hello, ", "world!!"]

    response = httpx.Response(200, content=b"Hello, world!")
    parts = list(response.iter_text(chunk_size=7))
    assert parts == ["Hello, ", "world!"]

    response = httpx.Response(200, content=b"Hello, world!")
    parts = list(response.iter_text(chunk_size=13))
    assert parts == ["Hello, world!"]

    response = httpx.Response(200, content=b"Hello, world!")
    parts = list(response.iter_text(chunk_size=20))
    assert parts == ["Hello, world!"]


@pytest.mark.anyio
async def test_aiter_text():
    response = httpx.Response(
        200,
        content=b"Hello, world!",
    )

    content = ""
    async for part in response.aiter_text():
        content += part
    assert content == "Hello, world!"


@pytest.mark.anyio
async def test_aiter_text_with_chunk_size():
    response = httpx.Response(200, content=b"Hello, world!")
    parts = [part async for part in response.aiter_text(chunk_size=5)]
    assert parts == ["Hello", ", wor", "ld!"]

    response = httpx.Response(200, content=b"Hello, world!")
    parts = [part async for part in response.aiter_text(chunk_size=13)]
    assert parts == ["Hello, world!"]

    response = httpx.Response(200, content=b"Hello, world!")
    parts = [part async for part in response.aiter_text(chunk_size=20)]
    assert parts == ["Hello, world!"]


def test_iter_lines():
    response = httpx.Response(
        200,
        content=b"Hello,\nworld!",
    )
    content = list(response.iter_lines())
    assert content == ["Hello,", "world!"]


@pytest.mark.anyio
async def test_aiter_lines():
    response = httpx.Response(
        200,
        content=b"Hello,\nworld!",
    )

    content = []
    async for line in response.aiter_lines():
        content.append(line)
    assert content == ["Hello,", "world!"]


def test_sync_streaming_response():
    response = httpx.Response(
        200,
        content=streaming_body(),
    )

    assert response.status_code == 200
    assert not response.is_closed

    content = response.read()

    assert content == b"Hello, world!"
    assert response.content == b"Hello, world!"
    assert response.is_closed


@pytest.mark.anyio
async def test_async_streaming_response():
    response = httpx.Response(
        200,
        content=async_streaming_body(),
    )

    assert response.status_code == 200
    assert not response.is_closed

    content = await response.aread()

    assert content == b"Hello, world!"
    assert response.content == b"Hello, world!"
    assert response.is_closed


def test_cannot_read_after_stream_consumed():
    response = httpx.Response(
        200,
        content=streaming_body(),
    )

    content = b""
    for part in response.iter_bytes():
        content += part

    with pytest.raises(httpx.StreamConsumed):
        response.read()


@pytest.mark.anyio
async def test_cannot_aread_after_stream_consumed():
    response = httpx.Response(
        200,
        content=async_streaming_body(),
    )

    content = b""
    async for part in response.aiter_bytes():
        content += part

    with pytest.raises(httpx.StreamConsumed):
        await response.aread()


def test_cannot_read_after_response_closed():
    response = httpx.Response(
        200,
        content=streaming_body(),
    )

    response.close()
    with pytest.raises(httpx.StreamClosed):
        response.read()


@pytest.mark.anyio
async def test_cannot_aread_after_response_closed():
    response = httpx.Response(
        200,
        content=async_streaming_body(),
    )

    await response.aclose()
    with pytest.raises(httpx.StreamClosed):
        await response.aread()


@pytest.mark.anyio
async def test_elapsed_not_available_until_closed():
    response = httpx.Response(
        200,
        content=async_streaming_body(),
    )

    with pytest.raises(RuntimeError):
        response.elapsed  # noqa: B018


def test_unknown_status_code():
    response = httpx.Response(
        600,
    )
    assert response.status_code == 600
    assert response.reason_phrase == ""
    assert response.text == ""


def test_json_with_specified_encoding():
    data = {"greeting": "hello", "recipient": "world"}
    content = json.dumps(data).encode("utf-16")
    headers = {"Content-Type": "application/json, charset=utf-16"}
    response = httpx.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.json() == data


def test_json_with_options():
    data = {"greeting": "hello", "recipient": "world", "amount": 1}
    content = json.dumps(data).encode("utf-16")
    headers = {"Content-Type": "application/json, charset=utf-16"}
    response = httpx.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.json(parse_int=str)["amount"] == "1"


@pytest.mark.parametrize(
    "encoding",
    [
        "utf-8",
        "utf-8-sig",
        "utf-16",
        "utf-16-be",
        "utf-16-le",
        "utf-32",
        "utf-32-be",
        "utf-32-le",
    ],
)
def test_json_without_specified_charset(encoding):
    data = {"greeting": "hello", "recipient": "world"}
    content = json.dumps(data).encode(encoding)
    headers = {"Content-Type": "application/json"}
    response = httpx.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.json() == data


@pytest.mark.parametrize(
    "encoding",
    [
        "utf-8",
        "utf-8-sig",
        "utf-16",
        "utf-16-be",
        "utf-16-le",
        "utf-32",
        "utf-32-be",
        "utf-32-le",
    ],
)
def test_json_with_specified_charset(encoding):
    data = {"greeting": "hello", "recipient": "world"}
    content = json.dumps(data).encode(encoding)
    headers = {"Content-Type": f"application/json; charset={encoding}"}
    response = httpx.Response(
        200,
        content=content,
        headers=headers,
    )
    assert response.json() == data


@pytest.mark.parametrize(
    "headers, expected",
    [
        (
            {"Link": "<https://example.com>; rel='preload'"},
            {"preload": {"rel": "preload", "url": "https://example.com"}},
        ),
        (
            {"Link": '</hub>; rel="hub", </resource>; rel="self"'},
            {
                "hub": {"url": "/hub", "rel": "hub"},
                "self": {"url": "/resource", "rel": "self"},
            },
        ),
    ],
)
def test_link_headers(headers, expected):
    response = httpx.Response(
        200,
        content=None,
        headers=headers,
    )
    assert response.links == expected


@pytest.mark.parametrize("header_value", (b"deflate", b"gzip", b"br"))
def test_decode_error_with_request(header_value):
    headers = [(b"Content-Encoding", header_value)]
    broken_compressed_body = b"xxxxxxxxxxxxxx"
    with pytest.raises(httpx.DecodingError):
        httpx.Response(
            200,
            headers=headers,
            content=broken_compressed_body,
        )

    with pytest.raises(httpx.DecodingError):
        httpx.Response(
            200,
            headers=headers,
            content=broken_compressed_body,
            request=httpx.Request("GET", "https://www.example.org/"),
        )


@pytest.mark.parametrize("header_value", (b"deflate", b"gzip", b"br"))
def test_value_error_without_request(header_value):
    headers = [(b"Content-Encoding", header_value)]
    broken_compressed_body = b"xxxxxxxxxxxxxx"
    with pytest.raises(httpx.DecodingError):
        httpx.Response(200, headers=headers, content=broken_compressed_body)


def test_response_with_unset_request():
    response = httpx.Response(200, content=b"Hello, world!")

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.text == "Hello, world!"
    assert not response.is_error


def test_set_request_after_init():
    response = httpx.Response(200, content=b"Hello, world!")

    response.request = httpx.Request("GET", "https://www.example.org")

    assert response.request.method == "GET"
    assert response.request.url == "https://www.example.org"


def test_cannot_access_unset_request():
    response = httpx.Response(200, content=b"Hello, world!")

    with pytest.raises(RuntimeError):
        response.request  # noqa: B018


def test_generator_with_transfer_encoding_header():
    def content() -> typing.Iterator[bytes]:
        yield b"test 123"  # pragma: no cover

    response = httpx.Response(200, content=content())
    assert response.headers == {"Transfer-Encoding": "chunked"}


def test_generator_with_content_length_header():
    def content() -> typing.Iterator[bytes]:
        yield b"test 123"  # pragma: no cover

    headers = {"Content-Length": "8"}
    response = httpx.Response(200, content=content(), headers=headers)
    assert response.headers == {"Content-Length": "8"}


def test_response_picklable():
    response = httpx.Response(
        200,
        content=b"Hello, world!",
        request=httpx.Request("GET", "https://example.org"),
    )
    pickle_response = pickle.loads(pickle.dumps(response))
    assert pickle_response.is_closed is True
    assert pickle_response.is_stream_consumed is True
    assert pickle_response.next_request is None
    assert pickle_response.stream is not None
    assert pickle_response.content == b"Hello, world!"
    assert pickle_response.status_code == 200
    assert pickle_response.request.url == response.request.url
    assert pickle_response.extensions == {}
    assert pickle_response.history == []


@pytest.mark.anyio
async def test_response_async_streaming_picklable():
    response = httpx.Response(200, content=async_streaming_body())
    pickle_response = pickle.loads(pickle.dumps(response))
    with pytest.raises(httpx.ResponseNotRead):
        pickle_response.content  # noqa: B018
    with pytest.raises(httpx.StreamClosed):
        await pickle_response.aread()
    assert pickle_response.is_stream_consumed is False
    assert pickle_response.num_bytes_downloaded == 0
    assert pickle_response.headers == {"Transfer-Encoding": "chunked"}

    response = httpx.Response(200, content=async_streaming_body())
    await response.aread()
    pickle_response = pickle.loads(pickle.dumps(response))
    assert pickle_response.is_stream_consumed is True
    assert pickle_response.content == b"Hello, world!"
    assert pickle_response.num_bytes_downloaded == 13


def test_response_decode_text_using_autodetect():
    # Ensure that a 'default_encoding="autodetect"' on the response allows for
    # encoding autodetection to be used when no "Content-Type: text/plain; charset=..."
    # info is present.
    #
    # Here we have some french text encoded with ISO-8859-1, rather than UTF-8.
    text = (
        "Non-seulement Despréaux ne se trompait pas, mais de tous les écrivains "
        "que la France a produits, sans excepter Voltaire lui-même, imprégné de "
        "l'esprit anglais par son séjour à Londres, c'est incontestablement "
        "Molière ou Poquelin qui reproduit avec l'exactitude la plus vive et la "
        "plus complète le fond du génie français."
    )
    content = text.encode("ISO-8859-1")
    response = httpx.Response(200, content=content, default_encoding=autodetect)

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    # The encoded byte string is consistent with either ISO-8859-1 or
    # WINDOWS-1252. Versions <6.0 of chardet claim the former, while chardet
    # 6.0 detects the latter.
    assert response.encoding in ("ISO-8859-1", "WINDOWS-1252")
    assert response.text == text


def test_response_decode_text_using_explicit_encoding():
    # Ensure that a 'default_encoding="..."' on the response is used for text decoding
    # when no "Content-Type: text/plain; charset=..."" info is present.
    #
    # Here we have some french text encoded with Windows-1252, rather than UTF-8.
    # https://en.wikipedia.org/wiki/Windows-1252
    text = (
        "Non-seulement Despréaux ne se trompait pas, mais de tous les écrivains "
        "que la France a produits, sans excepter Voltaire lui-même, imprégné de "
        "l'esprit anglais par son séjour à Londres, c'est incontestablement "
        "Molière ou Poquelin qui reproduit avec l'exactitude la plus vive et la "
        "plus complète le fond du génie français."
    )
    content = text.encode("cp1252")
    response = httpx.Response(200, content=content, default_encoding="cp1252")

    assert response.status_code == 200
    assert response.reason_phrase == "OK"
    assert response.encoding == "cp1252"
    assert response.text == text


@pytest.mark.parametrize(
    ["content_type", "expected"],
    [
        ("application/json", None),
        ("text/plain", None),
        ("text/plain; charset=utf-8", "utf-8"),
        ('text/html; charset="UTF-8"', "utf-8"),
        ("multipart/form-data; boundary=abc; charset=ISO-8859-1", "iso-8859-1"),
        ("text/plain; charset=utf-8; format=flowed", "utf-8"),
        ("text/plain; charset-extra=1; charset=cp1252", "cp1252"),
    ],
)
def test_parse_content_type_charset_bypasses_email_message_for_simple_headers(
    monkeypatch: pytest.MonkeyPatch,
    content_type: str,
    expected: str | None,
) -> None:
    calls = 0
    original_message = email.message.Message

    def counting_message(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        nonlocal calls
        calls += 1
        return original_message(*args, **kwargs)

    monkeypatch.setattr(email.message, "Message", counting_message)

    response = httpx.Response(200, headers={"Content-Type": content_type})
    fallback_response = httpx.Response(
        200,
        headers={"Content-Type": "text/plain; charset*=utf-8''latin-1"},
    )

    assert response.charset_encoding == expected
    assert calls == 0
    assert fallback_response.charset_encoding == "latin-1"
    assert calls == 1


@pytest.mark.parametrize(
    ["content_type", "expected"],
    [
        ("text/plain; charset*=utf-8''iso-8859-1", "iso-8859-1"),
        ("charset; charset=utf-8", ""),
        ("text/plain; charset; charset=utf-8", ""),
        ("text/plain; charset='utf-8'", "'utf-8'"),
        ('text/plain; charset=" utf-8 "', " utf-8 "),
        ('text/plain; title="café"; charset=utf-8', "utf-8"),
        ("text/plain; charset=utf-8; note=\u212a", "utf-8"),
        ("text/plain; charset=", ""),
        ('text/plain; charset=""', ""),
    ],
)
def test_parse_content_type_charset_falls_back_for_complex_headers(
    content_type: str,
    expected: str | None,
) -> None:
    response = httpx.Response(
        200,
        headers=[(b"Content-Type", content_type.encode("utf-8"))],
    )

    assert response.charset_encoding == expected


@pytest.mark.parametrize(
    ["encoding", "content", "expected"],
    [
        ("utf-8", b"Hello \xc3\xa9\xff", "Hello é\ufffd"),
        ("ascii", b"Hello\x80", "Hello\ufffd"),
        ("latin-1", "Latin 1: ÿ".encode("latin-1"), "Latin 1: ÿ"),
        ("iso-8859-1", "Österreich".encode("iso-8859-1"), "Österreich"),
        ("cp1252", "Euro: €".encode("cp1252"), "Euro: €"),
        ("WINDOWS-1252", "Euro: €".encode("cp1252"), "Euro: €"),
    ],
)
def test_response_text_bypasses_text_decoder_for_direct_encodings(
    monkeypatch: pytest.MonkeyPatch,
    encoding: str,
    content: bytes,
    expected: str,
) -> None:
    calls = 0

    def counting_decoder(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        nonlocal calls
        calls += 1
        return TextDecoder(*args, **kwargs)

    monkeypatch.setattr(httpx._models, "TextDecoder", counting_decoder)

    response = httpx.Response(
        200,
        content=content,
        headers={"Content-Type": f"text/plain; charset={encoding}"},
    )
    fallback_response = httpx.Response(
        200,
        content=b"\xef",
        headers={"Content-Type": "text/plain; charset=utf-8-sig"},
    )

    assert response.text == expected
    assert calls == 0
    assert fallback_response.text == ""
    assert calls == 1


@pytest.mark.anyio
async def test_response_read_and_aread_bypass_byte_chunker_for_byte_stream(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def counting_chunker(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        nonlocal calls
        calls += 1
        return ByteChunker(*args, **kwargs)

    monkeypatch.setattr(httpx._models, "ByteChunker", counting_chunker)

    compressor = zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS | 16)
    gzip_body = compressor.compress(b"compressed") + compressor.flush()
    request = httpx.Request("GET", "https://example.org")

    sync_response = httpx.Response(200, stream=ByteStream(b"hello"))
    async_response = httpx.Response(200, stream=ByteStream(b"async-hello"))
    gzip_response = httpx.Response(
        200,
        stream=ByteStream(gzip_body),
        headers={"Content-Encoding": "gzip"},
    )
    broken_response = httpx.Response(
        200,
        stream=ByteStream(b"invalid"),
        headers={"Content-Encoding": "gzip"},
        request=request,
    )

    assert sync_response.read() == b"hello"
    assert sync_response.is_closed is True
    assert sync_response.num_bytes_downloaded == 5
    assert await async_response.aread() == b"async-hello"
    assert async_response.is_closed is True
    assert async_response.num_bytes_downloaded == 11
    assert gzip_response.read() == b"compressed"
    assert gzip_response.is_closed is True

    with pytest.raises(httpx.DecodingError) as exc_info:
        broken_response.read()

    assert exc_info.value.request is request
    assert broken_response.is_stream_consumed is True
    assert broken_response.is_closed is False
    assert calls == 0

    chunked_response = httpx.Response(200, content=streaming_body())
    assert list(chunked_response.iter_bytes(chunk_size=5)) == [
        b"Hello",
        b", wor",
        b"ld!",
    ]
    assert calls == 1


@pytest.mark.anyio
async def test_response_subclass_uses_overridden_iter_bytes_on_read_and_aread() -> None:
    class PrefixedResponse(httpx.Response):
        def iter_bytes(self, chunk_size: int | None = None) -> typing.Iterator[bytes]:
            yield b"sync:"
            yield from super().iter_bytes(chunk_size=chunk_size)

        async def aiter_bytes(
            self, chunk_size: int | None = None
        ) -> typing.AsyncIterator[bytes]:
            yield b"async:"
            async for chunk in super().aiter_bytes(chunk_size=chunk_size):
                yield chunk

    sync_response = PrefixedResponse(200, stream=ByteStream(b"body"))
    async_response = PrefixedResponse(200, stream=ByteStream(b"body"))

    assert sync_response.read() == b"sync:body"
    assert await async_response.aread() == b"async:body"


@pytest.mark.anyio
async def test_streaming_iterators_bypass_chunkers_when_chunk_size_is_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    byte_calls = 0
    text_calls = 0

    def counting_byte_chunker(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        nonlocal byte_calls
        byte_calls += 1
        return ByteChunker(*args, **kwargs)

    def counting_text_chunker(*args: typing.Any, **kwargs: typing.Any) -> typing.Any:
        nonlocal text_calls
        text_calls += 1
        return TextChunker(*args, **kwargs)

    monkeypatch.setattr(httpx._models, "ByteChunker", counting_byte_chunker)
    monkeypatch.setattr(httpx._models, "TextChunker", counting_text_chunker)

    compressor = zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS | 16)
    gzip_body = compressor.compress(b"streamed") + compressor.flush()
    gzip_parts = [b"", gzip_body[:6], gzip_body[6:], b""]
    utf8_parts = [b"hi", b"\xe3", b"\x83\x88", b"\xe3"]

    def make_sync_gen(parts: list[bytes]) -> typing.Iterator[bytes]:
        yield from parts

    async def make_async_gen(parts: list[bytes]) -> typing.AsyncIterator[bytes]:
        for part in parts:
            yield part

    sync_gzip = httpx.Response(
        200,
        content=make_sync_gen(gzip_parts),
        headers={"Content-Encoding": "gzip"},
    )
    async_gzip = httpx.Response(
        200,
        content=make_async_gen(gzip_parts),
        headers={"Content-Encoding": "gzip"},
    )
    sync_text = httpx.Response(200, content=make_sync_gen(utf8_parts))
    async_text = httpx.Response(200, content=make_async_gen(utf8_parts))
    async_raw = httpx.Response(200, content=make_async_gen([b"", b"ab", b"", b"cd"]))

    assert b"".join(sync_gzip.iter_bytes()) == b"streamed"
    assert b"".join([p async for p in async_gzip.aiter_bytes()]) == b"streamed"
    assert list(sync_text.iter_text()) == ["hi", "ト", "\ufffd"]
    assert [p async for p in async_text.aiter_text()] == ["hi", "ト", "\ufffd"]
    assert [p async for p in async_raw.aiter_raw()] == [b"ab", b"cd"]
    assert byte_calls == 0
    assert text_calls == 0

    chunked_text = httpx.Response(200, content=b"abcdef")
    assert list(chunked_text.iter_text(chunk_size=3)) == ["abc", "def"]
    chunked_bytes = httpx.Response(200, content=streaming_body())
    assert list(chunked_bytes.iter_bytes(chunk_size=5)) == [b"Hello", b", wor", b"ld!"]
    assert byte_calls == 1
    assert text_calls == 1


@pytest.mark.anyio
async def test_response_read_and_aread_honor_instance_and_class_overrides(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    sync_close_response = httpx.Response(200, stream=ByteStream(b"abc"))
    original_close = sync_close_response.close

    def instance_close() -> None:
        events.append("instance_close")
        original_close()

    monkeypatch.setattr(sync_close_response, "close", instance_close)
    assert sync_close_response.read() == b"abc"
    assert sync_close_response.is_closed is True

    async_close_response = httpx.Response(200, stream=ByteStream(b"abc"))
    original_aclose = async_close_response.aclose

    async def instance_aclose() -> None:
        events.append("instance_aclose")
        await original_aclose()

    monkeypatch.setattr(async_close_response, "aclose", instance_aclose)
    assert await async_close_response.aread() == b"abc"
    assert async_close_response.is_closed is True

    sync_iter_response = httpx.Response(200, stream=ByteStream(b"abc"))

    def instance_iter_bytes(
        chunk_size: int | None = None,
    ) -> typing.Iterator[bytes]:
        events.append("instance_iter_bytes")
        yield b"override"

    monkeypatch.setattr(sync_iter_response, "iter_bytes", instance_iter_bytes)
    assert sync_iter_response.read() == b"override"
    assert sync_iter_response.is_closed is False

    async_iter_response = httpx.Response(200, stream=ByteStream(b"abc"))

    async def instance_aiter_bytes(
        chunk_size: int | None = None,
    ) -> typing.AsyncIterator[bytes]:
        events.append("instance_aiter_bytes")
        yield b"aoverride"

    monkeypatch.setattr(async_iter_response, "aiter_bytes", instance_aiter_bytes)
    assert await async_iter_response.aread() == b"aoverride"
    assert async_iter_response.is_closed is False

    original_cls_close = httpx.Response.close
    original_cls_aclose = httpx.Response.aclose

    def cls_close(self: httpx.Response) -> None:
        events.append("cls_close")
        original_cls_close(self)

    async def cls_aclose(self: httpx.Response) -> None:
        events.append("cls_aclose")
        await original_cls_aclose(self)

    monkeypatch.setattr(httpx.Response, "close", cls_close)
    monkeypatch.setattr(httpx.Response, "aclose", cls_aclose)

    cls_sync = httpx.Response(200, stream=ByteStream(b"hi"))
    cls_async = httpx.Response(200, stream=ByteStream(b"hi"))

    assert cls_sync.read() == b"hi"
    assert await cls_async.aread() == b"hi"
    assert events == [
        "instance_close",
        "instance_aclose",
        "instance_iter_bytes",
        "instance_aiter_bytes",
        "cls_close",
        "cls_aclose",
    ]


@pytest.mark.anyio
async def test_iter_bytes_filters_empty_chunks_from_overridden_iter_raw() -> None:
    class EmptyChunkRawResponse(httpx.Response):
        def iter_raw(self, chunk_size: int | None = None) -> typing.Iterator[bytes]:
            yield b""
            yield b"hi"
            yield b""

        async def aiter_raw(
            self, chunk_size: int | None = None
        ) -> typing.AsyncIterator[bytes]:
            yield b""
            yield b"hi"
            yield b""

    sync_response = EmptyChunkRawResponse(200, stream=ByteStream(b"hi"))
    async_response = EmptyChunkRawResponse(200, stream=ByteStream(b"hi"))

    assert list(sync_response.iter_bytes()) == [b"hi"]
    assert [chunk async for chunk in async_response.aiter_bytes()] == [b"hi"]

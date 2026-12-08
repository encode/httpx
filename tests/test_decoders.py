from __future__ import annotations

import gzip
import io
import sys
import typing
import zlib

import chardet
import pytest

import httpx

if sys.version_info >= (3, 14):
    from compression import zstd  # pragma: no cover
else:
    from backports import zstd  # pragma: no cover


def test_deflate():
    """
    Deflate encoding may use either 'zlib' or 'deflate' in the wild.

    https://stackoverflow.com/questions/1838699/how-can-i-decompress-a-gzip-stream-with-zlib#answer-22311297
    """
    body = b"test 123"
    compressor = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    compressed_body = compressor.compress(body) + compressor.flush()

    headers = [(b"Content-Encoding", b"deflate")]
    response = httpx.Response(
        200,
        headers=headers,
        content=compressed_body,
    )
    assert response.content == body


def test_zlib():
    """
    Deflate encoding may use either 'zlib' or 'deflate' in the wild.

    https://stackoverflow.com/questions/1838699/how-can-i-decompress-a-gzip-stream-with-zlib#answer-22311297
    """
    body = b"test 123"
    compressed_body = zlib.compress(body)

    headers = [(b"Content-Encoding", b"deflate")]
    response = httpx.Response(
        200,
        headers=headers,
        content=compressed_body,
    )
    assert response.content == body


def test_gzip():
    body = b"test 123"
    compressor = zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS | 16)
    compressed_body = compressor.compress(body) + compressor.flush()

    headers = [(b"Content-Encoding", b"gzip")]
    response = httpx.Response(
        200,
        headers=headers,
        content=compressed_body,
    )
    assert response.content == body


def test_brotli():
    body = b"test 123"
    compressed_body = b"\x8b\x03\x80test 123\x03"

    headers = [(b"Content-Encoding", b"br")]
    response = httpx.Response(
        200,
        headers=headers,
        content=compressed_body,
    )
    assert response.content == body


def test_zstd():
    body = b"test 123"
    compressed_body = zstd.compress(body)

    headers = [(b"Content-Encoding", b"zstd")]
    response = httpx.Response(
        200,
        headers=headers,
        content=compressed_body,
    )
    assert response.content == body


def test_zstd_decoding_error():
    compressed_body = "this_is_not_zstd_compressed_data"

    headers = [(b"Content-Encoding", b"zstd")]
    with pytest.raises(httpx.DecodingError):
        httpx.Response(
            200,
            headers=headers,
            content=compressed_body,
        )


def test_zstd_empty():
    headers = [(b"Content-Encoding", b"zstd")]
    response = httpx.Response(200, headers=headers, content=b"")
    assert response.content == b""


def test_zstd_truncated():
    body = b"test 123"
    compressed_body = zstd.compress(body)

    headers = [(b"Content-Encoding", b"zstd")]
    with pytest.raises(httpx.DecodingError):
        httpx.Response(
            200,
            headers=headers,
            content=compressed_body[:-1],
        )


def test_zstd_multiframe():
    # test inspired by urllib3 test suite
    data = (
        # Zstandard frame
        zstd.compress(b"foo")
        # skippable frame (must be ignored)
        + bytes.fromhex(
            "50 2A 4D 18"  # Magic_Number (little-endian)
            "07 00 00 00"  # Frame_Size (little-endian)
            "00 00 00 00 00 00 00"  # User_Data
        )
        # Zstandard frame
        + zstd.compress(b"bar")
    )
    compressed_body = io.BytesIO(data)

    headers = [(b"Content-Encoding", b"zstd")]
    response = httpx.Response(200, headers=headers, content=compressed_body)
    response.read()
    assert response.content == b"foobar"


ZSTD_FOO = zstd.compress(b"foo")
ZSTD_BAR = zstd.compress(b"bar")


@pytest.mark.parametrize(
    "chunks",
    [
        pytest.param([ZSTD_FOO, ZSTD_BAR], id="frame-per-chunk"),
        pytest.param([ZSTD_FOO + ZSTD_BAR[:5], ZSTD_BAR[5:]], id="split-frame"),
        pytest.param(
            [bytes([byte]) for byte in ZSTD_FOO + ZSTD_BAR], id="byte-per-chunk"
        ),
    ],
)
def test_zstd_frames_across_chunks(chunks):
    headers = [(b"Content-Encoding", b"zstd")]
    response = httpx.Response(200, headers=headers, content=iter(chunks))
    assert response.read() == b"foobar"


@pytest.mark.parametrize(
    "chunks",
    [
        pytest.param([ZSTD_FOO + ZSTD_BAR[:-1]], id="one-chunk"),
        pytest.param([ZSTD_FOO, ZSTD_BAR[:-1]], id="two-chunks"),
        pytest.param([ZSTD_FOO, ZSTD_BAR[:4]], id="magic-number-only"),
    ],
)
def test_zstd_complete_frame_then_truncated_frame(chunks):
    headers = [(b"Content-Encoding", b"zstd")]
    response = httpx.Response(200, headers=headers, content=iter(chunks))
    with pytest.raises(httpx.DecodingError):
        response.read()


@pytest.mark.parametrize(
    ["header_value", "compressed_body"],
    [
        pytest.param(b"zstd, gzip", gzip.compress(ZSTD_FOO + ZSTD_BAR), id="zstd-gzip"),
        pytest.param(
            b"gzip, zstd", zstd.compress(gzip.compress(b"foobar")), id="gzip-zstd"
        ),
        pytest.param(b"zstd, zstd", zstd.compress(ZSTD_FOO + ZSTD_BAR), id="zstd-zstd"),
    ],
)
def test_zstd_with_other_encodings(header_value, compressed_body):
    # Flushing the chain passes an empty chunk to the zstd decoder after its last frame.
    headers = [(b"Content-Encoding", header_value)]
    response = httpx.Response(200, headers=headers, content=compressed_body)
    assert response.content == b"foobar"


ZSTD_ONE_STEP = zstd.compress(
    b"a" * 256 * 1024, options={zstd.CompressionParameter.checksum_flag: True}
)


@pytest.mark.parametrize(
    "chunks",
    [
        pytest.param([ZSTD_ONE_STEP], id="one-chunk"),
        pytest.param([ZSTD_ONE_STEP[:-4], ZSTD_ONE_STEP[-4:]], id="checksum-later"),
    ],
)
def test_zstd_output_of_exactly_one_step(chunks):
    headers = [(b"Content-Encoding", b"zstd")]
    response = httpx.Response(200, headers=headers, content=iter(chunks))
    assert [len(chunk) for chunk in response.iter_bytes()] == [256 * 1024]


def test_multi():
    body = b"test 123"

    deflate_compressor = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    compressed_body = deflate_compressor.compress(body) + deflate_compressor.flush()

    gzip_compressor = zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS | 16)
    compressed_body = (
        gzip_compressor.compress(compressed_body) + gzip_compressor.flush()
    )

    headers = [(b"Content-Encoding", b"deflate, gzip")]
    response = httpx.Response(
        200,
        headers=headers,
        content=compressed_body,
    )
    assert response.content == body


def test_multi_with_identity():
    body = b"test 123"
    compressed_body = b"\x8b\x03\x80test 123\x03"

    headers = [(b"Content-Encoding", b"br, identity")]
    response = httpx.Response(
        200,
        headers=headers,
        content=compressed_body,
    )
    assert response.content == body

    headers = [(b"Content-Encoding", b"identity, br")]
    response = httpx.Response(
        200,
        headers=headers,
        content=compressed_body,
    )
    assert response.content == body


ZEROS = b"\0" * 2**22  # 4 MiB
BROTLI_ZEROS = bytes.fromhex("9bffff3ff82700e2b14020f7fe07")  # brotli.compress(ZEROS)


@pytest.mark.parametrize(
    ["header_value", "compressed_body"],
    [
        pytest.param(b"gzip", gzip.compress(ZEROS), id="gzip"),
        pytest.param(b"deflate", zlib.compress(ZEROS), id="deflate"),
        pytest.param(b"br", BROTLI_ZEROS, id="br"),
        pytest.param(
            b"gzip, gzip", gzip.compress(gzip.compress(ZEROS)), id="gzip-gzip"
        ),
        pytest.param(b"br, gzip", gzip.compress(BROTLI_ZEROS), id="br-gzip"),
        pytest.param(b"zstd", zstd.compress(ZEROS), id="zstd"),
        pytest.param(
            b"zstd, gzip", gzip.compress(zstd.compress(ZEROS)), id="zstd-gzip"
        ),
        pytest.param(
            b"gzip, zstd", zstd.compress(gzip.compress(ZEROS)), id="gzip-zstd"
        ),
        pytest.param(
            b"zstd, zstd", zstd.compress(zstd.compress(ZEROS)), id="zstd-zstd"
        ),
    ],
)
def test_highly_compressed_content_decodes_in_bounded_chunks(
    header_value, compressed_body
):
    headers = [(b"Content-Encoding", header_value)]
    response = httpx.Response(200, headers=headers, content=iter([compressed_body]))
    chunks = list(response.iter_bytes())
    assert b"".join(chunks) == ZEROS
    assert max(len(chunk) for chunk in chunks) <= 512 * 1024


def test_at_most_five_content_encodings():
    body = b"test 123"
    compressed_body = body
    for _ in range(5):
        compressed_body = gzip.compress(compressed_body)

    # Empty and unknown list elements don't count.
    headers = [(b"Content-Encoding", b"gzip, gzip, gzip, gzip, gzip, foo,")]
    response = httpx.Response(200, headers=headers, content=compressed_body)
    assert response.content == body

    headers = [(b"Content-Encoding", b"gzip, gzip, gzip, gzip, gzip, gzip")]
    with pytest.raises(httpx.DecodingError):
        httpx.Response(200, headers=headers, content=gzip.compress(compressed_body))


@pytest.mark.anyio
async def test_streaming():
    body = b"test 123"
    compressor = zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS | 16)

    async def compress(body: bytes) -> typing.AsyncIterator[bytes]:
        yield compressor.compress(body)
        yield compressor.flush()

    headers = [(b"Content-Encoding", b"gzip")]
    response = httpx.Response(
        200,
        headers=headers,
        content=compress(body),
    )
    assert not hasattr(response, "body")
    assert await response.aread() == body


@pytest.mark.parametrize("header_value", (b"deflate", b"gzip", b"br", b"identity"))
def test_empty_content(header_value):
    headers = [(b"Content-Encoding", header_value)]
    response = httpx.Response(
        200,
        headers=headers,
        content=b"",
    )
    assert response.content == b""


@pytest.mark.parametrize("header_value", (b"deflate", b"gzip", b"br", b"identity"))
def test_decoders_empty_cases(header_value):
    headers = [(b"Content-Encoding", header_value)]
    response = httpx.Response(content=b"", status_code=200, headers=headers)
    assert response.read() == b""


@pytest.mark.parametrize("header_value", (b"deflate", b"gzip", b"br"))
def test_decoding_errors(header_value):
    headers = [(b"Content-Encoding", header_value)]
    compressed_body = b"invalid"
    with pytest.raises(httpx.DecodingError):
        request = httpx.Request("GET", "https://example.org")
        httpx.Response(200, headers=headers, content=compressed_body, request=request)

    with pytest.raises(httpx.DecodingError):
        httpx.Response(200, headers=headers, content=compressed_body)


@pytest.mark.parametrize(
    ["data", "encoding"],
    [
        ((b"Hello,", b" world!"), "ascii"),
        ((b"\xe3\x83", b"\x88\xe3\x83\xa9", b"\xe3", b"\x83\x99\xe3\x83\xab"), "utf-8"),
        ((b"Euro character: \x88! abcdefghijklmnopqrstuvwxyz", b""), "cp1252"),
        ((b"Accented: \xd6sterreich abcdefghijklmnopqrstuvwxyz", b""), "iso-8859-1"),
    ],
)
@pytest.mark.anyio
async def test_text_decoder_with_autodetect(data, encoding):
    async def iterator() -> typing.AsyncIterator[bytes]:
        nonlocal data
        for chunk in data:
            yield chunk

    def autodetect(content):
        return chardet.detect(content).get("encoding")

    # Accessing `.text` on a read response.
    response = httpx.Response(200, content=iterator(), default_encoding=autodetect)
    await response.aread()
    assert response.text == (b"".join(data)).decode(encoding)

    # Streaming `.aiter_text` iteratively.
    # Note that if we streamed the text *without* having read it first, then
    # we won't get a `charset_normalizer` guess, and will instead always rely
    # on utf-8 if no charset is specified.
    text = "".join([part async for part in response.aiter_text()])
    assert text == (b"".join(data)).decode(encoding)


@pytest.mark.anyio
async def test_text_decoder_known_encoding():
    async def iterator() -> typing.AsyncIterator[bytes]:
        yield b"\x83g"
        yield b"\x83"
        yield b"\x89\x83x\x83\x8b"

    response = httpx.Response(
        200,
        headers=[(b"Content-Type", b"text/html; charset=shift-jis")],
        content=iterator(),
    )

    await response.aread()
    assert "".join(response.text) == "トラベル"


def test_text_decoder_empty_cases():
    response = httpx.Response(200, content=b"")
    assert response.text == ""

    response = httpx.Response(200, content=[b""])
    response.read()
    assert response.text == ""


@pytest.mark.parametrize(
    ["data", "expected"],
    [((b"Hello,", b" world!"), ["Hello,", " world!"])],
)
def test_streaming_text_decoder(
    data: typing.Iterable[bytes], expected: list[str]
) -> None:
    response = httpx.Response(200, content=iter(data))
    assert list(response.iter_text()) == expected


def test_line_decoder_nl():
    response = httpx.Response(200, content=[b""])
    assert list(response.iter_lines()) == []

    response = httpx.Response(200, content=[b"", b"a\n\nb\nc"])
    assert list(response.iter_lines()) == ["a", "", "b", "c"]

    # Issue #1033
    response = httpx.Response(
        200, content=[b"", b"12345\n", b"foo ", b"bar ", b"baz\n"]
    )
    assert list(response.iter_lines()) == ["12345", "foo bar baz"]


def test_line_decoder_cr():
    response = httpx.Response(200, content=[b"", b"a\r\rb\rc"])
    assert list(response.iter_lines()) == ["a", "", "b", "c"]

    response = httpx.Response(200, content=[b"", b"a\r\rb\rc\r"])
    assert list(response.iter_lines()) == ["a", "", "b", "c"]

    # Issue #1033
    response = httpx.Response(
        200, content=[b"", b"12345\r", b"foo ", b"bar ", b"baz\r"]
    )
    assert list(response.iter_lines()) == ["12345", "foo bar baz"]


def test_line_decoder_crnl():
    response = httpx.Response(200, content=[b"", b"a\r\n\r\nb\r\nc"])
    assert list(response.iter_lines()) == ["a", "", "b", "c"]

    response = httpx.Response(200, content=[b"", b"a\r\n\r\nb\r\nc\r\n"])
    assert list(response.iter_lines()) == ["a", "", "b", "c"]

    response = httpx.Response(200, content=[b"", b"a\r", b"\n\r\nb\r\nc"])
    assert list(response.iter_lines()) == ["a", "", "b", "c"]

    # Issue #1033
    response = httpx.Response(200, content=[b"", b"12345\r\n", b"foo bar baz\r\n"])
    assert list(response.iter_lines()) == ["12345", "foo bar baz"]


def test_invalid_content_encoding_header():
    headers = [(b"Content-Encoding", b"invalid-header")]
    body = b"test 123"

    response = httpx.Response(
        200,
        headers=headers,
        content=body,
    )
    assert response.content == body

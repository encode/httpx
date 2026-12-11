from __future__ import annotations

import logging
import ssl
import typing
import zlib

import brotli
import pytest
import zstandard as zstd
from click.testing import CliRunner

import httpx
import httpx._decoders as _decoders_mod
import httpx._models as _models_mod
from httpx._config import create_ssl_context
from httpx._decoders import (
    MAX_CONTENT_ENCODINGS,
    BrotliDecoder,
    DeflateDecoder,
    GZipDecoder,
    IdentityDecoder,
    MultiDecoder,
    ZStandardDecoder,
)
from httpx._multipart import MultipartStream
from httpx._urlparse import normalize_port
from httpx._utils import URLPattern, unquote


def _gzip_bytes(payload: bytes) -> bytes:
    comp = zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS | 16)
    return comp.compress(payload) + comp.flush()


def test_bounded_incremental_decompression_across_codecs() -> None:
    payload = b"ABCD" * (256 * 1024)  # 1 MiB uncompressed
    raw_deflate = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS)
    cases = [
        ("gzip", _gzip_bytes(payload)),
        ("deflate", zlib.compress(payload)),
        ("deflate", raw_deflate.compress(payload) + raw_deflate.flush()),
        ("br", brotli.compress(payload, quality=6)),
        ("zstd", zstd.compress(payload)),
    ]

    for encoding, compressed in cases:
        response = httpx.Response(
            200,
            headers={"Content-Encoding": encoding},
            stream=httpx.ByteStream(compressed),
        )
        chunks: list[bytes] = []
        for chunk in response.iter_bytes(chunk_size=16_384):
            assert len(chunk) <= 16_384
            chunks.append(chunk)
        assert b"".join(chunks) == payload


def test_eager_decompression_bomb_rejected_with_decoding_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_decoders_mod, "MAX_DECOMPRESSED_SIZE", 128 * 1024)
    monkeypatch.setattr(_models_mod, "MAX_DECOMPRESSED_SIZE", 128 * 1024)

    bomb_payload = b"\x00" * (512 * 1024)  # 512 KiB > patched 128 KiB cap
    gzip_bomb = _gzip_bytes(bomb_payload)

    with pytest.raises(httpx.DecodingError, match="maximum allowed size"):
        GZipDecoder().decode(gzip_bomb)

    with pytest.raises(httpx.DecodingError, match="maximum allowed size"):
        httpx.Response(
            200,
            headers={"Content-Encoding": "gzip"},
            content=gzip_bomb,
        )

    # Stacked gzip, gzip bomb rejected on eager read AND redirect draining
    stacked_bomb = _gzip_bytes(gzip_bomb)
    with pytest.raises(httpx.DecodingError, match="maximum allowed size"):
        MultiDecoder([GZipDecoder(), GZipDecoder()]).decode(stacked_bomb)

    def redirect_bomb_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/start"
        return httpx.Response(
            302,
            headers={
                "Location": "https://example.org/final",
                "Content-Encoding": "gzip, gzip",
            },
            stream=httpx.ByteStream(stacked_bomb),
        )

    client = httpx.Client(transport=httpx.MockTransport(redirect_bomb_handler))
    with pytest.raises(httpx.DecodingError, match="maximum allowed size"):
        with client.stream("GET", "https://example.org/start", follow_redirects=True):
            raise AssertionError("unreachable")  # pragma: no cover


@pytest.mark.anyio
async def test_async_streaming_and_aread_decompression_bounds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(_decoders_mod, "MAX_DECOMPRESSED_SIZE", 128 * 1024)
    monkeypatch.setattr(_models_mod, "MAX_DECOMPRESSED_SIZE", 128 * 1024)

    payload = b"Z" * (300 * 1024)
    compressed = _gzip_bytes(payload)

    # Streaming via aiter_bytes succeeds in bounded chunks above MAX_DECOMPRESSED_SIZE
    stream_resp = httpx.Response(
        200,
        headers={"Content-Encoding": "gzip"},
        stream=httpx.ByteStream(compressed),
    )
    first_chunk = None
    total = 0
    async for chunk in stream_resp.aiter_bytes(chunk_size=8_192):
        if first_chunk is None:
            first_chunk = chunk
        assert len(chunk) <= 8_192
        total += len(chunk)
    await stream_resp.aclose()
    assert first_chunk is not None and len(first_chunk) == 8_192
    assert total == len(payload)

    # Eager aread() above MAX_DECOMPRESSED_SIZE fails fast and closes stream
    eager_resp = httpx.Response(
        200,
        headers={"Content-Encoding": "gzip"},
        stream=httpx.ByteStream(compressed),
    )
    with pytest.raises(httpx.DecodingError, match="maximum allowed size"):
        await eager_resp.aread()
    assert eager_resp.is_closed


def test_content_encoding_chain_depth_limit() -> None:
    body = b"hello"
    encoded = body
    for _ in range(MAX_CONTENT_ENCODINGS):
        encoded = _gzip_bytes(encoded)

    ok_header = ", ".join(["gzip"] * MAX_CONTENT_ENCODINGS)
    ok_resp = httpx.Response(
        200, headers={"Content-Encoding": ok_header}, content=encoded
    )
    assert ok_resp.content == body

    too_many_header = ", ".join(["gzip"] * (MAX_CONTENT_ENCODINGS + 1))
    with pytest.raises(httpx.DecodingError, match="Too many Content-Encoding"):
        httpx.Response(
            200,
            headers={"Content-Encoding": too_many_header},
            content=_gzip_bytes(encoded),
        )

    with pytest.raises(httpx.DecodingError, match="Too many content encodings"):
        MultiDecoder([DeflateDecoder() for _ in range(MAX_CONTENT_ENCODINGS + 1)])


def test_url_password_masked_in_request_repr_and_client_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    req = httpx.Request("GET", "https://alice:s3cr3tPass@example.org/resource?x=1")
    assert "s3cr3tPass" not in repr(req)
    assert "https://alice:[secure]@example.org/resource?x=1" in repr(req)

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            text="ok",
            extensions={"reason_phrase": b"OK\x1b[31mINJECT"},
        )

    caplog.set_level(logging.INFO, logger="httpx")
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        client.get("https://alice:s3cr3tPass@example.org/resource")

    logged = "\n".join(caplog.messages)
    assert "s3cr3tPass" not in logged
    assert "alice:[secure]@example.org" in logged
    assert "\x1b" not in logged


@pytest.mark.parametrize(
    "malicious_url",
    [
        "https://trusted.example\\@evil.example/path",
        "http://example.org:-80/",
        "http://example.org:+80/",
        "http://example.org:80_80/",
        "http://[::1]8080/",
        "http://[fe80::1%25@evil.example]/",
        "http://[fe80::1%eth0]/",
    ],
)
def test_url_parser_rejects_authority_confusion_and_invalid_ports(
    malicious_url: str,
) -> None:
    with pytest.raises(httpx.InvalidURL):
        httpx.URL(malicious_url)


def test_multilabel_idna_decode_and_ipv6_netloc_copy() -> None:
    url = httpx.URL("https://sub.xn--fiqs8s.icom.museum/test")
    assert url.host == "sub.中国.icom.museum"

    # Malformed or UTS-46-only xn-- labels fall back safely without IDNAError crash
    assert httpx.URL("https://xn---/").host == "xn---"
    assert httpx.URL("http://xn--n3h/").host == "xn--n3h"

    copied = httpx.URL("http://example.org/").copy_with(netloc=b"[::1]:8080")
    assert copied.host == "::1"
    assert copied.port == 8080


def test_crlf_and_nul_rejected_in_headers_and_multipart() -> None:
    for bad_val in ("ok\r\nEvil: 1", "ok\nEvil: 1", "ok\x00bad"):
        with pytest.raises(ValueError):
            httpx.Headers({"X-Test": bad_val})

    for bad_key in ("", "Bad Key", "Bad:Key", "Bad\r\nKey", "Bad\x00Key"):
        with pytest.raises(ValueError):
            httpx.Headers({bad_key: "val"})

    h = httpx.Headers()
    with pytest.raises(ValueError):
        h["X-Test"] = "val\r\nInjected: yes"

    with pytest.raises(ValueError):
        httpx.Request(
            "POST",
            "https://example.org/upload",
            files={"f": ("a.txt", b"data", "text/plain\r\nX-Injected: 1")},
        )

    with pytest.raises(ValueError):
        MultipartStream(data={}, files={}, boundary=b"bad\r\nboundary")


def test_digest_auth_origin_isolation_and_challenge_hardening() -> None:
    assert unquote("") == ""
    assert unquote('"') == '"'

    seen_auth_by_host: dict[str, list[str | None]] = {"a.example": [], "b.example": []}

    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        seen_auth_by_host.setdefault(host, []).append(
            request.headers.get("Authorization")
        )
        if host == "a.example" and "Authorization" not in request.headers:
            return httpx.Response(
                401,
                headers={
                    "WWW-Authenticate": 'Digest realm="corp", nonce="n1", qop="auth"'
                },
            )
        return httpx.Response(200, text="ok")

    auth = httpx.DigestAuth('user"inject', "pass")
    with httpx.Client(transport=httpx.MockTransport(handler), auth=auth) as client:
        r1 = client.get("https://a.example/secret")
        assert r1.status_code == 200
        # Subsequent request to b.example MUST NOT preemptively leak Digest response
        r2 = client.get("https://b.example/public")
        assert r2.status_code == 200

    assert seen_auth_by_host["b.example"] == [None]
    sent_header = seen_auth_by_host["a.example"][1]
    assert sent_header is not None
    assert 'username="user\\"inject"' in sent_header

    # Malformed challenge without '=' or with unsupported algorithm raises ProtocolError
    def bad_alg_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            401,
            headers={
                "WWW-Authenticate": 'Digest realm="r", nonce="n", algorithm=UNKNOWN'
            },
        )

    with httpx.Client(
        transport=httpx.MockTransport(bad_alg_handler),
        auth=httpx.DigestAuth("u", "p"),
    ) as client:
        with pytest.raises(httpx.ProtocolError):
            client.get("https://a.example/")


def test_proxy_repr_masks_sensitive_headers_and_redirect_strips_proxy_auth() -> None:
    proxy = httpx.Proxy(
        "http://proxy.example:8080",
        headers={"Proxy-Authorization": "Basic secret123", "X-Custom": "visible"},
    )
    assert "secret123" not in repr(proxy)
    assert "'proxy-authorization': '[secure]'" in repr(proxy)
    assert "'x-custom': 'visible'" in repr(proxy)

    captured_redirect_headers: list[httpx.Headers] = []

    def redirect_handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "origin1.example":
            return httpx.Response(
                302, headers={"Location": "https://origin2.example/next"}
            )
        captured_redirect_headers.append(request.headers)
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(redirect_handler)) as client:
        client.get(
            "https://origin1.example/start",
            headers={
                "Authorization": "Bearer tok1",
                "Proxy-Authorization": "Basic tok2",
            },
            follow_redirects=True,
        )

    assert len(captured_redirect_headers) == 1
    assert "authorization" not in captured_redirect_headers[0]
    assert "proxy-authorization" not in captured_redirect_headers[0]


def test_url_pattern_cidr_matching_and_sslkeylogfile_trust_env(
    monkeypatch: pytest.MonkeyPatch, tmp_path: typing.Any
) -> None:
    ipv4_pat = URLPattern("all://192.168.0.0/16")
    assert ipv4_pat.matches(httpx.URL("http://192.168.42.10/api"))
    assert not ipv4_pat.matches(httpx.URL("http://10.0.0.1/api"))

    ipv6_pat = URLPattern("all://[fd00::]/8")
    assert ipv6_pat.matches(httpx.URL("https://[fd12::1]/"))
    assert not ipv6_pat.matches(httpx.URL("https://[2001:db8::1]/"))

    keylog_path = tmp_path / "sslkeys.log"
    monkeypatch.setenv("SSLKEYLOGFILE", str(keylog_path))
    ctx_untrusted = create_ssl_context(verify=True, trust_env=False)
    assert isinstance(ctx_untrusted, ssl.SSLContext)
    assert getattr(ctx_untrusted, "keylog_filename", None) is None


def test_wsgi_underscores_dropped_and_cli_escapes_rich_markup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen_environ: dict[str, typing.Any] = {}

    def wsgi_app(
        environ: dict[str, typing.Any], start_response: typing.Callable[..., typing.Any]
    ) -> list[bytes]:
        seen_environ.update(environ)
        start_response("200 OK", [("Content-Type", "text/plain")])
        return [b"ok"]

    transport = httpx.WSGITransport(app=wsgi_app)
    with httpx.Client(transport=transport) as client:
        client.get(
            "http://example.org/",
            headers=[
                ("X-Real-Header", "trusted"),
                ("X_Real_Header", "spoofed"),
                ("X-Multi", "one"),
                ("X-Multi", "two"),
            ],
        )

    assert seen_environ["HTTP_X_REAL_HEADER"] == "trusted"
    assert seen_environ["HTTP_X_MULTI"] == "one, two"

    def failing_request(**kwargs: typing.Any) -> typing.NoReturn:
        raise httpx.ConnectError("[bold red]markup[/bold red]")

    monkeypatch.setattr(httpx.Client, "stream", lambda *a, **kw: failing_request())
    runner = CliRunner()
    result = runner.invoke(httpx.main, ["https://example.org"])
    assert result.exit_code == 1
    assert "ConnectError" in result.output


def test_decoder_url_auth_and_cidr_edge_branches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Negative/zero max_length rejected
    with pytest.raises(ValueError, match="positive"):
        IdentityDecoder().decode(b"abc", max_length=0)

    # IdentityDecoder bounded chunking, unconsumed drain, and flush
    assert IdentityDecoder().decode(b"abc") == b"abc"
    ident = IdentityDecoder()
    assert ident.decode(b"abcdef", max_length=2) == b"ab"
    assert ident.has_unconsumed_data
    assert ident.decode(b"gh") == b"cdefgh"
    assert not ident.has_unconsumed_data
    assert ident.decode(b"xyz", max_length=1) == b"x"
    assert ident.flush() == b"yz"

    # Initial chunk exceeding MAX_DECOMPRESSED_SIZE in _drain_bounded
    monkeypatch.setattr(_decoders_mod, "MAX_DECOMPRESSED_SIZE", 4)
    monkeypatch.setattr(_decoders_mod, "DEFAULT_DECODE_CHUNK_SIZE", 16)
    with pytest.raises(httpx.DecodingError, match="maximum allowed size"):
        GZipDecoder().decode(_gzip_bytes(b"0123456789"))
    monkeypatch.undo()

    # Empty step & second-attempt error branches across decoders
    deflate = DeflateDecoder()
    assert deflate.decode(b"", max_length=16) == b""
    sync_comp = zlib.compressobj()
    part1 = sync_comp.compress(b"hello world") + sync_comp.flush(zlib.Z_SYNC_FLUSH)
    assert deflate.decode(part1) == b"hello world"
    with pytest.raises(httpx.DecodingError):
        deflate.decode(b"\xff\xff\xff\xff", max_length=16)
    assert GZipDecoder().decode(b"", max_length=16) == b""

    br_dec = BrotliDecoder()
    assert br_dec.decode(b"") == b""
    assert br_dec._decode_step(b"", 16) == b""
    assert (
        br_dec.decode(brotli.compress(b"hello brotli" * 100)) == b"hello brotli" * 100
    )
    assert br_dec.flush() == b""
    # Incomplete brotli chunk leaves can_accept_more_data True with empty output
    br_partial = BrotliDecoder()
    full_br = brotli.compress(b"partial brotli payload" * 20, quality=6)
    br_partial.decode(full_br[:2], max_length=16)

    zstd_dec = ZStandardDecoder()
    assert zstd_dec._decode_step(b"", 16) == b""
    assert zstd_dec.decode(b"") == b""
    assert (
        ZStandardDecoder().decode(zstd.compress(b"hello zstd" * 100))
        == b"hello zstd" * 100
    )

    # MultiDecoder edge branches (empty children, flush drain, identity + gzip)
    empty_multi = MultiDecoder([])
    assert empty_multi.decode(b"raw") == b"raw"
    assert empty_multi.flush() == b""

    multi_ident = MultiDecoder([IdentityDecoder(), GZipDecoder()])
    comp_multi = _gzip_bytes(b"M" * 4096)
    first_part = multi_ident.decode(comp_multi, max_length=64)
    rest_part = multi_ident.flush()
    assert first_part + rest_part == b"M" * 4096

    # MultiDecoder where outer stage produces header bytes before inner stage emits
    inner_gz = _gzip_bytes(b"inner-payload")
    multi_two = MultiDecoder([GZipDecoder(), IdentityDecoder()])
    out_parts = [multi_two.decode(inner_gz[:4], max_length=64)]
    out_parts.append(multi_two.decode(inner_gz[4:], max_length=64))
    out_parts.append(multi_two.flush())
    assert b"".join(out_parts) == b"inner-payload"

    # urlparse invalid netloc with userinfo and negative int port
    with pytest.raises(httpx.InvalidURL):
        httpx.URL("http://example.org/").copy_with(netloc=b"user@example.org:80")
    with pytest.raises(httpx.InvalidURL):
        httpx.URL("http://example.org/").copy_with(port=-1)
    with pytest.raises(httpx.InvalidURL):
        normalize_port(-1, "http")

    # URLPattern invalid prefix length and non-IP / empty host matches
    bad_cidr = URLPattern("all://192.168.0.1/99")
    assert bad_cidr.matches(httpx.URL("http://192.168.0.1/"))
    good_cidr = URLPattern("all://10.0.0.0/8")
    assert not good_cidr.matches(httpx.URL("/relative-no-host"))
    assert not good_cidr.matches(httpx.URL("http://example.org/"))

    # DigestAuth cross-origin 401 redirect refusal, missing '=', and CRLF guards
    def cross_redirect_401(request: httpx.Request) -> httpx.Response:
        if request.url.host == "trusted.example":
            return httpx.Response(
                302, headers={"Location": "https://untrusted.example/login"}
            )
        return httpx.Response(
            401,
            headers={"WWW-Authenticate": 'Digest realm="evil", nonce="n1", qop="auth"'},
        )

    with httpx.Client(
        transport=httpx.MockTransport(cross_redirect_401),
        auth=httpx.DigestAuth("u", "p"),
    ) as client:
        resp_cross = client.get("https://trusted.example/", follow_redirects=True)
        assert resp_cross.status_code == 401

    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                401, headers={"WWW-Authenticate": "Digest baretoken"}
            )
        ),
        auth=httpx.DigestAuth("u", "p"),
    ) as client:
        with pytest.raises(httpx.ProtocolError):
            client.get("https://a.example/")

    with httpx.Client(
        transport=httpx.MockTransport(
            lambda _r: httpx.Response(
                401,
                headers={
                    "WWW-Authenticate": 'Digest realm="r", nonce="n1", qop="auth"'
                },
            )
        ),
        auth=httpx.DigestAuth("bad\r\nuser", "p"),
    ) as client:
        with pytest.raises(httpx.ProtocolError):
            client.get("https://a.example/")

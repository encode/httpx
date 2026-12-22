import datetime
import gzip
import typing

import pytest

import httpx


def redirects(request: httpx.Request) -> httpx.Response:
    if request.url.scheme not in ("http", "https"):
        raise httpx.UnsupportedProtocol(f"Scheme {request.url.scheme!r} not supported.")

    if request.url.path == "/redirect_301":
        status_code = httpx.codes.MOVED_PERMANENTLY
        content = b"<a href='https://example.org/'>here</a>"
        headers = {"location": "https://example.org/"}
        return httpx.Response(status_code, headers=headers, content=content)

    elif request.url.path == "/redirect_302":
        status_code = httpx.codes.FOUND
        headers = {"location": "https://example.org/"}
        return httpx.Response(status_code, headers=headers)

    elif request.url.path == "/redirect_303":
        status_code = httpx.codes.SEE_OTHER
        headers = {"location": "https://example.org/"}
        return httpx.Response(status_code, headers=headers)

    elif request.url.path == "/relative_redirect":
        status_code = httpx.codes.SEE_OTHER
        headers = {"location": "/"}
        return httpx.Response(status_code, headers=headers)

    elif request.url.path == "/malformed_redirect":
        status_code = httpx.codes.SEE_OTHER
        headers = {"location": "https://:443/"}
        return httpx.Response(status_code, headers=headers)

    elif request.url.path == "/invalid_redirect":
        status_code = httpx.codes.SEE_OTHER
        raw_headers = [(b"location", "https://😇/".encode("utf-8"))]
        return httpx.Response(status_code, headers=raw_headers)

    elif request.url.path == "/no_scheme_redirect":
        status_code = httpx.codes.SEE_OTHER
        headers = {"location": "//example.org/"}
        return httpx.Response(status_code, headers=headers)

    elif request.url.path == "/multiple_redirects":
        params = httpx.QueryParams(request.url.query)
        count = int(params.get("count", "0"))
        redirect_count = count - 1
        status_code = httpx.codes.SEE_OTHER if count else httpx.codes.OK
        if count:
            location = "/multiple_redirects"
            if redirect_count:
                location += f"?count={redirect_count}"
            headers = {"location": location}
        else:
            headers = {}
        return httpx.Response(status_code, headers=headers)

    if request.url.path == "/redirect_loop":
        status_code = httpx.codes.SEE_OTHER
        headers = {"location": "/redirect_loop"}
        return httpx.Response(status_code, headers=headers)

    elif request.url.path == "/cross_domain":
        status_code = httpx.codes.SEE_OTHER
        headers = {"location": "https://example.org/cross_domain_target"}
        return httpx.Response(status_code, headers=headers)

    elif request.url.path == "/cross_domain_target":
        status_code = httpx.codes.OK
        data = {
            "body": request.content.decode("ascii"),
            "headers": dict(request.headers),
        }
        return httpx.Response(status_code, json=data)

    elif request.url.path == "/redirect_body":
        status_code = httpx.codes.PERMANENT_REDIRECT
        headers = {"location": "/redirect_body_target"}
        return httpx.Response(status_code, headers=headers)

    elif request.url.path == "/redirect_no_body":
        status_code = httpx.codes.SEE_OTHER
        headers = {"location": "/redirect_body_target"}
        return httpx.Response(status_code, headers=headers)

    elif request.url.path == "/redirect_body_target":
        data = {
            "body": request.content.decode("ascii"),
            "headers": dict(request.headers),
        }
        return httpx.Response(200, json=data)

    elif request.url.path == "/cross_subdomain":
        if request.headers["Host"] != "www.example.org":
            status_code = httpx.codes.PERMANENT_REDIRECT
            headers = {"location": "https://www.example.org/cross_subdomain"}
            return httpx.Response(status_code, headers=headers)
        else:
            return httpx.Response(200, text="Hello, world!")

    elif request.url.path == "/redirect_custom_scheme":
        status_code = httpx.codes.MOVED_PERMANENTLY
        headers = {"location": "market://details?id=42"}
        return httpx.Response(status_code, headers=headers)

    if request.method == "HEAD":
        return httpx.Response(200)

    return httpx.Response(200, html="<html><body>Hello, world!</body></html>")


def test_redirect_301():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    response = client.post("https://example.org/redirect_301", follow_redirects=True)
    assert response.status_code == httpx.codes.OK
    assert response.url == "https://example.org/"
    assert len(response.history) == 1


def test_redirect_302():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    response = client.post("https://example.org/redirect_302", follow_redirects=True)
    assert response.status_code == httpx.codes.OK
    assert response.url == "https://example.org/"
    assert len(response.history) == 1


def test_redirect_303():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    response = client.get("https://example.org/redirect_303", follow_redirects=True)
    assert response.status_code == httpx.codes.OK
    assert response.url == "https://example.org/"
    assert len(response.history) == 1


def test_next_request():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    request = client.build_request("POST", "https://example.org/redirect_303")
    response = client.send(request, follow_redirects=False)
    assert response.status_code == httpx.codes.SEE_OTHER
    assert response.url == "https://example.org/redirect_303"
    assert response.next_request is not None

    response = client.send(response.next_request, follow_redirects=False)
    assert response.status_code == httpx.codes.OK
    assert response.url == "https://example.org/"
    assert response.next_request is None


@pytest.mark.anyio
async def test_async_next_request():
    async with httpx.AsyncClient(transport=httpx.MockTransport(redirects)) as client:
        request = client.build_request("POST", "https://example.org/redirect_303")
        response = await client.send(request, follow_redirects=False)
        assert response.status_code == httpx.codes.SEE_OTHER
        assert response.url == "https://example.org/redirect_303"
        assert response.next_request is not None

        response = await client.send(response.next_request, follow_redirects=False)
        assert response.status_code == httpx.codes.OK
        assert response.url == "https://example.org/"
        assert response.next_request is None


def test_head_redirect():
    """
    Contrary to Requests, redirects remain enabled by default for HEAD requests.
    """
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    response = client.head("https://example.org/redirect_302", follow_redirects=True)
    assert response.status_code == httpx.codes.OK
    assert response.url == "https://example.org/"
    assert response.request.method == "HEAD"
    assert len(response.history) == 1
    assert response.text == ""


def test_relative_redirect():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    response = client.get(
        "https://example.org/relative_redirect", follow_redirects=True
    )
    assert response.status_code == httpx.codes.OK
    assert response.url == "https://example.org/"
    assert len(response.history) == 1


def test_malformed_redirect():
    # https://github.com/encode/httpx/issues/771
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    response = client.get(
        "http://example.org/malformed_redirect", follow_redirects=True
    )
    assert response.status_code == httpx.codes.OK
    assert response.url == "https://example.org:443/"
    assert len(response.history) == 1


def test_invalid_redirect():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    with pytest.raises(httpx.RemoteProtocolError):
        client.get("http://example.org/invalid_redirect", follow_redirects=True)


def test_no_scheme_redirect():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    response = client.get(
        "https://example.org/no_scheme_redirect", follow_redirects=True
    )
    assert response.status_code == httpx.codes.OK
    assert response.url == "https://example.org/"
    assert len(response.history) == 1


def test_fragment_redirect():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    response = client.get(
        "https://example.org/relative_redirect#fragment", follow_redirects=True
    )
    assert response.status_code == httpx.codes.OK
    assert response.url == "https://example.org/#fragment"
    assert len(response.history) == 1


def test_multiple_redirects():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    response = client.get(
        "https://example.org/multiple_redirects?count=20", follow_redirects=True
    )
    assert response.status_code == httpx.codes.OK
    assert response.url == "https://example.org/multiple_redirects"
    assert len(response.history) == 20
    assert response.history[0].url == "https://example.org/multiple_redirects?count=20"
    assert response.history[1].url == "https://example.org/multiple_redirects?count=19"
    assert len(response.history[0].history) == 0
    assert len(response.history[1].history) == 1


@pytest.mark.anyio
async def test_async_too_many_redirects():
    async with httpx.AsyncClient(transport=httpx.MockTransport(redirects)) as client:
        with pytest.raises(httpx.TooManyRedirects):
            await client.get(
                "https://example.org/multiple_redirects?count=21", follow_redirects=True
            )


def test_sync_too_many_redirects():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    with pytest.raises(httpx.TooManyRedirects):
        client.get(
            "https://example.org/multiple_redirects?count=21", follow_redirects=True
        )


def test_redirect_loop():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    with pytest.raises(httpx.TooManyRedirects):
        client.get("https://example.org/redirect_loop", follow_redirects=True)


def test_cross_domain_redirect_with_auth_header():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    url = "https://example.com/cross_domain"
    headers = {"Authorization": "abc"}
    response = client.get(url, headers=headers, follow_redirects=True)
    assert response.url == "https://example.org/cross_domain_target"
    assert "authorization" not in response.json()["headers"]


def test_cross_domain_https_redirect_with_auth_header():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    url = "http://example.com/cross_domain"
    headers = {"Authorization": "abc"}
    response = client.get(url, headers=headers, follow_redirects=True)
    assert response.url == "https://example.org/cross_domain_target"
    assert "authorization" not in response.json()["headers"]


def test_cross_domain_redirect_with_auth():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    url = "https://example.com/cross_domain"
    response = client.get(url, auth=("user", "pass"), follow_redirects=True)
    assert response.url == "https://example.org/cross_domain_target"
    assert "authorization" not in response.json()["headers"]


def test_same_domain_redirect():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    url = "https://example.org/cross_domain"
    headers = {"Authorization": "abc"}
    response = client.get(url, headers=headers, follow_redirects=True)
    assert response.url == "https://example.org/cross_domain_target"
    assert response.json()["headers"]["authorization"] == "abc"


def test_same_domain_https_redirect_with_auth_header():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    url = "http://example.org/cross_domain"
    headers = {"Authorization": "abc"}
    response = client.get(url, headers=headers, follow_redirects=True)
    assert response.url == "https://example.org/cross_domain_target"
    assert response.json()["headers"]["authorization"] == "abc"


def test_body_redirect():
    """
    A 308 redirect should preserve the request body.
    """
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    url = "https://example.org/redirect_body"
    content = b"Example request body"
    response = client.post(url, content=content, follow_redirects=True)
    assert response.url == "https://example.org/redirect_body_target"
    assert response.json()["body"] == "Example request body"
    assert "content-length" in response.json()["headers"]


def test_no_body_redirect():
    """
    A 303 redirect should remove the request body.
    """
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    url = "https://example.org/redirect_no_body"
    content = b"Example request body"
    response = client.post(url, content=content, follow_redirects=True)
    assert response.url == "https://example.org/redirect_body_target"
    assert response.json()["body"] == ""
    assert "content-length" not in response.json()["headers"]


def test_can_stream_if_no_redirect():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    url = "https://example.org/redirect_301"
    with client.stream("GET", url, follow_redirects=False) as response:
        pass
    assert response.status_code == httpx.codes.MOVED_PERMANENTLY
    assert response.headers["location"] == "https://example.org/"


class ConsumeBodyTransport(httpx.MockTransport):
    def handle_request(self, request: httpx.Request) -> httpx.Response:
        assert isinstance(request.stream, httpx.SyncByteStream)
        list(request.stream)
        return self.handler(request)  # type: ignore[return-value]


def test_cannot_redirect_streaming_body():
    client = httpx.Client(transport=ConsumeBodyTransport(redirects))
    url = "https://example.org/redirect_body"

    def streaming_body() -> typing.Iterator[bytes]:
        yield b"Example request body"  # pragma: no cover

    with pytest.raises(httpx.StreamConsumed):
        client.post(url, content=streaming_body(), follow_redirects=True)


def test_cross_subdomain_redirect():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    url = "https://example.com/cross_subdomain"
    response = client.get(url, follow_redirects=True)
    assert response.url == "https://www.example.org/cross_subdomain"


def cookie_sessions(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/":
        cookie = request.headers.get("Cookie")
        if cookie is not None:
            content = b"Logged in"
        else:
            content = b"Not logged in"
        return httpx.Response(200, content=content)

    elif request.url.path == "/login":
        status_code = httpx.codes.SEE_OTHER
        headers = {
            "location": "/",
            "set-cookie": (
                "session=eyJ1c2VybmFtZSI6ICJ0b21; path=/; Max-Age=1209600; "
                "httponly; samesite=lax"
            ),
        }
        return httpx.Response(status_code, headers=headers)

    else:
        assert request.url.path == "/logout"
        status_code = httpx.codes.SEE_OTHER
        headers = {
            "location": "/",
            "set-cookie": (
                "session=null; path=/; expires=Thu, 01 Jan 1970 00:00:00 GMT; "
                "httponly; samesite=lax"
            ),
        }
        return httpx.Response(status_code, headers=headers)


def test_redirect_cookie_behavior():
    client = httpx.Client(
        transport=httpx.MockTransport(cookie_sessions), follow_redirects=True
    )

    # The client is not logged in.
    response = client.get("https://example.com/")
    assert response.url == "https://example.com/"
    assert response.text == "Not logged in"

    # Login redirects to the homepage, setting a session cookie.
    response = client.post("https://example.com/login")
    assert response.url == "https://example.com/"
    assert response.text == "Logged in"

    # The client is logged in.
    response = client.get("https://example.com/")
    assert response.url == "https://example.com/"
    assert response.text == "Logged in"

    # Logout redirects to the homepage, expiring the session cookie.
    response = client.post("https://example.com/logout")
    assert response.url == "https://example.com/"
    assert response.text == "Not logged in"

    # The client is not logged in.
    response = client.get("https://example.com/")
    assert response.url == "https://example.com/"
    assert response.text == "Not logged in"


def test_redirect_custom_scheme():
    client = httpx.Client(transport=httpx.MockTransport(redirects))
    with pytest.raises(httpx.UnsupportedProtocol) as e:
        client.post("https://example.org/redirect_custom_scheme", follow_redirects=True)
    assert str(e.value) == "Scheme 'market' not supported."


@pytest.mark.anyio
async def test_async_invalid_redirect():
    async with httpx.AsyncClient(transport=httpx.MockTransport(redirects)) as client:
        with pytest.raises(httpx.RemoteProtocolError):
            await client.get(
                "http://example.org/invalid_redirect", follow_redirects=True
            )


class StreamingBody(httpx.SyncByteStream, httpx.AsyncByteStream):
    """
    A response body that a sync or an async client has to stream.
    """

    def __init__(self, *chunks: bytes) -> None:
        self.chunks = chunks

    def __iter__(self) -> typing.Iterator[bytes]:
        yield from self.chunks

    async def __aiter__(self) -> typing.AsyncIterator[bytes]:
        for chunk in self.chunks:
            yield chunk


def redirect_with_body(
    *chunks: bytes, content_encoding: str = "gzip"
) -> typing.Callable[[httpx.Request], httpx.Response]:
    """
    Returns a mock app that redirects from '/redirect' to '/', sending the
    redirect response with a streaming body.
    """

    def app(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/redirect":
            headers = {"location": "/", "content-encoding": content_encoding}
            return httpx.Response(302, headers=headers, stream=StreamingBody(*chunks))
        return httpx.Response(200, text="Hello, world!")

    return app


def fetch(
    client: httpx.Client, url: httpx.URL | str, stream: bool, **kwargs: typing.Any
) -> httpx.Response:
    """
    Sends a GET request that follows redirects, with or without streaming, and
    returns the response once it's read.
    """
    if not stream:
        return client.get(url, follow_redirects=True, **kwargs)
    with client.stream("GET", url, follow_redirects=True, **kwargs) as response:
        response.read()
    return response


async def afetch(
    client: httpx.AsyncClient,
    url: httpx.URL | str,
    stream: bool,
    **kwargs: typing.Any,
) -> httpx.Response:
    """
    Sends a GET request that follows redirects, with or without streaming, and
    returns the response once it's read.
    """
    if not stream:
        return await client.get(url, follow_redirects=True, **kwargs)
    async with client.stream("GET", url, follow_redirects=True, **kwargs) as response:
        await response.aread()
    return response


# Decoding these redirect bodies would raise an error, as they aren't gzip data,
# and as we don't decode more than five content encodings.
@pytest.mark.parametrize(
    "content_encoding", ["gzip", "gzip, gzip, gzip, gzip, gzip, gzip"]
)
@pytest.mark.parametrize("stream", [True, False])
def test_redirect_does_not_decode_history(content_encoding: str, stream: bool) -> None:
    app = redirect_with_body(b"not gzip data", content_encoding=content_encoding)
    url = "https://example.org/redirect"
    with httpx.Client(transport=httpx.MockTransport(app)) as client:
        response = fetch(client, url, stream=stream)

    assert response.content == b"Hello, world!"
    [redirect] = response.history
    assert redirect.is_closed
    assert redirect.elapsed >= datetime.timedelta(0)
    assert redirect.num_bytes_downloaded == len(b"not gzip data")
    with pytest.raises(httpx.ResponseNotRead):
        redirect.content  # noqa: B018


@pytest.mark.anyio
@pytest.mark.parametrize(
    "content_encoding", ["gzip", "gzip, gzip, gzip, gzip, gzip, gzip"]
)
@pytest.mark.parametrize("stream", [True, False])
async def test_async_redirect_does_not_decode_history(
    content_encoding: str, stream: bool
) -> None:
    app = redirect_with_body(b"not gzip data", content_encoding=content_encoding)
    url = "https://example.org/redirect"
    async with httpx.AsyncClient(transport=httpx.MockTransport(app)) as client:
        response = await afetch(client, url, stream=stream)

    assert response.content == b"Hello, world!"
    [redirect] = response.history
    assert redirect.is_closed
    assert redirect.elapsed >= datetime.timedelta(0)
    assert redirect.num_bytes_downloaded == len(b"not gzip data")
    with pytest.raises(httpx.ResponseNotRead):
        redirect.content  # noqa: B018


@pytest.mark.parametrize("stream", [True, False])
def test_redirect_stops_reading_large_history(stream: bool) -> None:
    chunk = b"x" * 64 * 1024
    app = redirect_with_body(*[chunk] * 16)
    url = "https://example.org/redirect"
    with httpx.Client(transport=httpx.MockTransport(app)) as client:
        response = fetch(client, url, stream=stream)

    assert response.content == b"Hello, world!"
    [redirect] = response.history
    assert redirect.is_closed
    assert redirect.num_bytes_downloaded == 2 * len(chunk)


# Trio warns about each async generator that is left for the garbage collector.
@pytest.mark.filterwarnings("error::pytest.PytestUnraisableExceptionWarning")
@pytest.mark.anyio
@pytest.mark.parametrize("stream", [True, False])
async def test_async_redirect_stops_reading_large_history(stream: bool) -> None:
    chunk = b"x" * 64 * 1024
    app = redirect_with_body(*[chunk] * 16)
    url = "https://example.org/redirect"
    async with httpx.AsyncClient(transport=httpx.MockTransport(app)) as client:
        response = await afetch(client, url, stream=stream)

    assert response.content == b"Hello, world!"
    [redirect] = response.history
    assert redirect.is_closed
    assert redirect.num_bytes_downloaded == 2 * len(chunk)


@pytest.mark.parametrize("stream", [True, False])
def test_redirect_keeps_read_history(stream: bool) -> None:
    url = "https://example.org/redirect_301"
    with httpx.Client(transport=httpx.MockTransport(redirects)) as client:
        response = fetch(client, url, stream=stream)

    assert response.content == b"<html><body>Hello, world!</body></html>"
    [redirect] = response.history
    assert redirect.content == b"<a href='https://example.org/'>here</a>"


@pytest.mark.parametrize("stream", [True, False])
def test_redirect_keeps_history_read_by_hook(stream: bool) -> None:
    def read_redirect(response: httpx.Response) -> None:
        if response.is_redirect:
            response.read()

    app = redirect_with_body(gzip.compress(b"Redirecting"))
    event_hooks = {"response": [read_redirect]}
    url = "https://example.org/redirect"
    with httpx.Client(
        transport=httpx.MockTransport(app), event_hooks=event_hooks
    ) as client:
        response = fetch(client, url, stream=stream)

    assert response.content == b"Hello, world!"
    [redirect] = response.history
    assert redirect.content == b"Redirecting"


@pytest.mark.anyio
@pytest.mark.parametrize("stream", [True, False])
async def test_async_redirect_keeps_history_read_by_hook(stream: bool) -> None:
    async def read_redirect(response: httpx.Response) -> None:
        if response.is_redirect:
            await response.aread()

    app = redirect_with_body(gzip.compress(b"Redirecting"))
    event_hooks = {"response": [read_redirect]}
    url = "https://example.org/redirect"
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(app), event_hooks=event_hooks
    ) as client:
        response = await afetch(client, url, stream=stream)

    assert response.content == b"Hello, world!"
    [redirect] = response.history
    assert redirect.content == b"Redirecting"


@pytest.mark.parametrize("stream", [True, False])
def test_redirect_closes_history_partly_read_by_hook(stream: bool) -> None:
    def read_first_chunk(response: httpx.Response) -> None:
        if response.is_redirect:
            next(response.iter_raw())

    app = redirect_with_body(b"first", b"second")
    event_hooks = {"response": [read_first_chunk]}
    url = "https://example.org/redirect"
    with httpx.Client(
        transport=httpx.MockTransport(app), event_hooks=event_hooks
    ) as client:
        response = fetch(client, url, stream=stream)

    assert response.content == b"Hello, world!"
    [redirect] = response.history
    assert redirect.is_closed
    assert redirect.num_bytes_downloaded == len(b"first")


@pytest.mark.parametrize("stream", [True, False])
def test_redirect_reuses_connection(server, stream):
    events = []

    def trace(event_name: str, info: typing.Dict[str, typing.Any]) -> None:
        events.append(event_name)

    url = server.url.copy_with(path="/redirect_301")
    extensions = {"trace": trace}
    with httpx.Client() as client:
        response = fetch(client, url, stream=stream, extensions=extensions)

    assert response.content == b"Hello, world!"
    assert response.history[0].is_closed
    assert events.count("connection.connect_tcp.complete") == 1


@pytest.mark.anyio
@pytest.mark.parametrize("stream", [True, False])
async def test_async_redirect_reuses_connection(server, stream):
    events = []

    async def trace(event_name: str, info: typing.Dict[str, typing.Any]) -> None:
        events.append(event_name)

    url = server.url.copy_with(path="/redirect_301")
    extensions = {"trace": trace}
    async with httpx.AsyncClient() as client:
        response = await afetch(client, url, stream=stream, extensions=extensions)

    assert response.content == b"Hello, world!"
    assert response.history[0].is_closed
    assert events.count("connection.connect_tcp.complete") == 1

from __future__ import annotations

import contextlib
import typing

import httpcore
import pytest

import httpx
from httpx._exceptions import request_context

if typing.TYPE_CHECKING:  # pragma: no cover
    from conftest import TestServer


def test_httpcore_all_exceptions_mapped() -> None:
    """
    All exception classes exposed by HTTPCore are properly mapped to an HTTPX-specific
    exception class.
    """
    expected_mapped_httpcore_exceptions = {
        value.__name__
        for _, value in vars(httpcore).items()
        if isinstance(value, type)
        and issubclass(value, Exception)
        and value is not httpcore.ConnectionNotAvailable
    }

    httpx_exceptions = {
        value.__name__
        for _, value in vars(httpx).items()
        if isinstance(value, type) and issubclass(value, Exception)
    }

    unmapped_exceptions = expected_mapped_httpcore_exceptions - httpx_exceptions

    if unmapped_exceptions:  # pragma: no cover
        pytest.fail(f"Unmapped httpcore exceptions: {unmapped_exceptions}")


def test_httpcore_exception_mapping(server: TestServer) -> None:
    """
    HTTPCore exception mapping works as expected.
    """
    impossible_port = 123456
    with pytest.raises(httpx.ConnectError):
        httpx.get(server.url.copy_with(port=impossible_port))

    with pytest.raises(httpx.ReadTimeout):
        httpx.get(
            server.url.copy_with(path="/slow_response"),
            timeout=httpx.Timeout(5, read=0.01),
        )


def test_request_attribute() -> None:
    # Exception without request attribute
    exc = httpx.ReadTimeout("Read operation timed out")
    with pytest.raises(RuntimeError):
        exc.request  # noqa: B018

    # Exception with request attribute
    request = httpx.Request("GET", "https://www.example.com")
    exc = httpx.ReadTimeout("Read operation timed out", request=request)
    assert exc.request == request


def test_request_context_attaches_request_without_generator_wrapper() -> None:
    request = httpx.Request("GET", "https://www.example.com")
    empty_ctx = request_context(None)
    bound_ctx = request_context(request)

    assert empty_ctx is request_context(None)
    assert not isinstance(bound_ctx, contextlib._GeneratorContextManager)

    with empty_ctx:
        pass

    with pytest.raises(httpx.DecodingError) as no_req_exc:
        with request_context(None):
            raise httpx.DecodingError("bad payload")

    with pytest.raises(RuntimeError):
        no_req_exc.value.request  # noqa: B018

    with pytest.raises(httpx.DecodingError) as req_exc:
        with request_context(request):
            raise httpx.DecodingError("bad payload")

    assert req_exc.value.request is request

    with pytest.raises(ValueError, match="unrelated"):
        with request_context(request):
            raise ValueError("unrelated")

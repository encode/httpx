import httpx


def test_all_imports_are_exported() -> None:
    included_private_members = ["__description__", "__title__", "__version__"]
    assert httpx.__all__ == sorted(
        (
            member
            for member in vars(httpx).keys()
            if not member.startswith("_") or member in included_private_members
        ),
        key=str.casefold,
    )


def test_public_api_docstrings() -> None:
    # The transports, streams, and configuration classes that make up the
    # public API should all include docstrings, so that they are properly
    # documented in IDE autocompletion and hover help. See issue #3355.
    members = [
        httpx.AsyncBaseTransport,
        httpx.AsyncByteStream,
        httpx.AsyncHTTPTransport,
        httpx.BaseTransport,
        httpx.ByteStream,
        httpx.DigestAuth,
        httpx.HTTPTransport,
        httpx.MockTransport,
        httpx.Proxy,
        httpx.SyncByteStream,
        httpx.create_ssl_context,
    ]
    for member in members:
        assert member.__doc__ and member.__doc__.strip(), member.__name__

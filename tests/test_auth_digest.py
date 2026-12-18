import httpx


DIGEST_HEADER = (
    'Digest realm="...", qop="auth", nonce="...", opaque="..."'
)


def test_digest_auth_authenticate_methods() -> None:
    auth = httpx.DigestAuth(username="user", password="pass")
    request = httpx.Request("GET", "https://example.com")

    initial = auth.authenticate_request(request)
    assert initial is request
    assert "Authorization" not in initial.headers

    challenge = httpx.Response(
        401,
        headers={"WWW-Authenticate": DIGEST_HEADER},
        request=request,
    )
    retry = auth.authenticate_response(challenge)
    assert retry is not None
    assert retry.headers["Authorization"].startswith("Digest ")

    assert auth.authenticate_response(
        httpx.Response(200, request=retry)
    ) is None

    next_request = httpx.Request("GET", "https://example.com")
    assert auth.authenticate_request(next_request).headers[
        "Authorization"
    ].startswith("Digest ")


def test_digest_auth_retries_once_per_flow_and_resets_for_new_flow() -> None:
    auth = httpx.DigestAuth(username="user", password="pass")

    request = httpx.Request("GET", "https://example.com")
    initial = auth.authenticate_request(request)
    first_challenge = httpx.Response(
        401,
        headers={"WWW-Authenticate": DIGEST_HEADER},
        request=initial,
    )
    retry = auth.authenticate_response(first_challenge)
    assert retry is not None

    second_challenge = httpx.Response(
        401,
        headers={"WWW-Authenticate": DIGEST_HEADER},
        request=retry,
    )
    assert auth.authenticate_response(second_challenge) is None

    new_request = httpx.Request("GET", "https://example.com")
    prepared = auth.authenticate_request(new_request)
    assert prepared.headers["Authorization"].startswith("Digest ")
    new_challenge = httpx.Response(
        401,
        headers={"WWW-Authenticate": DIGEST_HEADER},
        request=prepared,
    )
    retried_again = auth.authenticate_response(new_challenge)
    assert retried_again is not None
    assert retried_again.headers["Authorization"].startswith("Digest ")

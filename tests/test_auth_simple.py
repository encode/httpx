import httpx


def test_basic_auth_authenticate_methods() -> None:
    auth = httpx.BasicAuth(username="user", password="pass")
    request = httpx.Request("GET", "https://example.com")

    result = auth.authenticate_request(request)
    assert result is request
    assert result.headers["Authorization"].startswith("Basic ")
    assert auth.authenticate_response(
        httpx.Response(200, request=request)
    ) is None


def test_function_auth_authenticate_request() -> None:
    def add_header(request: httpx.Request) -> httpx.Request:
        request.headers["X-Auth"] = "token"
        return request

    auth = httpx.FunctionAuth(add_header)
    request = httpx.Request("GET", "https://example.com")

    result = auth.authenticate_request(request)
    assert result is request
    assert result.headers["X-Auth"] == "token"
    assert auth.authenticate_response(
        httpx.Response(200, request=request)
    ) is None


def test_netrc_auth_authenticate_request(tmp_path) -> None:
    netrc_file = tmp_path / ".netrc"
    netrc_file.write_text(
        "machine example.com login user password pass\n", encoding="utf-8"
    )
    netrc_file.chmod(0o600)
    auth = httpx.NetRCAuth(file=str(netrc_file))

    request = httpx.Request("GET", "https://example.com")
    result = auth.authenticate_request(request)
    assert result is request
    assert result.headers["Authorization"] == "Basic dXNlcjpwYXNz"

    other = httpx.Request("GET", "https://other.example")
    assert "Authorization" not in auth.authenticate_request(other).headers

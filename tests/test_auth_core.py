import hashlib

import pytest

import httpx


class RequestHeaderAuth(httpx.Auth):
    def authenticate_request(self, request: httpx.Request) -> httpx.Request:
        request.headers["X-Token"] = "secret"
        return request


class ChallengeAuth(httpx.Auth):
    requires_response_body = True

    def __init__(self) -> None:
        self.response_count = 0

    def authenticate_request(self, request: httpx.Request) -> httpx.Request:
        request.headers["X-Stage"] = "initial"
        return request

    def authenticate_response(
        self, response: httpx.Response
    ) -> httpx.Request | None:
        self.response_count += 1
        data = response.json()
        if data["stage"] == "done":
            return None
        request = response.request
        request.headers["X-Stage"] = f"retry-{data['stage']}"
        return request


class BodyHashAuth(httpx.Auth):
    requires_request_body = True

    def authenticate_request(self, request: httpx.Request) -> httpx.Request:
        request.headers["X-Body-SHA256"] = hashlib.sha256(
            request.content
        ).hexdigest()
        return request


class LegacyFlowAuth(httpx.Auth):
    requires_response_body = True

    def auth_flow(self, request: httpx.Request):
        request.headers["X-Legacy"] = "first"
        response = yield request
        assert response.json() == {"stage": "challenge"}
        if response.status_code == 401:
            request.headers["X-Legacy"] = "second"
            yield request


def test_auth_default_methods() -> None:
    auth = httpx.Auth()
    request = httpx.Request("GET", "https://example.com")

    assert auth.authenticate_request(request) is request
    assert auth.authenticate_response(
        httpx.Response(200, request=request)
    ) is None


def test_authenticate_request_with_sync_client() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("X-Token"))
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        response = client.get("https://example.com", auth=RequestHeaderAuth())

    assert response.status_code == 200
    assert seen == ["secret"]


@pytest.mark.anyio
async def test_authenticate_request_with_async_client() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("X-Token"))
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        response = await client.get(
            "https://example.com", auth=RequestHeaderAuth()
        )

    assert response.status_code == 200
    assert seen == ["secret"]


def test_authenticate_response_multi_stage_with_body() -> None:
    stages = []

    def handler(request: httpx.Request) -> httpx.Response:
        stage = request.headers.get("X-Stage")
        stages.append(stage)
        if len(stages) > 3:
            raise AssertionError("Authentication loop did not terminate")
        if stage == "initial":
            return httpx.Response(401, json={"stage": 1})
        if stage == "retry-1":
            return httpx.Response(401, json={"stage": 2})
        if stage == "retry-2":
            return httpx.Response(200, json={"stage": "done"})
        raise AssertionError(f"Unexpected request stage: {stage!r}")

    auth = ChallengeAuth()
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        response = client.get("https://example.com", auth=auth)

    assert response.status_code == 200
    assert response.json() == {"stage": "done"}
    assert stages == ["initial", "retry-1", "retry-2"]
    assert len(response.history) == 2
    assert auth.response_count == 3


def test_authenticate_request_reads_request_body() -> None:
    expected = hashlib.sha256(b"payload").hexdigest()
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("X-Body-SHA256"))
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        client.post("https://example.com", content=b"payload", auth=BodyHashAuth())

    assert seen == [expected]


def test_legacy_auth_flow_still_works() -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("X-Legacy"))
        if request.headers.get("X-Legacy") == "first":
            return httpx.Response(401, json={"stage": "challenge"})
        return httpx.Response(200, json={"stage": "done"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        response = client.get("https://example.com", auth=LegacyFlowAuth())

    assert response.status_code == 200
    assert response.json() == {"stage": "done"}
    assert seen == ["first", "second"]
    assert len(response.history) == 1

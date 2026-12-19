"""Regression: redirects followed while an auth flow is active must stay in
Response.history. Run directly with `python3 -m unittest` (stdlib only)."""
import asyncio
import unittest

import httpx


class TwoChallengeAuth(httpx.Auth):
    """Retries twice: after the first 401 and after the redirected 401."""

    def _with_auth(self, req, value):
        hdrs = [
            (k, value if k.lower() == "authorization" else v)
            for k, v in req.headers.multi_items()
        ]
        if not any(k.lower() == "authorization" for k, _ in hdrs):
            hdrs.append(("Authorization", value))
        return httpx.Request(req.method, req.url, headers=hdrs)

    def sync_auth_flow(self, request):
        r0 = yield request
        r1 = yield self._with_auth(r0.request, "attempt-1")
        yield self._with_auth(r1.request, "attempt-2")

    async def async_auth_flow(self, request):
        r0 = yield request
        r1 = yield self._with_auth(r0.request, "attempt-1")
        yield self._with_auth(r1.request, "attempt-2")


def handler(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    auth = request.headers.get("Authorization")
    if path == "/a" and auth is None:
        return httpx.Response(401, headers={"WWW-Authenticate": 'Basic realm="a"'})
    if path == "/a" and auth == "attempt-1":
        return httpx.Response(302, headers={"Location": "https://a.test/protected"})
    if path == "/protected" and auth == "attempt-1":
        return httpx.Response(401, headers={"WWW-Authenticate": 'Basic realm="b"'})
    if path == "/protected" and auth == "attempt-2":
        return httpx.Response(200, text="ok")
    return httpx.Response(500, text=f"unexpected {path} {auth!r}")


EXPECTED = [401, 302, 401]


class AuthRedirectHistory(unittest.TestCase):
    def test_sync_redirect_kept_in_history(self):
        with httpx.Client(
            transport=httpx.MockTransport(handler),
            auth=TwoChallengeAuth(),
            follow_redirects=True,
            base_url="https://a.test",
        ) as client:
            resp = client.get("/a")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([r.status_code for r in resp.history], EXPECTED)

    def test_async_redirect_kept_in_history(self):
        async def run():
            async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler),
                auth=TwoChallengeAuth(),
                follow_redirects=True,
                base_url="https://a.test",
            ) as client:
                return await client.get("/a")

        resp = asyncio.run(run())
        self.assertEqual(resp.status_code, 200)
        self.assertEqual([r.status_code for r in resp.history], EXPECTED)


if __name__ == "__main__":
    unittest.main(verbosity=2)

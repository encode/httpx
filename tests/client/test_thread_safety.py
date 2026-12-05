"""
Thread-safety regression tests for a synchronous `Client` shared
between threads, as reported in #3633.

With HTTP/2 enabled, httpcore multiplexes concurrent requests onto a
single connection, but the connection state is not thread-safe. Two
threads encoding headers at the same time could corrupt the shared
HPACK dynamic table, raising `RuntimeError: deque mutated during
iteration`, alongside companion failures such as `KeyError` and
`LocalProtocolError` from the h2 state machine.

These tests use a minimal prior-knowledge HTTP/2 server, implemented
with the `h2` package, so that requests really are served over HTTP/2.
"""

import socket
import sys
import threading
import time
import typing

import h2.config
import h2.connection
import h2.events
import pytest

import httpx


class HTTP2TestServer:
    """
    A threaded TCP server speaking prior-knowledge HTTP/2.

    Every request is answered with a `200` response and the body `b"ok"`.
    A small optional delay before responding makes concurrent requests
    overlap in flight.
    """

    def __init__(self, response_delay: float = 0.0) -> None:
        self._response_delay = response_delay
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(50)
        self.port = self._listener.getsockname()[1]
        self.connections = 0
        self._lock = threading.Lock()
        self._stopped = False

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def start(self) -> None:
        threading.Thread(target=self._accept_loop, daemon=True).start()

    def stop(self) -> None:
        self._stopped = True
        try:
            self._listener.close()
        except OSError:  # pragma: no cover
            pass

    def _accept_loop(self) -> None:
        while not self._stopped:
            try:
                sock, _ = self._listener.accept()
            except OSError:
                return
            with self._lock:
                self.connections += 1
            threading.Thread(
                target=self._serve_connection, args=(sock,), daemon=True
            ).start()

    def _serve_connection(self, sock: socket.socket) -> None:
        config = h2.config.H2Configuration(client_side=False)
        connection = h2.connection.H2Connection(config=config)
        connection.initiate_connection()
        try:
            sock.sendall(connection.data_to_send())
            while True:
                data = sock.recv(65535)
                if not data:
                    return
                for event in connection.receive_data(data):
                    if isinstance(event, h2.events.RequestReceived):
                        if self._response_delay:
                            time.sleep(self._response_delay)
                        connection.send_headers(
                            event.stream_id,
                            [(":status", "200"), ("content-type", "text/plain")],
                        )
                        connection.send_data(event.stream_id, b"ok", end_stream=True)
                outgoing = connection.data_to_send()
                if outgoing:
                    sock.sendall(outgoing)
        except Exception:  # noqa: BLE001 - a broken connection ends its thread
            return
        finally:
            try:
                sock.close()
            except OSError:  # pragma: no cover
                pass


@pytest.fixture()
def h2_server() -> typing.Iterator[HTTP2TestServer]:
    server = HTTP2TestServer(response_delay=0.01)
    server.start()
    yield server
    server.stop()


def test_shared_sync_client_with_http2_used_from_many_threads(
    h2_server: HTTP2TestServer,
) -> None:
    """
    Many threads sharing one synchronous HTTP/2 client must all complete
    successfully. Before the fix this reliably raised errors from the
    shared connection state within the first few concurrent requests.
    """
    thread_count = 12
    requests_per_thread = 50
    barrier = threading.Barrier(thread_count)
    failures: list[str] = []
    failures_lock = threading.Lock()

    def worker(index: int) -> None:
        barrier.wait(timeout=30)
        for count in range(requests_per_thread):
            try:
                # Distinct header values on every request churn the
                # HPACK dynamic table of the shared connection.
                response = client.get(
                    h2_server.url,
                    headers={"x-seq": f"t{index}-r{count}-" + "v" * (count % 37)},
                )
                assert response.status_code == 200
                assert response.content == b"ok"
            except Exception as exc:  # noqa: BLE001 - collected and asserted below
                with failures_lock:
                    failures.append(
                        f"thread {index} request {count}: {type(exc).__name__}: {exc}"
                    )
                return

    # Tighten the GIL switch interval while the test runs, to maximise
    # interleaving between the worker threads.
    previous_interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)
    try:
        with httpx.Client(
            http1=False, http2=True, trust_env=False, timeout=30.0
        ) as client:
            threads = [
                threading.Thread(target=worker, args=(index,))
                for index in range(thread_count)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=60)
    finally:
        sys.setswitchinterval(previous_interval)

    assert not any(thread.is_alive() for thread in threads)
    assert failures == []


def test_concurrent_requests_are_not_multiplexed_onto_one_connection(
    h2_server: HTTP2TestServer,
) -> None:
    """
    While one request is in flight, a concurrent request on a shared
    synchronous HTTP/2 client must be served by a separate connection,
    rather than sharing connection state with the first.
    """
    started = threading.Event()
    release = threading.Event()
    responses: dict[str, int] = {}

    def first_request() -> None:
        with client.stream("GET", h2_server.url) as response:
            started.set()
            release.wait(timeout=30)
            responses["first"] = response.status_code

    with httpx.Client(http1=False, http2=True, trust_env=False, timeout=30.0) as client:
        thread = threading.Thread(target=first_request)
        thread.start()
        try:
            assert started.wait(timeout=30)
            response = client.get(h2_server.url)
            responses["second"] = response.status_code
        finally:
            release.set()
            thread.join(timeout=30)

    assert responses == {"first": 200, "second": 200}
    assert h2_server.connections >= 2


def test_sequential_requests_reuse_a_single_connection(
    h2_server: HTTP2TestServer,
) -> None:
    """
    The single-request guard must not disable connection reuse:
    sequential requests on a shared client still use one connection.
    """
    with httpx.Client(http1=False, http2=True, trust_env=False, timeout=30.0) as client:
        for count in range(20):
            response = client.get(h2_server.url, headers={"x-seq": f"seq-{count}"})
            assert response.status_code == 200

    assert h2_server.connections == 1

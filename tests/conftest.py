from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
import requests

from calendar_sync.caldav import CalDavClient


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@dataclass(frozen=True)
class RadicaleServer:
    url: str
    user: str
    password: str


@pytest.fixture(scope="session")
def radicale_server(tmp_path_factory: pytest.TempPathFactory) -> Iterator[RadicaleServer]:
    binary = os.environ.get("RADICALE") or shutil.which("radicale")
    if binary is None:
        raise RuntimeError("radicale executable not found; set RADICALE or add it to PATH")

    root = tmp_path_factory.mktemp("radicale")
    port = free_port()
    config = root / "config"
    storage = root / "collections"
    config.write_text(
        f"[server]\n"
        f"hosts = 127.0.0.1:{port}\n"
        f"[storage]\n"
        f"filesystem_folder = {storage}\n"
        f"strict_preconditions = true\n"
        f"[auth]\n"
        f"type = none\n"
    )

    log = root / "radicale.log"
    log_file = log.open("w")
    process = subprocess.Popen(
        [binary, "--config", str(config)],
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 10
    while True:
        if process.poll() is not None:
            raise RuntimeError(f"radicale exited early ({process.returncode}):\n{log.read_text()}")
        try:
            requests.get(url + "/", timeout=0.5)
            break
        except requests.RequestException:
            if time.monotonic() > deadline:
                process.terminate()
                process.wait(timeout=5)
                raise RuntimeError(f"radicale did not start in time:\n{log.read_text()}")
            time.sleep(0.05)

    try:
        yield RadicaleServer(url=url, user="test-user", password="test-password")
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        log_file.close()


@pytest.fixture
def target() -> str:
    return uuid.uuid4().hex


@pytest.fixture
def client(radicale_server: RadicaleServer) -> CalDavClient:
    session = requests.Session()
    session.auth = (radicale_server.user, radicale_server.password)
    return CalDavClient(session, radicale_server.url, radicale_server.user)


class _FeedHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        content = self.server.feeds.get(self.path)  # type: ignore[attr-defined]
        if content is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/calendar; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, format: str, *args: object) -> None:
        pass


class FeedServer:
    def __init__(self) -> None:
        self.feeds: dict[str, bytes] = {}
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _FeedHandler)
        self._httpd.feeds = self.feeds  # type: ignore[attr-defined]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def set(self, path: str, content: bytes | str) -> str:
        if isinstance(content, str):
            content = content.encode()
        self.feeds[path] = content
        return self.url(path)

    def url(self, path: str) -> str:
        return self.base_url + path

    def close(self) -> None:
        self._httpd.shutdown()
        self._httpd.server_close()
        self._thread.join(timeout=5)


@pytest.fixture
def feed_server() -> Iterator[FeedServer]:
    server = FeedServer()
    try:
        yield server
    finally:
        server.close()

"""Gives single files to a platform that fetches them by itself, such as Meta's interface for Instagram.

Castwerk usually stands in a network at home, where no platform can reach it, and that is how it should stay. So this is a
server of its own on a port of its own. It knows nothing but the files that are being posted this minute, each under an
address that nobody can guess, and it forgets them as soon as the post is out.
"""

from __future__ import annotations

import asyncio
import logging
import secrets
import socket
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.routing import Route

LOG = logging.getLogger("castwerk")
PRIVATE = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex", "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"}


class _Server(uvicorn.Server):
    @contextmanager
    def capture_signals(self):
        yield  # the signals belong to the server of Castwerk itself


class Handout:
    def __init__(self, address: str, host: str, port: int) -> None:
        """``address`` is what the internet calls this server, for example https://files.example.org."""
        parts = urlsplit(address.strip())
        usable = parts.scheme == "https" and bool(parts.hostname) and not parts.query and not parts.fragment and not parts.username
        if address.strip() and not usable:
            LOG.warning("CASTWERK_FILES_URL has to be an address like https://files.example.org, so it is ignored")
        self.address = address.strip().rstrip("/") if usable else ""
        self.name = parts.hostname or "" if usable else ""
        self.host, self.port = host, port
        self._files: dict[str, Path] = {}
        self.app = Starlette(routes=[Route("/{path:path}", self._give, methods=["GET"])])  # HEAD comes with it

    @asynccontextmanager
    async def offered(self, path: Path):
        """The address of this file, which works as long as the block runs."""
        word = secrets.token_urlsafe(32)
        self._files[word] = path
        try:
            yield f"{self.address}/{word}/file{path.suffix.lower()}"
        finally:
            del self._files[word]

    async def _give(self, request: Request) -> Response:
        parts = request.path_params["path"].split("/")  # a proxy may put folders of its own in front
        path = self._files.get(parts[-2]) if len(parts) > 1 else None
        if path is None or not path.is_file():
            return Response(status_code=404, headers=PRIVATE)
        return FileResponse(path, headers=PRIVATE)

    async def run(self) -> None:
        """Serve until this task is cancelled. Without an address there is nothing to do."""
        if not self.address:
            return
        try:
            door = socket.create_server((self.host, self.port))  # uvicorn would end the whole program when the port is taken
        except OSError as error:
            LOG.error("no platform can fetch files from Castwerk, port %s cannot be opened: %s", self.port, error)
            return
        server = _Server(uvicorn.Config(self.app, log_level="warning", access_log=False, server_header=False, proxy_headers=False, lifespan="off"))
        serving = asyncio.create_task(server.serve([door]))
        try:
            await asyncio.shield(serving)
        finally:
            server.should_exit = True
            await asyncio.wait({serving}, timeout=5)
            door.close()

"""The little server that a platform fetches files from."""

import asyncio
import socket

import httpx
import pytest

from castwerk.handout import Handout


def get(handout, **more):
    return httpx.AsyncClient(transport=httpx.ASGITransport(handout.app), base_url="https://files.example.org", **more)


async def test_a_file_is_there_only_while_it_is_offered(samples):
    handout, film = Handout(" https://files.example.org/ ", "127.0.0.1", 0), samples / "tall.mp4"
    async with get(handout) as meta:
        async with handout.offered(film) as address, handout.offered(film) as other:
            assert address != other and len(address.split("/")[-2]) > 40 and address.endswith("/file.mp4")
            reply = await meta.get(address)
            assert reply.status_code == 200 and reply.content == film.read_bytes() and reply.headers["content-type"] == "video/mp4"
            assert reply.headers["cache-control"] == "no-store" and "noindex" in reply.headers["x-robots-tag"]
            part = await meta.get(address, headers={"Range": "bytes=0-9"})  # large films are fetched in parts
            assert part.status_code == 206 and part.content == film.read_bytes()[:10]
            assert (await meta.head(address)).status_code == 200 and (await meta.post(address)).status_code == 405
            word = address.split("/")[-2]
            assert (await meta.get(f"/in/a/folder/{word}/file.mp4")).status_code == 200  # of a proxy
            for wrong in ("/", "/api/health", f"/{word}", "/x/file.mp4", f"/{word}x/file.mp4", f"/{word}/../../../etc/passwd", "//", f"/{film}"):
                assert (await meta.get(wrong)).status_code == 404, wrong
        assert (await meta.get(address)).status_code == 404


async def test_it_is_gone_after_an_error(samples):
    handout = Handout("https://files.example.org", "127.0.0.1", 0)
    with pytest.raises(ZeroDivisionError):
        async with handout.offered(samples / "tall.jpg"):
            raise ZeroDivisionError
    assert not handout._files


@pytest.mark.parametrize("address", ["", "http://files.example.org", "files.example.org", "https://", "https://me:secret@files.example.org", "https://a.example/?x=1"])
async def test_without_a_usable_address_nothing_listens(address):
    handout = Handout(address, "127.0.0.1", 0)
    assert not handout.address
    await asyncio.wait_for(handout.run(), 2)


def free() -> int:
    with socket.create_server(("127.0.0.1", 0)) as door:
        return door.getsockname()[1]


async def test_it_listens_and_stops(samples):
    handout = Handout("https://files.example.org", "127.0.0.1", free())
    task = asyncio.create_task(handout.run())
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{handout.port}", trust_env=False) as meta, handout.offered(samples / "tall.jpg") as address:
        for _ in range(100):
            try:
                reply = await meta.get(address.removeprefix("https://files.example.org"))
                break
            except httpx.ConnectError:
                await asyncio.sleep(0.05)
        assert reply.content == (samples / "tall.jpg").read_bytes() and "server" not in reply.headers
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(task, 10)
    with socket.create_server(("127.0.0.1", handout.port)):
        pass  # the port is free again


async def test_a_port_that_is_taken_does_not_end_castwerk(caplog):
    with socket.create_server(("127.0.0.1", 0)) as door:
        await asyncio.wait_for(Handout("https://files.example.org", "127.0.0.1", door.getsockname()[1]).run(), 5)
    assert "cannot be opened" in caplog.text

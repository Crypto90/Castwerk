# ruff: noqa: F811 - fixtures of other files are imported
"""The window with the browser of an account, in the real interface. Instead of Xvnc a stand-in answers, which writes down what arrives."""

import asyncio
import struct
from types import SimpleNamespace

import pytest
from playwright.async_api import expect
from test_design import interface, packages  # noqa: F401
from test_together import house  # noqa: F401

CONTROL, ALT, ENTER = 0xFFE3, 0xFFE9, 0xFF0D


@pytest.fixture
async def window(house, tmp_path_factory):
    """A page that shows the window. `seen` are the keys (code, pressed) and the texts for the clipboard, in their order."""
    seen, path = [], tmp_path_factory.mktemp("w") / "vnc"

    async def screen(reader, writer):
        try:
            writer.write(b"RFB 003.008\n")
            await reader.readexactly(12)
            writer.write(bytes([1, 1]))
            await reader.readexactly(1)
            writer.write(bytes(4))
            await reader.readexactly(1)
            writer.write(struct.pack(">HH", 1360, 900) + bytes([32, 24, 0, 1, 0, 255, 0, 255, 0, 255, 16, 8, 0, 0, 0, 0]) + struct.pack(">I", 1) + b"x")
            while True:
                kind = (await reader.readexactly(1))[0]
                if kind == 2:
                    await reader.readexactly(4 * struct.unpack(">xH", await reader.readexactly(3))[0])
                elif kind == 4:
                    pressed, key = struct.unpack(">BxxI", await reader.readexactly(7))
                    seen.append((key, bool(pressed)))
                elif kind == 6:
                    seen.append((await reader.readexactly(struct.unpack(">xxxI", await reader.readexactly(7))[0])).decode("latin-1"))
                else:
                    await reader.readexactly({0: 19, 3: 9, 5: 5}[kind])
        except (asyncio.IncompleteReadError, ConnectionError):
            writer.close()

    server = await asyncio.start_unix_server(screen, path)
    account = house.account("instagram")
    browsers = house.app.state.browsers
    browsers.sessions[account] = SimpleNamespace(alive=True, vnc=path, port=1, url="", processes=[], touched=0.0, expected=0)
    browsers.available = lambda: True
    page = await house.visit("Owner", path="accounts", viewport={"width": 1300, "height": 650})
    await page.context.grant_permissions(["clipboard-read", "clipboard-write"])
    await page.get_by_role("button", name="Open window", exact=True).click()
    await expect(page.locator(".screen .cover")).to_have_count(0)

    async def until(*wanted):
        async with asyncio.timeout(20):
            while seen[-len(wanted):] != list(wanted):
                await asyncio.sleep(0.02)

    yield SimpleNamespace(page=page, seen=seen, until=until)
    browsers.sessions.clear()
    await page.context.close()
    server.close()


def pasted(text: str) -> list:
    return [text, (CONTROL, True), (ord("v"), True), (ord("v"), False), (CONTROL, False)]


async def test_pasting_right_into_the_window(window):
    """Your browser alone may read your clipboard. The one in the window gets the text, and then Ctrl+V."""
    page = window.page
    await page.locator(".screen canvas").click()
    await page.evaluate("navigator.clipboard.writeText('pässwörd !$#9')")
    await page.keyboard.press("ControlOrMeta+v")
    await window.until(*pasted("")[1:])
    assert "pässwörd !$#9" in window.seen
    assert ALT not in [key[0] for key in window.seen if isinstance(key, tuple)]
    await page.keyboard.press("b")
    await window.until((ord("b"), True), (ord("b"), False))


async def test_the_field_for_pasting_is_always_in_sight(window):
    """The picture is taller than a small screen, and scrolling above it scrolls the page inside."""
    page, field = window.page, window.page.get_by_label("Text to paste into the browser")
    for _ in range(2):
        await expect(field).to_be_in_viewport(ratio=1)
        await field.click(trial=True)  # nothing lies above it
        await page.locator(".sheet").evaluate("sheet => { sheet.scrollTop = 9999 }")
    await field.fill("s3cret")
    await page.get_by_role("button", name="Insert", exact=True).click()
    await window.until(*pasted("s3cret"))
    await expect(field).to_have_value("")
    await page.get_by_role("button", name="Enter", exact=True).click()
    await window.until((ENTER, True), (ENTER, False))


PASTE = """text => {
    const clipboardData = new DataTransfer()
    clipboardData.setData('text/plain', text)
    document.activeElement.dispatchEvent(new ClipboardEvent('paste', { clipboardData, bubbles: true, cancelable: true }))
}"""


async def on(window, platform: str) -> None:
    """The same page on another computer, with the focus in the window."""
    page = window.page
    await page.add_init_script(f"Object.defineProperty(navigator, 'platform', {{ get: () => '{platform}' }})")
    await page.reload()
    await page.get_by_role("button", name="Open window", exact=True).click()
    await expect(page.locator(".screen .cover")).to_have_count(0)
    await page.locator(".screen canvas").click()
    del window.seen[:]


async def test_ctrl_stays_down_as_long_as_you_hold_it(window):
    """Otherwise Ctrl+V and then Ctrl+A, without letting go in between, would type an “a” over there."""
    await on(window, "Linux x86_64")
    keyboard = window.page.keyboard
    await keyboard.down("Control")
    await window.page.evaluate(PASTE, "text")
    await window.until("text", (CONTROL, True), (ord("v"), True), (ord("v"), False))
    await keyboard.press("a")
    await window.until((ord("a"), True), (ord("a"), False))
    await keyboard.up("Control")
    await window.until((CONTROL, False))
    assert window.seen.count((CONTROL, False)) == 1


async def test_the_keys_of_a_mac(window):
    """⌘ is Ctrl over there. Without this it would arrive as Alt, and a letter would open a menu."""
    await on(window, "MacIntel")
    await window.page.keyboard.press("Meta+a")
    await window.until((CONTROL, True), (ord("a"), True), (ord("a"), False), (CONTROL, False))
    await window.page.evaluate(PASTE, "from the Mac")
    await window.until(*pasted("from the Mac"))
    assert len(window.seen) == 9

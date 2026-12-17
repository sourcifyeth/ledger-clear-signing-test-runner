"""Run the Ledger emulator and walk through the pages of a review."""

from __future__ import annotations

import contextlib
import logging
import os
import typing as t
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path

from ledger_app_clients.ethereum import response_parser
from ledger_app_clients.ethereum.client import EthAppClient
from ledgered.devices import Devices
from ragger.backend import SpeculosBackend
from ragger.error import ExceptionRAPDU
from ragger.firmware.touch.use_cases import UseCaseViewDetails

APPS_DIR = Path(os.environ.get("LEDGER_APPS_DIR", "/opt/ledger"))

# The models with a touch screen. Both Nano models have buttons and other pages.
MODELS = ("flex", "stax", "apex_p")

PATH = "m/44'/60'/0'/0/0"

# PROVIDE TRANSACTION INFO with a wrong P1.
INVALID_COMMAND = (0x26, 0xFF)

# A review with more pages is an error of the runner.
MAX_PAGES = 200

# The emulator clock stops between the actions. One tick is 100 ms.
PAGE_TICKS = 2
HOLD_TICKS = 26
MAX_TICKS = 100

HOLD = "Hold to sign"
MORE = "More"


@dataclass(frozen=True)
class Line:
    """One line of text on the screen."""

    text: str
    x: int
    y: int
    width: int
    height: int

    @property
    def center(self) -> tuple[int, int]:
        return self.x + self.width // 2, self.y + self.height // 2


@dataclass
class Page:
    lines: list[Line]
    image: bytes  # PNG
    # The page shows the full text of a long value of the page before.
    details: bool = False

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


@dataclass
class Recording:
    pages: list[Page] = field(default_factory=list)


class ReviewStopped(RuntimeError):
    """The review does not go on."""


class Device:
    """An emulator that stays on for many cases."""

    def __init__(self, model: str) -> None:
        self.model = model
        self._backend: SpeculosBackend | None = None
        self.client: EthAppClient
        self.address = b""
        self.version = ""

    def __enter__(self) -> t.Self:
        self.start()
        return self

    def __exit__(self, *_: object) -> None:
        self.stop()

    @property
    def backend(self) -> SpeculosBackend:
        assert self._backend is not None
        return self._backend

    def start(self) -> None:
        logging.disable(logging.CRITICAL)
        self._backend = SpeculosBackend(
            APPS_DIR / f"{self.model}.elf",
            Devices.get_by_name(self.model),
            args=["--display", "headless"],
        )
        self._backend.__enter__()
        self._backend.wait_for_home_screen()
        self.client = EthAppClient(self._backend)
        configuration = self.client.send_raw(0xE0, 6, 0, 0, b"").data
        self.version = ".".join(str(part) for part in configuration[1:4])
        with self.client.get_public_addr(display=False):
            pass
        self.address = response_parser.pk_addr(self.client.response().data)[1]
        self._backend.pause_ticker()

    def stop(self) -> None:
        if self._backend:
            self._backend.__exit__(None, None, None)
        self._backend = None

    def restart(self) -> None:
        try:
            self.stop()
        finally:
            self._backend = None
            self.start()

    def reset(self) -> None:
        """Make the app forget the data of a case that it did not sign."""
        # The app cleans its state after each command with an error.
        with contextlib.suppress(ExceptionRAPDU):
            self.client.send_raw(0xE0, *INVALID_COMMAND, 0, b"")

    def _ticks(self, count: int) -> None:
        for _ in range(count):
            self.backend.send_tick()

    def read_page(self) -> Page:
        events = self.backend.get_current_screen_content()["events"]
        lines = [Line(e["text"], e["x"], e["y"], e["w"], e["h"]) for e in events]
        return Page(lines, self.backend._client.get_screenshot())

    def sign(self, start: AbstractContextManager[t.Any], recording: Recording) -> bytes:
        """Start the review, go through all pages, and sign. Return the signature."""
        with start:
            self._walk(recording)
        return self.client.response().data

    def _walk(self, recording: Recording) -> None:
        previous = None
        while len(recording.pages) < MAX_PAGES:
            page = self._next_page(previous)
            recording.pages.append(page)
            hold = next((line for line in page.lines if line.text == HOLD), None)
            if hold:
                self._hold(hold)
                return
            more = next((line for line in page.lines if line.text == MORE), None)
            if more:
                previous = self._read_details(more, page, recording)
                page = self._next_page(previous)
            self._swipe()
            previous = page
        raise ReviewStopped(f"The review has more than {MAX_PAGES} pages.")

    def _read_details(self, more: Line, page: Page, recording: Recording) -> Page:
        """Open the full text of a long value, read its pages, and close it."""
        self.backend.finger_touch(*more.center, 0)
        while True:
            page = self._next_page(page)
            page.details = True
            recording.pages.append(page)
            self._swipe()
            self._ticks(PAGE_TICKS)
            if self.read_page().image == page.image:
                UseCaseViewDetails(self.backend, self.backend.device).exit()
                return page

    def _swipe(self) -> None:
        size = self.backend.device.resolution
        self.backend.finger_swipe(size.x - 60, size.y // 2, "left", 0)

    def _next_page(self, previous: Page | None) -> Page:
        """Wait for a page that is new and complete."""
        last = None
        for _ in range(MAX_TICKS // PAGE_TICKS):
            self._ticks(PAGE_TICKS)
            self.backend._check_async_error()
            page = self.read_page()
            is_new = previous is None or page.image != previous.image
            if is_new and page.lines and last is not None and page.image == last.image:
                return page
            last = page
        text = " ".join(line.text for line in last.lines) if last else ""
        raise ReviewStopped(f"The review stops at the page: {text}")

    def _hold(self, button: Line) -> None:
        self._finger("press", *button.center)
        self._ticks(HOLD_TICKS)
        self._finger("release", *button.center)
        self._ticks(PAGE_TICKS)

    def _finger(self, action: str, x: int, y: int) -> None:
        client = self.backend._client
        data = {"action": action, "x": x, "y": y}
        client.session.post(f"{client.api_url}/finger", json=data).raise_for_status()

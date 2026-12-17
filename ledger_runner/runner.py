"""Run the cases of a test file and write results.json and the screens."""

from __future__ import annotations

import json
import os
import signal
import sys
import time
import typing as t
from contextlib import contextmanager
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

from .compare import Context, compare
from .descriptors import Unsupported, load_descriptor
from .device import Device, Page, Recording
from .screens import build_rendered
from .transaction import UnsupportedTransaction, decode_transaction
from .wallet import NoDescriptor, NotSupported, Refused, Wallet

RUNNER = "ledger-clear-signing-test-runner"

# The spec versions that the Ledger claims. Newer features are `skipped`.
SPEC_VERSIONS = ["2.0.0"]

# Seconds. A usual case takes one or two seconds.
CASE_TIMEOUT = 120

Json = dict[str, t.Any]


@dataclass
class Skip(Exception):
    """The Ledger cannot give a result for this case."""

    reason: str


def run_file(device: Device, test_file: Path, screens: Path | None, log: t.Callable[[str], None]):
    """Run all cases of a test file. Return the content of results.json."""
    data = json.loads(test_file.read_text("utf-8"))
    cases = []
    for number, case in enumerate(data["tests"]):
        start = time.monotonic()
        result: Json = {"id": case["id"]} if "id" in case else {}
        result["description"] = case.get("description", "")
        recording = Recording()
        try:
            with time_limit(CASE_TIMEOUT):
                result |= run_case(device, test_file, data, case, recording)
        except Skip as e:
            result |= {"status": "skipped", "message": e.reason}
        except Exception as e:
            # The emulator can be in the middle of a review. Start it again.
            result |= {"status": "error", "message": f"{type(e).__name__}: {e}"}
            device.restart()
        result["durationMs"] = round((time.monotonic() - start) * 1000)
        if recording.pages:
            result["display"] = "clear"
            if screens is not None:
                result["screens"] = save_screens(recording.pages, screens, number)
        log(f"{result['status']:<8} {result['description']}" + _note(result))
        cases.append(result)
    return {
        "runner": f"{RUNNER}@{version(RUNNER)}",
        "implementation": f"ledger-app-ethereum-{device.model}@{device.version}",
        "specVersions": SPEC_VERSIONS,
        "cases": cases,
    }


@contextmanager
def time_limit(seconds: int) -> t.Iterator[None]:
    """Stop a case when the emulator does not answer."""

    def stop(*_: object) -> None:
        raise TimeoutError(f"The emulator gave no result in {seconds} seconds.")

    previous = signal.signal(signal.SIGALRM, stop)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def _note(result: Json) -> str:
    return f"\n         {result['message']}" if result.get("message") else ""


def save_screens(pages: list[Page], folder: Path, number: int) -> list[Json]:
    folder.mkdir(parents=True, exist_ok=True)
    result = []
    for i, page in enumerate(pages):
        name = f"{number:03}-{i:02}.png"
        (folder / name).write_bytes(page.image)
        result.append(
            {
                "file": f"{folder.name}/{name}",
                "title": page.lines[0].text.strip() if page.lines else "",
                "text": page.text,
            }
        )
    return result


def run_case(device: Device, test_file: Path, data: Json, case: Json, recording: Recording) -> Json:
    expected = case["expected"]
    if "valid" in expected:
        raise Skip("The Ledger does not validate descriptors.")
    until = case.get("until")
    if until and _version(until) <= max(map(_version, SPEC_VERSIONS)):
        raise Skip(f"The case applies only to spec versions before {until}.")

    descriptor = (test_file.parent / data["descriptor"]).resolve()
    provider = data.get("dataProvider") or {}
    wallet = Wallet(device.client, device.address, descriptor, provider)
    no_match = expected.get("match") is False
    value = 0
    device.reset()
    try:
        if "data" in case:
            review = wallet.message(case["data"])
        else:
            tx = decode_transaction(case["rawTx"])
            value = tx.value
            review = wallet.call(tx)
        device.sign(review, recording)
    except UnsupportedTransaction as e:
        raise Skip(f"The Ledger cannot sign this transaction: {e}.") from None
    except NotSupported as e:
        raise Skip(str(e)) from None
    except Unsupported as e:
        raise Skip(f"The Ledger converter does not support this descriptor: {e}") from None
    except NoDescriptor:
        if no_match:
            return {"status": "pass", "rendered": {"match": False}}
        return {
            "status": "fail",
            "rendered": {"intent": "", "fields": []},
            "message": "The descriptor has no format for the contract and the function or message "
            "of the case, so the Ledger cannot use it.",
        }
    except Refused as e:
        # The app refuses a field when a `mustMatch` value is not in the list.
        if no_match and e.must_match:
            return {"status": "pass", "rendered": {"match": False}}
        return {
            "status": "fail",
            "rendered": {"intent": "", "fields": []},
            "message": f"The Ledger cannot show this format: {e}.",
        }

    assert wallet.sent is not None
    height = device.backend.device.resolution.y
    rendered = build_rendered(recording.pages, wallet.sent, device.model, height, value)
    if no_match:
        return {
            "status": "fail",
            "rendered": rendered.as_json(),
            "message": "The descriptor must not match, but the Ledger uses it.",
        }
    comparison = compare(expected, rendered, _context(device, descriptor, provider, case, wallet))
    result: Json = {
        "status": "fail" if comparison.differences else "pass",
        "rendered": rendered.as_json(),
        "format": wallet.sent.key,
    }
    if wallet.chain_id is not None:
        result["chainId"] = wallet.chain_id
    if comparison.differences:
        result["message"] = "; ".join(comparison.differences)
    warnings = comparison.warnings + [f"the Ledger also shows: {row}" for row in rendered.extra]
    if warnings := warnings + wallet.warnings:
        result["warnings"] = list(dict.fromkeys(warnings))
    return result


def _version(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in text.split("-")[0].split("."))


def _context(
    device: Device, descriptor: Path, provider: Json, case: Json, wallet: Wallet
) -> Context:
    context = Context(
        sender=case.get("from", ""),
        device_address="0x" + device.address.hex(),
        renamed=wallet.renamed,
        optional=set(_optional_labels(load_descriptor(descriptor).display)),
    )
    for address, token in (provider.get("tokens") or {}).items():
        context.decimals[token["symbol"]] = token["decimals"]
        context.token_names.setdefault(token["symbol"], set()).add(token["name"])
        context.names.setdefault(address.split(":")[-1].lower(), set()).add(token["name"])
    for block in ("addressNames", "ensNames"):
        for address, name in (provider.get(block) or {}).items():
            context.names.setdefault(address.split(":")[-1].lower(), set()).add(name)
    return context


def _optional_labels(node: t.Any) -> t.Iterator[str]:
    """Find the labels of the fields with `visible: optional`."""
    if getattr(node, "visible", None) == "optional" and getattr(node, "label", None):
        yield node.label
    if hasattr(node, "formats"):
        children = node.formats.values()
    else:
        children = getattr(node, "fields", None) or []
    for child in children:
        yield from _optional_labels(child)


def write_json(path: Path, content: Json) -> None:
    """Write the file in one step, so that a stop leaves no half file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", "utf-8")
    os.replace(temporary, path)


def stderr_log(text: str) -> None:
    print(text, file=sys.stderr, flush=True)

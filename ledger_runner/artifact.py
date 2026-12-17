"""Check the files of a run, and build a page with the screens.

A workflow with write access uses this module on an artifact that a fork can change.
So it accepts only the files that a run can write. It uses only the standard library
and does not import the rest of the package.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import struct
import sys
import typing as t
import zlib
from pathlib import Path

COMMANDS = ("check", "page")

# Width and height of the screens of each model.
SCREEN_SIZES = {(480, 600), (400, 672), (300, 400)}
MAX_FILES = 20_000
MAX_FILE_SIZE = 200_000
MAX_TOTAL_SIZE = 500_000_000
MAX_JSON_SIZE = 5_000_000

# A name cannot start with ".", and it has no "/".
NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,199}")
SCREEN = re.compile(r"\d{3,5}-\d{2,4}\.png")
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
PNG_CHUNKS = {b"IHDR", b"PLTE", b"IDAT", b"IEND"}
CHANNELS = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}

STATUSES = ("pass", "fail", "error", "skipped")


class InvalidArtifact(ValueError):
    pass


def check_name(name: str) -> str:
    if not NAME.fullmatch(name):
        raise InvalidArtifact(f"the name {name!r} is not permitted")
    return name


def clean_png(data: bytes) -> bytes:
    """Check a PNG file and write it again with the image data only."""
    if not data.startswith(PNG_SIGNATURE):
        raise InvalidArtifact("not a PNG file")
    pos = len(PNG_SIGNATURE)
    header = palette = None
    pixels = b""
    while True:
        if pos + 12 > len(data):
            raise InvalidArtifact("the PNG file is not complete")
        (size,) = struct.unpack(">I", data[pos : pos + 4])
        kind, body = data[pos + 4 : pos + 8], data[pos + 8 : pos + 8 + size]
        pos += size + 12
        if len(body) != size:
            raise InvalidArtifact("the PNG file is not complete")
        if kind == b"IHDR":
            header = body
        elif kind == b"PLTE":
            palette = body
        elif kind == b"IDAT":
            pixels += body
        elif kind == b"IEND":
            break
    if header is None or len(header) != 13:
        raise InvalidArtifact("the PNG file has no header")
    width, height, depth, color, compression, filtering, interlace = struct.unpack(
        ">IIBBBBB", header
    )
    if (width, height) not in SCREEN_SIZES:
        raise InvalidArtifact(f"{width}x{height} is not the size of a Ledger screen")
    if color not in CHANNELS or depth not in (1, 2, 4, 8) or compression or filtering or interlace:
        raise InvalidArtifact("the PNG type is not supported")

    expected = height * (1 + (width * CHANNELS[color] * depth + 7) // 8)
    decoder = zlib.decompressobj()
    try:
        raw = decoder.decompress(pixels, expected + 1)
    except zlib.error as e:
        raise InvalidArtifact(f"the PNG data is not valid: {e}") from None
    if len(raw) != expected:
        raise InvalidArtifact("the PNG data has the wrong size")

    chunks = [(b"IHDR", header)]
    if color == 3:
        if not palette or len(palette) % 3 or len(palette) > 768:
            raise InvalidArtifact("the PNG palette is not valid")
        chunks.append((b"PLTE", palette))
    chunks += [(b"IDAT", zlib.compress(raw, 9)), (b"IEND", b"")]
    return PNG_SIGNATURE + b"".join(
        struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        for kind, body in chunks
    )


def _text(value: t.Any, limit: int = 20_000) -> str:
    return value[:limit] if isinstance(value, str) else ""


def _rendered(value: t.Any, depth: int = 0) -> dict[str, t.Any] | None:
    """Copy the known keys of a `rendered` block."""
    if not isinstance(value, dict) or depth > 5:
        return None
    if value.get("match") is False:
        return {"match": False}
    result: dict[str, t.Any] = {"intent": _text(value.get("intent"))}
    if isinstance(value.get("owner"), str):
        result["owner"] = _text(value["owner"])
    fields = value.get("fields")
    result["fields"] = [
        {
            "label": _text(f.get("label")),
            "value": _rendered(f.get("value"), depth + 1)
            if isinstance(f.get("value"), dict)
            else _text(f.get("value")),
        }
        for f in (fields if isinstance(fields, list) else [])
        if isinstance(f, dict)
    ]
    return result


def clean_results(data: t.Any, name: str, images: t.Container[str]) -> dict[str, t.Any]:
    """Copy the known keys of a results.json. Keep only the screens that exist."""
    if not isinstance(data, dict) or not isinstance(data.get("cases"), list):
        raise InvalidArtifact(f"{name}.json is not a results file")
    cases = []
    for case in data["cases"]:
        if not isinstance(case, dict) or case.get("status") not in STATUSES:
            raise InvalidArtifact(f"{name}.json has a case without a valid status")
        clean: dict[str, t.Any] = {
            key: _text(case[key])
            for key in ("id", "description", "status", "message", "format")
            if isinstance(case.get(key), str)
        }
        clean.setdefault("description", "")
        if case.get("display") == "clear":
            clean["display"] = case["display"]
        for key in ("chainId", "durationMs"):
            if type(case.get(key)) is int:
                clean[key] = case[key]
        if isinstance(case.get("warnings"), list):
            clean["warnings"] = [_text(w) for w in case["warnings"][:100]]
        if (rendered := _rendered(case.get("rendered"))) is not None:
            clean["rendered"] = rendered
        screens = case.get("screens")
        clean["screens"] = [
            {"file": s["file"], "title": _text(s.get("title")), "text": _text(s.get("text"))}
            for s in (screens if isinstance(screens, list) else [])
            if isinstance(s, dict) and isinstance(s.get("file"), str) and s["file"] in images
        ]
        cases.append(clean)
    return {
        "runner": _text(data.get("runner"), 200),
        "implementation": _text(data.get("implementation"), 200),
        "cases": cases,
    }


def check(source: Path, target: Path) -> tuple[int, int]:
    """Copy the valid files of `source` to `target`. Return the number of files.

    `source` has one <name>.json for each test file, and the screens in
    screens/<name>/. A file that is not valid stops the check.
    """
    files = [p for p in sorted(source.rglob("*")) if p.is_symlink() or not p.is_dir()]
    if len(files) > MAX_FILES:
        raise InvalidArtifact(f"{len(files)} files are more than {MAX_FILES}")
    images: dict[str, bytes] = {}
    results: dict[str, t.Any] = {}
    total = 0
    for path in files:
        relative = path.relative_to(source)
        parts = relative.parts
        if path.is_symlink() or not path.is_file():
            raise InvalidArtifact(f"{relative} is not a regular file")
        size = path.stat().st_size
        total += size
        if total > MAX_TOTAL_SIZE:
            raise InvalidArtifact("the files are too large")
        if len(parts) == 3 and parts[0] == "screens" and SCREEN.fullmatch(parts[2]):
            if size > MAX_FILE_SIZE:
                raise InvalidArtifact(f"{relative} is too large")
            try:
                images[f"{check_name(parts[1])}/{parts[2]}"] = clean_png(path.read_bytes())
            except InvalidArtifact as e:
                raise InvalidArtifact(f"{relative}: {e}") from None
        elif len(parts) == 1 and path.suffix == ".json":
            if size > MAX_JSON_SIZE:
                raise InvalidArtifact(f"{relative} is too large")
            try:
                results[check_name(path.stem)] = json.loads(path.read_text("utf-8"))
            except (ValueError, RecursionError) as e:
                raise InvalidArtifact(f"{relative}: {e}") from None
        else:
            raise InvalidArtifact(f"{relative} is not a file of a run")

    cleaned = {name: clean_results(data, name, images) for name, data in results.items()}
    target.mkdir(parents=True, exist_ok=True)
    for name, data in cleaned.items():
        (target / f"{name}.json").write_text(
            json.dumps(data, indent=2, ensure_ascii=False) + "\n", "utf-8"
        )
    for name, image in images.items():
        path = target / "screens" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(image)
    return len(cleaned), len(images)


STYLE = """
:root { color-scheme: light dark; --line: #8884; --dim: #888; }
body { font: 15px/1.5 system-ui, sans-serif; margin: 0 auto; max-width: 1200px; padding: 24px; }
h1 { font-size: 22px; } h2 { font-size: 17px; margin-top: 36px; }
.case { border-top: 1px solid var(--line); padding: 14px 0; }
.case h3 { font-size: 15px; margin: 0; }
.status { border: 1px solid; border-radius: 4px; font-size: 12px; margin-right: 8px;
  padding: 1px 6px; }
.pass { color: #1a7f37; } .fail, .error { color: #cf222e; } .skipped { color: #9a6700; }
.note { color: var(--dim); margin: 4px 0 0; overflow-wrap: anywhere; }
.screens { display: flex; gap: 10px; overflow-x: auto; padding: 12px 0 4px; }
.screens img { background: #000; border-radius: 10px; height: 260px; width: auto; }
"""


def page(folder: Path) -> str:
    """Build one HTML page with the screens of all cases in `folder`."""
    e = html.escape
    parts = []
    implementation = ""
    for path in sorted(folder.glob("*.json")):
        data = json.loads(path.read_text("utf-8"))
        implementation = data.get("implementation", "")
        parts.append(f"<h2>{e(path.stem.replace('__', ' / '))}</h2>")
        for case in data["cases"]:
            status = e(case["status"])
            notes = [case.get("message")]
            images = "".join(
                f'<img src="screens/{e(s["file"])}" alt="{e(s["title"] + ": " + s["text"])}" '
                'loading="lazy">'
                for s in case.get("screens", [])
            )
            parts.append(
                f'<div class="case"><h3><span class="status {status}">{status}</span>'
                f"{e(case['description'])}</h3>"
                + "".join(f'<p class="note">{e(n)}</p>' for n in notes if n)
                + (f'<div class="screens">{images}</div>' if images else "")
                + "</div>"
            )
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; '
        "img-src 'self'; style-src 'unsafe-inline'\">"
        f"<title>Ledger screens</title><style>{STYLE}</style></head><body>"
        f"<h1>Ledger screens</h1><p>{e(implementation)}</p>{''.join(parts)}</body></html>\n"
    )


def add_commands(commands: t.Any) -> None:
    command = commands.add_parser("check", help="copy the valid files of an artifact")
    command.add_argument("source", type=Path)
    command.add_argument("target", type=Path)
    command = commands.add_parser("page", help="write index.html with the screens of a run")
    command.add_argument("folder", type=Path)


def run_command(args: argparse.Namespace) -> int:
    if args.command == "page":
        (args.folder / "index.html").write_text(page(args.folder), "utf-8")
        return 0
    try:
        results, images = check(args.source, args.target)
    except InvalidArtifact as e:
        print(f"The artifact is not valid: {e}", file=sys.stderr)
        return 1
    print(f"{results} results files and {images} screens are valid.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    add_commands(parser.add_subparsers(dest="command", required=True))
    return run_command(parser.parse_args())


if __name__ == "__main__":
    sys.exit(main())

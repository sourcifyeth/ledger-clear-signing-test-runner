import json
import struct
import zlib

import pytest

from ledger_runner.artifact import PNG_SIGNATURE, InvalidArtifact, check, clean_png, page


def png(width=480, height=600, extra=b"", pixels=None):
    def chunk(kind, body):
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    raw = bytes(height * (1 + width * 3)) if pixels is None else pixels
    return (
        PNG_SIGNATURE
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + extra
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


def results(**case):
    return json.dumps({"runner": "r", "implementation": "i", "cases": [case]})


@pytest.fixture
def run(tmp_path):
    source = tmp_path / "in"
    (source / "screens" / "a__b").mkdir(parents=True)
    (source / "screens" / "a__b" / "000-00.png").write_bytes(png())
    (source / "a__b.json").write_text(
        results(
            description="<script>alert(1)</script>",
            status="pass",
            unknown="x",
            screens=[
                {"file": "a__b/000-00.png", "title": '"><b>', "text": "x"},
                {"file": "../../secret.png", "title": "", "text": ""},
            ],
        )
    )
    return source, tmp_path / "out"


def test_valid_run(run):
    source, target = run
    assert check(source, target) == (1, 1)
    case = json.loads((target / "a__b.json").read_text())["cases"][0]
    assert "unknown" not in case
    assert [s["file"] for s in case["screens"]] == ["a__b/000-00.png"]


def test_page_escapes_text(run):
    source, target = run
    check(source, target)
    text = page(target)
    assert "<script>" not in text
    assert '"><b>' not in text


@pytest.mark.parametrize(
    "name", ["evil.sh", "screens/a__b/evil.svg", "screens/a__b/x/000-00.png", "a/b.json", ".x.json"]
)
def test_unknown_file(run, name):
    source, target = run
    path = source / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{}")
    with pytest.raises(InvalidArtifact):
        check(source, target)
    assert not target.exists()


def test_symlink(run):
    source, target = run
    (source / "c__d.json").symlink_to("/etc/passwd")
    with pytest.raises(InvalidArtifact, match="regular file"):
        check(source, target)


def test_png_loses_other_data():
    text = b"hidden"
    chunk = struct.pack(">I", len(text)) + b"tEXt" + text + bytes(4)
    cleaned = clean_png(png(extra=chunk) + b"after the end")
    assert b"hidden" not in cleaned and b"after" not in cleaned
    assert clean_png(cleaned) == cleaned


@pytest.mark.parametrize(
    "data",
    [
        b"<svg/>",
        PNG_SIGNATURE,
        png(width=5000, height=5000, pixels=b""),
        png(pixels=b"short"),
        png(pixels=bytes(10_000_000)),
    ],
)
def test_bad_png(data):
    with pytest.raises(InvalidArtifact):
        clean_png(data)

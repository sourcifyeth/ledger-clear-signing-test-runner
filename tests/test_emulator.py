"""These tests need the Docker image. They are skipped without the emulator."""

import json
from pathlib import Path

import pytest

from ledger_runner.artifact import check
from ledger_runner.cli import main

if not Path("/opt/ledger").exists():
    pytest.skip("the emulator is not installed", allow_module_level=True)

FIXTURES = Path(__file__).parent / "fixtures"


def run(tmp_path, name, model="flex"):
    output, screens = tmp_path / "out" / "a.json", tmp_path / "out" / "screens"
    args = ["run", str(FIXTURES / f"{name}.tests.json"), "-o", str(output)]
    assert main([*args, "--screens", str(screens), "--model", model]) == 0
    cases = json.loads(output.read_text())["cases"]
    files = sum(len(case.get("screens", [])) for case in cases)
    assert check(tmp_path / "out", tmp_path / "checked") == (1, files)
    return cases


@pytest.mark.parametrize("model", ["flex", "stax", "apex_p"])
def test_transactions(tmp_path, model):
    cases = run(tmp_path, "calldata-Vault", model)
    statuses = ["pass", "fail", "pass", "skipped", "pass", "skipped", "pass"]
    assert [case["status"] for case in cases] == statuses, cases
    assert "1501 TST" in cases[1]["message"]
    assert cases[2]["rendered"] == {"match": False}
    assert "Visibility conditions" in cases[3]["message"]
    assert cases[4]["rendered"]["fields"][1]["value"]["intent"] == "Lock tokens"
    assert "Amount: 0.001 ETH" in " ".join(cases[4]["warnings"])
    assert "nested call" in cases[5]["message"]
    assert len(cases[6]["rendered"]["fields"][0]["value"]) > 300
    for number in (0, 1, 4, 6):
        assert cases[number]["display"] == "clear" and cases[number]["screens"]


def test_message(tmp_path):
    [case] = run(tmp_path, "eip712-Permit")
    assert case["status"] == "pass", case
    values = [field["value"] for field in case["rendered"]["fields"]]
    assert values == ["Router v2", "2026-01-01 12:00:00 AM UTC"]

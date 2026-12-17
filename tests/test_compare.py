import pytest

from ledger_runner.compare import Context, compare, same_value
from ledger_runner.screens import CUT, Rendered

ALICE = "0x1111111111111111111111111111111111111111"
DEVICE = "0x2222222222222222222222222222222222222222"
TOKEN = "0x3333333333333333333333333333333333333333"
MIXED = "0xAbCdEf0123456789aBcDeF0123456789ABCDEF01"

CONTEXT = Context(
    sender=ALICE,
    device_address=DEVICE,
    names={TOKEN: {"USD Coin", "Router (v2)"}},
    token_names={"USDC": {"USD Coin"}},
    renamed={"Router (v2)": "Router v2", "USD₮": "USDT"},
    optional={"Memo"},
)


@pytest.mark.parametrize(
    ("expected", "shown"),
    [
        ("1234.5 USDC", "1,234.5 USDC"),
        ("5000", "5000 ???"),
        (str(2**256 - 1), "Unlimited ???"),
        (MIXED, MIXED.lower()),
        ("2026-01-02T00:04:05Z", "2026-01-02 12:04:05 AM UTC"),
        ("2026-01-02T12:04:05Z", "2026-01-02 12:04:05 PM UTC"),
        ("2026-01-02T23:04:05Z", "2026-01-02 11:04:05 PM UTC"),
        (TOKEN, TOKEN + "0" * 24),
        ("168:00:00", "7d"),
        ("26:03:04", "1d 2h 3m 4s"),
        (ALICE, DEVICE),
        ("Sender", DEVICE),
        (TOKEN, "USD Coin"),
        (TOKEN, "Router v2"),
        ("Router (v2)", "Router v2"),
        ("Router (v2)", TOKEN),
        ("1 USD₮", "1 USDT"),
        ("0xABCDEF", f"0xabc{CUT}"),
    ],
)
def test_same_value(expected, shown):
    assert same_value(expected, shown, CONTEXT) is not None


@pytest.mark.parametrize(
    ("expected", "shown"),
    [
        ("1234.5 USDC", "1234.6 USDC"),
        ("1 USDC", "1 DAI"),
        ("1 USDC", "1 ???"),
        ("5000", "Unlimited ???"),
        ("2026-01-02T12:04:05Z", "2026-01-02 12:04:05 AM UTC"),
        (TOKEN, TOKEN + "0" * 22),
        (TOKEN, TOKEN + "0" * 23 + "1"),
        ("168:00:00", "7h"),
        ("00:00:01", ""),
        ("Sender", TOKEN),
        (TOKEN, ALICE),
        (ALICE, "USD Coin"),
        (TOKEN, "Other"),
        ("0xABCDEF", f"0xabd{CUT}"),
        ("0xABCDEF", "0xabc"),
        ("0xABCDEF", CUT),
    ],
)
def test_other_value(expected, shown):
    assert same_value(expected, shown, CONTEXT) is None


def fields(*pairs):
    return [{"label": label, "value": value} for label, value in pairs]


def test_missing_and_additional_fields():
    expected = {"intent": "Pay", "fields": fields(("To", ALICE), ("Memo", "x"))}
    result = compare(expected, Rendered("Pay", None, [("Fee", "1")]), CONTEXT)
    assert len(result.differences) == 2
    assert result.warnings == ["the Ledger does not show the optional field 'Memo'"]


def test_owner_and_intent():
    expected = {"intent": "Pay", "owner": "Acme Company", "fields": []}
    assert not compare(expected, Rendered("Pay", "Acme Company"), CONTEXT).differences
    assert not compare(expected, Rendered("Pay", f"Acme Co{CUT}"), CONTEXT).differences
    assert compare(expected, Rendered("Pay", f"Acme X{CUT}"), CONTEXT).differences
    assert compare(expected, Rendered("Pay", CUT), CONTEXT).differences
    assert compare(expected, Rendered("Pay", None), CONTEXT).differences
    assert compare(expected, Rendered("Send", "Acme Company"), CONTEXT).differences
    assert not compare(expected, Rendered(f"Pa{CUT}", "Acme Company"), CONTEXT).differences
    assert compare(expected, Rendered(f"Pe{CUT}", "Acme Company"), CONTEXT).differences


def test_nested_call():
    inner = {"intent": "Swap", "owner": "Acme", "fields": fields(("Amount", "1 USDC"))}
    expected = {"intent": "Run", "fields": [{"label": "Call", "value": inner}]}
    good = Rendered("Run", None, [("Call", Rendered("Swap", None, [("Amount", "1 USDC")]))])
    bad = Rendered("Run", None, [("Call", Rendered("Swap", None, [("Amount", "2 USDC")]))])
    assert compare(expected, good, CONTEXT).differences == []
    assert "Call > Amount" in compare(expected, bad, CONTEXT).differences[0]


def test_message_has_no_hidden_mark():
    expected = {"intent": "Pay", "fields": fields(("To", "a"))}
    rendered = Rendered("Pay", None, [("To", f"b{CUT}")])
    assert compare(expected, rendered, CONTEXT).differences == [
        "To: expected 'a', the Ledger shows 'b...'"
    ]


def test_array_elements_that_are_not_interleaved():
    expected = {
        "intent": "Pay",
        "fields": fields(("To", ALICE), ("Share", "1"), ("To", ALICE), ("Share", "2")),
    }
    rendered = Rendered("Pay", None, [("To", ALICE), ("To", ALICE), ("Share", "1"), ("Share", "2")])
    [difference] = compare(expected, rendered, CONTEXT).differences
    assert difference.startswith("order of the fields")

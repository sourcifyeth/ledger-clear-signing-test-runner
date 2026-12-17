import pytest

from ledger_runner.device import Line, Page
from ledger_runner.screens import Rendered, build_rendered
from ledger_runner.wallet import Sent

HEIGHT = 600


def page(*rows, details=False):
    """Build a page of the Flex. A label starts with #."""
    lines = []
    for i, text in enumerate(rows):
        size = 36 if text.startswith("#") else 44
        lines.append(Line(text.removeprefix("#"), 32, 40 * (i + 1), 200, size))
    footer = [Line("Reject", 53, 534, 86, 36), Line("1 of 9", 299, 534, 73, 36)]
    return Page(lines + footer, b"", details)


FIRST = page("Review transaction to ", "Send ", "tokens", "#Swipe to review")
LAST = page("Sign transaction to ", "Send tokens?", "Hold to sign")


def build(sent, *pages, value=0):
    return build_rendered([FIRST, *pages, LAST], sent, "flex", HEIGHT, value)


def test_rows():
    sent = Sent("", None, ["A label that is very long", "To"])
    result = build(
        sent,
        page("#Interaction with", "Acme Com", "pany", "#From", "0x1", "#A label that is v...", "1"),
        page("#To", "0xaa", "bb", "#To", "0xcc", "#Amount", "3 ETH", "#Max fees", "1 ETH"),
        value=3,
    )
    assert (result.intent, result.owner) == ("Send tokens", "Acme Company")
    assert result.fields == [("A label that is very long", "1"), ("To", "0xaabb"), ("To", "0xcc")]
    assert result.extra == ["From: 0x1", "Amount: 3 ETH", "Max fees: 1 ETH"]


@pytest.mark.parametrize(("value", "count"), [(0, 2), (3, 1)])
def test_native_amount_after_a_field_with_the_same_label(value, count):
    result = build(
        Sent("", None, ["Amount"]), page("#Amount", "1", "#Amount", "3 ETH"), value=value
    )
    assert len(result.fields) == count


def test_field_with_the_label_of_an_app_row():
    result = build(Sent("", None, ["From"]), page("#From", "0x12", "#From", "0x34"))
    assert result.fields == [("From", "0x34")]
    result = build(Sent("", None, ["From"]), page("#From", "0x34"))
    assert result.fields == [("From", "0x34")]


def test_details_replace_the_start_of_the_value():
    more = page("#Data", "0x12", "...")
    more.lines.insert(3, Line("More", 205, 346, 134, 36))
    result = build(
        Sent("", None, ["Data", "To"]),
        more,
        page("#Data", "0x1234", details=True),
        page("#Data", "56...", details=True),
        page("#To", "0xaa"),
    )
    assert result.as_json()["fields"] == [
        {"label": "Data", "value": "0x123456..."},
        {"label": "To", "value": "0xaa"},
    ]


def test_nested_calls():
    inner = Sent("", None, ["To", "Amount"])
    result = build(
        Sent("", None, ["Target", ("Calls", [inner, None, inner]), "Deadline"]),
        page("#Target", "0x1", "#Transaction type", "Swap", "#To", "0x2", "#Amount", "1 A"),
        page("#Transaction type", "Send", "#Amount", "5 ETH", "#To", "0x3"),
        page("Review transaction", "3 of 3", "#Swipe to review"),
        page("#Transaction type", "Pay", "#To", "0x4", "#Amount", "2 A", "#Deadline", "now"),
    )
    assert result.fields == [
        ("Target", "0x1"),
        ("Calls", Rendered("Swap", None, [("To", "0x2"), ("Amount", "1 A")])),
        ("Calls", "0x"),
        ("Calls", Rendered("Pay", None, [("To", "0x4"), ("Amount", "2 A")])),
        ("Deadline", "now"),
    ]
    assert result.extra == ["Transaction type: Send", "Amount: 5 ETH", "To: 0x3"]


def test_unknown_row_is_a_field():
    assert build(Sent("", None, []), page("#Other", "1")).fields == [("Other", "1")]


def test_labels_with_the_same_start():
    row = "#Across Recipient ..."
    result = build(
        Sent("", None, ["Across Recipient", "Across Recipient (EVM)", "Across Recipient (other)"]),
        page("#Across Recipient", "1", row, "2", row, "3"),
    )
    assert result.fields == [
        ("Across Recipient", "1"),
        ("Across Recipient (EVM)", "2"),
        ("Across Recipient (other)", "3"),
    ]
    result = build(Sent("", None, ["Across Recipient (EVM)"]), page(row, "2", row, "3"))
    assert [label for label, _ in result.fields] == ["Across Recipient (EVM)"] * 2

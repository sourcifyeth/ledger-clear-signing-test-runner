"""Compare what the Ledger shows with the `expected` block of a test case.

The Ledger does not use the exact text form of the test files. The rules here accept
a different form of the same value, and report it as a warning.
"""

from __future__ import annotations

import re
import typing as t
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation

from .screens import CUT, Rendered

ADDRESS = re.compile(r"^0x[0-9a-f]{40}$")
HEX = re.compile(r"^0x[0-9a-f]*$")
FIXED_BYTES = re.compile(r"^0x(?:[0-9a-f]{2}){1,31}$")
DATE = re.compile(r"^(\d{4}-\d{2}-\d{2})[ T](\d{2}:\d{2}:\d{2})(?:Z| UTC)?$")
SHOWN_DATE = re.compile(r"^(\d{4}-\d{2}-\d{2}) ?(\d{1,2}:\d{2}:\d{2}) ?(AM|PM) ?UTC$")
DURATION = re.compile(r"^(\d+):(\d{2}):(\d{2})$")
SHOWN_DURATION = re.compile(r"(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?")
AMOUNT = re.compile(r"^(-?[\d,]+(?:\.\d+)?)(?: (.+))?$")

# The app shows this symbol for an unknown token.
UNKNOWN_SYMBOL = "???"
UNLIMITED = f"Unlimited {UNKNOWN_SYMBOL}"
LARGE_AMOUNT = 2**255


@dataclass
class Context:
    """The facts of the test case that the comparison needs."""

    sender: str = ""  # the `from` of the case
    device_address: str = ""
    # address -> names, from `dataProvider`
    names: dict[str, set[str]] = field(default_factory=dict)
    # token symbol -> token names, from `dataProvider`
    token_names: dict[str, set[str]] = field(default_factory=dict)
    # token symbol -> decimals, from `dataProvider`
    decimals: dict[str, int] = field(default_factory=dict)
    # text -> the text that the runner sent, when the app does not accept the first one
    renamed: dict[str, str] = field(default_factory=dict)
    # labels of the fields with `visible: optional`
    optional: set[str] = field(default_factory=set)


@dataclass
class Comparison:
    differences: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def squash(text: str) -> str:
    return re.sub(r"\s+", "", text)


def _amount(text: str) -> tuple[Decimal, str] | None:
    """Read "1,000.5 USDC" as a number and a symbol."""
    match = AMOUNT.match(text)
    if not match:
        return None
    try:
        return Decimal(match[1].replace(",", "")), match[2] or ""
    except InvalidOperation:
        return None


def _date(text: str) -> str | None:
    if match := DATE.match(text):
        return f"{match[1]} {match[2]}"
    if match := SHOWN_DATE.match(text):
        moment = datetime.strptime(f"{match[1]} {match[2]} {match[3]}", "%Y-%m-%d %I:%M:%S %p")
        return moment.strftime("%Y-%m-%d %H:%M:%S")
    return None


def _seconds(text: str) -> int | None:
    """Read "1d2h3m4s" as a number of seconds."""
    match = SHOWN_DURATION.fullmatch(squash(text))
    if not match or not any(match.groups()):
        return None
    days, hours, minutes, seconds = (int(part or 0) for part in match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + seconds


def same_value(expected: str, shown: str, context: Context) -> str | None:
    """Return "" for the same text, a note for the same value, and None if it differs."""
    if CUT in shown:
        return _cut_note(expected, shown.replace(CUT, ""))
    if squash(expected) == squash(shown):
        return ""
    if HEX.match(expected.lower()) and expected.lower() == squash(shown).lower():
        return ""

    if FIXED_BYTES.match(expected.lower()) and shown.lower() == expected.lower().ljust(66, "0"):
        return "the Ledger shows bytes with zeros up to 32 bytes"

    # "Sender" is the name of the sender for a field with `senderAddress`.
    is_sender = expected.lower() in (context.sender.lower(), "sender")
    if is_sender and shown.lower() == context.device_address.lower():
        return "the Ledger shows its own account for the sender"

    for text, sent in context.renamed.items():
        if text in expected and squash(expected.replace(text, sent)) == squash(shown):
            return f"the Ledger app does not accept the text {text!r} and shows {sent!r}"

    if note := _name_note(expected, shown, context):
        return note

    expected_date = _date(expected)
    if expected_date and expected_date == _date(shown):
        return "the Ledger shows another date form"

    expected_duration = DURATION.match(expected)
    if expected_duration and _seconds(shown) == _seconds(
        "{}h{}m{}s".format(*expected_duration.groups())
    ):
        return "the Ledger shows another duration form"

    if expected.lower() in ("true", "false") and expected.lower() == shown.lower():
        return "the Ledger shows another boolean form"

    if shown == UNLIMITED and expected.isdecimal() and int(expected) >= LARGE_AMOUNT:
        return f"the Ledger shows {UNLIMITED!r} for a large amount of an unknown token"

    left, right = _amount(expected), _amount(shown)
    if left and right:
        if left == right:
            return "the Ledger shows another number form"
        if left[0] == right[0] and left[1].lower() == right[1].lower():
            return f"the Ledger shows the symbol as {right[1]}"
        raw_expected = left[1] == "" and left[0] == left[0].to_integral_value()
        if raw_expected and right[1] == UNKNOWN_SYMBOL and left[0] == right[0]:
            return f"the Ledger shows {UNKNOWN_SYMBOL} as the symbol of an unknown token"
    return None


def _cut_note(expected: str, start: str) -> str | None:
    """Compare the part of a long value that the Ledger shows."""
    wanted, start = squash(expected), squash(start)
    if HEX.match(wanted.lower()):
        wanted, start = wanted.lower(), start.lower()
    if start and wanted.startswith(start):
        return f"the Ledger shows only the first {len(start)} characters of a long value"
    return None


def _name_note(expected: str, shown: str, context: Context) -> str | None:
    """Accept a name for an address, and an address for a name."""
    if ADDRESS.match(shown.lower()):
        if expected in context.names.get(shown.lower(), ()):
            return "the Ledger shows the address and not the name"
        return None
    if ADDRESS.match(expected.lower()):
        sent = {shown, *(text for text, name in context.renamed.items() if name == shown)}
        if sent & context.names.get(expected.lower(), set()):
            return f"the Ledger shows the name {shown!r} and not the address"
        return None
    if shown in context.token_names.get(expected, ()):
        return "the Ledger shows the token name and not the ticker"
    return None


def _text(intent: t.Any) -> str:
    """Return the text of an intent. The converter uses "en", else the first text."""
    if isinstance(intent, dict):
        return intent.get("en") or next(iter(intent.values()), "")
    return intent or ""


def _by_label(fields: t.Iterable[tuple[str, t.Any]]) -> dict[str, list[t.Any]]:
    groups: dict[str, list[t.Any]] = {}
    for label, value in fields:
        groups.setdefault(squash(label), []).append(value)
    return groups


def compare(expected: dict[str, t.Any], rendered: Rendered, context: Context) -> Comparison:
    result = Comparison()
    _compare(expected, rendered, context, "", result)
    result.warnings = list(dict.fromkeys(result.warnings))
    return result


def _compare(
    expected: dict[str, t.Any],
    rendered: Rendered,
    context: Context,
    where: str,
    result: Comparison,
) -> None:
    def differ(name: str, want: object, got: object) -> None:
        text = f"{where}{name}: expected {want!r}, the Ledger shows {got!r}"
        result.differences.append(text.replace(repr(CUT)[1:-1], "...").replace(CUT, "..."))

    intent = _text(expected.get("intent"))
    if CUT in rendered.intent and _cut_note(intent, rendered.intent.replace(CUT, "")):
        result.warnings.append("the Ledger shows only the start of the intent")
    elif squash(intent) != squash(rendered.intent):
        differ("intent", intent, rendered.intent)

    owner = expected.get("owner")
    if owner and where:
        result.warnings.append("the Ledger does not show the owner of a nested call")
    elif owner:
        shown_owner = squash(rendered.owner or "").lower()
        start = shown_owner.removesuffix(CUT)
        same = squash(owner).lower() == shown_owner
        if CUT in shown_owner and start and squash(owner).lower().startswith(start):
            result.warnings.append("the Ledger shows only the start of the owner")
        elif not same:
            differ("owner", owner, rendered.owner)

    wanted = _by_label((f.get("label", ""), f.get("value")) for f in expected.get("fields", []))
    shown = _by_label(rendered.fields)
    names = {squash(label): label for label, _ in rendered.fields}
    names |= {squash(f.get("label", "")): f.get("label", "") for f in expected.get("fields", [])}

    for key, values in wanted.items():
        name = names[key]
        got = shown.pop(key, [])
        if not got and name in context.optional:
            result.warnings.append(f"the Ledger does not show the optional field {name!r}")
            continue
        if len(got) != len(values):
            readable = [g.as_json() if isinstance(g, Rendered) else g for g in got]
            differ(name, values, readable or None)
            continue
        for want, have in zip(values, got, strict=True):
            if isinstance(want, dict) and isinstance(have, Rendered):
                _compare(want, have, context, f"{where}{name} > ", result)
            elif isinstance(want, str) and isinstance(have, str):
                note = same_value(want, have, context)
                if note is None:
                    differ(name, want, have)
                elif note:
                    result.warnings.append(note)
            elif isinstance(want, str) and HEX.match(want.lower()):
                result.warnings.append("the Ledger decodes a nested call that the test shows raw")
            else:
                differ(name, want, have.as_json() if isinstance(have, Rendered) else have)
    for key, values in shown.items():
        differ(names[key], None, [v.as_json() if isinstance(v, Rendered) else v for v in values])

    # Compare the order of the labels that have the same number of values on both sides.
    want_order = [squash(f.get("label", "")) for f in expected.get("fields", [])]
    shown_order = [squash(label) for label, _ in rendered.fields]
    common = {k for k in want_order if want_order.count(k) == shown_order.count(k)}
    want_order = [names[k] for k in want_order if k in common]
    shown_order = [names[k] for k in shown_order if k in common]
    if want_order != shown_order:
        differ("order of the fields", want_order, shown_order)

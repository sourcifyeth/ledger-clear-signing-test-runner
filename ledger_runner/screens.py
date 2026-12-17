"""Turn the pages of a review into the `rendered` form of results.json."""

from __future__ import annotations

import re
import typing as t
from dataclasses import dataclass, field

from .device import HOLD, Page
from .wallet import Sent

# The text height of a label for each model. A value has a larger text.
LABEL_HEIGHTS = {"flex": 36, "stax": 31, "apex_p": 22}

# The part of the screen above the buttons.
CONTENT = 0.87

INTENT = re.compile(r"^(?:Review|Sign) (?:transaction|typed message|message)(?: to )?")
DATE_AND_TIME = re.compile(r"^(\d{4}-\d{2}-\d{2})(\d{1,2}:)")
ELLIPSIS = "..."

START = "Swipe to review"

# An invisible mark at the end of a value that the Ledger does not show to the end.
CUT = "⁣"

# The rows that the app adds.
OWNER_ROW = "Interaction with"
FROM_ROW = "From"
CALL_ROW = "Transaction type"
EMPTY_CALLS = ("Empty transaction", "Send")
CALL_ROWS = ("To", "Amount", "Network", "From")
LAST_ROWS = ("Max fees", "Network")
AMOUNT_ROW = "Amount"


@dataclass
class Row:
    label: str
    value: str = ""

    def __str__(self) -> str:
        return f"{self.label}: {_readable(self.value)}"


@dataclass
class Rendered:
    intent: str = ""
    owner: str | None = None
    # A value is a string, or a nested call.
    fields: list[tuple[str, str | Rendered]] = field(default_factory=list)
    # Rows that the app adds and that the descriptor does not have.
    extra: list[str] = field(default_factory=list)

    def as_json(self) -> dict[str, t.Any]:
        result: dict[str, t.Any] = {"intent": _readable(self.intent)}
        if self.owner is not None:
            result["owner"] = _readable(self.owner)
        result["fields"] = [
            {
                "label": label,
                "value": _readable(value) if isinstance(value, str) else value.as_json(),
            }
            for label, value in self.fields
        ]
        return result


def _readable(value: str) -> str:
    return value.replace(CUT, ELLIPSIS)


def _cut(value: str) -> str:
    """Mark a value that ends with the dots of the app."""
    return value.removesuffix(ELLIPSIS) + CUT if value.endswith(ELLIPSIS) else value


def read_intent(page: Page) -> str:
    """Read the title of the first page. A line that ends at a space keeps the space."""
    title = max((line.height for line in page.lines), default=0)
    text = "".join(line.text for line in page.lines if line.height == title)
    return _cut(INTENT.sub("", text).strip())


def read_rows(pages: list[Page], model: str, height: int) -> list[Row]:
    """Read the label and value pairs. The text size tells a label from a value."""
    rows: list[Row] = []
    in_details = False
    for page in pages:
        lines = [line for line in page.lines if line.y < height * CONTENT]
        texts = {line.text for line in lines}
        if HOLD in texts:
            break
        # A batch has a title page before each call.
        if START in texts:
            continue
        margin = min((line.x for line in lines), default=0)
        if page.details:
            if not in_details:
                rows[-1].value = ""
            # Each page of the details starts with the label.
            rows[-1].value += "".join(line.text for line in lines[1:])
            in_details = True
            continue
        in_details = False
        for line in lines:
            if line.height == LABEL_HEIGHTS[model]:
                if line.x == margin:
                    rows.append(Row(line.text))
            elif rows:
                rows[-1].value += line.text
    for row in rows:
        # The app breaks the line between the date and the time.
        row.value = DATE_AND_TIME.sub(r"\1 \2", _cut(row.value))
    return rows


def has_label(row: Row, label: str) -> bool:
    """The app cuts a long label."""
    shown = _squash(row.label)
    if shown.endswith(ELLIPSIS) and shown != _squash(label):
        start = shown.removesuffix(ELLIPSIS)
        return _squash(label).startswith(start) and _squash(label) != start
    return shown == _squash(label)


def build_rendered(pages: list[Page], sent: Sent, model: str, height: int, value: int) -> Rendered:
    """Build the output. `value` is the native value of the transaction."""
    result = Rendered(intent=read_intent(pages[0]))
    rows = read_rows(pages[1:], model, height)
    if rows and rows[0].label == OWNER_ROW:
        result.owner = rows.pop(0).value
    if rows and rows[0].label == FROM_ROW:
        first = sent.fields[0] if sent.fields else None
        is_field = isinstance(first, str) and has_label(rows[0], first)
        if not is_field or (len(rows) > 1 and rows[1].label == FROM_ROW):
            result.extra.append(str(rows.pop(0)))
    last: list[str] = []
    for label in LAST_ROWS:
        if rows and rows[-1].label == label:
            last.append(str(rows.pop()))
    if value and not sent.shows_value and rows and rows[-1].label == AMOUNT_ROW:
        last.append(str(rows.pop()))
    _take_empty_calls(rows, _count_empty(sent), result)
    _take(rows, sent, result, result.extra)
    result.extra += reversed(last)
    # A row that no field explains.
    result.fields += [(row.label, row.value) for row in rows]
    return result


def _count_empty(sent: Sent) -> int:
    calls = [call for item in sent.fields if isinstance(item, tuple) for call in item[1]]
    return sum(1 if call is None else _count_empty(call) for call in calls)


def _take_empty_calls(rows: list[Row], count: int, result: Rendered) -> None:
    """Remove the rows of the calls without calldata. The app can show them later."""
    start = 0
    while count and start < len(rows):
        row = rows[start]
        end = start + 1
        while end < len(rows) and rows[end].label in CALL_ROWS:
            end += 1
        if row.label == CALL_ROW and row.value in EMPTY_CALLS and end > start + 1:
            result.extra += [str(row) for row in rows[start:end]]
            del rows[start:end]
            count -= 1
        else:
            start += 1


def _take(rows: list[Row], sent: Sent, result: Rendered, extra: list[str]) -> None:
    """Move the rows of the fields from `rows` to `result`."""
    for position, item in enumerate(sent.fields):
        if isinstance(item, str):
            for _ in range(_count_rows(rows, item, sent.fields[position + 1 :])):
                result.fields.append((item, rows.pop(0).value))
            continue
        label, calls = item
        for call in calls:
            if call is None:
                result.fields.append((label, "0x"))
                continue
            nested = Rendered()
            if rows and rows[0].label == CALL_ROW:
                nested.intent = rows.pop(0).value
            _take(rows, call, nested, extra)
            result.fields.append((label, nested))
            while rows and rows[0].label in CALL_ROWS and not _is_next(rows[0], sent, item):
                extra.append(str(rows.pop(0)))


def _count_rows(rows: list[Row], label: str, following: list[t.Any]) -> int:
    """Count the first rows of a field. An array has one row for each element."""
    same = 0
    while same < len(rows) and has_label(rows[same], label):
        same += 1
    # Different labels can be equal after the app cuts them. Each has one row or more.
    others = 0
    for other in following:
        if not same or not isinstance(other, str) or not has_label(rows[0], other):
            break
        others += other != label
    return max(same - others, min(same, 1))


def _is_next(row: Row, sent: Sent, item: object) -> bool:
    """Tell if the row is of the field after the nested call."""
    following = sent.fields[sent.fields.index(item) + 1 :]
    return bool(following) and isinstance(following[0], str) and has_label(row, following[0])


def _squash(text: str) -> str:
    return re.sub(r"\s+", "", text)

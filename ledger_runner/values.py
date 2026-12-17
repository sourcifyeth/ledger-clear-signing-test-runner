"""Read values with the binary paths of the Ledger descriptors.

The app reads the values itself. The runner reads only the values of nested calls, because
it must send the descriptor of each nested call. The rules are those of `gtp_data_path.c`.
"""

from __future__ import annotations

import re
import typing as t
from dataclasses import dataclass

WORD = 32


class Unreadable(ValueError):
    """The path does not lead to a value."""


@dataclass(frozen=True)
class Call:
    """The transaction, or a nested call."""

    chain_id: int | None
    to: bytes
    sender: bytes
    value: int
    data: bytes  # with the selector

    @property
    def selector(self) -> bytes:
        return self.data[:4]


@dataclass(frozen=True)
class Message:
    """An EIP-712 message."""

    chain_id: int | None
    to: bytes
    sender: bytes
    typed_data: dict[str, t.Any]
    value: int = 0


Operation = Call | Message


def read(value: t.Any, operation: Operation) -> list[bytes]:
    """Return all values of a descriptor value. An array path gives many."""
    if value.type == "constant":
        return [bytes.fromhex(value.raw.removeprefix("0x"))]
    if value.type != "path":
        raise Unreadable(f"a value of type {value.type}")
    path = value.binary_path
    if path.type == "CONTAINER":
        return [_container(path.value.name, operation)]
    if path.type == "DATA":
        if not isinstance(operation, Call):
            raise Unreadable("a calldata path in a message")
        return _read_data(path.elements, operation.data[4:])
    if not isinstance(operation, Message):
        raise Unreadable("a message path in a call")
    return _read_message(path.elements, operation.typed_data)


def _container(name: str, operation: Operation) -> bytes:
    if name == "FROM":
        return operation.sender
    if name == "TO":
        return operation.to
    if name == "VALUE":
        return operation.value.to_bytes(WORD, "big")
    if operation.chain_id is None:
        raise Unreadable("the message has no chain")
    return operation.chain_id.to_bytes(WORD, "big")


def _bounds(element: t.Any, size: int) -> tuple[int, int]:
    start = 0 if element.start is None else element.start
    end = size if element.end is None else element.end
    start, end = start + size * (start < 0), end + size * (end < 0)
    if not 0 <= start <= end <= size:
        raise Unreadable(f"[{start}:{end}] is outside of {size} elements")
    return start, end


def _read_data(elements: list[t.Any], data: bytes) -> list[bytes]:
    def word(index: int) -> int:
        chunk = data[index * WORD : (index + 1) * WORD]
        if len(chunk) != WORD:
            raise Unreadable("the path ends outside of the calldata")
        return int.from_bytes(chunk, "big")

    def walk(position: int, offset: int, base: int) -> list[bytes]:
        element = elements[position]
        if element.type == "TUPLE":
            return walk(position + 1, offset + element.offset, offset)
        if element.type == "REF":
            distance = word(offset)
            if distance % WORD:
                raise Unreadable("an offset that is not a multiple of 32")
            return walk(position + 1, base + distance // WORD, base)
        if element.type == "ARRAY":
            start, end = _bounds(element, word(offset))
            first = offset + 1
            return [
                item
                for i in range(start, end)
                for item in walk(position + 1, first + i * element.weight, first)
            ]
        if element.type != "LEAF":
            raise Unreadable(f"a path element of type {element.type}")
        if element.leaf_type.name == "STATIC_LEAF":
            size, offset = WORD, offset
        elif element.leaf_type.name == "DYNAMIC_LEAF":
            size, offset = word(offset), offset + 1
        else:
            raise Unreadable(f"a leaf of type {element.leaf_type.name}")
        leaf = data[offset * WORD : offset * WORD + size]
        if len(leaf) != size:
            raise Unreadable("the path ends outside of the calldata")
        for slice_ in elements[position + 1 :]:
            start, end = _bounds(slice_, len(leaf))
            leaf = leaf[start:end]
        return [leaf]

    return walk(0, 0, 0)


ARRAY = re.compile(r"^(.*)\[\d*\]$")


def _read_message(elements: list[t.Any], typed_data: dict[str, t.Any]) -> list[bytes]:
    types = typed_data["types"]

    def walk(position: int, kind: str, value: t.Any) -> list[bytes]:
        if position == len(elements):
            return [encode_leaf(kind, value)]
        element = elements[position]
        if element.type == "struct_field":
            member = types[kind][element.index]
            return walk(position + 1, member["type"], value[member["name"]])
        if element.type == "array_slice":
            match = ARRAY.match(kind)
            if not match:
                raise Unreadable(f"{kind} is not an array")
            start, end = _bounds(element, len(value))
            return [
                leaf for item in value[start:end] for leaf in walk(position + 1, match[1], item)
            ]
        leaf = encode_leaf(kind, value)
        start, end = _bounds(element, len(leaf))
        return [leaf[start:end]]

    return walk(0, typed_data["primaryType"], typed_data["message"])


def encode_leaf(kind: str, value: t.Any) -> bytes:
    if kind == "string":
        return str(value).encode()
    if kind.startswith(("bytes", "address")):
        return bytes.fromhex(str(value).removeprefix("0x"))
    if kind == "bool":
        return bytes([bool(value)])
    if kind.startswith(("uint", "int")):
        number = int(value, 0) if isinstance(value, str) else int(value)
        return number.to_bytes(WORD, "big", signed=kind.startswith("int"))
    raise Unreadable(f"a value of type {kind}")

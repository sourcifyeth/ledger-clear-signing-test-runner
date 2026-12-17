"""Decode the `rawTx` of a test case."""

from __future__ import annotations

from dataclasses import dataclass

import rlp

# type -> (fields without the signature, index of `to`)
TYPED = {1: (8, 4), 2: (9, 5)}


class UnsupportedTransaction(ValueError):
    """A valid transaction that the runner cannot clear-sign."""


@dataclass(frozen=True)
class Transaction:
    chain_id: int
    to: bytes
    value: int
    data: bytes
    unsigned: bytes  # the bytes that the device signs


def _int(item: object) -> int:
    if not isinstance(item, bytes):
        raise ValueError("expected an RLP string")
    return int.from_bytes(item, "big")


def decode_transaction(raw_tx: str) -> Transaction:
    """Decode a signed or unsigned transaction of type 0, 1 or 2."""
    raw = bytes.fromhex(raw_tx.removeprefix("0x"))
    if not raw:
        raise ValueError("rawTx is empty")
    kind = 0 if raw[0] >= 0xC0 else raw[0]
    if kind and kind not in TYPED:
        raise UnsupportedTransaction(f"transaction type {kind} is not supported")
    fields = rlp.decode(raw[1:] if kind else raw)
    if not isinstance(fields, list):
        raise ValueError("the transaction is not an RLP list")

    if kind:
        size, first = TYPED[kind]
        if len(fields) not in (size, size + 3):
            raise ValueError(f"a type {kind} transaction with {len(fields)} fields")
        chain_id = _int(fields[0])
        unsigned = raw[:1] + rlp.encode(fields[:size])
    else:
        if len(fields) not in (6, 9):
            raise ValueError(f"a legacy transaction with {len(fields)} fields")
        first = 3
        v, r, s = (_int(f) for f in fields[6:9]) if len(fields) == 9 else (0, 0, 0)
        if v and not r and not s:
            chain_id = v
        elif v >= 35:
            chain_id = (v - 35) // 2
        else:
            raise UnsupportedTransaction("the transaction has no chain id")
        unsigned = rlp.encode([*fields[:6], chain_id, b"", b""])

    to, value, data = fields[first : first + 3]
    if not isinstance(to, bytes) or not isinstance(data, bytes):
        raise ValueError("expected an RLP string")
    if not to:
        raise UnsupportedTransaction("the transaction creates a contract")
    if len(to) != 20:
        raise ValueError(f"the target address has {len(to)} bytes")
    return Transaction(chain_id, to, _int(value), data, unsigned)

from types import SimpleNamespace as NS

import pytest

from ledger_runner.values import Call, Message, Unreadable, read

WORD = 32


def word(value):
    return value.to_bytes(WORD, "big")


def data_path(*elements):
    return NS(type="path", binary_path=NS(type="DATA", elements=elements))


def tuple_(offset):
    return NS(type="TUPLE", offset=offset)


def array(weight, start=None, end=None):
    return NS(type="ARRAY", weight=weight, start=start, end=end)


REF = NS(type="REF")
STATIC = NS(type="LEAF", leaf_type=NS(name="STATIC_LEAF"))
DYNAMIC = NS(type="LEAF", leaf_type=NS(name="DYNAMIC_LEAF"))

# f(uint256, bytes[])
CALL = Call(
    1,
    b"\1" * 20,
    b"\2" * 20,
    7,
    b"\xaa\xbb\xcc\xdd"
    + word(5)
    + word(64)
    + word(2)
    + word(64)
    + word(128)
    + (word(3) + b"one".ljust(WORD, b"\0"))
    + (word(5) + b"three".ljust(WORD, b"\0")),
)


def test_calldata():
    assert read(data_path(tuple_(0), STATIC), CALL) == [word(5)]
    items = (tuple_(1), REF)
    assert read(data_path(*items, array(1), REF, DYNAMIC), CALL) == [b"one", b"three"]
    assert read(data_path(*items, array(1, -1), REF, DYNAMIC), CALL) == [b"three"]
    part = NS(type="SLICE", start=-2, end=None)
    assert read(data_path(*items, array(1, 0, 1), REF, DYNAMIC, part), CALL) == [b"ne"]


def test_path_outside_of_the_calldata():
    with pytest.raises(Unreadable):
        read(data_path(tuple_(99), STATIC), CALL)
    with pytest.raises(Unreadable):
        read(data_path(tuple_(1), REF, array(1, 0, 3), REF, DYNAMIC), CALL)


def test_container():
    def container(name):
        return NS(type="path", binary_path=NS(type="CONTAINER", value=NS(name=name)))

    assert read(container("TO"), CALL) == [b"\1" * 20]
    assert read(container("VALUE"), CALL) == [word(7)]
    assert read(container("CHAIN_ID"), CALL) == [word(1)]


def test_message():
    message = Message(
        1,
        b"",
        b"",
        {
            "primaryType": "Batch",
            "types": {
                "Batch": [{"name": "calls", "type": "Call[]"}],
                "Call": [{"name": "data", "type": "bytes"}, {"name": "nonce", "type": "uint8"}],
            },
            "message": {"calls": [{"data": "0x1234", "nonce": "1"}, {"data": "0x", "nonce": 2}]},
        },
    )

    def path(index):
        elements = [
            NS(type="struct_field", index=0),
            NS(type="array_slice", start=None, end=None),
            NS(type="struct_field", index=index),
        ]
        return NS(type="path", binary_path=NS(type="EIP712", elements=elements))

    assert read(path(0), message) == [b"\x12\x34", b""]
    assert read(path(1), message) == [word(1), word(2)]

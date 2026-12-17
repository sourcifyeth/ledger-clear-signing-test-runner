"""Send the data of a test case to the Ledger app, as a wallet does.

The data has the signatures of the public Ledger test keys. The emulator accepts them. A real
device does not.
"""

from __future__ import annotations

import re
import typing as t
import unicodedata
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from erc7730.model.calldata.v1.instruction import CalldataDescriptorFieldVisibilityV1
from erc7730.model.calldata.v1.value import CalldataDescriptorTypeFamily
from eth_account._utils.encode_typed_data.encoding_and_hashing import hash_struct, hash_type
from ledger_app_clients.ethereum import response_parser
from ledger_app_clients.ethereum.client import EthAppClient, SignMode
from ledger_app_clients.ethereum.dynamic_networks import DynamicNetwork
from ledger_app_clients.ethereum.eip712 import json_to_tlv
from ledger_app_clients.ethereum.signing_partners import CALLDATA_PARTNER
from ledger_app_clients.ethereum.trusted_name import TrustedName
from ledger_app_clients.ethereum.trusted_name import TrustedNameSource as Origin
from ledger_app_clients.ethereum.trusted_name import TrustedNameType as Kind
from ragger.error import ExceptionRAPDU
from ragger.tlv import TlvSerializable

from .descriptors import (
    Converted,
    convert_call,
    convert_message,
    find_nested,
    has_message,
    missing_domain_fields,
    network,
    own_token,
)
from .device import PATH
from .transaction import Transaction
from .values import WORD, Call, Message, Operation, Unreadable, read

SIGNATURE_TAG = 0xFF

# Limits of the app. When it refuses a name, it also forgets the data that it received before.
MAX_SYMBOL = 49
MAX_COLLECTION = 70
MAX_NAME = 30
# A larger nested call can be too large for the memory of the app.
LARGE_CALL = 2000
# The app refuses a longer string. It shows the start of other long values.
MAX_TEXT = 380
CHAIN_ID_SIZE = 8
NOT_IN_NAME = re.compile(r"[^A-Za-z0-9. _-]")
ENS_NAME = re.compile(r"[a-z0-9._-]{1,26}\.eth")

# Networks that the app knows.
BUILT_IN_NETWORKS = frozenset(
    # fmt: off
    [
        1,
        3,
        4,
        5,
        10,
        14,
        16,
        19,
        24,
        25,
        30,
        40,
        42,
        50,
        51,
        56,
        57,
        61,
        66,
        82,
        99,
        100,
        106,
        137,
        138,
        146,
        196,
        199,
        246,
        248,
        250,
        288,
        300,
        321,
        324,
        336,
        369,
        592,
        888,
        943,
        999,
        1030,
        1088,
        1101,
        1116,
        1135,
        1284,
        1285,
        1329,
        1818,
        1868,
        1907,
        1923,
        1924,
        1946,
        2222,
        3776,
        4201,
        4202,
        4689,
        4690,
        4919,
        5000,
        5003,
        5165,
        7000,
        7171,
        7341,
        8217,
        8453,
        9001,
        10200,
        10507,
        17000,
        39797,
        42161,
        42220,
        42793,
        43114,
        44787,
        47763,
        52014,
        59141,
        59144,
        60808,
        62320,
        62621,
        73799,
        80094,
        81457,
        84532,
        153153,
        200810,
        200901,
        421614,
        534351,
        534352,
        534353,
        543210,
        5201420,
        11155111,
        11155420,
        12227332,
        20531811,
        20531812,
        168587773,
        245022926,
        245022934,
        994873017,
        1666600000,
        1666600001,
        11297108109,
    ]
    # fmt: on
)


@dataclass
class Refused(Exception):
    """The app does not accept the data."""

    step: str
    status: int
    must_match: bool = False

    def __str__(self) -> str:
        return f"the Ledger app refused {self.step} (status 0x{self.status:04x})"


class NoDescriptor(Exception):
    """The descriptor of the test has no format for the case."""


class NotSupported(Exception):
    """The Ledger cannot clear-sign this case."""


@dataclass
class Sent:
    """What the app received for one operation. It gives the structure of the review."""

    intent: str
    owner: str | None
    # A label, or a label with the nested calls of the field.
    fields: list[str | tuple[str, list[Sent | None]]] = field(default_factory=list)
    key: str = ""
    # A field shows the native value of the transaction. Then the app adds no row for it.
    shows_value: bool = False


def printable(text: str) -> str:
    """Replace the characters that the app cannot show."""
    text = unicodedata.normalize("NFKD", text.replace("₮", "T"))
    return text.encode("ascii", "ignore").decode()


def _signed(descriptor: str) -> bytes:
    payload = bytes.fromhex(descriptor.removeprefix("0x"))
    signature = CALLDATA_PARTNER.sign(payload)
    return payload + TlvSerializable.serialize_field(SIGNATURE_TAG, signature)


@contextmanager
def _step(name: str, must_match: bool = False) -> t.Iterator[None]:
    try:
        yield
    except ExceptionRAPDU as e:
        raise Refused(name, e.status, must_match) from None


class Wallet:
    """Answers for one test case."""

    def __init__(
        self,
        client: EthAppClient,
        address: bytes,
        descriptor: Path,
        data_provider: dict[str, t.Any],
    ) -> None:
        self.client = client
        self.address = address
        self.descriptor = descriptor
        self.provider = data_provider
        self.warnings: list[str] = []
        self.renamed: dict[str, str] = {}
        self.sent: Sent | None = None
        self.chain_id: int | None = None
        self._networks: set[int] = set()

    def call(self, tx: Transaction) -> AbstractContextManager[t.Any]:
        """Send a transaction. Return the command that starts the review."""
        operation = Call(tx.chain_id, tx.to, self.address, tx.value, tx.data)
        if len(tx.data) < 4:
            raise NotSupported("The transaction calls no function.")
        found = convert_call(self.descriptor, tx.chain_id, tx.to, operation.selector)
        descriptor = self._only(found)
        commands = self.client._cmd_builder.sign(SignMode.STORE, PATH, tx.unsigned)
        try:
            for command in commands:
                self.client._exchange(command)
        except ExceptionRAPDU as e:
            raise NotSupported(
                f"The Ledger app refused the transaction with {len(tx.data)} bytes of calldata "
                f"(status 0x{e.status:04x})."
            ) from None
        self.chain_id = operation.chain_id
        self.sent = Sent("", None, key=found.key)
        self._describe(operation, descriptor, self.sent)
        return self.client.sign(mode=SignMode.START_FLOW)

    def message(self, typed_data: dict[str, t.Any]) -> AbstractContextManager[t.Any]:
        """Send an EIP-712 message. Return the command that starts the review."""
        typed_data = _with_domain_type(typed_data)
        types, domain = typed_data["types"], typed_data["domain"]
        chain = domain.get("chainId")
        chain_id = None if chain is None else int(str(chain), 0)
        contract = bytes.fromhex(domain.get("verifyingContract", "").removeprefix("0x"))
        operation = Message(chain_id, contract, self.address, typed_data)
        type_hash = hash_type(typed_data["primaryType"], types)
        domain_separator = hash_struct("EIP712Domain", types, domain)
        found = convert_message(self.descriptor, chain_id, domain_separator, type_hash)
        if found is None and has_message(self.descriptor, type_hash):
            if missing := missing_domain_fields(self.descriptor, domain):
                raise NotSupported(
                    "The Ledger converter needs all fields of the message domain. The descriptor "
                    f"does not give: {', '.join(missing)}."
                )
        descriptor = self._only(found)
        try:
            json_to_tlv.process_data(self.client, typed_data, PATH)
        except AssertionError as e:
            raise NotSupported(f"The Ledger client does not support this message: {e}") from None
        except ExceptionRAPDU as e:
            raise NotSupported(
                f"The Ledger app refused the message (status 0x{e.status:04x})."
            ) from None
        self.chain_id = operation.chain_id
        self.sent = Sent("", None, key=found.key)
        self._describe(operation, descriptor, self.sent)
        return self.client.eip712_v2_sign()

    def _only(self, found: Converted | None) -> t.Any:
        if found is None:
            raise NoDescriptor
        if not found.descriptors or found.problems:
            problems = "; ".join(dict.fromkeys(found.problems)) or "the converter gives no reason"
            raise NotSupported(f"The Ledger converter does not support this format: {problems}")
        self.warnings += [f"converter: {text}" for text in found.warnings]
        descriptor = found.descriptors[0]
        if descriptor.oracles:
            raise NotSupported("The runner does not support oracles.")
        return descriptor

    def _describe(self, operation: Operation, descriptor: t.Any, sent: Sent) -> None:
        is_call = isinstance(operation, Call)
        info = descriptor.transaction_info if is_call else descriptor.message_info
        sent.intent, sent.owner = info.operation_type, info.creator_name
        with _step(f"the description of the format {sent.key!r}"):
            if is_call:
                self.client.provide_operation_info(_signed(info.descriptor))
            else:
                self.client.eip712_v2_send_message_info(_signed(info.descriptor))
        enums = {f.param.id for f in descriptor.fields if f.param.type == "ENUM"}
        for enum in descriptor.enums:
            if enum.id in enums:
                with _step(f"the enum value {enum.name!r}"):
                    self.client.provide_enum_value(_signed(enum.descriptor))
        for entry in descriptor.maps:
            with _step(f"an entry of the map {entry.map!r}"):
                self.client.provide_map_entry(_signed(entry.descriptor))
        self._provide_metadata(operation.chain_id)
        if is_call:
            self._provide_own_token(operation)

        for item in descriptor.fields:
            payload = bytes.fromhex(item.descriptor.removeprefix("0x"))
            if item.param.type == "NETWORK":
                for value in read(item.param.value, operation):
                    self._provide_network(int.from_bytes(value, "big"))
            must_match = item.visibility is CalldataDescriptorFieldVisibilityV1.MUST_BE
            with _step(f"the field {item.name!r}{_reason(item, operation)}", must_match):
                if is_call:
                    self.client.provide_operation_field_desc(payload)
                else:
                    self.client.eip712_v2_send_field_desc(payload)
            if item.param.type == "CALLDATA":
                sent.fields.append((item.name, self._nested(operation, item.param)))
            elif not must_match:
                sent.fields.append(item.name)
                sent.shows_value |= _is_native_value(item.param.value)

    def _nested(self, parent: Operation, param: t.Any) -> list[Sent | None]:
        """Describe the nested calls of a field. An empty call has no description."""

        def values(value: t.Any) -> list[bytes] | None:
            return None if value is None else read(value, parent)

        calldatas = read(param.value, parent)
        callees, selectors = read(param.callee, parent), values(param.selector)
        chains, amounts = values(param.chain_id), values(param.amount)
        senders = values(param.spender)
        result: list[Sent | None] = []
        for i, data in enumerate(calldatas):

            def pick(items: list[bytes] | None, index: int = i) -> bytes | None:
                if items is None:
                    return None
                return items[0 if len(items) == 1 else index]

            selector, chain = pick(selectors), pick(chains)
            call = Call(
                parent.chain_id if chain is None else int.from_bytes(chain, "big"),
                _address(pick(callees) or b""),
                parent.sender if senders is None else _address(pick(senders) or b""),
                int.from_bytes(pick(amounts) or b"", "big"),
                data if selector is None else selector[-4:].rjust(4, b"\0") + data,
            )
            if not call.data:
                result.append(None)
                continue
            found = find_nested(self.descriptor, call.chain_id or 0, call.to, call.selector)
            if found is None:
                raise NotSupported(
                    "The Ledger needs a descriptor for each nested call. There is none for "
                    f"0x{call.to.hex()} and the function 0x{call.selector.hex()}."
                )
            nested = Sent("", None, key=found.key)
            self._describe(call, self._only(found), nested)
            result.append(nested)
        return result

    def _provide_metadata(self, chain_id: int | None) -> None:
        """Send the network, the tokens and the names of `dataProvider`."""
        if chain_id is None or chain_id in self._networks:
            return
        self._networks.add(chain_id)
        self._provide_network(chain_id)
        for address, token in self._entries("tokens", chain_id):
            symbol = self._rename(token["symbol"], printable(token["symbol"])[:MAX_SYMBOL])
            with _step(f"the token {symbol!r}"):
                self.client.provide_token_metadata(symbol, address, token["decimals"], chain_id)
        for address, name in self._entries("nftCollectionNames", chain_id):
            name = self._rename(name, printable(name)[:MAX_COLLECTION])
            with _step(f"the collection {name!r}"):
                self.client.provide_nft_metadata(name, address, chain_id)
        # The test does not tell the type of a name. The app selects the name with the type
        # and the source that the field accepts.
        for address, name in self._entries("addressNames", chain_id):
            name = self._rename(name, NOT_IN_NAME.sub("", printable(name))[:MAX_NAME].strip())
            if name:
                self._provide_name(chain_id, address, name, Kind.CONTRACT, Origin.CAL)
                origin = Origin.MULTISIG_ADDRESS_BOOK
                self._provide_name(chain_id, address, name, Kind.ACCOUNT, origin)
        for address, name in self._entries("ensNames", chain_id):
            if ENS_NAME.fullmatch(name):
                self._provide_name(chain_id, address, name, Kind.ACCOUNT, Origin.ENS)
            else:
                self.warnings.append(f"the Ledger app does not accept the ENS name {name!r}")

    def _provide_network(self, chain_id: int) -> None:
        if chain_id not in BUILT_IN_NETWORKS and (known := network(chain_id)):
            name, symbol = printable(known[0]), printable(known[1])
            with _step(f"the network {name!r}"):
                self.client.provide_network_info(DynamicNetwork(name, symbol, chain_id))

    def _provide_own_token(self, call: Call) -> None:
        """Send `metadata.token` of the descriptor when the test gives no other data."""
        token = own_token(self.descriptor, call.chain_id, call.to)
        if token is None or call.to in dict(self._entries("tokens", call.chain_id)):
            return
        symbol = self._rename(token["symbol"], printable(token["symbol"])[:MAX_SYMBOL])
        with _step(f"the token {symbol!r}"):
            self.client.provide_token_metadata(symbol, call.to, token["decimals"], call.chain_id)

    def _provide_name(
        self, chain_id: int, address: bytes, name: str, kind: Kind, origin: Origin
    ) -> None:
        owner = {}
        if origin is Origin.MULTISIG_ADDRESS_BOOK:
            owner = {"owner": self.address, "owner_deriv_path": PATH}
        with _step(f"the name {name!r}"):
            challenge = response_parser.challenge(self.client.get_challenge().data)
            self.client.provide_trusted_name(
                TrustedName(
                    2,
                    address,
                    name,
                    tn_type=kind,
                    tn_source=origin,
                    chain_id=chain_id,
                    challenge=challenge,
                    **owner,
                )
            )

    def _rename(self, text: str, accepted: str) -> str:
        """Remember a text that the app does not accept as it is."""
        if text != accepted:
            self.renamed[text] = accepted
        return accepted

    def _entries(self, block: str, chain_id: int) -> t.Iterator[tuple[bytes, t.Any]]:
        """Return the addresses of a block for a chain. A key can start with the chain."""
        for key, value in (self.provider.get(block) or {}).items():
            *chain, address = key.split(":")
            if not chain or chain[-1] == str(chain_id):
                yield bytes.fromhex(address.removeprefix("0x")), value


def _address(value: bytes) -> bytes:
    return value[-20:].rjust(20, b"\0")


def _is_native_value(value: t.Any) -> bool:
    path = getattr(value, "binary_path", None)
    return path is not None and path.type == "CONTAINER" and path.value.name == "VALUE"


def _reason(item: t.Any, operation: Operation) -> str:
    """Tell the usual reasons why the app refuses a field."""
    family = getattr(item.param.value, "type_family", None)
    if item.param.type == "ENUM" and family != CalldataDescriptorTypeFamily.UINT:
        return " (the app shows an enum only for an unsigned integer)"
    if item.param.type == "NETWORK" and item.param.value.type_size != CHAIN_ID_SIZE:
        return " (the app shows a network name only for an integer with 64 bits)"
    is_small = (getattr(item.param.value, "type_size", None) or WORD) < WORD
    if family == CalldataDescriptorTypeFamily.INT and is_small and isinstance(operation, Call):
        return " (the app shows a signed integer only when it has 256 bits)"
    try:
        values = read(item.param.value, operation)
    except Unreadable as e:
        return f" ({e})"
    except Exception:
        return ""
    if not values:
        return " (an array without elements)"
    size = max(map(len, values))
    if item.param.type == "CALLDATA" and size > LARGE_CALL:
        return f" (a nested call with {size} bytes)"
    if family == CalldataDescriptorTypeFamily.STRING and size >= MAX_TEXT:
        return f" (a text with {size} bytes)"
    return f" (an array with {len(values)} elements)" if len(values) > 16 else ""


DOMAIN_FIELDS = {
    "name": "string",
    "version": "string",
    "chainId": "uint256",
    "verifyingContract": "address",
    "salt": "bytes32",
}


def _with_domain_type(typed_data: dict[str, t.Any]) -> dict[str, t.Any]:
    """Add the type of the domain, which a message can omit."""
    if "EIP712Domain" in typed_data["types"]:
        return typed_data
    fields = [
        {"name": name, "type": kind}
        for name, kind in DOMAIN_FIELDS.items()
        if name in typed_data["domain"]
    ]
    return typed_data | {"types": {"EIP712Domain": fields, **typed_data["types"]}}

"""Convert ERC-7730 descriptors to the binary format of the Ledger."""

from __future__ import annotations

import functools
import json
import os
import typing as t
from dataclasses import dataclass, field
from pathlib import Path

from erc7730.common.abi import reduce_signature, signature_to_selector
from erc7730.common.output import ListOutputAdder, Output
from erc7730.convert.calldata.convert_erc7730_v2_input_to_calldata import (
    erc7730_v2_descriptor_to_calldata_descriptors,
)
from erc7730.model.input.v2.descriptor import InputERC7730Descriptor
from eth_utils import keccak

CHAINS_DIR = Path(os.environ.get("CHAINS_DIR", "/opt/chains/_data/chains"))

# The domain fields that a deployment gives.
PLACE = ("chainId", "verifyingContract")


class Unsupported(Exception):
    """The converter does not support the descriptor."""


@dataclass
class Converted:
    """One format of a descriptor for one deployment or one message domain."""

    key: str  # the format key
    descriptors: list[t.Any] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@functools.cache
def load_descriptor(path: Path) -> InputERC7730Descriptor:
    """Load a descriptor and its includes."""
    try:
        return InputERC7730Descriptor.load(path)
    except ValueError as e:
        raise Unsupported(f"it cannot read the descriptor: {' '.join(str(e).split())}") from None


def own_token(path: Path, chain_id: int, address: bytes) -> dict[str, t.Any] | None:
    """Return `metadata.token` when the contract of the descriptor is itself the token."""
    descriptor = load_descriptor(path)
    contract = getattr(descriptor.context, "contract", None)
    token = descriptor.metadata.token if descriptor.metadata else None
    places = {(d.chainId, d.address.lower()) for d in (contract and contract.deployments) or []}
    if token is None or (chain_id, "0x" + address.hex()) not in places:
        return None
    return {"symbol": token.ticker, "decimals": token.decimals}


def selector_of(key: str) -> bytes | None:
    """Return the selector of a format key."""
    try:
        if key.startswith("0x"):
            return bytes.fromhex(key[2:])
        return bytes.fromhex(signature_to_selector(reduce_signature(key)).removeprefix("0x"))
    except ValueError:
        return None


def _convert(descriptor: InputERC7730Descriptor, key: str, chain_id: int | None) -> Converted:
    """Convert one format. So each message of the converter is about this format."""
    display = descriptor.display
    one = display.model_copy(update={"formats": {key: display.formats[key]}})
    out = ListOutputAdder()
    converted = erc7730_v2_descriptor_to_calldata_descriptors(
        descriptor.model_copy(update={"display": one}), chain_id=chain_id, out=out
    )
    result = Converted(key, converted)
    for output in out.outputs:
        text = " ".join(output.message.split())
        is_error = output.level >= Output.Level.ERROR or not converted
        (result.problems if is_error else result.warnings).append(text)
    return result


@functools.cache
def convert_call(path: Path, chain_id: int, address: bytes, selector: bytes) -> Converted | None:
    """Return the format for a call, or None when the descriptor has none."""
    descriptor = load_descriptor(path)
    contract = getattr(descriptor.context, "contract", None)
    if contract is None:
        return None
    deployments = [
        d
        for d in contract.deployments or []
        if d.chainId == chain_id and d.address.lower() == "0x" + address.hex()
    ]
    key = next((k for k in descriptor.display.formats if selector_of(k) == selector), None)
    if not deployments or key is None:
        return None
    contract = contract.model_copy(update={"deployments": deployments[:1]})
    context = descriptor.context.model_copy(update={"contract": contract})
    return _convert(descriptor.model_copy(update={"context": context}), key, chain_id)


def _message_key(descriptor: InputERC7730Descriptor, type_hash: bytes) -> str | None:
    if getattr(descriptor.context, "eip712", None) is None:
        return None
    return next((k for k in descriptor.display.formats if keccak(text=k) == type_hash), None)


def has_message(path: Path, type_hash: bytes) -> bool:
    """Tell if the descriptor has a format for the message type, for any domain."""
    return _message_key(load_descriptor(path), type_hash) is not None


@functools.cache
def convert_message(
    path: Path, chain_id: int | None, domain_separator: bytes, type_hash: bytes
) -> Converted | None:
    """Return the format for an EIP-712 message, or None when the descriptor has none."""
    descriptor = load_descriptor(path)
    key = _message_key(descriptor, type_hash)
    deployments = descriptor.context.eip712.deployments if key else None
    if key is None or (deployments and chain_id not in {d.chainId for d in deployments}):
        return None
    result = _convert(descriptor, key, chain_id)
    if not result.descriptors:
        return result
    result.descriptors = [
        d for d in result.descriptors if d.domain_separator == "0x" + domain_separator.hex()
    ]
    return result if result.descriptors else None


def missing_domain_fields(path: Path, domain: dict[str, t.Any]) -> list[str]:
    """Return the fields of a message domain that a matching descriptor does not give.

    The Ledger uses the hash of the full domain. The converter calculates it from the
    descriptor, so it needs all fields.
    """
    context = load_descriptor(path).context.eip712
    given = context.domain.model_dump(exclude_none=True) if context.domain else {}
    places = [
        {"chainId": str(d.chainId), "verifyingContract": d.address.lower()}
        for d in context.deployments or []
    ]
    wanted = {key: str(domain[key]).lower() for key in PLACE if key in domain}
    if places and not any(wanted.items() <= place.items() for place in places):
        return []
    if any(str(domain.get(key)).lower() != str(value).lower() for key, value in given.items()):
        return []
    known = {*given, *(PLACE if places else ())}
    return [key for key in domain if key not in known]


def find_root(descriptor: Path) -> Path:
    """Return the folder to search for the descriptors of nested calls."""
    for parent in descriptor.parents:
        if parent.name == "registry":
            return parent
    return descriptor.parent


def _raw_context(path: Path) -> dict[str, t.Any]:
    """Read the context without a validation, because the registry has many files."""
    data = json.loads(path.read_text("utf-8"))
    if "deployments" in data.get("context", {}).get("contract", {}) or "includes" not in data:
        return data["context"]
    return _raw_context(path.parent / data["includes"])


@functools.cache
def _deployments(root: Path) -> dict[tuple[int, str], list[Path]]:
    index: dict[tuple[int, str], list[Path]] = {}
    for path in sorted(root.rglob("*.json")):
        if path.name.endswith(".tests.json") or path.name.startswith("eip712-"):
            continue
        try:
            for d in _raw_context(path)["contract"]["deployments"]:
                key = (int(d["chainId"]), str(d["address"]).lower())
                index.setdefault(key, []).append(path)
        except Exception:
            # Not a contract descriptor, or a file that is not valid.
            continue
    return index


def find_nested(descriptor: Path, chain_id: int, to: bytes, selector: bytes) -> Converted | None:
    """Find the format of a nested call. The descriptor of the test goes first."""
    if found := convert_call(descriptor, chain_id, to, selector):
        return found
    for path in _deployments(find_root(descriptor)).get((chain_id, "0x" + to.hex()), []):
        if found := convert_call(path, chain_id, to, selector):
            return found
    return None


@functools.cache
def network(chain_id: int) -> tuple[str, str] | None:
    """Return the name and the symbol of a network."""
    path = CHAINS_DIR / f"eip155-{chain_id}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text("utf-8"))
    return data["name"], data["nativeCurrency"]["symbol"]

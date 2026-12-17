# Ledger clear signing test runner

This runner takes [ERC-7730](https://eips.ethereum.org/EIPS/eip-7730) test files and signs each
transaction and EIP-712 message on the Ledger emulator. For each case it writes the result and
saves the screens that a user of the device sees.

It reads the test files of two repositories:

- [clear-signing-erc7730-registry](https://github.com/ethereum/clear-signing-erc7730-registry)
- [erc7730-spec-tests](https://github.com/sourcifyeth/erc7730-spec-tests)

The [Trezor runner](https://github.com/sourcifyeth/trezor-clear-signing-test-runner) has the same
commands and output.

## Use it

You need only Docker. The runner uses no network.

```bash
docker build -t ledger-runner .
```

Run one test file from the root of the registry:

```bash
docker run --rm --network none --user "$(id -u):$(id -g)" -v "$PWD:/work" ledger-runner run registry/lido/testsv2/calldata-wstETH.tests.json -o out/lido.json --screens out/screens -v
```

Then write `out/index.html`, a page with the screens:

```bash
docker run --rm --user "$(id -u):$(id -g)" -v "$PWD:/work" ledger-runner page out
```

| Command | Purpose |
|---|---|
| `run <test file> -o <results.json>` | Run one test file |
| `matrix <JSON> --registry-root <dir> -o <dir>` | Run many files with one emulator. The JSON is the test matrix of the registry workflow |
| `check <source> <target>` | Copy the valid files of an artifact that is not trusted |
| `page <folder>` | Write `index.html` with the screens |

`run` and `matrix` also have `--screens <folder>`, `--model` and `--verbose`. The models are `flex`
(default), `stax` and `apex_p` (Nano Gen5). The models with buttons (Nano S Plus, Nano X) are not
supported. The commands exit with 0 when each file has a result, also when a case fails.

## How it works

1. The converter of [LedgerHQ/python-erc7730](https://github.com/LedgerHQ/python-erc7730) changes
   the descriptor into the binary format of the Ledger.
2. The runner does the work of the wallet. It signs this data, and the tokens, names and networks of
   the test, with the public test keys of Ledger. The emulator accepts these keys. A real device
   does not.
3. [Speculos](https://github.com/LedgerHQ/speculos) runs the released Ethereum app and shows the
   screens.
4. The runner goes through all pages, opens the full text of long values, saves the screens, signs,
   and compares the text with `expected`.

For a nested call, the runner searches the descriptor of the test, and then all descriptors in the
`registry` folder. The names of networks come from
[ethereum-lists/chains](https://github.com/ethereum-lists/chains).

The Dockerfile pins the app, the converter and all Python packages.

## Results

The output is the `results.json` format of the registry. These keys are additions:

| Key of a case | Meaning |
|---|---|
| `display` | `clear`: the Ledger used the descriptor. Without this key, it showed no screens |
| `screens` | The PNG file, title and text of each screen |
| `format`, `chainId` | The format key and the chain of the case |

| Status | Meaning |
|---|---|
| `pass` | The Ledger shows all expected values, or the descriptor does not match as expected |
| `fail` | A value is different or missing, or the app refused the format |
| `skipped` | The Ledger cannot give a result. `message` tells why |
| `error` | The emulator stopped or gave no answer |

The usual reasons for `skipped`:

- The converter does not support a feature of the descriptor, for example a condition for the
  visibility of an amount.
- An enum of the descriptor has a key larger than 255.
- A nested call has no descriptor. The app needs one for each nested call.
- The descriptor does not give all fields of the EIP-712 domain. The app uses the hash of the full
  domain.

The usual reasons why the app refuses a format:

- An array has no elements, or it has more than 16.
- A field shows a signed integer with less than 256 bits, an enum for a `bool`, or a network name
  for an integer that does not have 64 bits.
- A unit field has `prefix: true`.
- A string has 380 bytes or more.
- A nested call is too large for the memory of the app.

A wallet does not clear-sign these cases. It can only offer blind signing, which the runner does not
show.

### Comparison

The Ledger does not use the exact text form of the test files. The runner accepts these differences
and writes a warning for them:

- Another date form (`2026-01-01 12:00:00 AM UTC`) or duration form (`7d`).
- The address of the test device for the sender.
- A known name for an address, and an address for a name.
- `???` as the symbol of an unknown token.
- Short `bytesN` values with zeros up to 32 bytes.
- The start of a long value, owner or intent, when the app cuts the text.
- A name or symbol without the characters that the app does not accept, such as `(` or `₮`.
- A missing field with `visible: optional`.
- No owner for a nested call.

The order of the fields must be the same. The Ledger shows bundled arrays one after the other, so a
test that expects them interleaved fails.

The app adds rows, such as `From`, `Network` and `Max fees`. They are also in the warnings. The
Ledger does not show `interpolatedIntent`, so the runner does not compare it.

## In a GitHub workflow

The composite action has the same inputs as the other runner actions of the registry:

```yaml
- uses: sourcifyeth/ledger-clear-signing-test-runner@<commit>
  with:
    test-matrix: ${{ needs.detect.outputs.matrix }}
    registry-root: ${{ github.workspace }}
    output-dir: ${{ runner.temp }}/ledger
    image: ghcr.io/sourcifyeth/ledger-clear-signing-test-runner@sha256:<digest>
```

It needs no secrets, so it also works for a pull request from a fork.

A workflow with write access must not trust the artifact of such a run. Use `check` first. It
accepts only results files and PNG files with the size of a Ledger screen, and writes them again
without other data. The module has no dependencies: `python3 ledger_runner/artifact.py check in out`.

## Development

```bash
docker build --target test -t runner-test . && docker run --rm --network none runner-test
```

To use a new app version, change `APP_VERSION` and the checksums in the `Dockerfile`, and the commit
of `ledger-app-clients-ethereum` in `pyproject.toml`. Then run `uv lock`. Change
`BUILT_IN_NETWORKS` in `wallet.py` when the list in `src/network.c` of the app changes, and the
versions in `THIRD_PARTY_NOTICES.md`.

## License

No license is chosen yet. The Docker image contains software of other projects. See
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

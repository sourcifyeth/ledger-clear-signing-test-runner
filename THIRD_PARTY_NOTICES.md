# Third-party notices

The Docker image of this runner contains software of other projects. This repository does not
contain their code. In the image, this file and the license texts are in `/usr/share/doc/ledger-runner`.

| Part | Version | License | Source |
|---|---|---|---|
| Ledger Ethereum app (Flex, Stax, Apex P) | `1.24.0` | Apache-2.0 | [LedgerHQ/app-ethereum](https://github.com/LedgerHQ/app-ethereum/tree/1.24.0) |
| Python client of the Ethereum app | `936b61b0ccb7052fda1b1ac2596e38db6b1b1614` | Apache-2.0 | [LedgerHQ/app-ethereum](https://github.com/LedgerHQ/app-ethereum/tree/936b61b0ccb7052fda1b1ac2596e38db6b1b1614/client) |
| Speculos | `0.27.8` | LGPL-3.0 | [LedgerHQ/speculos](https://github.com/LedgerHQ/speculos/tree/v0.27.8) |
| ragger | `1.50.0` | Apache-2.0 | [LedgerHQ/ragger](https://github.com/LedgerHQ/ragger) |
| python-erc7730 | `78f3a3d8864e5f4e1256302432aaf4daf34d9446` | Apache-2.0 | [LedgerHQ/python-erc7730](https://github.com/LedgerHQ/python-erc7730/tree/78f3a3d8864e5f4e1256302432aaf4daf34d9446) |
| ethereum-lists/chains | `afa406c1b37af1b92c3e19e6d405488fb39551ee` | MIT | [ethereum-lists/chains](https://github.com/ethereum-lists/chains/tree/afa406c1b37af1b92c3e19e6d405488fb39551ee) |
| QEMU (`qemu-user-static`) | Debian trixie | GPL-2.0 | [packages.debian.org](https://packages.debian.org/source/trixie/qemu) |

The app files come from the GitHub releases of `LedgerHQ/app-ethereum` and are not changed.

The image also has Debian packages and other Python packages. Their licenses are in
`/usr/share/doc` and in the `.dist-info` folders of the packages.

This project is not a product of Ledger, and Ledger does not endorse it.

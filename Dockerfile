# syntax=docker/dockerfile:1
FROM debian:trixie-slim AS base

ARG APP_VERSION=1.24.0
ARG CHAINS_COMMIT=afa406c1b37af1b92c3e19e6d405488fb39551ee
ARG RELEASES=https://github.com/LedgerHQ/app-ethereum/releases/download

# gcc builds a Python package that has no wheel.
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates git gcc libc6-dev qemu-user-static \
      libdbus-1-3 libegl1 libfontconfig1 libgl1 libglib2.0-0 libudev1 libusb-1.0-0 libxkbcommon0 \
 && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.9.17 /uv /usr/local/bin/uv

WORKDIR /opt/ledger
ADD --chmod=644 --checksum=sha256:dc42544c1262932e86594d6acc115d9c3a526f5cd39641c5d65827fbf50bd23d \
    ${RELEASES}/${APP_VERSION}/app-${APP_VERSION}-flex.elf flex.elf
ADD --chmod=644 --checksum=sha256:2ebdf454d1ed31fea9e267ea38bf0272309562afa493ec739cf5e299f28a3c85 \
    ${RELEASES}/${APP_VERSION}/app-${APP_VERSION}-stax.elf stax.elf
ADD --chmod=644 --checksum=sha256:f689d4d170ab9bcaa4188300ba5753af57a8e197b1bdea86cc379de7592dc9c4 \
    ${RELEASES}/${APP_VERSION}/app-${APP_VERSION}-apex_p.elf apex_p.elf

RUN git init -q /opt/chains \
 && cd /opt/chains \
 && git fetch -q --depth 1 https://github.com/ethereum-lists/chains.git ${CHAINS_COMMIT} \
 && git checkout -q FETCH_HEAD -- _data/chains LICENSE \
 && rm -rf .git

WORKDIR /opt/runner
ENV UV_PYTHON_INSTALL_DIR=/opt/python UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
COPY THIRD_PARTY_NOTICES.md /usr/share/doc/ledger-runner/
RUN cp -L /usr/share/common-licenses/Apache-2.0 /usr/share/common-licenses/GPL-2 \
      /usr/share/common-licenses/GPL-3 /usr/share/common-licenses/LGPL-3 /usr/share/doc/ledger-runner/
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project --no-cache
COPY ledger_runner ledger_runner
RUN uv sync --frozen --no-dev --no-cache
# The container must also work for a user id that does not exist in the image.
ENV PATH=/opt/runner/.venv/bin:$PATH HOME=/tmp PYTHONDONTWRITEBYTECODE=1

FROM base AS test
RUN uv sync --frozen --no-cache
COPY tests tests
WORKDIR /opt/runner
ENTRYPOINT []
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

FROM base

WORKDIR /work
ENTRYPOINT ["ledger-runner"]

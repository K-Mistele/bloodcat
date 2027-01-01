#!/usr/bin/env bash
set -euo pipefail

case "${TARGET}" in
    linux-x86_64) triple=x86_64-unknown-linux-gnu ;;
    linux-arm64) triple=aarch64-unknown-linux-gnu ;;
    macos-x86_64) triple=x86_64-apple-darwin ;;
    macos-arm64) triple=aarch64-apple-darwin ;;
    *) echo "Unknown target: ${TARGET}" >&2; exit 1 ;;
esac

if [[ "$(uname -s)" == Linux ]]; then
    export BLOOD_CC="${BLOOD_CC:-clang-18}"
else
    export BLOOD_CC="${BLOOD_CC:-/usr/bin/clang}"
fi
"${BLOOD_CC}" --version
blood --version
if [[ "${TARGET}" != macos-x86_64 ]]; then
    blood test
    blood check
    blood lint
fi
BLOOD_CPU=generic blood build --target "${triple}" -o ./bloodcat
if [[ "${TARGET}" == macos-* ]]; then
    codesign --force --sign - --timestamp=none ./bloodcat
fi
if [[ "${TARGET}" == linux-x86_64 ]]; then
    python3 tests/loopback.py
    python3 tests/proxy.py
fi
mkdir -p dist
python3 .github/release/package.py pack "dist/bloodcat-${VERSION}-${TARGET}.tar.gz"

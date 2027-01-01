#!/usr/bin/env bash
set -euo pipefail

case "$(uname -sm)" in
    "Linux x86_64") host=linux-x86_64 ;;
    "Linux aarch64") host=linux-arm64 ;;
    "Darwin arm64") host=macos-arm64 ;;
    "Darwin x86_64") host=macos-x86_64 ;;
    *) exit 1 ;;
esac
test "${host}" = "${TARGET}"
archive="dist/bloodcat-${VERSION}-${TARGET}.tar.gz"
dir="${RUNNER_TEMP}/test-${TARGET}"
python3 .github/release/package.py unpack "${archive}" "${dir}"
export BLOODCAT="${dir}/bloodcat"
test -x "${BLOODCAT}"
cmp LICENSE "${dir}/LICENSE"
cmp README.md "${dir}/README.md"
file "${BLOODCAT}"
case "${TARGET}" in
    linux-x86_64)
        readelf -h "${BLOODCAT}" | grep 'Machine:.*X86-64'
        readelf -n "${BLOODCAT}"
        ;;
    linux-arm64)
        readelf -h "${BLOODCAT}" | grep 'Machine:.*AArch64'
        ;;
    macos-*)
        test "$(lipo -archs "${BLOODCAT}")" = "$(uname -m)"
        codesign --verify --strict "${BLOODCAT}"
        ;;
esac
python3 tests/release_smoke.py "${BLOODCAT}"
python3 tests/fdpass.py
printf 'Native socket and descriptor tests passed: %s on %s.\n' \
    "${archive}" "$(uname -sm)" >> "${GITHUB_STEP_SUMMARY}"

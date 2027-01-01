#!/usr/bin/env bash
set -euo pipefail

case "$(uname -sm)" in
    "Linux x86_64")
        host=linux-x86_64
        digest=9b79537d6096747979ea1d63d92a14aacd4a041ab8e1b4c6e8e74329ab421083
        ;;
    "Linux aarch64")
        host=linux-arm64
        digest=7d89c373b932ae318c022644e7101fa9a2cd792ff293e76012c19abcc5b51025
        ;;
    "Darwin arm64")
        host=macos-arm64
        digest=f9d08c66232ecf20ac9b57653e9556fd1f21e956e72cae2ba7cf829e303e7e86
        ;;
    *) echo "Unsupported Blood compiler host" >&2; exit 1 ;;
esac

root="${RUNNER_TEMP}/blood-0.0.29"
mkdir "${root}"
cd "${root}"
archive="blood-0.0.29-${host}.tar.gz"
curl --proto '=https' --proto-redir '=https' --fail --silent --show-error --location --retry 3 \
    "https://github.com/anomalyco/blood/releases/download/v0.0.29/${archive}" -o "${archive}"
printf '%s  %s\n' "${digest}" "${archive}" | shasum -a 256 -c -
tar -xzf "${archive}"
test -s std-store/sysroot.k2
./blood --version
printf '%s\n' "${root}" >> "${GITHUB_PATH}"

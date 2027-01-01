#!/usr/bin/env bash
set -euo pipefail

export GH_REPO="${GITHUB_REPOSITORY}"
tag="${GITHUB_REF_NAME}"
[[ "${tag}" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
api="repos/${GH_REPO}"
test "$(gh api "${api}/commits/main" --jq '.sha')" = "${GITHUB_SHA}"
test "$(gh api "${api}/commits/${tag}" --jq '.sha')" = "${GITHUB_SHA}"
tags="$(gh api "${api}/releases" --paginate --jq '.[].tag_name')"
if grep -Fxq "${tag}" <<< "${tags}"; then
    echo "Refusing to replace an existing release or draft for ${tag}" >&2
    exit 1
fi

assets=(SHA256SUMS)
for target in linux-arm64 linux-x86_64 macos-arm64 macos-x86_64; do
    file="bloodcat-${tag}-${target}.tar.gz"
    test -s "${file}"
    assets+=("${file}")
done
sha256sum --check SHA256SUMS

notes="Four native-tested archives: Linux x86-64 and ARM64 (Ubuntu 24.04), macOS 15+ Intel and Apple Silicon. Each contains bloodcat, LICENSE and README.md. Verify with SHA256SUMS and GitHub build attestations. macOS binaries are ad-hoc signed, not notarized. Linux-only flags and sockets are documented in README.md."
gh release create "${tag}" --verify-tag --draft --title "Bloodcat ${tag}" --notes "${notes}" "${assets[@]}"
id="$(gh release view "${tag}" --json databaseId --jq .databaseId)"
[[ "${id}" =~ ^[0-9]+$ ]]
# A failed upload or digest mismatch must leave only a draft.
remote="$(gh api "${api}/releases/${id}" --jq \
    'select(.draft) | .assets[] | "\(.digest | sub("^sha256:"; ""))  \(.name)"')"
diff -u <(sha256sum -- "${assets[@]}" | sort) <(sort <<< "${remote}")
test "$(gh api "${api}/commits/${tag}" --jq '.sha')" = "${GITHUB_SHA}"
gh api --method PATCH "${api}/releases/${id}" -F draft=false --jq '.html_url' >> "${GITHUB_STEP_SUMMARY}"

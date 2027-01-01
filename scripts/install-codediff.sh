#!/usr/bin/env bash
# Install only for Jarvis. Never run as root.
set -euo pipefail
target=${JARVIS_CODEDIFF:-"$HOME/.local/share/jarvis-plugins/codediff.nvim"}
if [[ -e $target || -L $target ]]; then
    echo "Already exists: $target. Leaving it untouched."
    exit 0
fi
mkdir -p "$(dirname "$target")"
build=$(mktemp -d "$(dirname "$target")/.codediff.XXXXXXXX")
trap 'rm -rf -- "$build"' EXIT
curl -fLsS --retry 2 https://codeload.github.com/esmuellert/codediff.nvim/tar.gz/refs/tags/v4.2.2 -o "$build/source.tgz"
(
    cd "$build"
    echo 'ceac8cf3c37216f4ce34a66242c642b4c67a30439047f2c14ca1972c9b937b0f  source.tgz' | sha256sum -c -
    tar -xzf source.tgz
    cd codediff.nvim-4.2.2
    # Keep the upstream compiler probe in our private build directory.
    mkdir -p libvscode-diff/build
    sed 's@/tmp/omp_test@build/omp_test@g' build.sh > build-local.sh
    bash build-local.sh
    test -s libvscode_diff.so
)
mv -T "$build/codediff.nvim-4.2.2" "$target"
echo "Jarvis CodeDiff installed in $target"

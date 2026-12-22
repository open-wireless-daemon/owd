#!/bin/bash
set -euo pipefail

if [[ -f .ci-cache/local.nar ]]; then
	# Import local outputs only after fetching their public dependencies.
	if ! nix copy --from https://cache.nixos.org --stdin < .ci-cache/public-paths ||
			! nix-store --import < .ci-cache/local.nar; then
		echo "::warning::Could not restore local builds. Rebuilding."
	fi
fi

nix_args=(
	--file "$CI_PROJECT/.github/nix"
	--argstr owdSrc "$PWD/owd" --argstr ellSrc "$PWD/ell"
	--argstr system "$CI_ARCH-linux" --argstr cc "$CI_CC"
	--argstr libc "$CI_LIBC" --arg sanitizers "$CI_SANITIZERS"
	--argstr series "$CI_SERIES" --argstr suite "$CI_SUITE"
)

# Require cached kernels and toolchains before building the driver.
nix eval "${nix_args[@]}" cachedInputs --json \
	--option allow-import-from-derivation false |
	tee .ci-logs/cached-inputs.json |
	jq -er '.[]' | nix copy --from https://cache.nixos.org --stdin

nix build "${nix_args[@]}" driver --out-link .ci-driver -L 2>&1 |
	tee .ci-logs/build.log
driver=$(readlink -f .ci-driver)
nix path-info --recursive --json "$driver" > .ci-logs/closure.json

#!/bin/bash
set -euo pipefail

# Only the first attempt has a checkout of the companion's moving ref.
# Later attempts must use the original artifact, even if the ref moved.
if [[ $GITHUB_RUN_ATTEMPT == 1 ]]; then
	for project in owd ell; do
		sha=$(git -C "$project" rev-parse HEAD)
		printf '%s_sha=%s\n' "$project" "$sha"
	done > source-revisions.txt
fi

mapfile -t pair < source-revisions.txt
if [[ ${#pair[@]} != 2 || ! ${pair[0]} =~ ^owd_sha=[0-9a-f]{40}$ ||
		! ${pair[1]} =~ ^ell_sha=[0-9a-f]{40}$ ]] ||
		! grep -Fxq "${1}_sha=$GITHUB_SHA" source-revisions.txt; then
	echo 'Invalid source revisions for this workflow run' >&2
	exit 1
fi

printf '%s\n' "${pair[@]}" | tee -a "$GITHUB_OUTPUT"

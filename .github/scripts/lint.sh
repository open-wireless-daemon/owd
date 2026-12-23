#!/bin/bash
set -euo pipefail
: "${CHECKPATCH:?Set CHECKPATCH to checkpatch.pl}"

# Check the commits introduced by a push or PR, not inherited history.
head=$(git rev-parse --verify "${HEAD_SHA:-HEAD}^{commit}")
base=${BASE_SHA:-}
if [[ -z "$base" || "$base" =~ ^0+$ ]]; then
	# New branches have no 'before' SHA. Compare with the default branch.
	base=$(git merge-base "$head" "origin/${DEFAULT_BRANCH:-master}")
elif ! git cat-file -e "$base^{commit}"; then
	# The old tip may no longer be reachable after a force push.
	git fetch --no-tags origin "$base"
fi
base=$(git rev-parse --verify "$base^{commit}")

check_patch()
{
	local patch

	patch=$(cat)
	# Mode changes and binary-only diffs have no text for checkpatch.
	if [[ "$patch" == *$'\n@@ '* ]]; then
		printf '%s\n' "$patch" | perl "$CHECKPATCH" -
	fi
}

status=0
gitlint --ignore-stdin --commits "$base..$head" || status=1
git diff --check "$base...$head" || status=1
# The final diff also includes changes introduced while merging.
git diff --no-ext-diff --no-renames "$base...$head" |
	check_patch || status=1
for commit in $(git rev-list --reverse "$base..$head"); do
	git show -s --format='%h %s' "$commit"
	if git show -s --format=%B "$commit" | grep -qi '^Signed-off-by:'; then
		echo 'Signed-off-by trailers are not used here; see HACKING.'
		status=1
	fi
	# Combined diffs have @@@ hunks that checkpatch cannot read. Show
	# conflict resolutions against Git's automatic merge. For octopus
	# merges, which cannot be remerged, compare with the first parent.
	merge_diff=--remerge-diff
	if git rev-parse --verify --quiet "$commit^3" >/dev/null; then
		merge_diff=--diff-merges=first-parent
	fi
	git show --format= --no-ext-diff --no-renames "$merge_diff" "$commit" |
		check_patch || status=1
done
exit "$status"

#!/usr/bin/env bash
# rc-resources.sh SHA DIR: the formula's resources.json, from the release-candidate run that passed for exactly SHA
# (scripts/ci/rc-green.sh), into DIR; only when every homebrew job of that run passed. After a release candidate that
# used the escape (HOMEBREW_RC_REQUIRED=false) and whose formula failed, there is none: exit 1, and the tap skips
# that version (docs/release.md › Homebrew). The file is data: render.py checks it wherever it is read.
# Needs `gh` with GH_TOKEN (`actions: read`) and GITHUB_REPOSITORY.
set -euo pipefail
sha=${1:?usage: rc-resources.sh SHA DIR}
dir=${2:?usage: rc-resources.sh SHA DIR}
here=$(dirname "$0")
run=$("$here/../ci/rc-green.sh" --run-id "$sha")
jobs=$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$run/jobs?per_page=100" \
  --jq '[.jobs[] | select(.name | startswith("homebrew")) | {name, conclusion}]')
printf '%s\n' "$jobs" | jq -r '.[] | "  \(.name): \(.conclusion)"'
if ! printf '%s\n' "$jobs" | jq -e 'length >= 3 and all(.[]; .conclusion == "success")' >/dev/null; then
  echo "rc-resources: the formula did not pass in release-candidate run $run: the tap skips this version" >&2
  exit 1
fi
# And each OS's mark, uploaded by homebrew-rc's last step only (keep in step with its matrix): a second sign of the
# same, which does not depend on how GitHub reports a job that failed under continue-on-error.
names=$(gh api "repos/$GITHUB_REPOSITORY/actions/runs/$run/artifacts?per_page=100" --jq '[.artifacts[].name]')
for mark in homebrew-resources homebrew-rc-passed-macos-latest homebrew-rc-passed-ubuntu-latest; do
  if ! printf '%s\n' "$names" | jq -e --arg m "$mark" 'index($m) != null' >/dev/null; then
    echo "rc-resources: release-candidate run $run has no $mark: the tap skips this version" >&2
    exit 1
  fi
done
gh run download "$run" -R "$GITHUB_REPOSITORY" -n homebrew-resources -D "$dir"
test -s "$dir/resources.json"

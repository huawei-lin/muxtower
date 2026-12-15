#!/usr/bin/env bash
# rc-green.sh [--run-id] SHA: has the release-candidate workflow (.github/workflows/release-candidate.yml) passed
# for exactly this commit? Exit 0 when a run of it, pushed to an rc/ branch for SHA, completed with success (its URL
# printed; with --run-id, only that run's id, for `gh run download`); 1 when none did (the runs found, and their
# states, printed on stderr); 2 when the API could not be asked.
# Needs `gh` with GH_TOKEN (a workflow's GITHUB_TOKEN with `actions: read`) and GITHUB_REPOSITORY (owner/repo).
set -euo pipefail
id_only=false
if [ "${1:-}" = "--run-id" ]; then id_only=true; shift; fi
sha=${1:?usage: rc-green.sh [--run-id] SHA}
repo=${GITHUB_REPOSITORY:?GITHUB_REPOSITORY (owner/repo) is not set}
runs=$(gh api "repos/$repo/actions/workflows/release-candidate.yml/runs?head_sha=$sha&event=push&per_page=100" \
  --jq '.workflow_runs[] | select(.head_sha == "'"$sha"'" and (.head_branch | startswith("rc/")))
        | [.status, (.conclusion // "-"), .html_url, .id] | @tsv') || { echo "rc-green: could not list the runs" >&2; exit 2; }
green=$(printf '%s\n' "$runs" | awk -F'\t' '$1 == "completed" && $2 == "success" { print $3 "\t" $4; exit }')
if [ -n "$green" ]; then
  if $id_only; then printf '%s\n' "${green##*$'\t'}"; else echo "rc-green: $sha passed: ${green%%$'\t'*}"; fi
  exit 0
fi
echo "rc-green: no release-candidate run passed for $sha" >&2
[ -z "$runs" ] || printf '%s\n' "$runs" | cut -f1-3 | sed 's/^/  /' >&2
exit 1

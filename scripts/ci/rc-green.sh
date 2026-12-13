#!/usr/bin/env bash
# rc-green.sh SHA: has the release-candidate workflow (.github/workflows/release-candidate.yml) passed for exactly
# this commit? Exit 0 when a run of it, pushed to an rc/ branch for SHA, completed with success (its URL printed);
# 1 when none did (the runs found, and their states, printed); 2 when the API could not be asked.
# Needs `gh` with GH_TOKEN (a workflow's GITHUB_TOKEN with `actions: read`) and GITHUB_REPOSITORY (owner/repo).
set -euo pipefail
sha=${1:?usage: rc-green.sh SHA}
repo=${GITHUB_REPOSITORY:?GITHUB_REPOSITORY (owner/repo) is not set}
runs=$(gh api "repos/$repo/actions/workflows/release-candidate.yml/runs?head_sha=$sha&event=push&per_page=100" \
  --jq '.workflow_runs[] | select(.head_sha == "'"$sha"'" and (.head_branch | startswith("rc/")))
        | [.status, (.conclusion // "-"), .html_url] | @tsv') || { echo "rc-green: could not list the runs"; exit 2; }
green=$(printf '%s\n' "$runs" | awk -F'\t' '$1 == "completed" && $2 == "success" { print $3; exit }')
if [ -n "$green" ]; then echo "rc-green: $sha passed: $green"; exit 0; fi
echo "rc-green: no release-candidate run passed for $sha"
[ -z "$runs" ] || printf '%s\n' "$runs" | sed 's/^/  /'
exit 1

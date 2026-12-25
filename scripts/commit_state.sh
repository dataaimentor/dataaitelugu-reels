#!/usr/bin/env bash
# Commit agent state (and archived reels) and push, retrying when another workflow pushed first.
# Each workflow writes different files (one file per lesson per stage), so a
# rebase never has to merge the same file.
set -euo pipefail
msg="$1"
git config user.name "dataaitelugu-bot"
git config user.email "dataaitelugu-bot@users.noreply.github.com"
mkdir -p memory
paths=()
for d in state curriculum archive memory; do [ -e "$d" ] && paths+=("$d"); done
[ ${#paths[@]} -gt 0 ] && git add -A -- "${paths[@]}"
# Per-reel lead-magnet PDFs land in docs/ (produce collect / publish); Pages serves them.
shopt -s nullglob
reel_pdfs=(docs/reel-*.pdf)
if [ ${#reel_pdfs[@]} -gt 0 ]; then
  git add -- "${reel_pdfs[@]}"
fi
if git diff --cached --quiet; then
  echo "No state changes to commit."
  exit 0
fi
git commit -q -m "$msg"
for attempt in 1 2 3 4 5; do
  if git pull -q --rebase origin main && git push -q origin HEAD:main; then
    echo "State pushed (attempt $attempt)."
    exit 0
  fi
  git rebase --abort 2>/dev/null || true
  sleep $((attempt * 7))
done
echo "::error::Could not push state after 5 attempts."
exit 1

#!/usr/bin/env bash
# 바뀐 자료와 알림 기록만 커밋해 올린다. 끝내 못 올리면 실패로 끝난다.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"
git add bigmoney/data bigmoney/jump/data.json contract-tracker/data/bigmoney-alerts.json contract-tracker/data/jump-state.json
if git diff --cached --quiet; then echo "바뀐 것이 없습니다"; exit 0; fi
git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" commit -q -m "$1"
for i in 1 2 3 4; do
  if git -c user.name="github-actions[bot]" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" pull -q --rebase --autostash origin "$GITHUB_REF_NAME" &&
     git push -q origin "HEAD:$GITHUB_REF_NAME"; then exit 0; fi
  git rebase --abort 2>/dev/null || true
  sleep 5
done
echo "올리지 못했습니다" >&2
exit 1

#!/usr/bin/env bash
set -euo pipefail

python3 ./cevio_spider.py
git add -A -- docs

if git diff --cached --quiet -- docs; then
    echo "No documentation changes. Skipping commit."
    exit 0
else
    status=$?
    if [ "$status" -ne 1 ]; then
        exit "$status"
    fi
fi

git -c user.name="Crawler" -c user.email="41898282+github-actions[bot]@users.noreply.github.com" \
    commit -m "update $(date +%F)" -- docs

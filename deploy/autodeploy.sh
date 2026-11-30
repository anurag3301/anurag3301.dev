#!/bin/bash
# Pull-based deploy, run every 2 minutes by the systemd user timer website-autodeploy.timer.
#
# GitHub's runners could never reach this server's SSH port (every push-based deploy
# since May 2026 timed out), so the server pulls instead: if origin/master moved and
# GitHub's "checks" job passed for exactly that commit, run build.sh. No secrets, no
# inbound SSH from GitHub. A commit whose checks fail, or whose build fails, is not
# retried until master moves again.
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
REPO="anurag3301/anurag3301.dev"
STATE="${XDG_STATE_HOME:-$HOME/.local/state}/website-autodeploy"
mkdir -p "$STATE"

remote=$(git ls-remote origin refs/heads/master | cut -f1)
[ -n "$remote" ] || { echo "could not read origin/master"; exit 0; }
[ "$remote" = "$(git rev-parse HEAD)" ] && exit 0
[ "$remote" = "$(cat "$STATE/skipped" 2>/dev/null)" ] && exit 0

state=$(curl -fsS -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/$REPO/commits/$remote/check-runs?check_name=checks" |
    python3 -c 'import sys, json
runs = json.load(sys.stdin).get("check_runs", [])
print(runs[0]["status"] + ":" + str(runs[0]["conclusion"]) if runs else "missing")') || exit 0

case "$state" in
    completed:success) ;;
    completed:*)  echo "master ${remote:0:7}: checks $state, not deploying"; echo "$remote" > "$STATE/skipped"; exit 0 ;;
    *)            exit 0 ;;                                # queued / running: try next tick
esac

echo "deploying ${remote:0:7} (checks passed)"
if ./build.sh; then
    echo "deployed $(git rev-parse --short HEAD)"
else
    echo "build.sh failed for ${remote:0:7}; not retrying this commit"
    echo "$remote" > "$STATE/skipped"
fi

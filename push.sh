#!/data/data/com.termux/files/usr/bin/bash
# Push this folder to GitHub from Termux. Uses github.repo / github.token from server_config.json.
# The token is sent only for this push; it is never saved in .git or the remote URL.
# Usage: ./push.sh "what changed"
cd "$(dirname "$0")" || exit 1
command -v git >/dev/null || { echo "Run first: pkg install git"; exit 1; }
[ -f server_config.json ] || { echo "server_config.json is missing"; exit 1; }
read -r REPO BRANCH TOKEN < <(python3 - <<'PY'
import json
g = json.load(open("server_config.json", encoding="utf-8"))["github"]
print(g["repo"], g.get("branch", "main"), g["token"])
PY
)
AUTH="Authorization: Basic $(printf 'x-access-token:%s' "$TOKEN" | base64 -w0)"
G() { git -c "http.extraheader=$AUTH" "$@"; }
if [ ! -d .git ]; then
  git init -q -b "$BRANCH"
  git remote add origin "https://github.com/$REPO.git"
  G fetch -q origin "$BRANCH" && git reset -q "origin/$BRANCH"   # keep your files, compare against GitHub
fi
git config user.name  >/dev/null || git config user.name  "Rafiullah-1980"
git config user.email >/dev/null || git config user.email "Rafiullah-1980@users.noreply.github.com"
G fetch -q origin "$BRANCH" && git checkout -q "origin/$BRANCH" -- backend.json 2>/dev/null
git add -A
if git ls-files | grep -qE '^(server_config\.json|maweshi\.db|uploads/|run/)'; then
  echo "STOP: a secret or database file is tracked. Run: git rm -r --cached server_config.json maweshi.db uploads run"; exit 1
fi
git diff --cached --quiet || git commit -q -m "${1:-update site}"
G pull -q --rebase origin "$BRANCH"        # backend.json is updated by the phone itself
G push -u origin "$BRANCH" && echo "pushed to github.com/$REPO"

#!/data/data/com.termux/files/usr/bin/bash
cd "$(dirname "$0")" || exit 1
DL="$HOME/storage/downloads"
[ -d "$DL" ] || { echo "Run once: termux-setup-storage (allow access), then try again"; exit 1; }
PUSH=1; [ "$1" = "-n" ] && { PUSH=0; shift; }
MSG="${1:-update from downloads}"
export DL
CHANGED=$(python3 - <<'PY'
import os, re, shutil, glob, time, sys
dl = os.environ["DL"]
names = ["index.html","config.js","robots.txt","README.md","STEPS.md","maweshi_server.py",
         "publish_url.py","start.sh","stop.sh","push.sh","server_config.example.json"]
changed = []
for n in names:
    base, ext = os.path.splitext(n)
    pat = re.compile(r"^" + re.escape(base) + r"( ?\(\d+\)|-\d+)?" + re.escape(ext) + r"$")
    hits = [f for f in glob.glob(os.path.join(dl, "*")) if pat.match(os.path.basename(f))]
    if not hits:
        continue
    best = max(hits, key=os.path.getmtime)
    if os.path.exists(n) and os.path.getmtime(best) <= os.path.getmtime(n):
        continue
    shutil.copy2(best, n)
    changed.append(n)
    print("  picked %s (%s)" % (os.path.basename(best), time.strftime("%d %b %H:%M", time.localtime(os.path.getmtime(best)))), file=sys.stderr)
print(" ".join(changed))
PY
)
chmod +x start.sh stop.sh push.sh 2>/dev/null
[ -z "$CHANGED" ] && echo "Nothing new in Downloads (project files are already the newest)."
echo "$CHANGED" | grep -q maweshi_server.py && echo ">> Server file changed: restart with  ./stop.sh && ./start.sh"
[ "$PUSH" = 1 ] && ./push.sh "$MSG"

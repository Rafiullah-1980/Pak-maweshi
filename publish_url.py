#!/usr/bin/env python3
"""Publish the current tunnel address to backend.json in the public GitHub repo.
Usage: python3 publish_url.py https://xxxx.trycloudflare.com
The website reads that file to find the phone. Needs github.repo and github.token in server_config.json."""
import base64, json, os, sys, urllib.request, urllib.error
from datetime import datetime, timezone

here = os.path.dirname(os.path.abspath(__file__))
cfg = json.load(open(os.path.join(here, "server_config.json"), encoding="utf-8"))
gh = cfg.get("github", {})
repo, token = gh.get("repo", ""), gh.get("token", "")
branch, path = gh.get("branch", "main"), gh.get("path", "backend.json")
if not (repo and token) or len(sys.argv) < 2:
    sys.exit("usage: publish_url.py <url>  (and set github.repo / github.token in server_config.json)")
url = sys.argv[1].rstrip("/")
api = f"https://api.github.com/repos/{repo}/contents/{path}"
hdr = {"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json", "User-Agent": "maweshi-phone"}

def call(method, data=None, q=""):
    req = urllib.request.Request(api + q, data=json.dumps(data).encode() if data else None, headers=hdr, method=method)
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())

sha = None
try:
    cur = call("GET", q="?ref=" + branch)
    sha = cur["sha"]
    if json.loads(base64.b64decode(cur["content"])).get("url") == url:
        print("already published"); sys.exit(0)
except urllib.error.HTTPError as e:
    if e.code != 404:
        sys.exit("github error %s" % e.code)
body = {"message": "backend address", "branch": branch,
        "content": base64.b64encode(json.dumps({"url": url, "updated": datetime.now(timezone.utc).isoformat(timespec="seconds")}).encode()).decode()}
if sha:
    body["sha"] = sha
call("PUT", body)
print("published", url)

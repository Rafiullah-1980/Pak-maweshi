#!/data/data/com.termux/files/usr/bin/bash
# Starts the Pak Maweshi server + a Cloudflare quick tunnel, publishes the tunnel address to GitHub,
# and keeps both alive. Only touches its own processes (pid files in ./run), never other servers.
cd "$(dirname "$0")" || exit 1
mkdir -p run
PORT=$(python3 -c "import json;print(json.load(open('server_config.json')).get('port',8791))")
alive(){ [ -f "run/$1.pid" ] && kill -0 "$(cat run/$1.pid)" 2>/dev/null; }
[ -f run/loop.pid ] && kill "$(cat run/loop.pid)" 2>/dev/null
echo $$ > run/loop.pid
trap 'kill $(cat run/server.pid run/tunnel.pid 2>/dev/null) 2>/dev/null; exit' INT TERM
LAST=""
while true; do
  if ! alive server; then
    nohup python3 maweshi_server.py >> run/server.log 2>&1 &
    echo $! > run/server.pid; sleep 2
  fi
  if ! alive tunnel; then
    : > run/tunnel.log
    nohup cloudflared tunnel --url "http://127.0.0.1:$PORT" --no-autoupdate > run/tunnel.log 2>&1 &
    echo $! > run/tunnel.pid
    URL=""
    for i in $(seq 1 45); do
      URL=$(grep -o 'https://[a-z0-9-]*\.trycloudflare\.com' run/tunnel.log | head -1)
      [ -n "$URL" ] && break; sleep 1
    done
    if [ -n "$URL" ]; then echo "tunnel: $URL"; python3 publish_url.py "$URL" || echo "publish failed, will retry"; LAST="$URL"; fi
  fi
  sleep 10
done

#!/data/data/com.termux/files/usr/bin/bash
cd "$(dirname "$0")" || exit 1
for n in loop server tunnel; do [ -f run/$n.pid ] && kill "$(cat run/$n.pid)" 2>/dev/null; rm -f run/$n.pid; done
echo stopped

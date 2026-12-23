#!/bin/sh
# A full booth session in Safari's own engine, the one iPads use. The other two
# suites run in Chrome. Telegram and guest storage are faked; nothing is sent.
# Needs the macOS command line tools (swiftc), not Xcode.
#   sh tests/webkit/run.sh [folder_with_index_html]
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "${1:-$HERE/../..}" && pwd); OUT=$(mktemp -d)
swiftc -swift-version 5 -suppress-warnings "$HERE/run.swift" -o "$OUT/run" || exit 1
python3 "$HERE/serve.py" "$ROOT" "$OUT" 3219 & SERVER=$!
trap 'kill $SERVER' EXIT
sleep 1
"$OUT/run" http://localhost:3219/__test.html 200 "$OUT/done.json"
cat "$OUT/log.txt"
[ -f "$OUT/done.json" ] || { echo "FAIL did not finish"; exit 1; }
echo "files: $OUT"
! grep -q "^FAIL" "$OUT/log.txt"

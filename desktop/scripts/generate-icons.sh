#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$ROOT/public/logo.svg"
OUT="$ROOT/src-tauri/icons"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

# App icon: accent tile, white Research Loop mark, optical padding.
cat > "$TMP/app-icon.svg" <<'EOF'
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
  <rect width="1024" height="1024" rx="220" fill="#416be7"/>
  <g transform="translate(192 192) scale(20)">
    <g transform="translate(5.5 5.5) scale(0.656)">
      <path fill="#ffffff" fill-rule="evenodd" d="M18 3H8L3 8v14l5 5h10v-5H10.5L8 19.5v-9L10.5 8H18V3Zm-2 5h-4.2L10 10.2v7.6L11.8 20H16v-5h-2.2l-.6-.6v-4.8l.6-.6H16V8ZM14 29h10l5-5V10l-5-5H14v5h7.5L24 12.5v9L21.5 24H14v5Zm2-5h4.2L22 21.8v-7.6L20.2 12H16v5h2.2l.6.6v4.8l-.6.6H16v5Z"/>
    </g>
  </g>
</svg>
EOF

if command -v rsvg-convert >/dev/null 2>&1; then
  rsvg-convert -w 1024 -h 1024 "$TMP/app-icon.svg" -o "$TMP/app-icon.png"
else
  google-chrome --headless=new --disable-gpu --no-sandbox --window-size=1024,1024 \
    --screenshot="$TMP/app-icon.png" "file://$TMP/app-icon.svg"
fi
cd "$ROOT"
npx tauri icon "$TMP/app-icon.png" -o "$OUT"
# Keep a 64x64 PNG if the generator skipped it.
if [[ ! -f "$OUT/64x64.png" ]]; then
  if command -v rsvg-convert >/dev/null 2>&1; then
    rsvg-convert -w 64 -h 64 "$TMP/app-icon.svg" -o "$OUT/64x64.png"
  fi
fi
echo "Wrote Tauri icons to $OUT"

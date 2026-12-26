#!/usr/bin/env bash
set -euo pipefail

ROOT=$(cd "$(dirname "$0")" && pwd)
PACKAGE=metapanda-mouse
VERSION=1.1.1
STAGING="$ROOT/build/root"
OUTPUT="$ROOT/dist/${PACKAGE}_${VERSION}_all.deb"

rm -rf "$STAGING"
mkdir -p "$STAGING" "$ROOT/dist"

install -Dm644 "$ROOT/src/metapanda_mouse.py" "$STAGING/usr/lib/metapanda-mouse/metapanda_mouse.py"
install -Dm755 "$ROOT/packaging/metapanda-mouse" "$STAGING/usr/bin/metapanda-mouse"
install -Dm644 "$ROOT/packaging/local.metapanda.Mouse.desktop" "$STAGING/usr/share/applications/metapanda-mouse.desktop"
install -Dm644 "$ROOT/packaging/60-metapanda-mouse.rules" "$STAGING/usr/lib/udev/rules.d/60-metapanda-mouse.rules"
install -Dm644 "$ROOT/packaging/copyright" "$STAGING/usr/share/doc/metapanda-mouse/copyright"
install -Dm644 "$ROOT/packaging/control" "$STAGING/DEBIAN/control"
install -Dm755 "$ROOT/packaging/postinst" "$STAGING/DEBIAN/postinst"
install -Dm755 "$ROOT/packaging/postrm" "$STAGING/DEBIAN/postrm"

if command -v desktop-file-validate >/dev/null; then
    desktop-file-validate "$ROOT/packaging/local.metapanda.Mouse.desktop"
fi
sh -n "$ROOT/packaging/metapanda-mouse" "$ROOT/packaging/postinst" "$ROOT/packaging/postrm"
dpkg-deb --root-owner-group --build "$STAGING" "$OUTPUT"
printf '%s\n' "$OUTPUT"

#!/usr/bin/bash
# Puts Local AI's files under DESTDIR (shared by the .rpm, .deb and Arch builds).
#   install.sh DESTDIR VERSION
set -euo pipefail
dest=$1 version=$2
src=$(cd "$(dirname "$0")/.." && pwd)
install -Dm755 "$src/src/mcos-local-ai" "$dest/usr/bin/mcos-local-ai"
install -dm755 "$dest/usr/lib/mcos-local-ai/mcos_local_ai"
install -m644 "$src"/src/mcos_local_ai/*.py "$dest/usr/lib/mcos-local-ai/mcos_local_ai/"
install -Dm755 "$src/data/mcos-local-ai-block" "$dest/usr/lib/mcos-local-ai/mcos-local-ai-block"
install -Dm644 "$src/data/org.mcos.local-ai.block.policy" \
    "$dest/usr/share/polkit-1/actions/org.mcos.local-ai.block.policy"
install -Dm644 "$src/data/systemd/mcos-local-ai-bridge.service" \
    "$dest/usr/lib/systemd/user/mcos-local-ai-bridge.service"
# on for everyone at login, so games find it without any setup
install -dm755 "$dest/usr/lib/systemd/user/default.target.wants"
ln -sf ../mcos-local-ai-bridge.service \
    "$dest/usr/lib/systemd/user/default.target.wants/mcos-local-ai-bridge.service"
install -Dm644 "$src/data/mcos-local-ai.desktop" "$dest/usr/share/applications/mcos-local-ai.desktop"
install -Dm644 "$src/data/mcos-local-ai.svg" "$dest/usr/share/icons/hicolor/scalable/apps/mcos-local-ai.svg"
install -Dm644 "$src/data/catalog.json" "$dest/usr/share/mcos-local-ai/catalog.json"
install -Dm644 "$src/data/countries.json" "$dest/usr/share/mcos-local-ai/countries.json"
# lets the browser extension (extension/) reach MCOS AI. MC-Browser looks here too
install -Dm755 "$src/src/mcos-ai-browser-link" "$dest/usr/lib/mcos-local-ai/mcos-ai-browser-link"
install -Dm644 "$src/data/org.mcos.ai.json" "$dest/usr/lib/mozilla/native-messaging-hosts/org.mcos.ai.json"
install -dm755 "$dest/usr/share/mcos-local-ai/lib"
install -m644 "$src"/data/lib/* "$dest/usr/share/mcos-local-ai/lib/"
echo "$version" > "$dest/usr/share/mcos-local-ai/version"

#!/usr/bin/bash
# Builds Local AI's .deb (Debian, Ubuntu) into out/.  Usage: build-deb.sh VERSION
set -euo pipefail
version=$1
root=$(mktemp -d)
chmod 755 "$root"
packaging/install.sh "$root" "$version"
install -Dm644 LICENSE "$root/usr/share/doc/mcos-local-ai/copyright"
mkdir -p "$root/DEBIAN"
cat > "$root/DEBIAN/control" <<CONTROL
Package: mcos-local-ai
Version: $version-1
Architecture: all
Maintainer: MC OS <noreply@github.com>
Depends: python3, python3-pyqt6, python3-cryptography, python3-numpy, polkitd | policykit-1, bubblewrap, git, libglib2.0-bin, libsecret-tools, tar, zstd, qemu-system-x86 | qemu-system-arm, qemu-utils, passt, xorriso, openssh-client, libgtk-3-0t64 | libgtk-3-0, libasound2t64 | libasound2
Recommends: python3-pyqt6.qtwebengine, pulseaudio-utils | alsa-utils, libnotify-bin, poppler-utils, xdg-utils, qemu-efi-aarch64
Section: utils
Priority: optional
Homepage: https://github.com/MCOperatingSystem/local-ai
Description: MCOS AI, an assistant that can use the web and your computer
 Chat with an AI on this computer, your ChatGPT plan, or an API key from
 Claude, OpenAI, Gemini and others. It asks before it changes anything.
 .
 Answer a few questions (chat, coding, writing...) and Local AI picks the best
 AI model from Hugging Face that runs well on this computer and runs it with
 Ollama. It refuses models that would run badly. The coding helper gets its own
 isolated Linux virtual machine.
CONTROL
{ echo '#!/bin/sh'; cat packaging/blocked-check.sh; echo 'exit 0'; } > "$root/DEBIAN/preinst"
chmod 755 "$root/DEBIAN/preinst"
mkdir -p out
dpkg-deb --root-owner-group --build "$root" "out/mcos-local-ai_${version}-1_all.deb"
rm -rf "$root"

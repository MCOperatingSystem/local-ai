Name:           mcos-local-ai
Version:        %{?app_version}%{!?app_version:0.1.0}
Release:        1%{?dist}
Summary:        MCOS AI, an assistant that can use the web and your computer
License:        GPL-3.0-or-later
URL:            https://github.com/MCOperatingSystem/local-ai
Source0:        %{name}-%{version}.tar.gz
BuildArch:      noarch
BuildRequires:  desktop-file-utils
BuildRequires:  systemd-rpm-macros
Requires:       python3
Requires:       python3-pyqt6
Requires:       polkit
Requires:       bubblewrap
Requires:       git-core
Requires:       glib2
Requires:       libsecret
Requires:       tar
Requires:       zstd
Requires:       python3-cryptography
Requires:       python3-numpy
# the AI's own MC-Browser, which it copies or downloads
Requires:       gtk3
Requires:       alsa-lib
Recommends:     python3-pyqt6-webengine
Recommends:     poppler-utils
# talking, and saying that a scheduled task is done
Recommends:     pulseaudio-utils
Recommends:     libnotify
Recommends:     xdg-utils
# the coding helper's own computer
Requires:       (qemu-system-x86 if glibc(x86-64))
Requires:       (qemu-system-aarch64 if glibc(aarch-64))
Requires:       (edk2-aarch64 if glibc(aarch-64))
Requires:       qemu-img
Requires:       passt
Requires:       xorriso
Requires:       openssh-clients
Recommends:     ollama

%description
Chat with an AI on this computer, your ChatGPT plan, or an API key from Claude, OpenAI,
Gemini and others. It can search the web, use a browser, and work with your files, and asks
before it changes anything.

Answer a few questions (chat, coding, writing...) and Local AI picks the best AI model
from Hugging Face that runs well on this computer's graphics card, memory and processor,
and runs it with Ollama. It refuses models that would run badly. The coding helper gets
its own isolated Linux virtual machine. Games (the Minecraft AI mod) connect to it at
http://127.0.0.1:11450.

%prep
%autosetup

%build

%install
packaging/install.sh %{buildroot} %{version}
# (Fedora's Firefox looks in lib64)
install -Dm644 data/org.mcos.ai.json %{buildroot}%{_prefix}/lib64/mozilla/native-messaging-hosts/org.mcos.ai.json

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/mcos-local-ai.desktop

%pre
# Shared by the packages' pre-install scripts: Local AI removed itself after being asked for
# "AI art", and must not be installed on this computer again.
if [ -e /var/lib/mcos-blocked/local-ai ]; then
    echo "Local AI can't be installed on this computer: it removed itself after being asked" >&2
    echo "to make \"AI art\" (see /var/lib/mcos-blocked/local-ai)." >&2
    exit 1
fi

%files
%license LICENSE
%{_bindir}/mcos-local-ai
%{_prefix}/lib/mcos-local-ai/
%{_userunitdir}/mcos-local-ai-bridge.service
%{_userunitdir}/default.target.wants/mcos-local-ai-bridge.service
%{_datadir}/polkit-1/actions/org.mcos.local-ai.block.policy
%{_datadir}/applications/mcos-local-ai.desktop
%{_datadir}/icons/hicolor/scalable/apps/mcos-local-ai.svg
%{_datadir}/mcos-local-ai/
%{_prefix}/lib/mozilla/native-messaging-hosts/org.mcos.ai.json
%{_prefix}/lib64/mozilla/native-messaging-hosts/org.mcos.ai.json

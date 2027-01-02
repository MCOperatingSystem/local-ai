# MCOS AI (Local AI)

One chat with an AI that can search the web, use its own browser, look at and change
your files, and run commands. It just does what you ask. Small AIs decide
what it may do (see Security), and it only asks you before it uses administrator rights, buys
something or types your password into a website. "Asks first" under the message box makes it ask
every time.

**Full autonomy** (in the same menu, off by default) is for an AI on this PC or your own home server: it
then doesn't ask about those either. The small AIs still watch it and can stop it. If they aren't there,
it asks you. The system's own password window still comes up for administrator rights. An online AI never gets full
autonomy, and the small AIs also check each file and folder it wants to read, because what it reads is
sent to its company. If a chat moves from your own AI to an online one, that one doesn't get to see what your
own AI found with its tools. "Someone else's PC" can be ticked for a connected PC in Settings: its AI is then treated like
an online one.

You pick who answers, and can switch in the middle of a chat:

- **An AI on this computer**: free and private (see below).
- **Your ChatGPT plan** (Settings → Continue with ChatGPT), through OpenAI's
  [Sign in with ChatGPT for open-source apps](https://developers.openai.com/siwc/token-sharing-open-source).
- **An API key** from Claude, OpenAI, Google Gemini, xAI, Mistral, DeepSeek, Groq, OpenRouter,
  or any company with an OpenAI-compatible address.

A Claude plan can't be used here: Anthropic
[doesn't allow](https://code.claude.com/docs/en/legal-and-compliance) other apps to offer its
sign-in. Claude works with an API key.

What it may do without asking is described at the top of
[`assistant.py`](src/mcos_local_ai/assistant.py). Keys and sign-ins are saved in
`~/.local/share/mcos-local-ai/connections.json`, readable only by you; the AI can't open that
folder. The file isn't encrypted.

**Private chat** opens a chat that isn't saved, or, with a passphrase, one that's saved encrypted (see below). Only an AI on
this computer answers it, or one on a server in your own [Server Link](https://github.com/MCOperatingSystem/Server-Link)
network when you pick that: never a company, a proxy or an Ollama cloud model, and it has
no web, files or browser. No setting changes that.

**Minecraft mods**: it looks for mods, modpacks, resource packs, shaders and plugins on
[Modrinth](https://modrinth.com) itself, for your Minecraft version and loader. Only the search words, the version
and the loader are sent there.

**Pictures** you paste or add are shown in the chat, and they're in a chat you export or save too. Passwords in pictures
aren't looked for.

**Passwords and keys** don't reach online AIs. A small AI on this computer, next to fixed rules, looks
for them in what you write, and the company gets a random stand-in; your chat looks the same. The
root password is only given to `sudo` itself, after your yes. What it can't catch is listed at the top of
[`guard.py`](src/mcos_local_ai/guard.py).

**Security**: small AIs on this computer decide whether the assistant may do something. They're never
by the maker of the AI they watch, so one maker's models can't cover for each other. Low is one of them,
medium two (one no is a no), high five that discuss it until all agree, where each can say a final no.
See [`overseers.py`](src/mcos_local_ai/overseers.py). They can be wrong: what must never happen is
blocked by code, not by them.

**Your own browsers** are off limits to every AI, also with "Works on its own". The AI has its own
[MC-Browser](https://github.com/Kinggregv2/MC-Browser), with its own cookies, marked "MCOS AI's browser".
It stays off your screen while the AI works; the button "Open browser" under the chat shows it, and closing it only puts it
away again. Every search and every page it reads or uses opens there, so you can see all of it: there is no second way
([`own_browser.py`](src/mcos_local_ai/own_browser.py)). Pages it only reads open without your sign-ins.
It's copied from the installed MC-Browser, or downloaded the first time (about 100 MB). [`browsers.py`](src/mcos_local_ai/browsers.py) finds Firefox- and
Chromium-based browsers, and commands run in a sandbox (bubblewrap) without the browsers' programs
and folders, the screen and the message bus. `sudo` commands can't be sandboxed: they're checked by
their text and always need your yes and password.

## What it can do besides answering

- **Artifacts**: small apps, charts, diagrams and documents open beside the chat, with all their versions. An app runs
  without internet and can't send anything away ([`artifact_panel.py`](src/mcos_local_ai/artifact_panel.py)).
- **Word, Excel, PowerPoint and PDF** files: makes and reads them. Reads **.zip** files too, without unpacking them on your PC. It also looks at pictures on your computer, if the AI can see.
- **Research** (＋ under the message box): reads many websites and writes a report with sources.
- **Projects**: chats that share instructions, files and a folder.
- **Memory**: what you write under Settings → About you, and what it's told to remember. What your own AI remembers isn't
  given to online AIs.
- **Skills**: instructions for a kind of task, in the same format as Claude's.
- **Connectors**: other services and apps through [MCP](https://modelcontextprotocol.io), by address or command. A command
  runs as a normal program of yours, so only add ones you trust.
- **Scheduled tasks**: "Every morning at 8, …" in any chat. They run while the computer is on, and can't do what needs your yes.
- **Talking**: dictate, have answers read aloud, or talk back and forth. Speech is turned into text and back on this PC, after
  one download.
- **Export** (under the answer, or right-click a chat): one file with every step the AI took and the text of every page it
  opened, to send to someone when something goes wrong. Passwords and keys that are found are taken out. Works in a
  private chat too, but the file isn't encrypted. See [`export.py`](src/mcos_local_ai/export.py).
- Change an earlier message, pin chats, save them as a file, and pick how long the AI thinks.

Long chats with your own AI are summed up by it, so they can go on; the chat you see keeps everything. A private chat has
none of these except talking, exporting and changing a message. They aren't in the phone app.

## A team of AIs

**Team** under the message box takes more AIs into a chat: your ChatGPT plan, any AI with an API key, one on this PC, one
on the home PC and one that another PC shares through Server Link. You talk with one of them. They write to
each other and work at the same time, and the chat shows what they say and do. Each has the same rules as when it works alone. What an
own AI writes to an online one is checked first, and an own AI doesn't have full autonomy for work
that an online one gave it. All of them work on the files of the PC you're sitting at, or in the safe
computer and the machines with a screen. See [`team.py`](src/mcos_local_ai/team.py).

**A manager** (at the top of the same menu) does this by itself. Gemma, or the AI you pick, splits what you ask into tasks
and starts agents for each, with the AI that's best at that kind of work: a coding AI for code, a good writer for texts,
Grok for dark humour. Your own AIs go first when they're good enough ([`strengths.py`](src/mcos_local_ai/strengths.py));
of an online one it uses 10 agents at most, and you can untick any. Say how many you want, up to 500: agents
on one task share it out, write to each other, put it together and check it. One file is only ever changed by one of them at a
time. They run on this PC, the home PC and every PC that's a Connected AI in Server Link. As many think at the
same time as fit in this PC's memory, one on each other PC, and the rest take turns. See [`crew.py`](src/mcos_local_ai/crew.py).
You can write to the manager while its agents work: it answers you and says how far they are, and they go on. They only stop
when you ask for that or press stop.

## GitHub

Sign in under GitHub on the left (or in Settings). The page there lists your open pull requests, issues and repositories, and
one click puts an AI on them. In a chat, paste a link or say what you want:

- **Read** anything: a pull request comes with its checks, the end of the logs of failed ones, the review comments that
  aren't settled and its changes ([`github_view.py`](src/mcos_local_ai/github_view.py)). Also issues, files, runs, search.
- **Work**: projects are copied straight into the AI's safe computer, where it builds and tests them, and go back as a pull
  request. It can also add commits to one that's open: fix its checks, solve conflicts, do what a review asks.
- **Everything around it**: comment, review with remarks on lines, open and close issues, label, run failed checks again, make
  private repositories, merge and release. Merging and releasing need your yes, unless your own AI has full autonomy.
- **Looking after it** ([`github_watch.py`](src/mcos_local_ai/github_watch.py)): while the computer is on, a pull request your
  own AI opened is watched. When a check fails or somebody who works on the project comments, an AI deals with it in a new
  chat, at most 5 times in a row. For an online AI you switch it on under the pull request. Comments by strangers don't start
  anything. An issue with the label `mcos-ai` is worked on too, so you can hand out work from your phone. Both can be switched off
  in Settings.

The AIs never see the sign-in: MCOS AI sends their commits itself, to a new `mcos-ai/…` branch or on top of an open pull request,
never to a main branch, after the small AIs allowed it and no key or password was found in them. See
[`pull_requests.py`](src/mcos_local_ai/pull_requests.py).

## An AI on this computer

One click on "Use a free AI on this PC" looks at the graphics card (VRAM), memory, processor and free
disk space, and downloads two models from Hugging Face that run **well** here: a quick one and
the smartest one. Switch between them under the message box. Settings has "Let me pick any model
myself (advanced)", off by default.

With ChatGPT or an API key, a quick one is downloaded by itself and answers whenever the online
AI can't. Cancel or remove it in Settings and it stays away.

## Wikipedia and countries, offline

AI traffic is a burden for Wikipedia, so the assistant never loads pages from wikipedia.org. It reads the
copy you downloaded with [Offline Wikipedia](https://github.com/MCOperatingSystem/OfflineWIki), on this PC
or on the home PC. Without a copy it uses other websites; it never starts that download itself.

Population, size, languages, capital and neighbours of every country come with the app and need no
internet. Sources: United Nations, World Population Prospects 2024 (population, CC BY 3.0 IGO), Demographic Yearbook
2023 (size) and UNGEGN List of Country Names 2025 (official languages); [Unicode CLDR](https://cldr.unicode.org/)
(how many people speak a language) and [GeoNames](https://www.geonames.org/) (capitals, neighbours,
currencies, CC BY 4.0). [`tools/make-countries.py`](tools/make-countries.py) makes the list.
See [`knowledge.py`](src/mcos_local_ai/knowledge.py).

## Home PC

The switch at the top left picks where your own AI runs: **This PC**, or your **Home PC** with
the better graphics card. On the home PC press Settings → "Share this PC's AI"; it shows a code
to type on the other one. It works on the home network only, over TLS 1.3 with a pinned
certificate, and shares only the AI and its offline Wikipedia, no files. See [`home.py`](src/mcos_local_ai/home.py).
Files and commands always mean the computer you're sitting at.

## Android

`mcos-local-ai-VERSION.apk` from the release: the same chat on a phone, with web search, pictures
and text files. A phone can't run an AI like this, so there's no "this phone" option: it uses the
**Connected AI** of the home network through [Server Link](https://github.com/MCOperatingSystem/Server-Link)
on the phone (it asks once), or a home PC connected with the code from "Share this PC's AI".
There's no private chat on the phone. The code is in [`android/`](android/).

## How it runs

Models run with [Ollama](https://ollama.com): Local AI always uses its own copy of Ollama's
official build (in its own folder, port 11435) with CUDA, ROCm (AMD) and Vulkan switched
on, because distribution packages are often built without graphics card support. If a model
still lands on the processor, the chat says so.

"Free up disk space" in Settings deletes downloaded models that weren't used for a week or more,
after showing the list. Learned brains are never deleted.

## How "runs well" is decided

A model must sit in memory while it runs, and every word it writes reads all its active
weights once. Local AI uses the real file size on Hugging Face (so quantization, e.g. Q4 at
~4.8 bits per weight, is included), adds the conversation memory (KV cache) and working space,
and places it on the graphics card first, the rest in normal memory. Speed is estimated from
memory bandwidth (graphics memory is ~10x faster than normal memory). Anything that doesn't
fit, or would write fewer than 6 words per second, is refused. See
[`fit.py`](src/mcos_local_ai/fit.py). The model list is [`data/catalog.json`](data/catalog.json);
the app reads it from this repository, so new models reach everyone without an update.

## The safe computer

To build or try programs, the AI has its own computer: an Arch Linux virtual machine (QEMU;
Debian on ARM computers), downloaded the first time after asking. It has full access in there but
can't see your files, and its network (through passt with `--no-map-gw`) reaches the internet but
not your computer's own services. What it made is copied to a new folder of yours when you say
yes.

Needs: `qemu`, `qemu-img`, `xorriso`, `openssh` and (for internet) `passt`. The packages bring them along,
and MCOS AI installs what's missing. Fast with KVM. Compilers are installed in it the first time it's used.
What makes the AI good at programming is in `coding.py`.

## Compiling on your other computers

With Server Link installed, the AI and all agents of a team compile on the computers that chip in with compute
(`build_project`, [`builds.py`](src/mcos_local_ai/builds.py)): Minecraft mods, Android, Windows, Linux packages, web, games,
microcontrollers and more, many builds at once. Only what changed is compiled again. Apps for Mac and iPhone are built only when
you ask for them: on a Mac that chips in, otherwise on GitHub's Macs with your GitHub sign-in (it asks first; the branch it
uses is deleted afterwards). Nobody has tested the Mac part on a real Mac, and iPhone apps come out unsigned.
Finished packages for several systems at once, and everything when no computer chips in, come from GitHub's Windows,
Mac and Linux computers ([`packer.py`](src/mcos_local_ai/packer.py)). What an AI says about packages is checked against
the files that are really there ([`finished.py`](src/mcos_local_ai/finished.py)).

## Machines with a screen

With [Server Link](https://github.com/MCOperatingSystem/Server-Link) installed, agents can get whole computers
of their own: virtual machines with Debian, Fedora or CachyOS and the KDE desktop, on whichever of your PCs chips in with compute.
They use the mouse and keyboard there, run commands and move files in and out. *Watch live* in the chat (or
Server Link's Network tab) opens the machine's screen, where you can also take over. A machine reaches the
internet, but nothing in your home.

## Private chat

For talking about things you'd rather not put in a cloud chat. Nothing shows whether one exists.
It has no tools, so nothing goes to the web. Without a passphrase it's never saved, and Esc closes it for good.
With one, Esc or minimising locks it, and it's saved only encrypted (AES-256-GCM, key from your passphrase with scrypt);
without the passphrase nobody can read it, not even Local AI. It runs on this PC, or on a server that's a connected AI in your
Server Link network ("Runs on"): encrypted on the way and not saved there, but whoever controls that server could read along. Only mainstream models with
their normal safety training are offered (never "uncensored" or "abliterated" ones, never
tiny ones): they talk about hard topics, suicide included, with care instead of refusing,
and never encourage harm. Help lines are behind a small link. It is not a replacement for a therapist or doctor.

## Games (Minecraft AI control mod)

A small user service (`mcos-local-ai-bridge`, on at login) answers on
`http://127.0.0.1:11450` (also written to `~/.local/share/mcos-local-ai/bridge.json`).
Games declare their actions, send what they see, get actions back and report points. API: see
[`bridge.py`](src/mcos_local_ai/bridge.py).

Minecraft (Settings → Minecraft) doesn't use a downloaded model: it's an empty neural network (the
"brain", [`brain.py`](src/mcos_local_ai/brain.py)) that learns only from the mod's points, with
advantage actor-critic. It learns while it plays, and in watch mode from what the player does
and the points that follow (getting hit after an action teaches "don't", not "copy"). It's tiny
and trains on the processor; its size follows the computer's memory. Export and import it as
a file from Settings.

## "AI art"

MCOS AI doesn't make "AI art" and never downloads image models. When
`/var/lib/mcos-blocked/local-ai` exists, its packages refuse to install, the
app refuses to run and the MCOS Store doesn't list it (Advanced mode can install it again,
for testing). Nothing else on the computer is touched.

## Packages

Every merge to `main` releases `.deb`, `.rpm` and Arch packages (see
[`.github/workflows/build.yml`](.github/workflows/build.yml)); the MCOS Store installs the one
for your system.

**Windows** 10 and 11: `mcos-local-ai-VERSION-windows-setup.exe`, or `-windows-arm64-setup.exe` for a PC
with an ARM processor. **Mac** (macOS 14 or newer): `-mac-apple-silicon-untested.dmg` or
`-mac-intel-untested.dmg`. **The Mac version is not tested**: nobody has tried it on a real Mac.

Different there:

- Windows has no sandbox that keeps commands away from your browsers, so the AI can't run a single command on
  your PC without your yes,
  and only work from the safe computer can become a pull request. On a Mac, macOS' own sandbox does that.
- The safe computer needs QEMU. MCOS AI installs it when you allow the safe computer (with winget, or with
  Homebrew on a Mac that has it). Homebrew has no ready-made QEMU for Intel Macs, so there the safe computer
  only works when QEMU is already installed.
- There's no MC-Browser for them yet, so the AI reads web pages as text and has no browser of its own there.
- Git for Windows (GPL-2.0, from [git-for-windows](https://github.com/git-for-windows/git)) comes along in the Windows version.
- The MCOS Store tools and offline Wikipedia aren't there.

The app icon (`data/mcos-local-ai.svg`) was drawn by the MC OS maintainer; the phone app uses the same drawing.

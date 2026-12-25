# MCOS assistant (Local AI)

One chat with an AI that can search the web, use a browser beside the chat, look at and change
your files, and run commands. It asks before it changes anything.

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

**More tools** holds what the first version could do: private talk, coding in a virtual machine,
the mouse and keyboard helper, and the Minecraft AI.

## An AI on this computer

Run a good AI model on your own computer without knowing anything about AI models.

1. Say what you want to do: chat, write code, write stories, homework, or let it play
   Minecraft (with the AI control mod).
2. Say what matters more: quick answers or the smartest answers (and if you paste long texts).
3. Local AI looks at your graphics card (VRAM), memory (RAM), processor and free disk space,
   and picks the best model from Hugging Face that runs **well** here. Models that would be
   too big or too slow are shown greyed out with the reason, and can't be downloaded.

Each model you set up is listed under the message box. Games use the Minecraft profile if there
is one.

Models run with [Ollama](https://ollama.com): Local AI always uses its own copy of Ollama's
official Linux build (in its own folder, port 11435) with CUDA, ROCm (AMD) and Vulkan switched
on, because distribution packages are often built without graphics card support. If a model
still lands on the processor, the chat says so.

**Clean up disk…** (in Profile options) deletes downloaded models that weren't used for a week
or more, after showing the list. Learned brains are never deleted.

## How "runs well" is decided

A model must sit in memory while it runs, and every word it writes reads all its active
weights once. Local AI uses the real file size on Hugging Face (so quantization, e.g. Q4 at
~4.8 bits per weight, is included), adds the conversation memory (KV cache) and working space,
and places it on the graphics card first, the rest in normal memory. Speed is estimated from
memory bandwidth (graphics memory is ~10x faster than normal memory). Anything that doesn't
fit, or would write fewer than 6 words per second, is refused. See
[`fit.py`](src/mcos_local_ai/fit.py). The model list is [`data/catalog.json`](data/catalog.json);
the app reads it from this repository, so new models reach everyone without an update.

## Coding

When you pick coding, the AI gets its own computer: an Arch Linux virtual machine (QEMU; Debian on ARM computers) where
it has full access (root) to install things, write files, run and fix code. It can't see your
files, and its network (through passt with `--no-map-gw`) reaches the internet but not your
computer's own services. Without passt it has no network at all. "Copy the AI's files here"
copies its work folder to `~/Local AI projects/`.

Needs: `qemu`, `qemu-img`, `xorriso`, `openssh` and (for internet) `passt`. Fast with KVM.

When the computer has room for it, coding profiles also get a small, fast helper model next to
the big one. The big model hands it easy jobs (boilerplate, a simple function, a summary) with
an `ask_helper` tool, so it doesn't spend heavy compute on trivial work.

## Coding on this computer

A second coding option works on your real computer instead of a VM. It may read any file
without asking, but every file it wants to write is shown to you first, and every command is
shown complete (e.g. `sudo pacman -U ./mcos-store-0.1.6-1-any.pkg.tar.zst`) and only runs if
you allow it. An allowed command may run again for the next 30 minutes without asking.
Commands starting with `sudo` ask for your password through polkit.

## Private talk

A profile for talking about how you feel, for people who'd rather not put that in a cloud
chat. The chat is saved only encrypted (AES-256-GCM, key from your passphrase with scrypt);
without the passphrase nobody can read it, not even Local AI. Only mainstream models with
their normal safety training are offered (never "uncensored" or "abliterated" ones, never
tiny ones): they talk about hard topics, suicide included, with care instead of refusing,
and never encourage harm. Help lines are always on screen, and shown again in the chat when
suicide or self-harm comes up. It is not a replacement for a therapist or doctor.

## Games (Minecraft AI control mod)

A small user service (`mcos-local-ai-bridge`, on at login) answers on
`http://127.0.0.1:11450` (also written to `~/.local/share/mcos-local-ai/bridge.json`).
Games declare their actions, send what they see, get actions back and report points. API: see
[`bridge.py`](src/mcos_local_ai/bridge.py).

The **Minecraft** profile is not a downloaded model: it's an empty neural network (the
"brain", [`brain.py`](src/mcos_local_ai/brain.py)) that learns only from the mod's points, with
advantage actor-critic. It learns while it plays, and in watch mode from what the player does
and the points that follow (getting hit after an action teaches "don't", not "copy"). It's tiny
and trains on the processor; its size follows the computer's memory. Export and import it as
an `.npz` file from its page.

## "AI art"

Local AI doesn't make "AI art" and never downloads image models. Picking "Make pictures"
uninstalls Local AI and writes `/var/lib/mcos-blocked/local-ai` (the system asks for the
password, as for any uninstall). With that file there, its packages refuse to install, the
app refuses to run and the MCOS Store doesn't list it (Advanced mode can install it again,
for testing). Nothing else on the computer is touched.

## Packages

Every merge to `main` releases `.deb`, `.rpm` and Arch packages (see
[`.github/workflows/build.yml`](.github/workflows/build.yml)); the MCOS Store installs the one
for your system.

The app icon is a theme icon (`applications-science`) for now.

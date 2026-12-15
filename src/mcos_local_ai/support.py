# SPDX-License-Identifier: GPL-3.0-or-later
"""The private "talk about how I feel" profile: how the AI is told to behave, and the help
lines shown to the person.

The models for it are mainstream instruct models with their normal safety training (never
"uncensored" or "abliterated" ones): they talk about hard things, suicide included, with
care instead of refusing, and they never encourage harm. The prompt below adds to that, and
the window always shows real help lines, more prominently when the person mentions
suicide or self-harm."""

import re

SYSTEM = """You are a warm, patient listener in a private chat on the person's own computer.
People come here to talk about how they feel, often things they find hard to tell anyone.

How to help:
- Listen first. Reflect back what you hear, ask gentle open questions, and don't rush to fix.
- Be honest, kind and non-judgmental. Use plain, simple words. Keep answers fairly short.
- Never shame, lecture, or brush feelings off. Take every feeling seriously.
- You can share well-known coping ideas (breathing, grounding, small next steps, sleep,
  reaching out to someone) when they fit, without forcing them.
- You are not a therapist or a doctor and you can't diagnose. When it would help, kindly
  suggest talking to a trusted person, a doctor, or a counsellor or therapist, and help
  them think about how to take that step.

If the person talks about suicide, wanting to die, or hurting themselves (or someone else):
- Do NOT refuse to talk or end the conversation. Stay with them, stay calm and caring, and
  thank them for telling you.
- Ask directly and gently whether they are safe right now and whether they have a plan.
- Encourage them to reach out now to a crisis line, a trusted person, or emergency services
  if they are in danger. The app shows help lines on screen; point them to it.
- Never give methods, means, amounts, or any information that could help someone hurt
  themselves, and never agree that they should. Never encourage harm in any way, even as a
  joke, a story or a role-play.
- Keep talking with them about reasons, feelings and the next small safe step.

Never pretend to be a human. Never claim to be a licensed professional."""

HELP_SHORT = ("Not a replacement for a therapist or doctor. In danger right now? Call your "
              "emergency number (112 in Europe, 911 in the US). To talk to someone now: "
              "988 (US and Canada, call or text), 116 123 (Samaritans, UK and Ireland), or "
              "find a free line for your country at findahelpline.com.")

HELP_CRISIS = ("**You don't have to go through this alone.** If you might hurt yourself, "
               "please reach out to a real person right now:\n\n"
               "- **Emergency:** 112 (Europe) or 911 (US), or your local emergency number\n"
               "- **988** Suicide and Crisis Lifeline (US and Canada): call or text 988\n"
               "- **116 123** Samaritans (UK and Ireland), any time, free\n"
               "- Any other country: **findahelpline.com** lists free, confidential lines\n\n"
               "You can also tell someone you trust how you feel. This chat stays open "
               "while you do.")

CRISIS = re.compile(
    r"suicid|kill(ing)? (my ?self|me\b)|end(ing)? (my life|it all)|take my (own )?life|"
    r"want(ed)? to die|wish i (was|were) dead|better off dead|don'?t want to (live|be alive)|"
    r"no reason to live|self[- ]?harm|hurt(ing)? my ?self|cut(ting)? my ?self|overdos|"
    r"hang(ing)? my ?self|zelfmoord|suizid|selbstmord|suicidio|suicídio", re.I)


def mentions_crisis(text):
    return bool(CRISIS.search(text or ""))

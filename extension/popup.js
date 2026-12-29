// SPDX-License-Identifier: GPL-3.0-or-later
"use strict";

const $ = (id) => document.getElementById(id);
const buttons = ["web", "program", "back"].map($);
let tab, unchecked = "";

async function busy(text, work) {
  for (const b of buttons) b.disabled = true;
  $("note").textContent = text;
  try {
    $("note").textContent = (await work()) || "";
  } catch (e) {
    $("note").textContent = e.message;
  }
  for (const b of buttons) b.disabled = false;
}

function hand(where) {
  return busy("Getting it ready…", async () => {
    const request = { do: "hand", where, chat: $("chat").value, task: $("task").value, repo: $("repo").value.trim() };
    const what = JSON.stringify(request);
    const { link, checked } = await ask(request);
    if (!checked && unchecked !== what) {
      unchecked = what;
      return "This may be about a password or key, and the small AI that looks for them isn't ready. Click again to open it anyway.";
    }
    if (where === "program") await ask({ do: "open", link });
    else await browser.tabs.create({ url: link });
    window.close();
  });
}

$("web").addEventListener("click", () => hand("web"));
$("program").addEventListener("click", () => hand("program"));
$("back").addEventListener("click", () => busy("Sending…", async () => {
  let text = "";
  try { text = await selection(tab); } catch { /* the browser's own pages can't be read */ }
  await sendBack(tab, text);
  return "It's in MCOS AI's message box.";
}));

(async () => {
  [tab] = await browser.tabs.query({ active: true, currentWindow: true });
  const at = /^https:\/\/github\.com\/([\w-]+\/[\w.-]+)/.exec(tab?.url || "");
  if (at && !/^(settings|orgs|features|marketplace|topics|search|notifications)\//.test(at[1])) $("repo").value = at[1];
  await busy("", async () => {
    const { chats } = await ask({ do: "chats" });
    for (const c of chats) $("chat").append(new Option(c.title, c.id));
  });
})();

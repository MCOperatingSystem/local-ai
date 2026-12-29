// SPDX-License-Identifier: GPL-3.0-or-later
"use strict";

async function ask(request) {
  let answer;
  try {
    answer = await browser.runtime.sendNativeMessage("org.mcos.ai", request);
  } catch (e) {
    console.error(e);
    throw new Error("MCOS AI isn't on this computer, or it's an old version. Install or update it from the MCOS Store.");
  }
  if (!answer.ok) throw new Error(answer.why);
  return answer;
}

// What the person selected in this tab, with its line breaks. Works only after they clicked.
async function selection(tab, frame) {
  const target = { tabId: tab.id, ...(frame === undefined ? {} : { frameIds: [frame] }) };
  const [found] = await browser.scripting.executeScript({ target, func: () => {
    const box = document.activeElement;
    const typed = box && typeof box.value === "string" && box.type !== "password" && box.selectionEnd > box.selectionStart;
    return typed ? box.value.slice(box.selectionStart, box.selectionEnd) : String(getSelection());
  } });
  return found?.result || "";
}

async function sendBack(tab, text) {
  if (!text.trim()) throw new Error("Select the text on the page first.");
  let source = "a website";
  try { source = new URL(tab.url).hostname || source; } catch { /* a page without an address */ }
  await ask({ do: "back", text, source });
}

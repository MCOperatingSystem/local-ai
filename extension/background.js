// SPDX-License-Identifier: GPL-3.0-or-later
// Does nothing by itself: only when the person clicks "Send to MCOS AI" on selected text.
"use strict";

browser.runtime.onInstalled.addListener(() => {
  browser.contextMenus.create({ id: "back", title: "Send to MCOS AI", contexts: ["selection"] });
});

browser.contextMenus.onClicked.addListener(async (info, tab) => {
  let sign = "✓", title = "It's in MCOS AI's message box";
  try {
    const text = await selection(tab, info.frameId).catch(() => "");
    await sendBack(tab, text || info.selectionText || "");
  } catch (e) {
    [sign, title] = ["!", e.message];
  }
  await browser.action.setBadgeText({ text: sign, tabId: tab.id });
  await browser.action.setTitle({ title, tabId: tab.id });
  setTimeout(() => browser.action.setBadgeText({ text: "", tabId: tab.id }).catch(() => {}), 4000);
});

# MCOS AI link

A Firefox and MC-Browser extension between [MCOS AI](https://github.com/MCOperatingSystem/local-ai) and Claude.

- **Continue in Claude**: pick a chat from MCOS AI or write what you want. Claude Code opens, on claude.ai or on this
  PC, with it filled in. You press send there, and it uses your own Claude plan.
- **Send to MCOS AI**: select text on any page, like Claude's answer, and right-click it. It lands in MCOS AI's message box.

It never sends anything on claude.ai or reads pages by itself: Anthropic doesn't allow programs to do that with a Claude plan
([Consumer Terms](https://www.anthropic.com/legal/consumer-terms), section 3). It only acts when you click, and private
chats aren't in its list. It isn't made or endorsed by Anthropic.

It needs MCOS AI from the packages. In MC-Browser, install it from the MCOS Store. Firefox only installs extensions signed by
Mozilla, and this one isn't yet: there, `about:debugging` → This Firefox → Load Temporary Add-on keeps it until Firefox closes.
`./build.sh` makes the `.xpi`.

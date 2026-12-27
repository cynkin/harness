# Changelog

What changed for people who use cuse, newest first.

## 0.4.0

### New

- **The island**: Alt+X interrupts a running task and opens a box at the top of the screen, where you can tell cuse what to
  change. `[island] use = "off"` in the settings file turns it off.
- **Document viewer**: files a task made open beside the conversation: Markdown, code, text, PDF, Word, Excel, CSV and
  pictures. Select a passage and "Ask cuse" puts it into your message.

## 0.3.1

The first public release of the Windows app.

### New

- **First run**: choose DeepSeek, OpenAI, OpenRouter, Anthropic or Ollama. A key is tested before it is
  saved, and the app says what leaves the PC.
- **A new look** for the whole app.
- **A browser of its own**: after one question cuse sets up a separate Chrome or Edge window for its web
  tasks. Edge is enough; Chrome is no longer needed. Working in your own browser is a separate choice.
- **Scheduled**: pick a day and a time, then how often it repeats, then the task.
- **Automations** in Settings: start a task when files change, when a mail arrives or when a webhook is called.
- **Uploads**: cuse can give files to a website, judged for each file and site.
- cuse tells you when a sign-in page is at an address that only looks like the one you named.
- A task that is stuck, or only keeps reading, is reminded to change its approach or to finish.
- **Settings > Workspace > Tools** turns each set of tools on or off.
- Choose whether password fields are blacked out in the pictures cuse takes of windows.
- A key to take over the screen from cuse.

### Better

- Approval cards scroll through a long command and count the lines still out of sight.
- When no model can judge a click, cuse asks you about the button by its name.
- A rule in Settings that could never match is refused.
- A failed task says "Nothing was changed" only when every step just read.
- The check at the end of a task takes your answers during the task into account.
- Text typed into Notepad arrives whole.
- Small text in pictures, several monitors, sideways scrolling, and pages with frames from other sites
  work better.
- A task goes on when another program holds a file for a moment, and cleans up after a crash.
- A task that failed says why.
- Python programs cuse writes no longer fail to start while another cuse on the PC starts or closes.
- A saved key takes effect at once.
- Many smaller improvements to the safety rules and the shell sandbox.

### Changed

- **Uninstalling** also removes the Windows tasks of your schedules. Your data stays, as before.
- A site's CAPTCHA is always handed to you.
- The app comes with a list of the work of others in it, and their licences.

## 0.2.2

11 December 2026. The last version before the public release.

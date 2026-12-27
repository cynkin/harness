# Privacy

This says what cuse sends, to whom, and what it keeps on your PC. It describes the Windows app,
version 0.3.1. cuse has no account, no advertising, and sends no usage statistics or crash reports.

## Sent without you turning anything on

| To | What | When |
|---|---|---|
| The company of the model you chose (DeepSeek, OpenAI, OpenRouter, Anthropic or another you add) | Your task and messages, files you attach, and what cuse reads for the task: pages, files, text and pictures of windows, the output of commands, folder and file names (these can contain your Windows user name), and cuse's memory and skills. Your API key, to that company only | While a task works, when you test a key, and when cuse checks a step or a result |
| Websites | What any browser sends to a page it opens, and what the task types or uploads there | When a task uses the web |
| DuckDuckGo | The words searched for | When a task searches the web |
| `updates.cynkin.in` | A request for the newest version. It carries no name, key or id. As with any request, the server sees your IP address. It is hosted by Cloudflare | At start, when the window comes to the front, and every 3 hours |

What a company does with what it receives is set by its own terms. Read them before you let cuse work
with private or work documents.

cuse's own browser is a Chrome or Edge window, and talks to Google or Microsoft as that browser does.
cuse starts Edge without sign-in and sync. The installer downloads Microsoft's WebView2 if the PC lacks it.

### With Ollama

If Ollama runs on this PC with a local model, what cuse reads stays on the PC, except for what the task
itself does on the web. If Ollama runs on another machine, it goes to that machine. A model whose name
ends in `cloud` runs on Ollama's own servers, and what cuse reads goes there.

### What cuse holds back

- A password, code or card number that cuse recognises in your task is replaced by a placeholder before
  the model or the record sees it. It recognises common forms, not every one: do not put secrets in a
  task when you can avoid it.
- Password fields it finds in a window are blacked out in pictures, unless you choose uncensored
  pictures in Settings.
- Windows of common password managers (KeePass, Bitwarden, 1Password, LastPass, Dashlane, Enpass) are
  not sent to a hosted model.

## Sent only if you turn it on

| What you turn on | What is sent |
|---|---|
| A key for TypeSafe (its model Jev checks steps) | The steps to check go to `api.typesafe.ai`. About once a day a public price list is downloaded from GitHub |
| Voice input, reading aloud, or reading documents through DeepSeek | The recording, text or file goes to DeepSeek |
| The phone app | Everything goes through a relay you put on your own Cloudflare account. Messages are sealed from end to end: the relay sees when they pass and how big they are, never what they say. It stores hashes of device ids and your PC's public key |
| The phone page through Tailscale or a Cloudflare tunnel | The same messages, sealed, through that service |
| Telegram | Notices, questions and your answers go through Telegram, which can read them |
| Notices through ntfy, Discord, Slack or e-mail | That a task needs you or has ended. No task text, unless you ask for it |
| MCP servers, plugins, hooks, mail automations | What each one needs, to the server or program you set up |
| "Let tasks read what watch-mon recorded", with the separate program watch-mon installed | What a task reads of this PC's history goes to the company of your model. By default that is which programs you used and when, and what each program did. "Full" adds recorded text: window titles, pages, messages and commands. "Metrics" is the least |
| Sharing a task | The page you agree to upload goes to your GitHub account as a secret gist. Anyone with the link can open it. Keys and home folder names are taken out as far as cuse recognises them |

## Kept on your PC

| Where | What |
|---|---|
| `%APPDATA%\cuse` | Settings and rules, schedules, automations, memory, skills. `runs\sessions` has a folder for each task: what you wrote, every step and result, pictures it took, and copies of files from before it changed them |
| `%APPDATA%\cuse\keys.dat` and other `.dat` files | API keys, saved sign-ins, and the tokens of phones and channels, encrypted by Windows for your account. Another Windows user cannot read them; a program that runs as you could |
| `%APPDATA%\cuse\work` | Files made by tasks for which you chose no folder |
| `%LOCALAPPDATA%\cuse` | cuse's own browser profile, with the cookies and sign-ins of sites you used in it, and logs |
| `%LOCALAPPDATA%\dev.cuse.app` | The window's own data and logs |
| `%ProgramData%\cuse` | A log of actions done with administrator rights, if you ever allowed one |

Task records are not encrypted, and cuse does not delete them by itself. Delete a task in the app to
remove its folder.

Uninstalling removes the program, `%LOCALAPPDATA%\cuse\runs` and the Windows tasks of your schedules.
The rest stays until you delete it. If you installed the separate key service in a terminal
(`cuse keys install`), run `cuse keys uninstall` before you uninstall cuse.

## Questions

Ask in the [issues](https://github.com/cynkin/harness/issues), which are public. For something that
should not be public, use the private way in [SECURITY.md](SECURITY.md).

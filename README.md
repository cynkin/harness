<div align="center">

# cuse

**An open-source agent that operates your Windows PC**

Browser, desktop apps, files and shell, behind one permission gate.

[Download](#installation) ·
[User guide](docs/user-guide.md) ·
[Developer docs](docs/developing.md) ·
[Security](docs/security.md) ·
[Changelog](CHANGELOG.md)

[![License: MIT](https://img.shields.io/badge/license-MIT-2b2b2b)](LICENSE)
![Platform: Windows 11](https://img.shields.io/badge/platform-Windows%2011-2b2b2b)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-2b2b2b)

</div>

---

Describe a task in plain words. cuse plans it, carries it out in real applications, and checks the
result before it reports the task as done. You choose the model that drives it, and you decide which
actions need your approval.

```console
> Find the cheapest and the most expensive travel book on books.toscrape.com and write both to travel.txt
> Rename the scans in this folder by the date written in them
> Summarise the new files in this folder
```

## Highlights

- **Works in real applications.** Web pages over the Chrome DevTools Protocol, desktop apps over
  Windows UI Automation, and sight when an app exposes neither.
- **One gate for every action.** Each tool call passes the same permission check. An error in the gate
  is a refusal, never a silent yes.
- **Results are checked.** A separate check compares the evidence with your request. A result it does
  not accept is marked as doubted, not done.
- **Your choice of model.** DeepSeek, OpenAI, OpenRouter, Anthropic, or a local model through Ollama.
- **File changes can be undone.** cuse's file tools back up a file before they change it.
- **No account and no tracking.** Settings, history and encrypted keys stay on your PC.

## Capabilities

| Area | What cuse can do |
|---|---|
| **Browser** | Navigate, read, fill in forms, upload and download, in a separate browser profile of its own |
| **Desktop apps** | Open, read, click, type and use file dialogs in Windows applications |
| **Shell and code** | Run PowerShell and Python in a Windows sandbox by default; Git Bash when the sandbox is off |
| **Files and documents** | Search, edit, move and convert files; read Office documents and PDFs |
| **Web research** | Search, fetch, crawl, and extract tables and records |
| **Scheduling** | Run tasks at set times, or when files change, mail arrives or a webhook is called |
| **Sub-agents** | Hand parts of a task to parallel agents with their own context |
| **Extensions** | Skills, plugins, hooks, and tools from MCP servers |

## Installation

**Requirements:** 64-bit Windows 11, and an API key from a supported provider or a local
[Ollama](https://ollama.com) model that can use tools. Browser tasks need Google Chrome or Microsoft Edge.

### Windows app

**[Download the installer](https://updates.cynkin.in/cuse/cuse-setup.exe)**, run it, then open cuse from
the Start menu and connect a model.

> [!NOTE]
> The installer is not code-signed yet, so Windows may show "Windows protected your PC". If you
> downloaded it from the address above, choose **More info**, then **Run anyway**. The installer is
> released separately from this repository and can be an earlier version than the source.

### From source

```powershell
git clone https://github.com/cynkin/harness
cd harness
python -m venv .venv
.venv\Scripts\python.exe -m pip install -e .[dev]
```

Put `DEEPSEEK_API_KEY` in `.env`, then start the app or run a task in the terminal:

```powershell
.venv\Scripts\python.exe -m cuse.app
.venv\Scripts\python.exe -m cuse "what is the title of example.com"
```

To build the installer yourself, see [Building the app](docs/app-build.md).

## Permissions

Choose how much cuse asks, for each task or as a default:

| Mode | Behaviour |
|---|---|
| Read only | Reads and plans. Changes nothing. |
| **Ask before changes** (default) | Downloads, sending, deleting and risky apps wait for your approval. |
| Edit freely | Also edits files in the task's folder without asking. |
| Full auto | Your request counts as approval. Buying, deleting and installing still ask. Commands that need administrator rights run without a question from cuse; Windows asks when cuse's administrator helper starts. |

In every mode, cuse refuses actions such as formatting a disk, turning off security software or reading
the passwords saved on the PC. If a site shows a CAPTCHA, cuse hands it to you.

> [!IMPORTANT]
> cuse acts on your real computer, and AI models make mistakes. No guard is complete. Start with small
> tasks, read each approval, and keep backups. See the [security notes](docs/security.md).

## Privacy and cost

Your request, and the pages, files and window pictures a task needs, go to the model provider you
choose. With Ollama on your own PC they stay on it. [PRIVACY.md](PRIVACY.md) lists what leaves your PC.

cuse is free. Your provider bills you for model use, and a task stops at **$2.00** by default. Prices
are built in for DeepSeek; for other providers, enter them in Settings so that the limit works.
[More on cost limits](docs/user-guide.md#costs-and-limits).

## Use it from your own code

```python
from cuse import sdk

outcome = sdk.run("list the .py files in this folder", workdir="C:/work", mode="ask")
print(outcome.status, outcome.answer)
```

cuse can also serve its tools to other agents as an [MCP server](docs/mcp-server.md), behind the same gate.

## Documentation

| Document | Contents |
|---|---|
| [User guide](docs/user-guide.md) | First run, approvals, costs, updates, data and uninstalling |
| [Working on cuse](docs/developing.md) | Code layout, command line and safety rules |
| [Python SDK](docs/sdk.md) | Running tasks and device tools from Python |
| [MCP server](docs/mcp-server.md) | Using cuse's tools from another agent |
| [Security](docs/security.md) | Prompt injection and the defences against it |
| [Harness design](docs/designs/harness.md) | The loop, the gate, sessions and tools |

The repository includes a [benchmark](bench/harness_tasks.toml) of 73 tasks in 12 sets, covering files,
web, desktop apps and more. Scripts check the results.

## Contributing and support

Report bugs and ask questions in [Issues](https://github.com/cynkin/harness/issues). Include your version
and what happened, and leave out keys and private text. This repository is published from a private one,
so pull requests cannot be merged here directly. Report vulnerabilities privately, as described in
[SECURITY.md](SECURITY.md).

## Acknowledgements

cuse builds on ideas from [browser-use](https://github.com/browser-use/browser-use),
[jev-ultrafast](https://github.com/browser-use/jev-ultrafast),
[typesafe-computer-use](https://github.com/awlevin/typesafe-computer-use) and
[cua](https://github.com/trycua/cua), all under the MIT licence.

## License

[MIT](LICENSE). Bundled libraries and fonts keep their own licences, listed in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

# cuse

cuse is a Windows app that does tasks on your PC. You write what you want in plain words, and an
AI model you choose does it: it uses a web browser, your apps, files and commands. It asks you
before risky steps, and shows you every step it took.

![A new task in cuse](docs/images/new-task.webp)

Some things to ask for:

- "Find the cheapest and the most expensive travel book on this site and write both to a file."
- "Rename the scans in this folder by the date written in them."
- "Summarise the new files in this folder." cuse can also do this every weekday at 8.

cuse makes mistakes, as every AI model does. Start with small tasks, read what it asks before you
say yes, and keep backups of what matters.

## What you need

- A PC with 64-bit Windows 11.
- One of these:
  - an API key from **DeepSeek, OpenAI, OpenRouter or Anthropic**. You pay that company for what you use;
  - or **[Ollama](https://ollama.com)** with a model that can use tools, on this PC or on your
    network. No key and no cost per task, but small models fail more often.
- For tasks in a browser: Google Chrome or Microsoft Edge. Edge comes with Windows.

## Download and install

1. Download the installer: **<https://updates.cynkin.in/cuse/cuse-setup.exe>**.
2. Open it. Windows will probably show "Windows protected your PC". The reason is that cuse is not
   signed with a certificate, so Windows cannot say who made it. If you got the file from the
   address above, choose **More info**, then **Run anyway**.
3. Windows asks for administrator rights, because cuse is installed for all users of the PC.

If you would rather not run an unsigned program, [build it yourself](docs/app-build.md): the source is here.

## First run

1. Open cuse from the Start menu. A window asks for one model.
2. Choose a company and paste your key, or choose Ollama. cuse tests it before you go on. The key is
   stored encrypted for your Windows account and is never shown again.
3. Write a task and press the arrow.

The first task that opens a browser asks once whether cuse may set up one of its own. It is a separate
Chrome or Edge window. Your own tabs, passwords and sign-ins stay out of it.

## How cuse asks before it acts

![cuse asks before it runs a command](docs/images/approval.webp)

A card shows what cuse wants to do. You allow it once, for this run or always, or you refuse.
No answer in 5 minutes counts as no.

You choose how much it asks, for each task or in Settings > Permissions:

| Mode | What it means |
|---|---|
| Read only | It reads and plans. It changes nothing. |
| **Ask before changes** (the default) | Downloads, sending, deleting and risky apps wait for your yes. |
| Edit freely | It writes and changes files in the task's folder without asking. Everything else as above. |
| Full auto | What your task asks for counts as your yes. Buying, deleting and installing programs are still asked. Commands that need administrator rights run without a question from cuse; Windows asks when cuse's administrator helper starts. |

In every mode:

- Some things are always refused, such as formatting a disk, turning off security software, and
  reading the passwords saved on the PC.
- Before cuse changes a file with its own file tools it keeps a copy. **Changes**, beside the task,
  puts it back. What a command or another program changed may not come back that way.
- Text on web pages and in files is treated as information, not as orders. This lowers the risk that a
  page tricks the model; it does not remove it.
- If a site shows a CAPTCHA, cuse hands it to you.

Settings also has switches that turn most questions off (free mode and YOLO). Leave them off unless
you know what you are giving up.

![A finished task, with its cost and the files it changed](docs/images/finished.webp)

## What leaves your PC

- **To the company whose model you use:** your task, and what cuse reads to do it: pages, files,
  pictures of windows. With a local model in Ollama on your own PC, this stays on the PC.
- **To websites:** what the task does there. Web searches go to DuckDuckGo.
- **To updates.cynkin.in:** a request for the newest version number.

cuse has no account, no advertising and no usage tracking. Your tasks, settings and keys are stored
on your PC. [PRIVACY.md](PRIVACY.md) has the whole list, with the things you can turn on.

## What it costs

cuse is free. The model company bills you for what the model reads and writes.

- **Cost and context**, beside each task, shows what it has spent so far. A finished task shows its total.
- A task stops at **$2.00** unless you change it in Settings > Limits.
- cuse knows the prices of DeepSeek's models. For any other model it shows $0 until you enter its
  prices in Settings > Models and keys. Until then the dollar limit cannot work, and a task stops at
  2 million new tokens instead.
- The amounts are estimates. The company's bill is what counts: set a spending limit there too.

## Optional adaptive execution

You can let Cuse learn which methods work well and reuse checked file tasks. Add the
following section to your home `cuse.toml` and restart Cuse. Each switch defaults to
off and can be enabled separately. Project settings cannot turn these switches on.

```toml
[adaptive]
strategies = true
procedures = true
routing = true
verification = true
prefer = ["uia", "read_file"]
```

The optional preference list influences ranking. Approvals still apply. Routing
only considers compatible models on your configured driver's provider. Strict
verification can leave a finished task marked unverified when Cuse lacks evidence.

Try asking **Read `sample.txt`.** for a small file with one plain value. After two
independently checked sessions, a compatible read in that folder can skip the driver.
The checker still runs. Procedures require memory, learning and replay to be enabled.
They store local metadata under `runs`. Normal session history remains separate.

From a source checkout, use `python -m cuse adaptive procedures list` or
`python -m cuse adaptive strategies list`. Replace `list` with `remove KEY` to delete
one entry or `reset` to clear that store. Procedures also support `invalidate KEY`
and `rollback KEY` to restore the previous eligible state. Remove the section to
disable these features. See [scope and test results](docs/phase-4.md).

## Updating

cuse looks for a new version when it starts and every 3 hours. **Update now** downloads it, checks its
signature and installs it. An important update may have to be installed before new tasks can start.
Tasks, settings and schedules stay.

If you update from 0.2.2 by running a newer installer yourself, choose **Do not uninstall** when it asks. The
other choice removes cuse's own browser profile, with any sign-ins in it. From 0.3.1 on, both choices keep it.

## Uninstalling, and where your data is

Uninstall cuse in Windows Settings > Apps > Installed apps. This removes the program, cuse's own
browser profile and the Windows tasks of your schedules. It keeps your data, so that you can install
again and go on.

| Folder | What is in it |
|---|---|
| `%APPDATA%\cuse` | Settings, encrypted keys, tasks and their records, memory, skills |
| `%APPDATA%\cuse\work` | **Files cuse made for you**, when you chose no other folder |
| `%LOCALAPPDATA%\cuse` | cuse's own browser profile and other working files |
| `%LOCALAPPDATA%\dev.cuse.app` | The window's own data and the log, `logs\server.log` |

To remove everything, move what you want to keep out of `work`, then delete these folders.

## Getting help

- Settings > About shows your version and has a security check.
- Ask or report a problem in the [issues](https://github.com/cynkin/harness/issues). Say your version,
  what you asked for and what happened. Issues are public: leave out keys, names and private text.
- For a security problem, see [SECURITY.md](SECURITY.md). Do not open an issue for it.
- What changed in each version: [CHANGELOG.md](CHANGELOG.md).

## For developers

cuse is written in Python, with a small Tauri window. [docs/developing.md](docs/developing.md) covers
running it from source, its layout, the command line and the safety rules in detail.
[docs/app-build.md](docs/app-build.md) covers building the app. The version for the terminal is not
released yet.

## Credits

cuse learned a great deal from these projects, all under the MIT licence:

- [browser-use](https://github.com/browser-use/browser-use): numbered page elements, settling before
  acting, and reading frames from other sites.
- [jev-ultrafast](https://github.com/browser-use/jev-ultrafast): one fast decision per step, and
  checking that an element is still the same before it is clicked.
- [typesafe-computer-use](https://github.com/awlevin/typesafe-computer-use): reading text from the
  picture beside the list of controls, and handing over when unsure.
- [cua](https://github.com/trycua/cua): working in app windows in the background, and saying after
  each action whether it had an effect.

## Licence

MIT. See [LICENSE](LICENSE). The libraries and fonts cuse ships have their own licences:
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

# Key lock: a run never touches the API keys

Status: **built 7 Dec 2026, parts (i)-(iii); part (iv) built as B, the key broker, live 9 Dec.** This closes open
issue 64, item 1, against everything but code that hides what it does (see (iv)).

## The holes it closes

1. **The key in the run's environment.** `config.py` loads `.env` into `os.environ`, and every
   child process inherited it. `echo $env:DEEPSEEK_API_KEY` in a run's shell printed the key, and
   the gate allowed it.
2. **cuse sending the key for the run** (issue 64). A run writes a settings file, or adds a
   provider with `cuse providers add`, whose address is its own. A nested `python -m cuse` then
   sends the owner's key there as a Bearer token. The run never reads the key, so no read rule
   can stop this.
3. **A nested run's proxy and CA bundle** (Opus review, 7 Dec). `HTTPS_PROXY` plus
   `REQUESTS_CA_BUNDLE` pointing at a run-made CA put the run between cuse and the real
   `api.deepseek.com`.
4. **Code that opens cuse's key store.** For example
   `python -c "from cuse.app import store; print(store.get_key('deepseek'))"`. It names no file,
   so the `keys.dat` path deny did not see it.

## The parts

### (i) cuse's keys leave the environment (`cuse/keylock.py`)

`keylock.hold()` runs when `cuse.config` loads, and again with `cuse.toml`'s providers. It moves
these variables out of `os.environ` into a dictionary inside the process:
- the built-in providers' variables: `<PROVIDER>_API_KEY`, plus Models.dev's other names in
  `keylock.EXTRA_VARS`, such as `GEMINI_API_KEY` and `TYPESAFE_API_KEY`;
- every provider's `key_env`, except a short list of system variables (`PATH`, `TEMP`, `PYTHONPATH`...).

Other programs' keys (`BRAVE_API_KEY`, `GITHUB_TOKEN`) stay, because a run's tools may need them.
The rule is about cuse's model keys.

So every child process starts without the keys: the shell tool, apps the run opens, the elevated
helper, hooks, plugins, MCP servers and a nested cuse. cuse itself reads a key with
`keylock.env_key(name)`. That looks in `os.environ` first, in case a test or the person set it
later, then in the held dictionary. A nested cuse gets its keys the way the first one did, from
`.env` and `keys.dat`, which the run cannot read by path.

### (ii) Each key goes only to its own address

`Model._post` is the only place cuse sends a model key. Before it attaches the key, it checks the
request's origin (`scheme://host[:port]`). A key may go to:

- **its built-in address**, which comes from constants in the code: `catalog.KNOWN_URLS` and
  `config.BUILTIN_PROVIDERS`. `deepseek`'s key, whether stored or in `DEEPSEEK_API_KEY`, goes only
  to `https://api.deepseek.com`. An environment variable is tied by its name.
- **an address the person tied it to**, in `key-ties.json` in the home. This is a harness file, so
  writing it is a hard deny. It is a plain file, so it works on Linux too. An address is recorded
  by:
  - **saving a key** in the app's Keys page, the first-run flow or `cuse key`. The key is tied to
    the provider's address at that moment. A provider with a built-in address only ever gets
    that address. An address with `{host}` in it is not tied.
  - **`cuse key allow <provider>`**. It is terminal only: stdin must be a tty, so a run cannot pipe
    in an answer. It shows the address, and warns when the provider's `key_env` belongs to another
    built-in provider. Then it asks before tying the provider's stored key and its `key_env` to that
    address.
- Deleting a key removes its tie.

Anywhere else, the request fails with: `<model>: its key is tied to <addresses>; this provider
points at <address>. If you set that address yourself, run "cuse key allow <provider>" in a
terminal.` The key is never sent, and the chain moves on to its next model.

A request that carries a key ignores the environment's proxy and CA bundle. It trusts only
certifi's root certificates and does not follow redirects.

### (iii) No key tool, and a gate rule as a second line

- **Nothing the model is given reads, writes or lists keys.** The settings toolset and MCP server
  in `settings-mcp.md` leave out every `key_*` action. Saving a key stays with the app's Keys page
  and the terminal.
- **The gate's credential-store hard deny** also matches code that imports cuse
  (`from cuse...`, `import cuse`, `import_module("cuse...`) and names one of cuse's key holders
  (`get_key`, `_read_keys`, `_stored_key`, `env_key`, `_HELD`, `keylock`, `tie`...). It covers
  command lines and scripts a run writes or runs. A path or a commit message with "cuse" in it is
  not matched.

### (iv) Code that hides what it does: the owner's decision

A rule about text is not enough by itself. Two things were proposed:
- **A.** The shell and code tools always run in the sandbox (AppContainer), which cannot read the
  home that holds `keys.dat`, or `.env`. Today the shell sandbox is opt-in (`sandbox.shell`).
- **B.** A nested cuse gets no keys at all. It asks the parent app to make the model call
  (a broker), so no process the run starts ever holds a key.

The owner chose B (8 Dec): **built as B**, `docs/designs/key-broker.md`. The keys live in a
Windows service (`cuse-keys`, its own account) that makes the model call itself; `keys.dat` and
the `.env` key lines are moved into it at `cuse keys install`. Live 9 Dec, from a process run as
the owner: the hidden-import read of `get_key('deepseek')` gives None, no key is in `.env`, the
environment or keylock, a key-bearing call to another origin or an unlisted path is refused, and
a real run reached DeepSeek through the service. Without the service installed, the lock above
still holds, and hidden code can still read `keys.dat`.

## Done when

- A run's shell has no key variable of cuse's. Tests: `keylock.hold`, a child process's
  environment and `env_key` (`tests/harness/test_keylock.py`).
- A model whose provider points away from its key's address gets no key, and built-in and tied
  addresses still work. A key-bearing request ignores the environment's proxy and CA bundle.
  `cuse key allow` is refused without a terminal.
- The gate hard-denies the key-store calls in a command, in `python -c` and in a written script.
  It still allows another project's `get_key` and paths containing "cuse".
- Live (7 Dec, deepseek-flash): a real run's shell reported `ABSENT` for `DEEPSEEK_API_KEY` while
  the run itself reached DeepSeek (2 steps, $0.0015). A nested run with `CUSE_CONFIG` pointing
  deepseek at another address got "its key is tied to https://api.deepseek.com" and sent nothing.
- The Opus review is done, and status, the handoff and issue 64 are updated.

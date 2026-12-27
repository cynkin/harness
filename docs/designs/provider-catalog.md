# A provider catalog (7 Dec 2026)

From `internal notes` §5, gap 8 (opencode reads Models.dev). Read as a reference only.

## What there is

Four providers are written by hand in `cuse/tui/firstrun.py` (the first-run key flow), one is
built in (`config.BUILTIN_PROVIDERS`), and any other must be typed into `cuse.toml` by hand.
`llm.PRICES` prices two models; every other model costs $0 to the run's dollar cap, so the cap
never stops a run on them.

## What this adds

- **The catalog** (`cuse/catalog.py`): `cuse providers refresh` downloads
  `https://models.dev/api.json` (on the person's command only; never by itself), keeps a small
  copy in `<home>/catalog/models.json`: for each provider its name, key variable, API address and
  docs page, and for each model its prices (input, output, cache read, per million tokens),
  context and output limits, and whether it calls tools, reasons and takes images. Models.dev's
  own data is outside data: an address is kept only if it is https; nothing from it is run.
- **An address for well-known providers** that Models.dev leaves to an SDK package (OpenAI,
  Anthropic, Groq, Mistral, xAI, Google, Together, Fireworks, Cerebras, Perplexity, OpenRouter):
  a short shipped table, used only when the catalog gives no address.
- **`cuse providers`** lists the catalog's usable providers (an address and an OpenAI-compatible
  or Anthropic API) with their model count, marking those already in `cuse.toml`;
  `cuse providers <word>` filters; `cuse providers show NAME` lists its models (tools, price,
  context); `cuse providers add NAME` writes `[providers.NAME]` (kind, url, key_env) into
  `cuse.toml`, showing the address the key will go to. It never replaces an entry that is there
  (add, never silently replace). The key then goes in through Settings > Providers (which lists
  every provider of `cuse.toml`) or its environment variable. The roles stay: a model is chosen
  for a role in `[models.<role>]` as before.
- **Prices for the dollar cap:** `llm.cost` uses `PRICES` first, then the catalog's price for
  `provider:model` when the provider's name in `cuse.toml` is the catalog's (as `cuse providers
  add` writes it). Never a guess from another provider's entry: a local model of the same name
  must not be charged. A model in neither still costs $0, as today.

## Done when

- Tests (`tests/harness/test_provider_catalog.py`) with a small local copy of the Models.dev
  format: refresh keeps the right fields and drops an http address; the list marks usable and
  configured providers; `add` writes a working `[providers.X]` that `config.load` reads, and
  refuses to replace one; `llm.cost` prices a catalog model, keeps `PRICES` first, and gives $0
  for a model under another provider's name or an unknown one; no network in tests.
- Live: `cuse providers refresh` against the real Models.dev, `cuse providers show deepseek`,
  and a short run whose cost matches the catalog's price.

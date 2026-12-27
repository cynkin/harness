# The price calendar: peak hours, off-peak prices and free days, per model (7 Dec 2026)

Asked for by the owner (7 Dec): free days that can be seen and changed, for any model.

Before this, the peak hours and the holiday list were DeepSeek-only constants in `cuse/llm.py`
(`PEAK_HOURS_UTC`, an empty `PEAK_FREE_DAYS`), and no person could see or change them.

## Shape

Each model has one entry, made of what cuse ships plus what `cuse.toml` sets:

```toml
[pricing."deepseek-flash"]           # a model name, or provider:model
peak = [0.006, 0.30, 1.20]           # USD per 1M tokens: cache hit, cache miss, output
off_peak = [0.003, 0.15, 0.60]       # outside the peak hours; leave out for one price all day
peak_hours_utc = ["01:00-04:00", "06:00-10:00"]
peak_weekdays = [1, 2, 3, 4, 5]      # ISO weekdays (1 = Monday) that have peak hours
free_days = ["2026-10-01", ...]      # UTC dates with no peak hours at all
```

- cuse ships `deepseek-flash` and `deepseek-v4-pro` with DeepSeek's prices, its two peak windows,
  Monday to Friday, and the official Chinese public holidays of 2026 and 2027 as `free_days`
  (State Council notices of 4 Nov 2025 and 5 Nov 2026). Weekend make-up workdays stay
  off-peak, because DeepSeek's peak is "Monday to Friday".
- A key set in `cuse.toml` replaces the shipped value of that key. Any model can have an entry,
  so a model the shipped table does not price gets a price and its own calendar.
- A project file's `[pricing]` is ignored, as any key a project file may not set is: a lower
  price would loosen the cost cap.
- `llm.prices(model, at)` reads the entry, and so do the run's cost, the tally and the budget.

## Settings

Settings › Models and keys has a **Prices and off-peak hours** section with one card per model:
- the prices;
- the peak hours and weekdays;
- the free days, one per line.

Each card has **Save** and **Reset to shipped**. The routes are `GET /api/pricing` (each model's
entry with its shipped values) and `PUT /api/pricing` (`{model: {key: value | null}}`). A null
value returns that key to the shipped one, and **Reset to shipped** sends null for every key.

## Done when

- Tests: the shipped calendar (a 2026 holiday at 02:00 UTC is off-peak; an ordinary weekday at
  that time is peak), an override from cuse.toml, a new model priced from cuse.toml, a project
  file ignored, and the routes' checks.
- The Settings section is screenshotted in both themes.

## As built (7 Dec)

- `cuse/pricing.py` holds SHIPPED, CN_HOLIDAYS (62 days in 2026 and 2027), `entry`, `peak`,
  `prices`, `check` and `listing`. `llm.prices` and `llm.peak(at, model)` read it, and
  `PEAK_FREE_DAYS` is gone.
- `Config.pricing` reads `[pricing]` from the home file only. The schema knows the key.
- Routes: `GET /api/pricing` is open to the phone; `PUT /api/pricing` needs the phone password,
  as Limits does.
- Settings › Models and keys › Prices and off-peak hours has one card per model, with Save, Reset
  to shipped and Add a model. "Add a model" starts it at 0 until its prices are saved.
- Tests: `test_price_calendar.py` (19) and `test_deepseek_prices.py`. Screenshots were taken in
  both themes and both frame styles.

## Live check (7 Dec)

- The app server ran in an isolated home. Saving from the Settings page in the built-in browser
  was refused with "cuse did not see your click or key on its window". That is the answer guard
  (`app/answer_guard.py`) working: a program's injected click does not count, so the Save
  button takes only the owner's own hand.
- The same values went into that home's cuse.toml with the store functions the route uses:
  deepseek-flash at $1 per 1M tokens, peak all day, every day. `GET /api/pricing` showed them.
  A real run was then priced by the edited calendar: 13,184 tokens cost exactly $0.013184.
  The home was reset afterwards.
- Fixed in passing: the weekday checkboxes had no accessible names ("on"); each is now named
  "<model> peak on Mon", and so on.

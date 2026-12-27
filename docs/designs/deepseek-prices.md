# DeepSeek prices by the hour (7 Dec 2026)

From the owner (7 Dec), source api-docs.deepseek.com/quick_start/pricing. DeepSeek charges peak
and off-peak prices; cuse charged the peak price always, so the dollar cap and the stats were
high outside peak hours.

## Prices (USD per 1M tokens; off-peak / peak)

| Model | Cache hit | Cache miss | Output |
|---|---|---|---|
| deepseek-flash | 0.003 / 0.006 | 0.15 / 0.30 | 0.60 / 1.20 |
| deepseek-v4-pro | 0.022 / 0.044 | 0.66 / 1.32 | 1.98 / 3.96 |

Peak: 01:00-04:00 and 06:00-10:00 UTC, Monday to Friday, except Chinese public holidays; every
other hour is off-peak. `deepseek-v4-flash` and `deepseek-v4-flash-vision-exp` are billed as
Flash. Both models take 1M tokens of context and give at most 384K; Flash takes images, v4-pro
does not (facts for the multimodal work; nothing here turns vision on).

## How

`llm.prices(model, at)` and `llm.cost(model, usage, at=None)`: `at` is when the call was made
(None: now). The run's own count (`Run.count`) and the process tally (`llm._count`) price each
call as it is made, so a run across a peak boundary is right; the terminal's totals price each
logged reply by its own time.

Chinese holidays (owner, 8 Dec 2026): no holiday calendar is kept.
`llm.PEAK_FREE_DAYS` stays empty, so a Chinese holiday on a weekday is priced as peak in its
peak hours: a cost shown on such a day may be slightly high, never low.

Other DeepSeek charges, for the features that will use them: web search and fetch are billed as
tokens (from 18 Nov); file parsing and OCR $0.225 per 1,000 pages; TTS $0.45 per 10K characters
($0.225 for a limited time); ASR $0.116 an hour ($0.058 for a limited time).

## Done when

- Tests (`tests/harness/test_deepseek_prices.py`): the peak hours on a weekday, weekends, the
  prices on each side, the old names, a peak-free day, and the tally pricing each call when made.
- Live: one run whose recorded cost matches the price of the hour it ran in.

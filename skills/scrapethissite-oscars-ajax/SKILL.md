---
name: scrapethissite-oscars-ajax
description: Get Oscar film data from scrapethissite.com's AJAX page as JSON via ?ajax=true (not ajax=1)
---

## When to use
Scraping https://www.scrapethissite.com/pages/ajax-javascript/ (Oscar Winning Films) without clicking each year link.

## Procedure
- The page's own JS calls `$.ajax({url: <same path>, data: {ajax: true, year: year}})`.
- So the JSON endpoint is: `https://www.scrapethissite.com/pages/ajax-javascript/?ajax=true&year=2015`
- `?ajax=1` returns the full HTML page instead of JSON (jQuery sends `ajax=true`, and `1` fails the truthiness check server-side).
- Each record: title, year, awards, nominations, and `best_picture: true` only on the Best Picture winner. Titles have trailing spaces -> Trim().
- Years available: 2010-2015.

## Pitfalls
- Rendered table appears ~1.5s after the click (intentional setTimeout); reading too early gives no rows.
- Ties for most awards are real: 2010 (King's Speech/Inception 4), 2011 (Artist/Hugo 5), 2014 (Birdman/Grand Budapest 4). First record in the JSON order is the Best Picture winner, so "first max" tie-break is safe.

## Verification
Cross-check any year by clicking the year link, waiting ~2s, and comparing the rendered Title/Nominations/Awards/Best Picture table with the JSON.

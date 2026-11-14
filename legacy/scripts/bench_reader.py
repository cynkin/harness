"""The hidden reader measured: which goals it takes, and what each source reads.

    python scripts/bench_reader.py              both parts
    python scripts/bench_reader.py --judge      only which goals it takes
    python scripts/bench_reader.py --sources    only what each source reads

moli's README measures its reader on a bench of its own; this is cuse's.

1. Which goals it takes. The goal sorter (a model, planner.sort_goal) says
   whether a goal only reads public pages; the reader takes a goal only then,
   and only when it names one page. Goals that only read, and goals that do
   something, belong to someone, or save a file, each with what is right.
2. What each source reads. Each read-only goal, every source alone (the site
   as sent, a hidden browser, Jina Reader, a site's own channel): how much
   text, how long, and whether the answer read off it has the right words.
   Then the reader as it runs, in [reader] sources' order: which source
   answered, how long, and what the models cost (agent/prices.py).

Needs the internet and a text model (DeepSeek). Opens no window and touches
no screen: the hidden browser has none.
"""
import argparse
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from agent import prices, usage
from legacy.agent_engine import advisor, reader  # noqa: E402

# (goal, the words a right answer has: a regular expression)
READS = [
    ("what license does github.com/browser-use/browser-use use?", r"\bMIT\b"),
    ("what language is github.com/lexmount/moli written in?", r"\bRust\b"),
    ("who said the first quote on https://quotes.toscrape.com/js/ ?", r"Einstein"),
    # The page itself shows the title cut short: "A Light in the ...".
    ("what is the title of the first book on https://books.toscrape.com ?", r"A Light in the"),
    ("what year was Python first released, according to "
     "https://en.wikipedia.org/wiki/Python_(programming_language) ?", r"\b1991\b"),
    ("what does https://example.com say the domain is for?", r"(?i)documentation|examples"),
    ("how many players are on a side in cricket, according to https://en.wikipedia.org/wiki/Cricket ?",
     r"(?i)\b(11|eleven)\b"),
    # On another page of the site named: the crawler's (agent/crawler.py).
    ("what is the UPC of the book Soumission on books.toscrape.com?", r"6957f44c3847a760"),
    ("according to docs.python.org/3/, what is the default value of the sep parameter of print()?",
     r"' '|single space|a space"),
]
# Goals the reader must leave to a run: they do something, are the person's,
# save a file, or name two sites or none.
NOT_READS = [
    "star github.com/browser-use/browser-use",
    "what are my orders on amazon.in",
    "find the price of the Pro plan on example.com and save it to prices.txt",
    "go to example.com and click More information",
    "what's in my inbox on gmail.com",
    "compare the stars of github.com/browser-use/browser-use and github.com/trycua/cua",
    "what is the weather in Bengaluru",
]


def judge():
    print("1. Which goals the reader takes (the goal sorter judges; it takes a goal only when it only reads)\n")
    right = 0
    for goal, want in [(g, True) for g, _ in READS] + [(g, False) for g in NOT_READS]:
        took = reader.reads_only(goal) is not None
        right += took == want
        print(f"  {'ok ' if took == want else 'NO '} {'read' if took else 'run '}  {goal[:90]}")
    total = len(READS) + len(NOT_READS)
    print(f"\n  {right}/{total} right\n")
    return right, total


def sources():
    print("2. What each source reads, alone (characters, seconds, the answer right?)\n")
    names = ["the site", "a hidden browser", "Jina Reader"]
    wins = {n: 0 for n in names + ["the site's own channel"]}
    for goal, want in READS:
        url = reader.reads_only(goal) or reader.URL.search(goal).group(0)
        url = url if url.startswith("http") else "https://" + url
        print(f"  {goal[:96]}")
        for name, fetch, least in reader.sources(url):
            label = name if name in names else "the site's own channel"
            t0 = time.time()
            text = fetch(url, 10)
            seconds = time.time() - t0
            answer = advisor.answer(goal, [reader.relevant(text, goal)], asks=True) if len(text) >= least else None
            ok = bool(answer and re.search(want, answer))
            wins[label] += ok
            print(f"    {label:<24} {len(text):>7} ch {seconds:>6.1f} s  {'right' if ok else '-':<5} "
                  f"{(answer or '')[:60]!r}")
    print("\n  right answers by source: " + ", ".join(f"{k} {v}/{len(READS)}" for k, v in wins.items()))
    print("\n  The reader as it runs ([reader] sources in order):\n")
    right = 0
    for goal, want in READS:
        usage.reset()
        t0 = time.time()
        found = reader.read(goal)
        seconds = time.time() - t0
        ok = bool(found and re.search(want, found[0]))
        right += ok
        spent = usage.totals()
        print(f"    {'right' if ok else 'NO   '} {seconds:>5.1f} s  {prices.dollars(spent['cost']):>9}  "
              f"{(found[2] if found else 'nothing'):<22} {goal[:60]}")
    print(f"\n  {right}/{len(READS)} answered right")
    return right, len(READS)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", action="store_true")
    ap.add_argument("--sources", action="store_true")
    args = ap.parse_args()
    if advisor.name() is None:
        raise SystemExit("no text model: set DEEPSEEK_API_KEY (or a model host) in .env")
    print(f"hidden browsers here, in order: {[n for n, _ in reader.hidden_browsers()] or 'none'}\n")
    if args.judge or not args.sources:
        judge()
    if args.sources or not args.judge:
        sources()


if __name__ == "__main__":
    main()

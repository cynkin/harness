from agent import run
import time, traceback

TIERS = [
    #("T1 same-app 3 steps",  "click the search bar, clear search bar, type 'distributed systems', press enter"),
    ("T2 same-app 6 steps",  "search for 'raft consensus', then click the Images tab, then click the first image result"),
    ("T3 cross-app",         "open the Windows Start menu, launch Notepad, and type 'hello from the agent' into it"),
]
REPS = 1

print("Switch to Chrome (Google homepage). Starting in...")
for i in range(5, 0, -1): print(i); time.sleep(1)

for name, goal in TIERS:
    wins = 0
    for r in range(REPS):
        print(f"\n===== {name} — run {r} =====")
        try:
            if run(goal, max_steps=20): wins += 1
        except Exception:
            traceback.print_exc()
        time.sleep(2)
    print(f"\n##### {name}: {wins}/{REPS} #####\n")
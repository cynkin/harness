from agent import run
import time

print("Switch to Chrome now, on the Google homepage. Starting in...")
for i in range(5, 0, -1):
    print(i); time.sleep(1)

run("click search bar, clear search bar, type 'hello world', press enter, go to page 2 of the search results")
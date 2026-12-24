import time

from drive import app, softfall, root, say, shot, show, start, wait

app("/usr/bin/python3", str(root / "tests/practice.py"))
time.sleep(2.5)
start()
for name in ("save", "scroll", "two"):
    began, ended = say(name)
    wait(lambda e: e["t"] == "start", 6, began)
    time.sleep(0.12)
    shot("s-" + name)
    time.sleep(max(0, ended - time.monotonic()) + 3)
    shot("t-" + name)
    print(name, "speech", round(ended - began, 2))
    show(began, began)
print("close", softfall("f.close()"))
time.sleep(0.5)

"""Send one or more commands N times and count the replies.

    python3 reply_count.py PORT BAUD COMMAND[,COMMAND...] N [SPACING_S]
    query:     python3 reply_count.py /dev/ttyACM0 115200 B:SYNC=? 30 0.2
    set:       python3 reply_count.py /dev/ttyACM0 115200 B:STPS=1 30 1
    rotation:  python3 reply_count.py /dev/ttyACM0 115200 B:SYNC=?,C:SYNC=? 30 0.15
    TCP:       python3 reply_count.py socket://192.168.29.100:10015 57600 B:POLI=? 100
               (over TCP the terminal server's port setting decides the baud rate)

Several commands, separated by commas, are sent in turn for N rounds. SPACING_S
is the gap between consecutive commands, whichever axis they are for (default
1.0; 0 sends them back to back). A set command's echo must equal the command
and a SYNC reply must be 12345678; anything else counts as a wrong echo.
Environment: JITTER=s adds up to s of random extra spacing; TAIL=s is how long
to keep listening after the last send (default 1.0).
"""
import os
import random
import sys
import time

import serial

port, baud = sys.argv[1], int(sys.argv[2])
cmds = sys.argv[3].split(",")
rounds = int(sys.argv[4])
spacing = float(sys.argv[5]) if len(sys.argv) > 5 else 1.0
jitter = float(os.environ.get("JITTER", "0"))
tail = float(os.environ.get("TAIL", "1.0"))


def expected(cmd):
    """Return (reply prefix, exact reply or None) for one command."""
    axis = cmd[:2] if cmd[1:2] == ":" else "A:"
    tag, value = cmd.split(":")[-1].split("=")
    if value != "?":
        exact = f"{axis}{tag}={value}"  # a set command is echoed back as sent
    elif tag == "SYNC":
        exact = f"{axis}SYNC=12345678"
    else:
        exact = None
    return f"{axis}{tag}=", exact


checks = [expected(c) for c in cmds]
replies = [0] * len(cmds)
wrong = [0] * len(cmds)

s = serial.serial_for_url(port, baudrate=baud, timeout=0)
time.sleep(0.2)          # a terminal server sends what it stored; let it arrive...
s.reset_input_buffer()   # ...and drop it
queue = cmds * rounds
unparsed = b""
next_send, done_at = 0.0, None
last_send = last_reply = None
while done_at is None or time.monotonic() < done_at:
    now = time.monotonic()
    if queue and now >= next_send:
        s.write((queue.pop(0) + "\n").encode())
        last_send = now
        next_send = now + spacing + random.uniform(0, jitter)
        if not queue:
            done_at = now + tail  # wait for the last replies
    unparsed += s.read(4096)  # whatever has arrived; only complete lines are checked
    while b"\n" in unparsed:
        raw, unparsed = unparsed.split(b"\n", 1)
        line = raw.decode(errors="replace").strip()
        for i, (prefix, exact) in enumerate(checks):
            if line.startswith(prefix):
                replies[i] += 1
                last_reply = time.monotonic()
                bad = exact is not None and line != exact
                wrong[i] += bad
                print(f"{replies[i]:3d}  {line}{'   <-- WRONG' if bad else ''}")
                break
    time.sleep(0.002)

for cmd, n, w in zip(cmds, replies, wrong):
    label = f"{cmd:14s} " if len(cmds) > 1 else ""
    print(f"{label}{n}/{rounds} replies, {w} wrong echoes")
if last_reply is not None:
    print(f"last reply {last_reply - last_send:+.2f} s after last send")
s.close()

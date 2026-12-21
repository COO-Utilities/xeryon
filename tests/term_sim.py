import curses
import queue
import re
import sys
import threading
import time
import serial

PORT = sys.argv[1] if len(sys.argv) > 1 else "/dev/ttyUSB0"
BAUD = int(sys.argv[2]) if len(sys.argv) > 2 else 9600
HIDE = ("EPOS", "STAT", "TIME")  # streamed tags kept out of the right column

#: A well-formed line: axis letter, colon, 4-character tag, '=', integer
LINE_FORMAT = re.compile(r"^[A-Z]:[A-Z0-9]{4}=[+-]?\d+$")
#: An idle axis whose EPOS moves further than this between updates is suspect
JUMP_COUNTS = 1000
#: Skip the jump check for this long after commanding an axis
COMMAND_GRACE_S = 2.0
#: Spacing between the commands of an "@N" burst, and how long to wait for
#: the last replies before reporting
BURST_INTERVAL_S = 1.0
BURST_GRACE_S = 1.0


def main(scr):
    s = serial.serial_for_url(PORT, baudrate=BAUD, timeout=0.1)
    time.sleep(0.2)
    s.reset_input_buffer()
    lines = queue.Queue()

    def reader():
        while True:
            raw = s.readline()
            if raw:
                text = raw.decode(errors="replace").rstrip()
                # Garbage (e.g. at a mismatched baud rate) can hold null bytes,
                # which curses refuses to print
                text = "".join(c if c.isprintable() else "?" for c in text)
                lines.put((text, len(raw)))

    threading.Thread(target=reader, daemon=True).start()

    h, w = scr.getmaxyx()
    half = w // 2
    status = curses.newwin(1, w, 0, 0)                 # top: data rate and error counts
    feed = curses.newwin(h - 1, half, 1, 0)            # left: everything
    log = curses.newwin(h - 2, w - half, 1, half)      # right: your commands, replies, problems
    entry = curses.newwin(1, w - half, h - 1, half)
    feed.scrollok(True)
    log.scrollok(True)
    entry.keypad(True)
    entry.timeout(50)

    def note(text):
        log.addstr(text[:w - half - 1] + "\n")

    typed = ""
    nbytes = nlines = 0
    t_rate = time.monotonic()
    rate_text = "measuring..."
    bad_format = jumps = 0
    last_epos, motor_on, last_command = {}, {}, {}
    watch = None  # [axis letter, time sent, "waiting" or "moving"] after an X:DPOS command
    burst = None  # state of an "@N query" burst

    while True:
        while not lines.empty():
            line, size = lines.get()
            nbytes += size
            nlines += 1
            if not line:
                continue
            feed.addstr(line[:half - 1] + "\n")

            if not LINE_FORMAT.match(line):
                bad_format += 1
                note("?? " + line)
                continue
            if burst and line.startswith(burst["expect"]):
                burst["replies"] += 1
                continue
            if not any(tag in line for tag in HIDE):
                note("  " + line)

            axis, tag, value = line[0], line[2:6], int(line[7:])
            if tag == "STAT":
                motor_on[axis] = value >> 5 & 1
                if watch and axis == watch[0]:
                    elapsed = time.monotonic() - watch[1]
                    if watch[2] == "waiting" and motor_on[axis]:
                        note(f"  -- {axis} motor on after {elapsed:.2f} s")
                        watch[2] = "moving"
                    elif watch[2] == "moving" and not motor_on[axis]:
                        note(f"  -- {axis} landed after {elapsed:.2f} s")
                        watch = None
            elif tag == "EPOS":
                previous = last_epos.get(axis)
                idle = motor_on.get(axis) == 0
                quiet = time.monotonic() - last_command.get(axis, 0) > COMMAND_GRACE_S
                if previous is not None and idle and quiet and abs(value - previous) > JUMP_COUNTS:
                    jumps += 1
                    note(f"?? {axis} EPOS jumped {previous} -> {value}")
                last_epos[axis] = value

        now = time.monotonic()
        if burst:
            if burst["left"] and now >= burst["next"]:
                s.write((burst["cmd"] + "\n").encode())
                burst["left"] -= 1
                burst["next"] = now + BURST_INTERVAL_S
                burst["last"] = now
            elif not burst["left"] and now - burst["last"] > BURST_GRACE_S:
                note(f"  -- {burst['cmd']}: {burst['replies']}/{burst['n']} replies")
                burst = None
        if now - t_rate >= 1:
            bps = nbytes / (now - t_rate)
            rate_text = (f"{PORT} @ {BAUD} baud   rx {bps:5.0f} B/s "
                         f"({100 * bps / (BAUD / 10):3.0f}% of line)   "
                         f"{nlines / (now - t_rate):4.0f} lines/s   "
                         f"bad lines {bad_format}   EPOS jumps {jumps}")
            nbytes = nlines = 0
            t_rate = now

        status.erase()
        status.addstr(0, 0, rate_text[:w - 1], curses.A_REVERSE)
        status.refresh()
        feed.refresh()
        log.refresh()
        entry.erase()
        entry.addstr("> " + typed[-(w - half - 3):])
        entry.refresh()

        key = entry.getch()
        if key in (10, 13, curses.KEY_ENTER):
            if typed.startswith("@"):
                note("> " + typed)
                try:
                    count, cmd = typed[1:].split(None, 1)
                    n = int(count)
                    tag = cmd.split("=")[0][-4:]
                    if not cmd.endswith("=?") or tag in HIDE or n < 1:
                        raise ValueError
                except ValueError:
                    note("  usage: @N TAG=? or @N X:TAG=? (not a streamed tag)")
                else:
                    prefix = cmd[:2] if cmd[1:2] == ":" else "A:"
                    burst = {"cmd": cmd, "n": n, "left": n, "replies": 0,
                             "expect": f"{prefix}{tag}=", "next": 0.0, "last": 0.0}
                    note(f"  -- sending {cmd} {n} times...")
                typed = ""
                continue
            if typed:
                s.write((typed + "\n").encode())
                note("> " + typed)
                if len(typed) > 1 and typed[1] == ":":
                    last_command[typed[0]] = time.monotonic()
                if typed[1:7] == ":DPOS=":  # time this move
                    watch = [typed[0], time.monotonic(), "waiting"]
            typed = ""
        elif key in (curses.KEY_BACKSPACE, 127, 8):
            typed = typed[:-1]
        elif 32 <= key < 127:
            typed += chr(key)


try:
    curses.wrapper(main)
except KeyboardInterrupt:
    pass

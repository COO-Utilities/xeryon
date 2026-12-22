"""Live view of an XD-M controller: link status, one line per axis, timed moves.

    python3 live_feed.py [PORT] [BAUD]
    (asks for PORT if not given, e.g. /dev/serial/by-id/usb-Xeryon_...; BAUD: 115200)

The top bar shows the data rate, line usage, malformed lines and EPOS jumps.
Each axis line shows its position, target (DPOS), status word and flags, but
not the stream itself. The log only shows your commands, replies to them,
move timings and problems (malformed lines, EPOS jumps on an idle axis).

Type at the > prompt:
    B -19.9          move axis B to -19.9 mm and time it
    B:DPOS=-3980000  any raw command (a DPOS command is timed too)
    nojump C         toggle the EPOS jump warnings for axis C (e.g. an empty channel)
    q                quit (Ctrl-C works too; nothing is sent to the controller on exit)
Commands must look like X:TAG=value or X:TAG=? ; anything else (e.g. a typo
like B:DPOS:-4000000, which the controller treats as a move to 0) is refused.
"""
import curses
import re
import sys
import threading
import time

import serial

PORT = sys.argv[1] if len(sys.argv) > 1 else None  # asked for at start if not given
BAUD = int(sys.argv[2]) if len(sys.argv) > 2 else 115200
NM_PER_COUNT = 5                                  # XLS-5 encoders
STREAM_TAGS = {"EPOS", "STAT", "TIME", "DPOS", "FREQ"}  # never shown in the log
LINE_FORMAT = re.compile(r"^[A-Z]:[A-Z0-9]{4}=[+-]?\d+$")
COMMAND_FORMAT = re.compile(r"^([A-Z]:)?[A-Z0-9]{4}=(\?|[+-]?\d+)$")
JUMP_COUNTS = 1000       # an idle axis's EPOS moving more than this is suspect
LAND_TOLERANCE_COUNTS = 100  # a stopped axis this close to its target has landed
COMMAND_GRACE_S = 2.0    # no jump check for this long after commanding an axis
FAULT_BITS = {2: "thermal1", 3: "thermal2", 16: "error-limit",
              18: "safety-timeout", 21: "position-fail"}


def mm_to_counts(mm):
    return round(mm * 1e6 / NM_PER_COUNT)


def near_target(epos, target):
    return epos is not None and target is not None and \
        abs(epos - target) <= LAND_TOLERANCE_COUNTS


def main(scr, port):
    received = []            # complete lines from the reader thread, with byte counts
    lock = threading.Lock()

    def reader():
        unparsed = b""
        first_line = True    # the port may have opened mid-line: drop that part
        while True:
            try:
                unparsed += port.read(port.in_waiting or 1)
            except Exception:  # port closed on exit
                return
            while b"\n" in unparsed:
                raw, unparsed = unparsed.split(b"\n", 1)
                if first_line:
                    first_line = False
                    continue
                text = raw.decode(errors="replace").strip()
                text = "".join(c if c.isprintable() else "?" for c in text)
                with lock:
                    received.append((text, len(raw) + 1))

    threading.Thread(target=reader, daemon=True).start()

    h, w = scr.getmaxyx()
    status = curses.newwin(1, w, 0, 0)
    axes_win = curses.newwin(4, w, 1, 0)
    log = curses.newwin(h - 6, w, 5, 0)
    entry = curses.newwin(1, w, h - 1, 0)
    log.scrollok(True)
    entry.keypad(True)
    entry.timeout(50)

    def note(text):
        log.addstr(time.strftime("%H:%M:%S ") + text[:w - 11] + "\n")

    state = {L: {"EPOS": None, "DPOS": None, "STAT": None} for L in "ABC"}
    last_command = {}
    no_jump = set()          # axes whose EPOS jump warnings are turned off
    watch = None             # [axis, time sent, "waiting"/"moving", target counts]
    nbytes = nlines = bad_lines = jumps = 0
    t_rate = time.monotonic()
    rate_text = "measuring..."
    typed = ""

    while True:
        with lock:
            batch, received[:] = received[:], []
        for line, size in batch:
            nbytes += size
            nlines += 1
            if not line:
                continue
            if not LINE_FORMAT.match(line):
                bad_lines += 1
                note("?? malformed: " + line)
                continue
            axis, tag, value = line[0], line[2:6], int(line[7:])
            if tag not in STREAM_TAGS:
                note("   " + line)
            if axis not in state:
                continue
            if tag == "EPOS":
                previous = state[axis]["EPOS"]
                stat = state[axis]["STAT"]
                idle = stat is not None and not (stat >> 5 & 1)
                quiet = time.monotonic() - last_command.get(axis, 0) > COMMAND_GRACE_S
                if axis not in no_jump and previous is not None and idle and quiet and abs(value - previous) > JUMP_COUNTS:
                    jumps += 1
                    note(f"?? {axis} EPOS jumped {previous} -> {value} while idle")
                state[axis]["EPOS"] = value
            elif tag == "DPOS":
                state[axis]["DPOS"] = value
            elif tag == "STAT":
                state[axis]["STAT"] = value
                if watch and axis == watch[0]:
                    elapsed = time.monotonic() - watch[1]
                    motor_on, reached = value >> 5 & 1, value >> 10 & 1
                    if watch[2] == "waiting" and motor_on:
                        note(f"-- {axis} motor on after {elapsed:.2f} s")
                        watch[2] = "moving"
                    elif not motor_on and reached and (
                            watch[2] == "moving" or near_target(state[axis]["EPOS"], watch[3])):
                        # A target already within tolerance closes the loop
                        # and sets "reached" without the motor coming on
                        epos = state[axis]["EPOS"]
                        miss = "" if watch[3] is None or epos is None else \
                            f", {epos - watch[3]:+d} counts from target"
                        how = "" if watch[2] == "moving" else " (motor never came on)"
                        note(f"-- {axis} landed after {elapsed:.2f} s{how} at "
                             f"{epos * NM_PER_COUNT / 1e6:.6f} mm ({epos} counts){miss}")
                        watch = None
                    elif elapsed > 15:
                        note(f"?? {axis} still not landed after 15 s; stopped timing")
                        watch = None

        now = time.monotonic()
        if now - t_rate >= 1:
            bps = nbytes / (now - t_rate)
            rate_text = (f"{PORT} @ {BAUD}   rx {bps:5.0f} B/s "
                         f"({100 * bps / (BAUD / 10):3.0f}% of line)   "
                         f"{nlines / (now - t_rate):4.0f} lines/s   "
                         f"bad lines {bad_lines}   EPOS jumps {jumps}")
            nbytes = nlines = 0
            t_rate = now

        status.erase()
        status.addstr(0, 0, rate_text[:w - 1], curses.A_REVERSE)
        status.refresh()
        axes_win.erase()
        for row, (axis, st) in enumerate(state.items()):
            epos, dpos, stat = st["EPOS"], st["DPOS"], st["STAT"]
            if stat is None or epos is None:
                text = f"{axis}  waiting for data..."
            else:
                flags = ["motor ON " if stat >> 5 & 1 else "motor off",
                         "loop closed" if stat >> 6 & 1 else "loop OPEN  ",
                         "reached" if stat >> 10 & 1 else "       ",
                         "referenced" if stat >> 8 & 1 else "NOT referenced"]
                flags += [name for bit, name in FAULT_BITS.items() if stat >> bit & 1]
                target = "     ?    " if dpos is None else f"{dpos:+9d}"
                text = (f"{axis}  EPOS {epos * NM_PER_COUNT / 1e6:+11.6f} mm "
                        f"({epos:+9d} counts)   DPOS {target}   STAT {stat:<8d} "
                        + "  ".join(flags))
            axes_win.addstr(row, 0, text[:w - 1])
        axes_win.hline(3, 0, curses.ACS_HLINE, w)
        axes_win.refresh()
        log.refresh()
        entry.erase()
        entry.addstr("> " + typed[-(w - 3):])
        entry.refresh()

        key = entry.getch()
        if key in (10, 13, curses.KEY_ENTER):
            command, typed = typed.strip(), ""
            if command.lower() == "q":
                return
            parts = command.split()
            if len(parts) == 2 and parts[0].lower() == "nojump" and parts[1].upper() in state:
                letter = parts[1].upper()
                no_jump ^= {letter}
                note(f"   EPOS jump warnings for {letter}: " + ("off" if letter in no_jump else "on"))
                continue
            if len(parts) == 2 and parts[0].upper() in state:
                try:
                    command = f"{parts[0].upper()}:DPOS={mm_to_counts(float(parts[1]))}"
                except ValueError:
                    note("?? usage: B -19.9  (axis, then position in mm)")
                    continue
            if not command:
                continue
            if not COMMAND_FORMAT.match(command):
                note(f"?? not sent: {command}  (expected X:TAG=value or X:TAG=?)")
                continue
            port.write((command + "\n").encode())
            note("> " + command)
            tag, value = command.split(":")[-1].split("=")
            if value == "?" and tag in STREAM_TAGS:
                note(f"   ({tag} replies are hidden like the stream; see the axis lines)")
            if command[1:2] == ":":
                last_command[command[0]] = time.monotonic()
            if command[1:7] == ":DPOS=" and value != "?":  # time real moves only
                watch = [command[0], time.monotonic(), "waiting", int(value)]
        elif key in (curses.KEY_BACKSPACE, 127, 8):
            typed = typed[:-1]
        elif 32 <= key < 127:
            typed += chr(key)


if PORT is None:
    try:
        PORT = input("Controller port (e.g. /dev/serial/by-id/usb-Xeryon_... or /dev/ttyACM0): ").strip()
    except (KeyboardInterrupt, EOFError):
        print()
        sys.exit(0)
    if not PORT:
        sys.exit("No port given.")
port = serial.serial_for_url(PORT, baudrate=BAUD, timeout=0.1)
try:
    time.sleep(0.3)            # let any data stored by a terminal server arrive...
    port.reset_input_buffer()  # ...and drop it
    curses.wrapper(main, port)  # restores the terminal however main() ends
except KeyboardInterrupt:
    pass
finally:
    port.close()
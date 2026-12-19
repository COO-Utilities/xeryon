"""Back-and-forth move soak with timing, through the vendor library.

Pushes no settings and does no reset: it runs on whatever the controller holds.
All three axes must already be referenced (reference them as usual first).
Uses the repo's Xeryon.py and config/ folder, wherever it is run from:

    python3 move_soak.py [cycles] [echo] [port] [gap]
    python3 move_soak.py 30                     # USB (COM_PORT below), ECHO unchanged
    python3 move_soak.py 30 0                   # set ECHO=0 for this run (not saved)
    python3 move_soak.py 30 - socket://192.168.29.100:10015         # terminal server
    python3 move_soak.py 30 - socket://192.168.29.100:10015 0.15    # ... with command spacing

`echo`  0 or 1 sets ECHO for this run only (not saved); - leaves it as is.
`port`  a device path or a pyserial URL (socket://host:port); default COM_PORT.
`gap`   minimum seconds between commands written to the controller.
        Default 0: no spacing, the library sends exactly as it normally does.

The library itself only parses complete lines. The port given to it here
adds three things for these tests: socket:// URLs work, data a terminal
server stored before connecting is dropped, and writes can be spaced (gap).
Ctrl-C stops early and still prints the summary. Results also go to
move_soak_echo<E>_gap<G>_<time>.csv.

NOTE: Make sure to update the SETTINGS_FILENAME and COM_PORT for your desired system!
"""
import csv
import os
import statistics
import sys
import time
import types

import serial
# Use the repo's own library (Xeryon.py, one folder up) and its config folder
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_DIR)
import Xeryon as Xeryon_HISPEC  # pylint: disable=wrong-import-position
from Xeryon import Xeryon, Stage  # pylint: disable=wrong-import-position

COM_PORT = "/dev/serial/by-id/usb-Xeryon_XD-C_2423430353435110F0FF-if00"
#COM_PORT = "/dev/ttyACM0"
SETTINGS_FILENAME = os.path.join(REPO_DIR, "config", "settings_FEI_XD24494_20261217.txt")  # read for PTO2 etc.; not sent
# Each pose is applied one axis at a time, in the order listed (as in your manual tests).
POSES = [[("B", -19.9), ("C", 3.1), ("A", 0.1)],
         [("A", 0), ("B", -20), ("C", 3)]]
STOP_SPACING_S = 0.2     # B and C drop commands sent back to back
START_TIMEOUT_S = 2.0    # the motor must come on within this
SETTLE_TIMEOUT_S = 15.0  # the move must finish within this
FAULT_BITS = {2: "thermal 1", 3: "thermal 2", 16: "error limit",
              18: "safety timeout", 21: "position fail"}

cycles = int(sys.argv[1]) if len(sys.argv) > 1 else 30
echo = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] != "-" else None
port = sys.argv[3] if len(sys.argv) > 3 else COM_PORT
MIN_COMMAND_GAP_S = float(sys.argv[4]) if len(sys.argv) > 4 else 0.0


class SoakPort:
    """Serial port (or socket:// URL) given to the library in place of
    serial.Serial: drops stale terminal-server data on connect, reports exact
    byte counts on sockets too, and spaces out writes if a gap is set."""

    def __init__(self, url, baud, timeout=None):
        self._s = serial.serial_for_url(url, baudrate=baud, timeout=0)
        self._received = bytearray()
        self._last_write = 0.0
        # A terminal server sends what it stored while nothing was connected;
        # let it arrive, then drop it.
        time.sleep(0.3)
        self._s.reset_input_buffer()

    @property
    def in_waiting(self):
        # The real in_waiting is a byte count on serial ports but only 0/1 on
        # socket://, so read everything available (non-blocking, timeout=0).
        if self._s.in_waiting:
            self._received += self._s.read(4096)
        return len(self._received)

    def read(self, size=1):
        data = bytes(self._received[:size])
        del self._received[:size]
        return data

    def readline(self):  # not used by this library version; kept for older ones
        newline_index = self._received.find(b"\n")
        size = newline_index + 1 if newline_index >= 0 else len(self._received)
        return self.read(size)

    def write(self, data):
        if MIN_COMMAND_GAP_S > 0:
            wait = MIN_COMMAND_GAP_S - (time.monotonic() - self._last_write)
            if wait > 0:
                time.sleep(wait)
        n = self._s.write(data)
        self._last_write = time.monotonic()
        return n

    def reset_input_buffer(self):
        self._received.clear()
        self._s.reset_input_buffer()

    def __getattr__(self, name):
        return getattr(self._s, name)


# The library opens its port through serial.Serial. Give the library its own
# stand-in for the serial module, so the real serial.Serial stays untouched
# (serial_for_url uses it for plain device paths).
Xeryon_HISPEC.serial = types.SimpleNamespace(Serial=SoakPort, tools=serial.tools)
print(f"Port: {port}   command gap: {MIN_COMMAND_GAP_S:g} s")
controller = Xeryon(COM_port=port, baudrate=115200)
axes = {L: controller.addAxis(Stage.XLS_5_3N, L) for L in "ABC"}
controller.start(external_settings_default=SETTINGS_FILENAME, do_reset=False, send_settings=False)
time.sleep(2)


def query(ax, tag, timeout=1.0):
    """Ask one axis for one value ("TAG=?"); return the reply or None."""
    store = ax.axis_data if tag in ("SRNO", "SOFT") else ax.settings
    store.pop(tag, None)
    ax.sendCommand(f"{tag}=?")
    t0 = time.monotonic()
    while store.get(tag) is None and time.monotonic() - t0 < timeout:
        time.sleep(0.01)
    time.sleep(0.3)
    return store.get(tag)


def faults(ax):
    stat = int(ax.getData("STAT") or 0)
    return [name for bit, name in FAULT_BITS.items() if stat >> bit & 1]


def stop_all():
    """Send STOP to each axis, spaced so B and C don't drop theirs."""
    for f_axis in axes.values():
        f_axis.sendCommand("STOP=0")
        time.sleep(STOP_SPACING_S)


def do_move(letter, mm):
    """Send one move without blocking; time motor-on and settle from the status stream."""
    ax = axes[letter]
    target = ax.convertUnitsToEncoder(mm)
    tol = int(ax.getSetting("PTO2") or 40)
    t0 = time.monotonic()
    ax.sendCommand(f"DPOS={target}")
    t_on = t_done = None
    err = ""
    while time.monotonic() - t0 < START_TIMEOUT_S:
        if ax.isMotorOn():
            t_on = time.monotonic() - t0
            break
        time.sleep(0.005)
    if t_on is None:
        err = "motor never came on"
    else:
        while time.monotonic() - t0 < SETTLE_TIMEOUT_S:
            f = faults(ax)
            if f:
                err = ",".join(f)
                break
            if (not ax.isMotorOn() and ax.isPositionReached()
                    and abs(int(ax.getData("EPOS")) - target) <= tol):
                t_done = time.monotonic() - t0
                break
            time.sleep(0.005)
        else:
            err = "timeout"
    return t_on, t_done, ax.getEPOS(), err


print(f"SRNO = {query(axes['A'], 'SRNO')}")
if echo is not None:
    controller.getCommunication().sendCommand(f"ECHO={echo}")
    time.sleep(0.5)
echo_now = query(axes["A"], "ECHO")
print(f"ECHO = {echo_now} (not saved)")
if not all(ax.isEncoderValid() for ax in axes.values()):
    print("Not all axes are referenced. Reference them first, then rerun.")
    controller.getCommunication().closeCommunication()
    sys.exit(1)

stamp = time.strftime("%Y%m%d_%H%M%S")
csv_name = f"move_soak_echo{echo_now}_gap{MIN_COMMAND_GAP_S:g}_{stamp}.csv"
rows = []
print("Warm-up move to the second pose (not counted)...")
for letter, mm in POSES[1]:
    do_move(letter, mm)

try:
    for c in range(1, cycles + 1):
        parts = []
        for pose in POSES:
            for letter, mm in pose:
                t_on, t_done, final, err = do_move(letter, mm)
                rows.append(dict(cycle=c, axis=letter, target_mm=mm, motor_on_s=t_on,
                                 settled_s=t_done, final_mm=round(final, 6), error=err))
                parts.append(f"{letter}{mm:+g}: " + (f"ERR {err}" if err else f"{t_on:.2f}/{t_done:.2f}"))
                if err:
                    stop_all()  # don't leave anything driving after a fault
                    raise RuntimeError(f"cycle {c}, axis {letter} to {mm} mm: {err}")
        print(f"cycle {c:3d}/{cycles}  " + "  ".join(parts))
except KeyboardInterrupt:
    print("Stopped by Ctrl-C.")
    stop_all()
except RuntimeError as e:
    print(f"STOPPED: {e}")

with open(csv_name, "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=["cycle", "axis", "target_mm", "motor_on_s",
                                       "settled_s", "final_mm", "error"])
    w.writeheader()
    w.writerows(rows)

print(f"\n-- Summary (ECHO={echo_now}, gap={MIN_COMMAND_GAP_S:g} s), times in s: motor-on / settled --")
for letter in "ABC":
    r = [x for x in rows if x["axis"] == letter]
    ok = [x for x in r if not x["error"]]
    if not ok:
        print(f"  {letter}: {len(r)} moves, none succeeded")
        continue
    on = [x["motor_on_s"] for x in ok]
    done = [x["settled_s"] for x in ok]
    print(f"  {letter}: {len(ok)}/{len(r)} ok   motor-on median {statistics.median(on):.2f} max {max(on):.2f}"
          f"   settled median {statistics.median(done):.2f} max {max(done):.2f}")
print(f"Saved {csv_name}")
controller.getCommunication().closeCommunication()  # no STOP/ZERO: loops stay closed
time.sleep(0.3)
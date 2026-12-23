"""Back-and-forth move soak with timing, through the vendor library.

Pushes no settings and does no reset: it runs on whatever the controller holds.
Every axis is moved except those in DISABLED_AXES, whose entries in POSES are
skipped (e.g. setting "C" for an empty third channel will ignore its POSES 
position and will also not move or test that stage).
The moved axes must already be referenced (reference them as usual first).
Uses the repo's Xeryon.py and config/ folder, wherever it is run from:

    python3 move_soak.py [cycles] [echo] [port]
    python3 move_soak.py 30                     # COM_PORT below, ECHO unchanged
    python3 move_soak.py 30 0                   # set ECHO=0 for this run (not saved)
    python3 move_soak.py 30 - /dev/<devname...> # another port

`echo`  0 or 1 sets ECHO for this run only (not saved); - leaves it as is.
`port`  the controller's device path; default COM_PORT.

The Xeryon library is used as-committed. Ctrl-C stops early and still prints the 
summary. Results also go to move_soak_echo<E>_<time>.csv.

NOTE: Make sure to update the SETTINGS_FILENAME and COM_PORT for your desired system!
"""
import csv
import os
import statistics
import sys
import time

# Use the repo's own library (Xeryon.py, one folder up) and its config folder
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_DIR)
from Xeryon import Xeryon, Stage  # pylint: disable=wrong-import-position

#COM_PORT = "/dev/serial/by-id/usb-Xeryon_XD-C_2423430353435110F0FF-if00"
COM_PORT = "/dev/ttyACM0"
SETTINGS_FILENAME = os.path.join(REPO_DIR, "config", "settings_FEI_XD24494_20261217.txt")  # read for PTO2 etc.; not sent
# Each pose is applied one axis at a time, in the order listed (as in your manual tests).
POSES = [[("B", -19.9), ("C", 3.1), ("A", 0.1)],
         [("A", 0), ("B", -20), ("C", 3)]]
DISABLED_AXES = ""       # axes to leave alone, e.g. "C" if the third channel is disconnected
MIN_STEP_MM = 0.005       # each axis's two positions must differ by at least this
STOP_SPACING_S = 0.2     # B and C can drop commands or replies sent back-to-back
START_TIMEOUT_S = 2.0    # the motor must come on within this
SETTLE_TIMEOUT_S = 15.0  # the move must finish within this
FAULT_BITS = {2: "thermal 1", 3: "thermal 2", 16: "error limit",
              18: "safety timeout", 21: "position fail"}

cycles = int(sys.argv[1]) if len(sys.argv) > 1 else 30
echo = sys.argv[2] if len(sys.argv) > 2 and sys.argv[2] != "-" else None
port = sys.argv[3] if len(sys.argv) > 3 else COM_PORT

disabled = set(DISABLED_AXES or "")
if not disabled <= set("ABC"):
    raise ValueError(f"DISABLED_AXES must only hold A, B or C, got {DISABLED_AXES!r}")
MOVE_AXES = sorted(set("ABC") - disabled)  # axes that are soaked
missing = set(MOVE_AXES) - {letter for pose in POSES for letter, _ in pose}
if missing:
    raise ValueError(f"POSES has no positions for axis {', '.join(sorted(missing))}; "
                     "add them, or list the axis in DISABLED_AXES")
for letter in MOVE_AXES:
    # A target within tolerance of where the axis already is never turns the
    # motor on, which this script counts as a failed move.
    first, second = (dict(pose).get(letter) for pose in POSES)
    if first is None or second is None or abs(first - second) < MIN_STEP_MM:
        raise ValueError(f"axis {letter} needs a position in both POSES, at least "
                         f"{MIN_STEP_MM} mm apart (got {first} and {second})")
POSES = [[(letter, mm) for letter, mm in pose if letter not in disabled] for pose in POSES]

print(f"Port: {port}")
controller = Xeryon(COM_port=port, baudrate=115200)
# Add all three axes even if some aren't soaked: the library hands lines from an
# axis it doesn't know to A, which would corrupt A's status.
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
    for letter in MOVE_AXES:
        axes[letter].sendCommand("STOP=0")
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
for letter in sorted(disabled):
    print(f"{letter}: disabled/ignored, not commanded.")
print(f"Soaking axes: {', '.join(MOVE_AXES)}"
      + (f"   (ignored: {', '.join(sorted(disabled))})" if disabled else ""))
if not all(axes[letter].isEncoderValid() for letter in MOVE_AXES):
    print("Not all soaked axes are referenced. Reference them first, then rerun.")
    controller.getCommunication().closeCommunication()
    sys.exit(1)

stamp = time.strftime("%Y%m%d_%H%M%S")
csv_name = f"move_soak_echo{echo_now}_{stamp}.csv"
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

print(f"\n-- Summary (ECHO={echo_now}), times in s: motor-on / settled --")
for letter in MOVE_AXES:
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

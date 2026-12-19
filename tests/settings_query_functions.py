"""Query-only checks for the Xeryon controller, for use inside SimpleUSBTester.py.

Load at the >>> prompt with:  
    exec(open("settings_query_functions.py").read())
Uses SimpleUSBTester's globals: controller, time, SETTINGS_FILENAME.
Everything here sends only "TAG=?" queries (plus a brief INFO change in
check_stage_type, which is restored). Nothing is set or saved.
"""
import collections
import Xeryon as Xeryon_HISPEC  # for NOT_SETTING_COMMANDS

raw_lines = collections.deque(maxlen=5000)  # (time, line) for every line received


def install_raw_tap():
    """Keep a copy of every complete line the controller sends, before the
    library parses and filters it."""
    comm = controller.getCommunication()
    if getattr(comm, "_tapped", False):
        return
    orig_read_lines = comm._readLines

    def tap_read_lines(max_lines):
        lines = orig_read_lines(max_lines)
        now = time.monotonic()
        for line in lines:
            raw_lines.append((now, line.rstrip()))
        return lines

    comm._readLines = tap_read_lines
    comm._tapped = True
    print("Raw-line tap installed.")


def show_raw(seconds=60, hide=("EPOS", "STAT", "DPOS", "TIME")):
    """Print every non-stream line received in the last `seconds`, exactly as sent."""
    t_min = time.monotonic() - seconds
    for t, line in list(raw_lines):
        if t >= t_min and not any(h in line for h in hide):
            print(f"{t - t_min:7.2f}  {line}")


def query_value(axis, tag, timeout=1.0, spacing=0.3):
    """Ask the controller for one value on one axis ("TAG=?").
    Returns the reply as a string, or None if no reply came within timeout.
    Waits at least `spacing` s in total, so queries never arrive back to back."""
    store = axis.axis_data if tag in Xeryon_HISPEC.NOT_SETTING_COMMANDS else axis.settings
    old = store.pop(tag, None)
    t0 = time.monotonic()
    axis.sendCommand(f"{tag}=?")
    while store.get(tag) is None and time.monotonic() - t0 < timeout:
        time.sleep(0.01)
    val = store.get(tag)
    if val is None and old is not None:
        store[tag] = old  # no reply: keep the library's cached value
    time.sleep(max(0.0, spacing - (time.monotonic() - t0)))
    return val


def check_identity():
    """Print the connected controller's serial number and firmware version."""
    a = controller.getAllAxis()[0]  # controller-level replies come back on the first axis
    print(f"SRNO = {query_value(a, 'SRNO')}   SOFT = {query_value(a, 'SOFT')}")


def check_stage_type(wait=1.5):
    """Read each axis's stage type/resolution from the INFO=1 stream (the MODEL line),
    then restore INFO. The library expects XLS3=5 for these stages."""
    prefixes = ("XLS", "XLA", "XVP", "XRT")
    axes = sorted(controller.getAllAxis(), key=lambda a: a.getLetter())

    def found(a):
        return {k: v for d in (a.axis_data, a.settings) for k, v in d.items() if k.startswith(prefixes)}

    for a in axes:
        for k in list(found(a)):
            a.axis_data.pop(k, None)
            a.settings.pop(k, None)
    old_info = query_value(axes[0], "INFO") or "4"
    comm = controller.getCommunication()
    comm.sendCommand("INFO=1")
    time.sleep(wait)
    comm.sendCommand(f"INFO={old_info}")
    time.sleep(0.3)
    print(f"-- Stage type (INFO restored to {old_info}) --")
    for a in axes:
        print(f"\t{a.getLetter()}: controller reports {found(a) or 'nothing'}; "
              f"library expects {a.stage.encoderResolutionCommand}")


def check_settings(filename=None, tags=None, spacing=0.3):
    """Compare every axis setting the library would push from the settings file
    (exactly what sendSettings() sends) with what the controller holds now.
    Sends only "TAG=?" queries: nothing is changed or saved. ~0.3 s per query (~1 min)."""
    filename = filename or SETTINGS_FILENAME
    axes = sorted(controller.getAllAxis(), key=lambda a: a.getLetter())
    for a in axes:
        a.settings.clear()  # so readSettings leaves exactly what sendSettings() would send
    controller.readSettings(filename)  # file values in controller units; sends nothing
    file_vals = {(a.getLetter(), t): v for a in axes for t, v in a.settings.items()}
    if tags is None:
        tags = list(dict.fromkeys(t for a in axes for t in a.settings))
    npt = set()
    with open(filename) as fh:
        for line in fh:
            body, _, comment = line.partition("%")
            if "=" in body and "NPT" in comment:
                npt.add(body.split("=")[0].split(":")[-1].strip())

    def show(v):
        return "--" if v is None else str(v).strip()

    def same(x, y):
        try:
            return float(x) == float(y)
        except (TypeError, ValueError):
            return show(x) == show(y)

    print(f"-- Settings: controller vs {filename}   (* = differs, -- = no value) --")
    print(f"{'':6s}" + "".join(f"{a.getLetter() + ': ctrl / file':>26s}" for a in axes))
    diffs = []
    for t in tags:
        cells = []
        for a in axes:
            f = file_vals.get((a.getLetter(), t))
            c = query_value(a, t, spacing=spacing)
            differs = c is not None and f is not None and not same(c, f)
            if differs:
                diffs.append(f"{a.getLetter()}:{t}  controller={show(c)}  file={show(f)}")
            cells.append(f"{show(c) + ' / ' + show(f) + (' *' if differs else ''):>26s}")
        print(f"{t + ('+' if t in npt else ''):6s}" + "".join(cells))
    m = controller.master_settings
    print("File's unprefixed (controller-level) values: "
          + ", ".join(f"{k}={show(v)}" for k, v in m.items()))
    if npt:
        print("+ = marked NPT in the file. The Windows GUI skips these, but this library sends them too.")
    print(f"{len(diffs)} difference(s)" + "".join(f"\n\t{d}" for d in diffs))


print("Loaded: install_raw_tap, check_identity, check_stage_type, check_settings, show_raw")
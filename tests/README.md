# Tests and hardware scripts

`test_xeryon_controller.py` is the unit test suite (no hardware). The other files are scripts
for checking an XD-M-3 controller directly over USB, outside the daemon.

Before using a hardware script: stop the daemon (only one program may use the port), use the
controller's `/dev/<devname...>` path, and run from this folder. The scripts use the repo's
`Xeryon.py` and `config/` folder. The full settings procedure is in
`../Xeryon_XD-M-3_setup_procedure.md`.

Make sure to update the COM_PORT and SETTINGS_FILENAME values in the scripts where relevant
to match your desired device.

| File | What it does | Basic use |
| --- | --- | --- |
| `test_xeryon_controller.py` | Unit tests for `xeryon_controller.py` against a fake port | `pytest tests` (from the repo root) |
| `SimpleUSBTester.py` | Connects through `Xeryon.py` and leaves you at a Python prompt. Set `COM_PORT`, `SETTINGS_FILENAME`, the axes and `DO_RESET, SEND_SETTINGS` at the top. | `python3 -i SimpleUSBTester.py`, then `exit()` |
| `settings_query_functions.py` | Query-only checks, loaded inside `SimpleUSBTester.py`. `check_settings()` compares the controller with the settings file. | `exec(open("settings_query_functions.py").read())`, then `check_identity(); check_settings()` |
| `move_soak.py` | Repeated small moves, timing each one; stops at the first failed move. Axes must be referenced. Set `COM_PORT`, `POSES`, and, for an empty channel, `DISABLED_AXES` at the top. | `python3 move_soak.py 100` |
| `live_feed.py` | Live view of each axis (position, target, status, loop state) with timed moves; does not use the library. | `python3 live_feed.py <devname>`, type `B -19.9` to move, `q` or Ctrl-C to quit |
| `reply_count.py` | Sends a command N times and counts replies and wrong echoes; does not use the library. | `python3 reply_count.py <devname> 115200 B:SYNC=? 30 0.2` |
| `term_sim.py` | Raw terminal showing every line the controller sends. | `python3 term_sim.py <devname> 115200` |

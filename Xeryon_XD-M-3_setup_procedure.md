# Setup Procedure: flashing settings to the Xeryon XD-M-3 controllers

Dec 17, 2026

## Overview

The Xeryon XD-M-3 controllers can have unreliable communications depending on the settings used and saved into their startup presets. **If you do not set POLI and ECHO as shown in this procedure, the Xeryon stages will not behave reliably!** For example, POLI values that are too low cause the controller to fail to receive messages correctly, and to send broken messages back to the computer. This can lead to clipped STAT values, such that the controller incorrectly reports thermal protection or limit errors.

In this procedure, we flash a new set of settings that have been proven to give reliable communications over USB. **More generally, this procedure shows how new settings can be flashed and saved to the controller.** For example, if you want to update the control parameters for a stage (PTOL, FREQ, TOUT, etc.), you can follow this same procedure, changing your desired settings instead of the POLI and ECHO ones.

A key benefit to this procedure is that it **only relies on Python** to update the settings, whereas previous procedures, even those provided by Xeryon, relied on using their Windows GUIs.

NOTE: we had previously tried to run the XD-M-3 controllers over RS232 but after some more testing, we discovered that the only way to get reasonably-reliable comms over RS232 was to set very large POLI values that made it so the stages had to be run very slowly (>0.5 seconds for a move request to even register and be confirmed by the controller). Even then, some commands sent to the controller would be clipped at times. This would, for example, cause a stage to go to encoder position 40 instead 400000, meaning physical positions could end up incorrect.

## Settings that change

In this document, we will be updating the comms settings to ensure the controllers communicate well over USB. You can update other settings similarly, but here is a list of which ones this procedure changes and why.

Make sure to use the the unit’s own known-good settings file as the starting point, and update only your desired settings in that file.

| Setting | Lines in the file | New value | Why |
| --- | --- | --- | --- |
| POLI | unprefixed POLI, A:POLI, B:POLI, C:POLI | 30 | Tells controller to provide a status every 30 ms. This is fast enough to have the motor-on flag be seen in \~0.05–0.1 s. POLI<20 caused corrupted communications. POLI=20 also worked but gained nothing and left less margin. |
| ECHO | A:ECHO | 1 | Without this, B and C will not reply to queries directly, you’ll only see the values in their INFO stream. |
| INFO | B:INFO, C:INFO | 2 | Testing showed that B and C cannot be changed from INFO=2; so in this procedure we update the value in the vendor-supplied settings file to match this and avoid confusion. |

## Before you start

Make sure you know the following things for the unit you will be updating:

- Serial Number
  - (printed on the front of the controller and also reported by the unit using the SRNO=? command). Example - `24494` for the red FAM unit.
- USB devname.
  - Example - `/dev/ttyACM0`. Make sure you know the devname for your specific unit, since the host machine has multiple connected Xeryons.
- PDU outlet for your unit.
  - You will need to power cycle it a few times in the procedure. \
Example - `hspower.fei2.state2` for the red FAM unit.

Make sure you have access to the following files:

- The HISPEC low-level Xeryon library. This should be the one that connects directly to the device via USB, not through the daemon. In this procedure, it is called `Xeryon.py`.
- The current settings file for the given unit.\
Example - `settings_FEI_XD24494_20261217.txt`
- The testing scripts and files:
  - `SimpleUSBTester.py`
  - `settings_query_functions.py`
  - `move_soak.py`
  - `reply_count.py`
  - `live_feed.py` (optional, for a live terminal dashboard of the controller).

## Step 1: Make the settings file

1. Copy the unit’s known-good file to a new dated name, for example `settings_<unit>_<YYYYMMDD>.txt`.
2. Make the edits for the settings you want to change. \
In this procedure: all POLI lines to 30, `A:ECHO=1`, `B:INFO=2`, `C:INFO=2`.

## Step 2: Record what is in flash now

This records the previous startup settings, in case you ever need to roll back.

1. Power cycle the unit so that it has the startup settings.
2. In `SimpleUSBTester.py` set:
   1. `DO_RESET, SEND_SETTINGS = False, False`
   2. `COM_PORT = <your devname>`
   3. `SETTINGS_FILENAME = <your settings file>`
3. Run `python3 -i SimpleUSBTester.py` and at the prompt:

   ```python
   exec(open("settings_query_functions.py").read())
   install_raw_tap(); check_identity(); check_settings(); show_raw(10)
   ```
4. Check:
   - SRNO is this unit’s.
   - PHAS (all three axes) and A:ENBL always differ, but aside from those, only your changes should appear. Note anything else that differs; in that case, the previously-saved startup settings did not match the known-good file. If that’s the case, decide which values you want to change or keep.
   - Optional - Garbled or broken lines in `show_raw` means there is a comms problem, so you’ll want to make sure your commands are being sent and received correctly at each step.
5. Close the connection and exit the python session: `exit()`. (An atexit handler takes care of disconnecting from the controller cleanly).

## Step 3: Push the file and check it

1. In `SimpleUSBTester.py` set:
   1. `DO_RESET, SEND_SETTINGS = True, True`
2. Run `python3 -i SimpleUSBTester.py`. Since SEND\_SETTINGS was true this time, it flashed the new values to the controller:

   ```python
   exec(open("settings_query_functions.py").read())
   check_identity(); check_settings()
   ```
3. Ideally: only A:ENBL differs and any PHAS changes, if present, can be ignored.\
NOTE: The push sends B and C settings back to back, so some may be dropped. If a B or C value differs, resend just that one and check again. \
For example, to update the POLI values for B and C explicitly:

   ```python
   comm = controller.getCommunication()
   for cmd in ["B:POLI=30", "C:POLI=30"]:
       comm.sendCommand(cmd); time.sleep(0.5)
   check_settings()
   ```
4. Repeat Step 3 until check\_settings only reports differences that don’t matter (like A:ENBL and PHAS).
5. Do not exit the python session, we will keep using it in Step 4.

## Step 4: Quick move check before saving

This guards against saving settings that cause poor behavior. Note that a longer test is done in Step 8 with move\_soak, so this is just a short test.

1. In the Step 3 session, reference each axis in your usual order and make one small move each. For example, for the redFAM in Dec 2026, I did the following shown below. Note - do not try to reference or move a disconnected axis:

   ```python
   yAxis.findIndex(direction=0); yAxis.setDPOS(-0.5)
   # for the redFAM: the zAxis must be homed in the positive (1) direction
   zAxis.findIndex(direction=1); zAxis.setDPOS(3)
   # for the redFAM: the xAxis should only be homed when Z > -6
   xAxis.findIndex(direction=1); xAxis.setDPOS(-20)
   check_reference(); check_positions()
   ```

   Each move should log a line like `Axis B: DPOS: -20 mm and EPOS: -20.000035 mm`. Use positions that suit this unit.
2. `exit()`.

## Step 5: Save to flash

1. In `SimpleUSBTester.py` set (so that we don’t change the loaded settings):
   1. `DO_RESET, SEND_SETTINGS = False, False`
2. Run `python3 -i SimpleUSBTester.py`. Check that all settings are still good:

   ```python
   exec(open("settings_query_functions.py").read())
   check_identity(); check_settings()
   ```

   This should match what you had when you completed Step 3.
3. Save:

   ```python
   comm = controller.getCommunication()
   for cmd in ["SAVE=0", "B:SAVE=0", "C:SAVE=0"]:
       comm.sendCommand(cmd); time.sleep(0.5)
   exit()
   ```

## Step 6: Confirm the flash after a power cycle

1. Power cycle.
2. Run `python3 -i SimpleUSBTester.py` with `False, False` (like before):

   ```python
   exec(open("settings_query_functions.py").read())
   install_raw_tap(); check_identity(); check_settings(); show_raw(10)
   ```
3. Check:
   - Only PHAS (all three axes) and A:ENBL differ.
   - Your desired settings should appear for all stages. In this procedure, POLI now reads 30 on A, B and C, and ECHO reads 1 on A.
   - The raw lines are clean.
4. If something you tried to change does not change, you can repeat Step 3 and 5.
5. Reference all three axes (skip any empty channels though) and make one small move each, as in Step 4. Then `exit()`.

## Step 7: Communication checks (for POLI updates specifically)

This step checks that the communications are clean and reliable; you only really need to check them if you changed comms settings, like POLI.

Here we talk to the controller directly, without the library. The checks take about 3 minutes to run. They confirm that B and C answer through A and that the 0.1 s spacing limit holds on this unit. In a terminal, in the folder with reply\_count, run:

```bash
P=<this units devname>; R=115200
val() { for ax in A B C; do python3 reply_count.py $P $R $ax:SYNC=? 50 1 | grep -v "=12345678"; done
  for ax in B C; do python3 reply_count.py $P $R $ax:STPS=1 30 1 | grep -E "WRONG|replies"; done; }
bsync() { for sp in "$@"; do echo "== B $sp s"; python3 reply_count.py $P $R B:SYNC=? 30 $sp | grep -v "=12345678"; done; }
csync() { for sp in "$@"; do echo "== C $sp s"; python3 reply_count.py $P $R C:SYNC=? 30 $sp | grep -v "=12345678"; done; }
rung() { val; bsync $S; csync $S; python3 reply_count.py $P $R B:SYNC=?,C:SYNC=? 30 $M | grep -v "=12345678"; }

# Rung Test
export JITTER=0.1; S="0.2 0.3"; M=0.15
rung

# Spacing Test
export JITTER=0; S="0 0.05 0.1 0.15"
bsync $S; csync $S
```

Pass Conditions:

- For the `rung` check: every test gets all its replies, with 0 wrong echoes.
- Spacing test: 0.1 s and 0.15 s get 30/30 on B and C. Dropped replies are expected at 0 s and 0.05 s spacing.

Example Result for `rung` with POLI=30:

```text
50/50 replies, 0 wrong echoes
last reply +0.01 s after last send
50/50 replies, 0 wrong echoes
last reply +0.07 s after last send
50/50 replies, 0 wrong echoes
last reply +0.08 s after last send
30/30 replies, 0 wrong echoes
30/30 replies, 0 wrong echoes
== B 0.2 s
30/30 replies, 0 wrong echoes
last reply +0.07 s after last send
== B 0.3 s
30/30 replies, 0 wrong echoes
last reply +0.06 s after last send
== C 0.2 s
30/30 replies, 0 wrong echoes
last reply +0.08 s after last send
== C 0.3 s
30/30 replies, 0 wrong echoes
last reply +0.07 s after last send
B:SYNC=?       30/30 replies, 0 wrong echoes
C:SYNC=?       30/30 replies, 0 wrong echoes
last reply +0.08 s after last send
```

Example Result for the spacing test with POLI=30. Note that only the 0.1 s cases give full replies every time:

```text
== B 0 s
1/30 replies, 0 wrong echoes
last reply +0.11 s after last send
== B 0.05 s
17/30 replies, 0 wrong echoes
last reply +0.06 s after last send
== B 0.1 s
30/30 replies, 0 wrong echoes
last reply +0.06 s after last send
== B 0.15 s
30/30 replies, 0 wrong echoes
last reply +0.05 s after last send
== C 0 s
1/30 replies, 0 wrong echoes
last reply +0.09 s after last send
== C 0.05 s
20/30 replies, 0 wrong echoes
last reply +0.07 s after last send
== C 0.1 s
30/30 replies, 0 wrong echoes
last reply +0.06 s after last send
== C 0.15 s
30/30 replies, 0 wrong echoes
last reply +0.09 s after last send
```

Optional:

`python3 live_feed.py <devname>` shows each axis’s position, target and status without the full data stream, and times moves typed as `B -19.9` (mm). The status bar at the very top also shows if there were any “bad lines” as well as how saturated the data line is. If you run it for a few minutes, it should show 0 bad lines and ideally <70% line usage.\
NOTE: if you have a disconnected axis, you can enter `nojump C` (or any axis) into the prompt to disable EPOS jump warnings that can fill the stream.

## Step 8: (Optional) Long soak

The soak runs 3600 cycles of six small moves (21,600 moves total). This takes about 3.2 hours for the preset example. The axes must still be referenced from Step 6.
1. In `move_soak.py` set:
   1. `COM_PORT = <your devname>`
   2. `SETTINGS_FILENAME = <your settings file>`
   3. `POSES` to match valid positions for your unit
   4. If you have a channel with no stage connected, include that channel in `DISABLED_AXES` (ex: `DISABLED_AXES = "C"` if the third channel is disconnected). Otherwise, `DISABLED_AXES = ""` if all channels have a connected stage.
2. `python3 move_soak.py 3600`

The script automatically sends STOP to all enabled axes and exits if a move fails, so as long as the `POSES` are valid and safe positions to move to, it should be okay to run this on its own. A move is considered to have failed if the motor does not come on within 2 s, if a fault bit appears while it moves (thermal, error limit, safety timeout, position fail), or if it does not settle within 15 s at its target (within PTO2).

Pass Condition: \
Every move OK on every axis and reasonable settling times. Note that settling times depend on the poses. Here is an example of a passing final result from a lengthy scan:

```bash
-- Summary (ECHO=1), times in s: motor-on / settled --
  A: 7200/7200 ok   motor-on median 0.06 max 0.08   settled median 0.75 max 0.90
  B: 7200/7200 ok   motor-on median 0.07 max 0.10   settled median 0.59 max 1.12
  C: 7200/7200 ok   motor-on median 0.07 max 0.10   settled median 0.40 max 0.52
Saved move_soak_echo1_20261221_170126.csv
```

## If something goes wrong

| Symptom | Likely cause | What to do |
| --- | --- | --- |
| Unexpected difference reported by check\_settings() after a settings push | A dropped or damaged write. Remember that full settings pushes are not paced by the library. | Do not save. Push again following Step 3's tips. If it persists, compare with the Step 2 pre-flash record to see if the setting is relevant. |
| B or C settings back at their original value after a power cycle | That axis was not saved | Push the settings, then send `B:SAVE=0` or `C:SAVE=0` alone, power cycle, check. |
| B and C do not answer queries | A:ECHO is 0 | Check A:ECHO in the file and in `check_settings()` or via an A:ECHO=? query directly to the stage |
| Wrong SRNO | Wrong devname | Check that you have the right devname for your desired unit |
| Garbled or broken lines | A:POLI=1 saved, or two programs on the port | Push the file (including POLI=30); close other programs. |
| No data at all (0 B/s in `live_feed.py`), SRNO None, even though the device shows in lsusb | USB cable may be plugged into a non-master board's port on the controller | Make sure you are plugged into the "Master USB" port |

To roll back settings, push the unit’s original known-good file (Step 3 with that file), check it, and save it (Step 5). The Step 2 log shows what the flash held before.

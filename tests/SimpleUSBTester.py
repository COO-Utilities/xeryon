"""
Basic script for setting up a python terminal for 
direct USB control of a Xeryon controller

Run as: 
    python3 -i SimpleUSBTester.py

This will leave you with a python >>> prompt where you can communicate with 
an instantiated and connected xeryon controller and axes, and you have some
helper functions (like check_reference, check_*...)

Type "exit()" to kill the python session; an atexit handler will clean up
the stage connection for you.

NOTE: Make sure to update the SETTINGS_FILENAME and COM_PORT for your desired system!
"""
import atexit
import logging
import os
import sys
import time
# Use the repo's own library (Xeryon.py, one folder up) and its config folder
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_DIR)
from Xeryon import Xeryon, Stage  # pylint: disable=wrong-import-position

logging.basicConfig(level=logging.INFO, format="%(message)s")

SETTINGS_FILENAME = os.path.join(REPO_DIR, "config", "settings_FEI_XD24494_20261217.txt")
#COM_PORT = "/dev/serial/by-id/usb-Xeryon_XD-C_2423430353435110F0FF-if00"
COM_PORT = "/dev/ttyACM0"

DO_RESET, SEND_SETTINGS = False, False

# Setup controller and axis objects
controller = Xeryon(COM_port = COM_PORT, baudrate = 115200)
# (letters are defined in the settings_default.txt file)
yAxis = controller.addAxis(Stage.XLS_5_3N, "A")
xAxis = controller.addAxis(Stage.XLS_5_3N, "B")
zAxis = controller.addAxis(Stage.XLS_5_3N, "C")
# Helpful letter-to-axis mapping for printing
LETTER_MAP = {"A":"Y", "B":"X", "C":"Z"}
ordered_axis_list = [xAxis, yAxis, zAxis]

def closer(controller):
    print('Sending stopMovements...')
    for ind in range(3):
        controller.stopMovements()
        time.sleep(0.1)
    print('  ... Sent')
    controller.stop()
    print()

# Connect to xeryon controller
print(f"Chosen Settings: Reset = {DO_RESET}, Send Settings = {SEND_SETTINGS}, Settings Filename = {SETTINGS_FILENAME}")
print(f"** Connecting to controller")
controller.start(external_settings_default = SETTINGS_FILENAME, do_reset=DO_RESET, send_settings=SEND_SETTINGS)
atexit.register(closer, controller)
time.sleep(5)
print(f"** Connected to: {COM_PORT}")

# Check Reference state
def check_reference():
    print('-- Reference States -- ')
    for axis in ordered_axis_list:
        axis_letter = axis.getLetter()
        axis_dir    = LETTER_MAP[axis_letter]
        # Check reference state
        resp = axis.isEncoderValid()
        print(f"\t{axis_dir} axis (letter {axis_letter}) is{' NOT' if not resp else ''} referenced")
check_reference()

# Check Positions
def check_positions():
    print('-- Positions -- ')
    for axis in ordered_axis_list:
        axis_letter = axis.getLetter()
        axis_dir    = LETTER_MAP[axis_letter]
        # Check positions
        dpos = axis.getDPOS()
        epos = axis.getEPOS()
        print(f"\t{axis_dir} axis (letter {axis_letter}): DPOS = {dpos:10.6f} mm | EPOS = {epos:10.6f} mm")
check_positions()

# Function for checking if stages are moving
def check_moving():
    print('-- IsMoving -- ')
    for axis in ordered_axis_list:
        axis_letter = axis.getLetter()
        axis_dir    = LETTER_MAP[axis_letter]
        # Check moving flag
        resp = axis.isMotorOn()
        print(f"\t{axis_dir} axis (letter {axis_letter}) is{' NOT' if not resp else ''} moving")

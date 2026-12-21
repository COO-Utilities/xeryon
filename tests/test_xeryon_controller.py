"""Tests for XeryonController, against a fake controller port."""

import threading
import time
from collections import deque

import pytest
import serial

from xeryon import Stage, Units, XeryonController
from xeryon.xeryon_controller import _status_word, resolve_stage, resolve_units

# 5 nm encoder resolution: 1 mm is 200000 encoder units
ENCODER_UNITS_PER_MM = 200_000

# Bit 8 (encoder valid), bit 10 (position reached); the motor is off once settled
STAT_IDLE_REFERENCED = (1 << 8) | (1 << 10)

# Bit 5 (motor on), bit 9 (searching index)
STAT_SEARCHING_INDEX = (1 << 5) | (1 << 9)

# Bit 10 (position reached): idle, encoder not valid
STAT_IDLE_UNREFERENCED = 1 << 10

POLL_PERIOD_S = 0.01

SETTINGS = """
POLI=97

A:LLIM=-25
A:HLIM=25
A:SSPD=5
B:LLIM=-12.5
B:HLIM=12.5
B:SSPD=5
"""


class FakePort:
    """Stand-in for the controller's port, replaying a fixed status.

    ``stat=None`` reports positions but never a status word. ``replies``
    maps a tag to the value the fake answers a "TAG=?" query with. Clearing
    ``write_gate`` holds every write until it is set again. With
    ``index_search=(seconds, final_stat)``, an INDX command makes the fake
    report a running index search for that long, then ``final_stat``.
    """

    def __init__(self, letters, stat=STAT_IDLE_REFERENCED, epos=0, silent=False,
                 replies=None, index_search=None):
        self.is_open = True
        self.written = []
        self.stat = stat
        self.silent = silent
        self.replies = dict(replies or {})
        self.index_search = index_search
        self._search_ends = None
        self.write_gate = threading.Event()
        self.write_gate.set()
        self._letters = list(letters)
        self._epos = {letter: epos for letter in self._letters}
        self._dpos = {}
        self._pending = deque()
        self._next_round = 0.0
        self._lock = threading.Lock()

    @property
    def in_waiting(self):
        """Return the bytes available, generating a status round when due.

        Paced like a real port, whose read timeout is what keeps the
        library's communication thread from spinning flat out.
        """
        with self._lock:
            now = time.monotonic()
            if self._search_ends is not None and now >= self._search_ends:
                self.stat = self.index_search[1]
                self._search_ends = None
            due = now >= self._next_round
            if not self._pending and not self.silent and due:
                self._next_round = time.monotonic() + POLL_PERIOD_S
                for letter in self._letters:
                    self._pending.append(f"{letter}:EPOS={self._epos[letter]}\n")
                    if letter in self._dpos:
                        self._pending.append(f"{letter}:DPOS={self._dpos[letter]}\n")
                    if self.stat is not None:
                        self._pending.append(f"{letter}:STAT={self.stat}\n")
            pending = sum(len(line) for line in self._pending)
        if not pending:
            time.sleep(POLL_PERIOD_S / 4)
        return pending

    def write(self, data):
        """Record a command and apply the ones the fake understands."""
        self.write_gate.wait()
        command = data.decode().strip()
        with self._lock:
            self.written.append(command)
            letter, _, body = command.partition(":")
            tag, _, value = body.partition("=")
            if tag == "DPOS" and letter in self._epos:
                self._epos[letter] = int(value)
                self._dpos[letter] = int(value)
            if tag == "INDX" and self.index_search is not None:
                self.stat = STAT_SEARCHING_INDEX
                self._search_ends = time.monotonic() + self.index_search[0]
            if value == "?" and tag in self.replies:
                self._pending.append(f"{letter}:{tag}={self.replies[tag]}\n")
        return len(data)

    def readline(self):
        """Return the next queued line from the controller."""
        with self._lock:
            return self._pending.popleft().encode() if self._pending else b""

    def read(self, size=1):
        """Return whole queued lines from the controller, up to ``size`` bytes."""
        with self._lock:
            data = bytearray()
            while self._pending and len(data) + len(self._pending[0]) <= size:
                data += self._pending.popleft().encode()
            return bytes(data)

    def commands(self, tag):
        """Return every command written for the given tag."""
        with self._lock:
            return [c for c in self.written if c.partition(":")[2].startswith(f"{tag}=")
                    or c.startswith(f"{tag}=")]

    def flush(self):
        """Accept the serial API; nothing is buffered."""

    def reset_input_buffer(self):
        """Accept the serial API; drop anything queued."""
        with self._lock:
            self._pending.clear()

    def reset_output_buffer(self):
        """Accept the serial API; nothing is buffered."""

    def close(self):
        """Close the port."""
        self.is_open = False


@pytest.fixture(name="settings_file")
def settings_file_fixture(tmp_path):
    """Write a two-axis settings file and return its path."""
    path = tmp_path / "settings.txt"
    path.write_text(SETTINGS, encoding="utf-8")
    return str(path)


@pytest.fixture(name="connect")
def connect_fixture(monkeypatch, settings_file):
    """Return a factory connecting a controller to a FakePort.

    ``axes`` lists (letter, units) pairs; ``settings`` replaces the
    contents of the settings file.
    """
    created = []

    def _connect(port=None, axes=(("A", "mm"), ("B", "mm")), settings=None,
                 **kwargs):
        letters = "".join(letter for letter, _ in axes)
        port = port if port is not None else FakePort(letters)
        monkeypatch.setattr(serial, "serial_for_url", lambda *args, **kwargs: port)
        if settings is not None:
            with open(settings_file, "w", encoding="utf-8") as f:
                f.write(settings)
        controller = XeryonController(settings_file=settings_file, log=False)
        for letter, units in axes:
            controller.add_axis(letter, Stage.XLS_5_3N, units=units)
        created.append(controller)
        controller.connect(host="127.0.0.1", port=10001, **kwargs)
        return controller, port

    yield _connect

    for controller in created:
        controller.disconnect()


def test_connect_reports_connected(connect):
    controller, _ = connect()
    assert controller.is_connected()
    assert controller.letters == ["A", "B"]


def test_connect_without_reset_sends_no_reset(connect):
    _, port = connect()
    assert port.commands("RSET") == []


def test_connect_with_reset_sends_reset(connect):
    _, port = connect(do_reset=True)
    assert port.commands("RSET") == ["A:RSET=0", "B:RSET=0"]


def test_connect_without_send_settings_leaves_controller_alone(connect):
    _, port = connect()
    # The queries start() sends are fine; pushing a value from the file is not
    assert port.commands("SSPD") == ["A:SSPD=?", "B:SSPD=?"]


def test_connect_refuses_to_push_settings_over_tcp(connect):
    with pytest.raises(ValueError, match="does not work over the terminal server"):
        connect(send_settings=True)


def test_connect_enables_the_amplifiers(connect):
    _, port = connect()
    assert port.commands("ENBL") == ["A:ENBL=1", "B:ENBL=1"]


def test_connect_raises_when_the_controller_is_silent(monkeypatch, settings_file):
    port = FakePort("AB", silent=True)
    monkeypatch.setattr(serial, "serial_for_url", lambda *args, **kwargs: port)
    controller = XeryonController(settings_file=settings_file, log=False)
    controller.add_axis("A", Stage.XLS_5_3N)
    controller.add_axis("B", Stage.XLS_5_3N)

    with pytest.raises(ConnectionError):
        controller.connect(host="127.0.0.1", port=10001, data_timeout=0.2)
    assert not controller.is_connected()


def test_get_pos_converts_to_millimeters(connect):
    controller, _ = connect(port=FakePort("AB", epos=2 * ENCODER_UNITS_PER_MM))
    assert controller.get_pos("A") == pytest.approx(2.0)


def test_set_pos_commands_encoder_units(connect):
    controller, port = connect()
    controller.set_pos(-1.5, "B")
    assert controller.flush_commands()
    assert f"B:DPOS={-1.5 * ENCODER_UNITS_PER_MM:.0f}" in port.written


def test_home_starts_an_index_search(connect):
    controller, port = connect()
    controller.home("A")
    assert controller.flush_commands()
    assert "A:INDX=1" in port.written


def test_home_searches_in_the_given_direction(connect):
    controller, port = connect()
    controller.home("A", direction=0)
    assert controller.flush_commands()
    assert "A:INDX=0" in port.written


def test_home_rejects_an_unknown_direction(connect):
    controller, _ = connect()
    with pytest.raises(ValueError):
        controller.home("A", direction=2)


def test_stop_without_a_letter_halts_every_axis(connect):
    controller, port = connect()
    controller.stop()
    assert controller.flush_commands()
    assert port.commands("STOP") == ["A:STOP=0", "B:STOP=0"]


def test_status_reflects_the_status_word(connect):
    controller, _ = connect()
    assert controller.is_homed("A")
    assert not controller.is_moving("A")
    assert not controller.is_loop_closed("A")
    assert controller.get_last_error("A") == ""


def test_moving_while_the_motor_drives_an_unreached_position(connect):
    # Motor on, encoder valid, position not reached
    controller, _ = connect(port=FakePort("AB", stat=(1 << 5) | (1 << 8)))
    assert controller.is_moving("A")


def test_last_error_names_the_active_faults(connect):
    # Bit 12 (encoder error) and bit 16 (error limit)
    controller, _ = connect(port=FakePort("AB", stat=(1 << 12) | (1 << 16)))
    assert controller.get_last_error("A") == "encoder error, error limit"


def test_limits_come_back_in_millimeters(connect):
    controller, _ = connect()
    assert controller.get_limits() == {"A": (-25.0, 25.0), "B": (-12.5, 12.5)}


def test_disconnect_halts_without_zeroing(connect):
    controller, port = connect()
    controller.disconnect()
    assert port.commands("STOP") == ["A:STOP=0", "B:STOP=0"]
    assert port.commands("ZERO") == []
    assert not controller.is_connected()


def test_unknown_axis_is_rejected(connect):
    controller, _ = connect()
    with pytest.raises(ValueError, match="unknown axis"):
        controller.get_pos("Z")


def test_connect_requires_one_transport(settings_file):
    controller = XeryonController(settings_file=settings_file, log=False)
    controller.add_axis("A", Stage.XLS_5_3N)
    with pytest.raises(ValueError, match="either host and port"):
        controller.connect()


def test_connect_requires_an_axis(settings_file):
    controller = XeryonController(settings_file=settings_file, log=False)
    with pytest.raises(RuntimeError, match="no axes configured"):
        controller.connect(host="127.0.0.1", port=10001)


@pytest.mark.parametrize("value,expected", [
    ("XLS_5_3N", Stage.XLS_5_3N),
    ("XLS3=5", Stage.XLS_5_3N),
    (Stage.XLS_1_3N, Stage.XLS_1_3N),
])
def test_resolve_stage_accepts_names_and_commands(value, expected):
    assert resolve_stage(value) is expected


def test_resolve_stage_rejects_the_unknown():
    with pytest.raises(ValueError, match="unknown stage"):
        resolve_stage("XLS_5_9000")


def test_resolve_units_accepts_names():
    assert resolve_units("mm") is Units.mm
    with pytest.raises(ValueError, match="unknown units"):
        resolve_units("furlongs")


# -- axis configuration ------------------------------------------------------

def test_add_axis_uppercases_the_letter_and_keeps_the_order(settings_file):
    controller = XeryonController(settings_file=settings_file, log=False)
    controller.add_axis("b", Stage.XLS_5_3N)
    controller.add_axis("a", Stage.XLS_5_3N)
    assert controller.letters == ["B", "A"]


def test_add_axis_rejects_a_duplicate_letter(settings_file):
    controller = XeryonController(settings_file=settings_file, log=False)
    controller.add_axis("A", Stage.XLS_5_3N)
    with pytest.raises(ValueError, match="already configured"):
        controller.add_axis("a", Stage.XLS_5_3N)


def test_add_axis_is_refused_while_connected(connect):
    controller, _ = connect()
    with pytest.raises(RuntimeError, match="while connected"):
        controller.add_axis("C", Stage.XLS_5_3N)


# -- connecting and disconnecting --------------------------------------------

def test_connect_requires_a_port_with_a_host(settings_file):
    controller = XeryonController(settings_file=settings_file, log=False)
    controller.add_axis("A", Stage.XLS_5_3N)
    with pytest.raises(ValueError, match="host given without port"):
        controller.connect(host="127.0.0.1")


def test_connect_twice_keeps_the_first_connection(connect):
    controller, _ = connect()
    first = controller._controller  # pylint: disable=protected-access
    controller.connect(host="127.0.0.1", port=10001)
    assert controller._controller is first  # pylint: disable=protected-access


def test_connect_with_no_data_timeout_skips_the_check(connect):
    controller, _ = connect(port=FakePort("AB", silent=True), data_timeout=0)
    assert controller.is_connected()


def test_connect_raises_when_the_controller_sends_no_status(connect):
    with pytest.raises(ConnectionError, match="no position or status"):
        connect(port=FakePort("AB", stat=None), data_timeout=0.2)


def test_disconnect_twice_is_harmless(connect):
    controller, _ = connect()
    controller.disconnect()
    controller.disconnect()
    assert not controller.is_connected()


def test_disconnect_before_connecting_is_harmless(settings_file):
    controller = XeryonController(settings_file=settings_file, log=False)
    controller.disconnect()
    assert not controller.is_connected()


def test_is_connected_notices_a_closed_port(connect):
    controller, port = connect()
    port.close()
    assert not controller.is_connected()


# -- calls that need a connection or a letter --------------------------------

@pytest.mark.parametrize("call", [
    lambda c: c.get_pos("A"),
    lambda c: c.set_pos(1.0, "A"),
    lambda c: c.stop(),
    lambda c: c.get_limits(),
    lambda c: c.flush_commands(),
    lambda c: c._send_command("POLI=97"),  # pylint: disable=protected-access
])
def test_calls_before_connecting_raise(settings_file, call):
    controller = XeryonController(settings_file=settings_file, log=False)
    controller.add_axis("A", Stage.XLS_5_3N)
    with pytest.raises(RuntimeError, match="not connected"):
        call(controller)


def test_a_letter_is_required_with_several_axes(connect):
    controller, _ = connect()
    with pytest.raises(ValueError, match=r"2 axes; name one of \['A', 'B'\]"):
        controller.get_pos()


def test_a_letter_is_optional_with_one_axis(connect):
    controller, _ = connect(port=FakePort("A", epos=ENCODER_UNITS_PER_MM),
                            axes=(("A", "mm"),))
    assert controller.get_pos() == pytest.approx(1.0)


def test_letters_are_case_insensitive(connect):
    controller, _ = connect(port=FakePort("AB", epos=ENCODER_UNITS_PER_MM))
    assert controller.get_pos("a") == pytest.approx(1.0)


# -- motion ------------------------------------------------------------------

def test_blocking_set_pos_waits_for_the_position(connect):
    controller, _ = connect()
    assert controller.set_pos(0.5, "A", blocking=True)
    assert controller.get_pos("A") == pytest.approx(0.5)


def test_blocking_home_returns_once_the_encoder_is_valid(connect):
    controller, port = connect()
    assert controller.home("A", blocking=True)
    assert "A:INDX=1" in port.written


def test_blocking_home_searches_in_the_given_direction(connect):
    controller, port = connect()
    assert controller.home("A", blocking=True, direction=0)
    assert "A:INDX=0" in port.written


def test_blocking_home_waits_out_the_index_search(connect):
    port = FakePort("AB", stat=STAT_IDLE_UNREFERENCED,
                    index_search=(0.3, STAT_IDLE_REFERENCED))
    controller, _ = connect(port=port)
    assert not controller.is_homed("A")
    started = time.monotonic()
    assert controller.home("A", blocking=True)
    assert time.monotonic() - started >= 0.3
    assert controller.is_homed("A")


def test_blocking_home_fails_when_the_search_ends_without_the_index(connect):
    port = FakePort("AB", stat=STAT_IDLE_UNREFERENCED,
                    index_search=(0.3, STAT_IDLE_UNREFERENCED))
    controller, _ = connect(port=port)
    assert not controller.home("A", blocking=True)
    assert not controller.is_homed("A")


def test_stop_with_a_letter_halts_only_that_axis(connect):
    controller, port = connect()
    controller.stop("B")
    assert controller.flush_commands()
    assert port.commands("STOP") == ["B:STOP=0"]


def test_positions_are_none_before_the_controller_reports_them(connect):
    controller, _ = connect(port=FakePort("AB", silent=True), data_timeout=0)
    assert controller.get_pos("A") is None
    assert controller.get_target_pos("A") is None


def test_target_pos_is_none_until_a_position_is_commanded(connect):
    controller, _ = connect()
    assert controller.get_pos("A") == pytest.approx(0.0)
    assert controller.get_target_pos("A") is None


def test_target_pos_reports_the_commanded_position(connect):
    controller, _ = connect()
    controller.set_pos(1.25, "A")
    assert controller.flush_commands()
    deadline = time.monotonic() + 1.0
    while controller.get_target_pos("A") != pytest.approx(1.25):
        assert time.monotonic() < deadline, "DPOS never came back"
        time.sleep(POLL_PERIOD_S)


@pytest.mark.parametrize("enable,command", [(True, "A:ENBL=1"), (False, "A:ENBL=0")])
def test_close_loop_sends_enbl(connect, enable, command):
    controller, port = connect()
    sent_on_connect = len(port.commands("ENBL"))
    assert controller.close_loop("A", enable=enable)
    assert controller.flush_commands()
    assert port.commands("ENBL")[sent_on_connect:] == [command]


# -- status ------------------------------------------------------------------

def test_loop_closed_reads_the_closed_loop_bit(connect):
    controller, _ = connect(port=FakePort("AB", stat=STAT_IDLE_REFERENCED | (1 << 6)))
    assert controller.is_loop_closed("A")


def test_not_homed_without_a_valid_encoder(connect):
    controller, _ = connect(port=FakePort("AB", stat=1 << 10))
    assert not controller.is_homed("A")


def test_not_moving_with_the_motor_off(connect):
    # Encoder valid, motor off, position not reached: parked with the loop open
    controller, _ = connect(port=FakePort("AB", stat=1 << 8))
    assert not controller.is_moving("A")


def test_status_before_any_status_word_arrives(connect):
    controller, _ = connect(port=FakePort("AB", silent=True), data_timeout=0)
    assert not controller.is_moving("A")
    assert not controller.is_homed("A")
    assert not controller.is_loop_closed("A")
    assert controller.get_last_error("A") == "no status received from the controller"


def test_get_units_names_the_axis_units(connect):
    controller, _ = connect(axes=(("A", "mm"), ("B", "mu")))
    assert controller.get_units("A") == "mm"
    assert controller.get_units("B") == "mu"


# -- limits ------------------------------------------------------------------

def test_limits_follow_each_axis_units(connect):
    controller, _ = connect(axes=(("A", "mm"), ("B", "mu")))
    assert controller.get_limits() == {"A": (-25.0, 25.0), "B": (-12500.0, 12500.0)}


def test_limits_are_none_without_them_in_the_settings(connect):
    controller, _ = connect(settings="POLI=97\n")
    assert controller.get_limits() is None


# -- raw commands and data ---------------------------------------------------

def test_request_asks_the_controller_for_a_tag(connect):
    controller, port = connect()
    controller.request("SRNO", "A")
    assert controller.flush_commands()
    assert "A:SRNO=?" in port.written


def test_get_data_returns_what_the_controller_reported(connect):
    controller, _ = connect(port=FakePort("AB", replies={"SRNO": "12345"}))
    controller.request("SRNO", "A")
    deadline = time.monotonic() + 1.0
    while controller.get_data("SRNO", "A") != "12345":
        assert time.monotonic() < deadline, "SRNO never came back"
        time.sleep(POLL_PERIOD_S)


def test_get_data_falls_back_to_the_settings(connect):
    controller, _ = connect()
    assert controller.get_data("LLIM", "A") is not None
    assert controller.get_data("NOPE", "A") is None


def test_send_command_without_a_letter_goes_to_the_controller(connect):
    controller, port = connect()
    assert controller._send_command("POLI=97")  # pylint: disable=protected-access
    assert controller.flush_commands()
    assert "POLI=97" in port.written


def test_send_command_with_a_letter_goes_to_that_axis(connect):
    controller, port = connect()
    assert controller._send_command("STOP=0", "B")  # pylint: disable=protected-access
    assert controller.flush_commands()
    assert port.commands("STOP") == ["B:STOP=0"]


def test_flush_commands_times_out_while_writes_are_held(connect):
    controller, port = connect()
    port.write_gate.clear()
    try:
        # The thread takes ten commands at a time; the rest stay queued
        for _ in range(12):
            controller.stop("A")
        assert not controller.flush_commands(timeout=0.1)
    finally:
        port.write_gate.set()
    assert controller.flush_commands()


# -- helpers -----------------------------------------------------------------

def test_resolve_stage_ignores_surrounding_whitespace():
    assert resolve_stage("  XLS_5_3N ") is Stage.XLS_5_3N
    assert resolve_stage("XLS3 = 5") is Stage.XLS_5_3N


def test_resolve_units_passes_a_member_through():
    assert resolve_units(Units.mu) is Units.mu


def test_resolve_units_rejects_the_unknown():
    with pytest.raises(ValueError, match="unknown units"):
        resolve_units("parsecs")


@pytest.mark.parametrize("cached,expected", [(0, None), (None, None), ("1312", "1312")])
def test_status_word_ignores_the_seeded_zero(cached, expected):
    class FakeAxis:  # pylint: disable=too-few-public-methods
        def getData(self, _tag):  # pylint: disable=invalid-name
            return cached
    assert _status_word(FakeAxis()) == expected

import queue
import time

import pytest

import hondaecu.worker as worker_mod
from hondaecu.config import DEFAULTS
from hondaecu.eculib import ECUSTATE, checksum8bitHonda
from hondaecu.sim import SIM_PASSWORD, SimulatedAdapter, SimulatedECU

FAST = dict(DEFAULTS, retries="1", timeout="0.05", kline_timeout="0.02")


class Events:

    def __init__(self):
        self.q = queue.Queue()
        self.seen = []

    def __call__(self, event, value):
        self.q.put((event, value))

    def wait_for(self, event, pred=lambda v: True, timeout=30):
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                e, v = self.q.get(timeout=0.1)
            except queue.Empty:
                continue
            self.seen.append((e, v))
            if e == event and pred(v):
                return v
        raise AssertionError("timed out waiting for %s; saw %s" % (event, sorted({e for e, _ in self.seen})))


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    real_sleep = time.sleep
    monkeypatch.setattr(worker_mod.time, "sleep", lambda s: real_sleep(min(s, 0.001)))


@pytest.fixture
def setup(tmp_path):
    sim = SimulatedECU(rom_size=0x800)
    events = Events()
    w = worker_mod.KlineWorker(events, FAST)
    w.set_device(lambda **kw: SimulatedAdapter(sim, **kw))
    w.start()
    yield sim, w, events
    w.stop()
    w.join(5)
    assert not w.is_alive()


def test_idle_reports_ecu_info(setup):
    sim, w, ev = setup
    ev.wait_for("state", lambda v: v == ECUSTATE.OK)
    assert ev.wait_for("ecmid", lambda v: len(v) == 5) == b"\x01\x00\x2b\x01\x01"
    assert ev.wait_for("flashcount", lambda v: v >= 0) == 3
    dtc = ev.wait_for("dtc")
    assert dtc["0x74"] == ["07-01"] and sorted(dtc["0x73"]) == ["07-01", "21-02"]
    ev.wait_for("data", lambda v: v[0] == 0x11)


def test_clear_codes(setup):
    sim, w, ev = setup
    ev.wait_for("dtccount", lambda v: v == 3)
    w.request_clear_codes()
    ev.wait_for("dtccount", lambda v: v == 0)


def test_settings_apply_while_connected(setup):
    sim, w, ev = setup
    ev.wait_for("state", lambda v: v == ECUSTATE.OK)
    w.apply_settings(dict(FAST, retries="2", kline_testbytes="3"))
    deadline = time.time() + 5
    while time.time() < deadline and w.ecu.dev.retries != 2:
        time.sleep(0.01)
    assert w.ecu.dev.retries == 2 and w.ecu.dev.kline_testbytes == 3


def _secure(sim, w, ev):
    ev.wait_for("state", lambda v: v == ECUSTATE.OK)
    w.request_password(SIM_PASSWORD)
    sim.set_power(False)
    ev.wait_for("state", lambda v: v == ECUSTATE.OFF)
    sim.set_power(True)
    assert ev.wait_for("password") is True
    ev.wait_for("state", lambda v: v == ECUSTATE.SECURE)


def test_password_and_read_flash(setup, tmp_path):
    sim, w, ev = setup
    _secure(sim, w, ev)
    out = tmp_path / "dump.bin"
    w.request_read_flash(str(out), 0)
    assert ev.wait_for("read.result") == "good"
    assert out.read_bytes() == bytes(sim.rom)


def test_eeprom_roundtrip(setup, tmp_path):
    sim, w, ev = setup
    _secure(sim, w, ev)
    original = bytes(sim.eeprom)
    out = tmp_path / "eeprom.bin"
    w.request_eeprom("read", str(out))
    assert ev.wait_for("read_eeprom.result") == "good"
    assert out.read_bytes() == original  # mirrored 512 -> 256 bytes

    new = bytes(range(256))
    w.request_eeprom("write", new)
    assert ev.wait_for("write_eeprom.result") == "good"
    assert bytes(sim.eeprom) == new

    w.request_eeprom("format", 1)
    assert ev.wait_for("format_eeprom.result") == "good"
    assert bytes(sim.eeprom) == b"\xff" * 256


def test_write_flash(setup):
    sim, w, ev = setup
    ev.wait_for("state", lambda v: v == ECUSTATE.OK)
    image = bytearray(range(256)) * 8
    image[-8] = 0
    image[-8] = checksum8bitHonda(image)
    w.request_write_flash(image, 0)
    ev.wait_for("busy", lambda v: v is True)
    assert ev.wait_for("write.result") == "good"
    ev.wait_for("state", lambda v: v == ECUSTATE.OK)
    ev.wait_for("busy", lambda v: v is False)
    assert bytes(sim.rom) == bytes(image)
    assert sim.flashcount == 4


def test_adapter_error_recovers(setup):
    sim, w, ev = setup
    ev.wait_for("state", lambda v: v == ECUSTATE.OK)
    from pyftdi.ftdi import FtdiError

    orig = SimulatedAdapter._write
    calls = {"n": 0}

    def flaky(self, data):
        calls["n"] += 1
        if calls["n"] == 1:
            raise FtdiError("UsbError: [Errno 19] No such device (it may have been disconnected)")
        return orig(self, data)

    SimulatedAdapter._write = flaky
    try:
        ev.wait_for("adapter.error")
        ev.wait_for("adapter.open", timeout=10)
        ev.wait_for("state", lambda v: v == ECUSTATE.OK)
    finally:
        SimulatedAdapter._write = orig


def test_transient_usb_error_is_retried(setup):
    sim, w, ev = setup
    ev.wait_for("state", lambda v: v == ECUSTATE.OK)
    from pyftdi.ftdi import FtdiError

    orig = SimulatedAdapter._write
    calls = {"n": 0}

    def flaky(self, data):
        calls["n"] += 1
        if calls["n"] in (3, 4):
            raise FtdiError("UsbError: [Errno 5] Input/Output Error")
        return orig(self, data)

    SimulatedAdapter._write = flaky
    try:
        ev.wait_for("dtc")
        assert not any(e == "adapter.error" for e, _ in ev.seen)
    finally:
        SimulatedAdapter._write = orig


def test_flash_image_problem():
    problem = worker_mod.flash_image_problem
    assert problem(bytes(256), 0) is None
    assert problem(bytes(0x100000), 0) is None
    assert "empty" in problem(b"", 0)
    assert "multiple of 0x10" in problem(bytes(256), 8)
    assert "multiple of 128" in problem(bytes(200), 0)
    assert "past 0x100000" in problem(bytes(256), 0x100000 - 128)
    assert "checksum" in problem(b"\x01" + bytes(255), 0)


def test_unwritable_image_is_rejected_before_erase(setup):
    sim, w, ev = setup
    ev.wait_for("state", lambda v: v == ECUSTATE.OK)
    rom = bytes(sim.rom)
    w.request_write_flash(bytes(200), 0)
    assert ev.wait_for("write.result").startswith("not written")
    ev.wait_for("busy", lambda v: v is False)
    assert bytes(sim.rom) == rom and sim.mode == "normal"


def test_adapter_lost_mid_write_is_reported(setup):
    sim, w, ev = setup
    ev.wait_for("state", lambda v: v == ECUSTATE.OK)
    from pyftdi.ftdi import FtdiError

    orig = SimulatedAdapter._write

    def unplugged_during_write(self, data):
        if bytes(data[:1]) == b"\x7e" and bytes(data[2:4]) == b"\x01\x06":
            raise FtdiError("UsbError: [Errno 19] No such device (it may have been disconnected)")
        return orig(self, data)

    image = bytearray(256)
    SimulatedAdapter._write = unplugged_during_write
    try:
        w.request_write_flash(image, 0)
        assert ev.wait_for("write.result").startswith("failed:")
        ev.wait_for("busy", lambda v: v is False)
        ev.wait_for("adapter.error")
    finally:
        SimulatedAdapter._write = orig

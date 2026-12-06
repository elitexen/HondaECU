"""Drive the real main window against the simulated ECU."""

import os
import time

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

import hondaecu.worker as worker_mod  # noqa: E402
from hondaecu.config import Config  # noqa: E402
from hondaecu.eculib import ECUSTATE, checksum8bitHonda  # noqa: E402
from hondaecu.sim import SimulatedECU  # noqa: E402
from hondaecu.ui.mainwindow import MainWindow  # noqa: E402
from hondaecu.usbmon import AdapterInfo, SimulatedMonitor  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def messages(monkeypatch):
    seen = []

    def record(kind, answer=None):
        def f(parent, title, text, *a, **kw):
            seen.append((kind, title, text))
            return answer
        return f

    monkeypatch.setattr(QMessageBox, "information", record("info"))
    monkeypatch.setattr(QMessageBox, "warning", record("warning", QMessageBox.Yes))
    monkeypatch.setattr(QMessageBox, "question", record("question", QMessageBox.Yes))
    return seen


@pytest.fixture
def window(app, tmp_path, monkeypatch, messages):
    real_sleep = time.sleep
    monkeypatch.setattr(worker_mod.time, "sleep", lambda s: real_sleep(min(s, 0.001)))
    sim = SimulatedECU(rom_size=0x800)
    w = MainWindow(Config(str(tmp_path / "cfg.ini")), lambda cb: SimulatedMonitor(cb, sim), simulator=sim)
    w.show()
    w.sim = sim
    yield w
    w.close()


def pump(app, until, timeout=30):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if until():
            return
        time.sleep(0.005)
    raise AssertionError("condition not met in time")


def test_connects_and_shows_ecu(app, window):
    pump(app, lambda: window.state == ECUSTATE.OK)
    pump(app, lambda: window.modell.text().startswith("CBR 1000 RR"))
    assert window.pnl.text() == "38770-MEL-D21"
    assert window.securebutton.isEnabled()
    dtc = window.pages[3]
    pump(app, lambda: dtc.table.rowCount() == 2)
    assert window.dtccountl.text() == "DTCs: 2"


def test_security_access_then_read_flash(app, window, tmp_path, messages):
    pump(app, lambda: window.state == ECUSTATE.OK)
    pw = window.passwordd
    pw.start()
    pw.on_ok()
    assert pw.instruction.text() == "Turn OFF the ECU"
    window.sim.set_power(False)
    pump(app, lambda: pw.instruction.text() == "Turn ON the ECU")
    window.sim.set_power(True)
    pump(app, lambda: window.state == ECUSTATE.SECURE)
    assert not pw.isVisible()

    page = window.pages[0]
    out = tmp_path / "dump.bin"
    page.picker.set_path(str(out))
    page.validate_file()
    assert page.gobutton.isEnabled(), page.hint.text()
    page.on_go()
    assert not page.gobutton.isEnabled()
    pump(app, lambda: any(m[1] == "Read complete" for m in messages))
    assert out.read_bytes() == bytes(window.sim.rom)
    pump(app, lambda: page.gobutton.isEnabled())


def test_write_flash(app, window, tmp_path, messages, monkeypatch):
    pump(app, lambda: window.state == ECUSTATE.OK)
    image = bytearray(range(256)) * 8
    image[-8] = 0
    path = tmp_path / "tune.bin"
    path.write_bytes(image)

    page = window.pages[0]
    page.write_radio.setChecked(True)
    page.picker.set_path(str(path))
    page.validate_file()
    assert not page.gobutton.isEnabled()     # checksum is bad until fixed
    page.fixchecksum.setChecked(True)
    page.checksum.setText("0x7f8")
    page.validate_file()
    assert page.gobutton.isEnabled(), page.hint.text()
    assert "changed from 0x00" in page.fileinfo.text()
    pump(app, lambda: page.ecmid)       # the ECM ID arrives just after the OK state
    assert "CBR 1000 RR" in page.connected_ecu()

    monkeypatch.setattr(page, "confirm_write", lambda offset: True)
    page.on_go()
    pump(app, lambda: window.busy)
    assert not window.adapters.isEnabled() and not page.gobutton.isEnabled()
    pump(app, lambda: any(m[1] == "Write complete" for m in messages))
    pump(app, lambda: not window.busy and window.state == ECUSTATE.OK)
    assert checksum8bitHonda(window.sim.rom) == 0 and window.sim.rom[:256] == bytes(range(256))


def test_unwritable_image_is_refused(app, window, tmp_path):
    pump(app, lambda: window.state == ECUSTATE.OK)
    path = tmp_path / "odd.bin"
    path.write_bytes(bytes(200))
    page = window.pages[0]
    page.write_radio.setChecked(True)
    page.picker.set_path(str(path))
    page.validate_file()
    assert not page.gobutton.isEnabled()
    assert "multiple of 128" in page.hint.text()


def test_data_page_shows_vfr_tables(app, window):
    page = window.pages[2]
    page.on_event("data", (0x16, 28, bytes.fromhex("711605c8190c0000234f040405774ea43b6f4bffff890002b89822c5")))
    page.on_event("data", (0xD1, 8, bytes.fromhex("71d1060001000000")))
    page.on_event("data", (0xD0, 22, bytes.fromhex("71d08700000000737200000000000000000000000027")))
    rows = page.main_group.rows
    assert page.main_group.title() == "Table 0x16"
    assert rows["Engine speed"][1].text() == "1480" and rows["Throttle grip"][1].isVisibleTo(page)
    assert not rows["IACV command"][1].isVisibleTo(page)
    assert page.switch_group.rows["Gear"][1].text() == "1" and page.switch_group.isEnabled()
    assert not page.d0_group.isEnabled()          # D0 isn't decoded on ride-by-wire ECUs


def test_adapter_problem_banner(app, window):
    window.on_devices([AdapterInfo("1", "FTDI (no access)", problem="Permission denied.")])
    assert window.banner.isVisibleTo(window)
    assert "Permission denied" in window.bannertext.text()
    window.on_devices([])
    assert "No FTDI adapter" in window.bannertext.text()

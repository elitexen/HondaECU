import pytest

from hondaecu.eculib import (
    ECUSTATE,
    HondaECU,
    checksum8bitHonda,
    do_validation,
    format_message,
    format_read,
)
from hondaecu.sim import SIM_ECMID, SIM_PASSWORD, SimulatedAdapter, SimulatedECU


@pytest.fixture
def sim():
    return SimulatedECU(rom_size=0x400)


@pytest.fixture
def ecu(sim):
    return HondaECU(SimulatedAdapter(sim, retries=1, timeout=0.05, kline_timeout=0.02))


def test_checksum_roundtrip():
    msg, ml, dl = format_message([0x72], [0x71, 0x00])
    assert msg == [0x72, 0x05, 0x71, 0x00, msg[-1]]
    assert checksum8bitHonda(msg) == 0


def test_format_read_is_honda_byte_order():
    assert format_read(0x123456) == [0x12, 0x56, 0x34]


def test_validation_fixes_checksum():
    data = bytearray(range(16))
    ok, status, fixed = do_validation(bytearray(data), 16)
    assert status == "bad"
    ok, status, fixed = do_validation(bytearray(data), 16, 8)
    assert ok and status == "fixed" and checksum8bitHonda(fixed) == 0


def test_detect_states(sim, ecu):
    assert ecu.detect_ecu_state() == ECUSTATE.OK
    sim.set_power(False)
    assert ecu.detect_ecu_state() == ECUSTATE.OFF
    sim.set_power(True)
    sim.mode = "secure"
    assert ecu.detect_ecu_state() == ECUSTATE.SECURE
    sim.mode = "flash"
    assert ecu.detect_ecu_state() == ECUSTATE.FLASH
    sim.mode = "recover_new"
    assert ecu.detect_ecu_state() == ECUSTATE.RECOVER_NEW


def test_detect_restores_retries(ecu):
    ecu.detect_ecu_state()
    assert ecu.dev.retries == 1


def test_send_command_parses_reply(ecu):
    info = ecu.send_command([0x72], [0x71, 0x00])
    assert info is not None
    rmtype, rml, rdata, rdl = info
    assert rmtype == b"\x02"
    assert bytes(rdata[2:7]) == SIM_ECMID
    assert rdl == len(rdata)


def test_no_reply_is_bounded(sim, ecu):
    sim.set_power(False)
    assert ecu.send_command([0x72], [0x71, 0x00]) is None
    assert ecu.dev.stats["retries"] == 2


def test_probe_tables(ecu):
    tables = ecu.probe_tables()
    assert set(tables) == {0x11, 0x20, 0x21, 0xD0}


def test_secure_flash_and_eeprom_reads(sim, ecu):
    sim.mode = "secure"
    ok, data = ecu.pgmfi_read_flash_bytes(0x10, 12)
    assert ok and bytes(data) == bytes(sim.rom[0x10:0x1C])
    ok, word = ecu.pgmfi_read_eeprom_word(3)
    assert ok and bytes(word) == bytes(sim.eeprom[6:8])
    assert ecu.pgmfi_write_eeprom_word(3, b"\xab\xcd")[0]
    assert sim.eeprom[6:8] == b"\xab\xcd"


def test_password_enters_secure_mode(sim, ecu):
    ecu.send_command([0x27], [0xE0] + SIM_PASSWORD[:7])
    ecu.send_command([0x27], [0xE0] + SIM_PASSWORD[7:])
    assert ecu.detect_ecu_state() == ECUSTATE.SECURE


def test_validation_does_not_report_unchanged_checksum_as_fixed():
    data = bytearray(range(16))
    data[8] = 0
    data[8] = checksum8bitHonda(data)
    ok, status, out = do_validation(bytearray(data), 16, 8)
    assert ok and status == "good" and out == data


def test_stale_bytes_do_not_shift_the_reply(ecu):
    # e.g. a reply that only arrived after its attempt had timed out
    ecu.dev.rx += bytes([0x02, 0x05, 0x71, 0x00, 0x88])
    info = ecu.send_command([0x72], [0x71, 0x00])
    assert info is not None and bytes(info[2][2:7]) == SIM_ECMID
    assert ecu.dev.stats["retries"] == 0


def test_bytes_after_the_reply_frame_are_ignored(sim, ecu, monkeypatch):
    handle = sim.handle
    monkeypatch.setattr(sim, "handle", lambda raw: handle(raw) + b"\x55\xaa")
    info = ecu.send_command([0x72], [0x71, 0x00])
    assert info is not None and bytes(info[2][2:7]) == SIM_ECMID
    assert ecu.dev.stats["retries"] == 0

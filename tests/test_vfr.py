"""VFR1200F support, checked against frames captured from a 2010 VFR1200F
(ECM ID 01 00 aa 05 01, calibration MGEA30H) and readings taken at the bike."""

import pytest

pytest.importorskip("PySide6")

from hondaecu.ecmids import ECM_IDs, lookup  # noqa: E402
from hondaecu.ui.datapage import MAIN, decode_main, decode_switches  # noqa: E402

VFR_ECMID = b"\x01\x00\xaa\x05\x01"

# rdata of table 0x16 replies (71 16 + 26 data bytes)
ENGINE_OFF = "71160000190c00002450050507a43ba9399565ffff81000000802926"
GRIP_WOT_ENGINE_OFF = "71160000e16d9c97c8d4a6a6d3a43ba63a9566ffff80000000802926"
IDLE = "711605c8190c0000234f040405774ea43b6f4bffff890002b89822c5"
BLIP_PEAK = "7116111724110807285309090b3c6a91435739ffff8c00022ec81c70"


def main_values(raw):
    data = decode_main(0x16, bytes.fromhex(raw)[2:])
    return {name: data[idx] for name, (_, idx) in MAIN.items() if idx < len(data) and data[idx] is not None}


def test_vfr_ecmid_is_known():
    assert lookup(VFR_ECMID) == ("VFR 1200 F (2010)", "38770-MGE-773")
    assert ECM_IDs[VFR_ECMID]["checksum"] == "0x7FFF8"


def test_engine_off_matches_garage_readings():
    v = main_values(ENGINE_OFF)
    assert v["Engine speed"] == 0
    assert v["ECT sensor"] == 19 and v["IAT sensor"] == 17       # cold engine, dash air 16 C
    assert v["MAP sensor"] == 1010                               # atmospheric
    assert v["Battery voltage"] == 12.9
    assert v["Injector duration"] == 0 and v["Ignition advance"] == 0
    assert v["Throttle grip"] == 0


def test_idle_matches_tach():
    v = main_values(IDLE)
    assert v["Engine speed"] == 1480                             # tach read ~1500
    assert v["ECT sensor"] == 38 and v["MAP sensor"] == 750
    assert v["Battery voltage"] == 13.7                          # meter read 14.44 at the terminals
    assert v["Injector duration"] == 2.82 and v["Ignition advance"] == 12.0


def test_blip_peak():
    v = main_values(BLIP_PEAK)
    assert v["Engine speed"] == 4375
    assert v["Ignition advance"] == 36.0 and v["MAP sensor"] == 570


def test_full_grip_with_engine_off():
    v = main_values(GRIP_WOT_ENGINE_OFF)
    assert v["Throttle grip"] == 97.5
    assert v["TPS sensor"] > 100                                 # valve opens fully at the grip stop


@pytest.mark.parametrize("raw, expected", [
    ("070020000000", ["N", "on", "no"]),      # neutral, clutch out, stand down
    ("050020000000", ["N", "on", "yes"]),     # clutch in (or side stand up)
    ("060001000000", ["1", "off", "no"]),     # 1st gear
])
def test_switches(raw, expected):
    assert decode_switches(bytes.fromhex(raw)) == expected

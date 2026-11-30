"""A simulated ECU behind a simulated FTDI adapter.

Used by the test-suite and by `hondaecu --simulate` to exercise the real
protocol code, worker thread and GUI without a motorcycle on the bench. It
emulates the raw byte stream an FTDI adapter would produce, including the
K-line echo and the two modem status bytes at the start of every USB packet.
"""

import math
import random
import struct
import threading
import time

from pyftdi.ftdi import Ftdi

from .eculib import KlineMixin, checksum8bit, checksum8bitHonda

SIM_ECMID = b"\x01\x00\x2b\x01\x01"   # CBR 1000 RR 2006-2007, 38770-MEL-D21
SIM_PASSWORD = list(b"HelloHowAreYou")
STATUS = b"\x31\x60"


def _message(mtype, data):
    msg = list(mtype) + [len(mtype) + len(data) + 2] + list(data)
    return bytes(msg + [checksum8bitHonda(msg)])


class SimulatedECU:

    def __init__(self, rom_size=0x40000, dtcs=(("07-01", True, True), ("21-02", False, True))):
        self.lock = threading.RLock()
        self.powered = True
        self.mode = "normal"            # normal | secure | flash | recover_new
        rng = random.Random(1234)
        rom = bytearray(rng.getrandbits(8) for _ in range(rom_size))
        rom[-8] = 0
        rom[-8] = checksum8bitHonda(rom)
        self.rom = rom
        self.rom_valid = True
        self.eeprom = bytearray(rng.getrandbits(8) for _ in range(256))
        self.flashcount = 3
        self.dtcs = list(dtcs)
        self.password_parts = []
        self.erase_polls = 0
        self.write_status = 0x00
        self.written = {}
        self.started = time.time()

    # Controls used by the GUI "Simulator" menu
    def set_power(self, on):
        with self.lock:
            if on and not self.powered:
                self.mode = "normal" if self.rom_valid else "recover_new"
                self.password_parts = []
            self.powered = on

    # ------------------------------------------------------------------ frames

    def handle(self, raw):
        """Return the ECU reply bytes for one message, or b"" for no reply."""
        with self.lock:
            if not self.powered or len(raw) < 3:
                return b""
            ml = 3 if raw[0] == 0x82 else 1
            if len(raw) != raw[ml] or checksum8bitHonda(raw[:-1]) != raw[-1]:
                return b""
            mtype = list(raw[:ml])
            data = list(raw[ml + 1:-1])
            handler = getattr(self, "_mode_" + self.mode)
            reply = handler(mtype, data)
            if reply is None:
                return b""
            if ml == 3:
                rtype = [mtype[0] | 0x10, mtype[1] | 0x10, mtype[2]]
            else:
                rtype = [mtype[0] & 0x0F]
            return _message(rtype, reply)

    def _tables(self, t):
        e = time.time() - self.started
        rpm = int(1350 + 400 * math.sin(e / 2))
        if t == 0x00:
            return [0x71, 0x00] + list(SIM_ECMID) + [0x00] * 8
        if t == 0x11:
            d = struct.pack(">H12BHBBH", rpm, 40, 16 + int(8 * math.sin(e)), 90, 125, 160, 62, 110, 35, 0, 0, 138, 0,
                            int(0xFFFF * 2.4 / 265.5), 64 + int(10 * math.sin(e)), 12, int(0xFFFF * 0.25))
            return [0x71, t] + list(d)
        if t in (0x20, 0x21):
            return [0x71, t, 100 + int(60 * math.sin(e * 3 + t)), 128, 200]
        if t == 0xD0:
            return [0x71, t] + list(struct.pack(">7Bb6B", 0, 0, 0, 0, 0, 120, 125, -3, 80, 82, 40, 0, 0, 0))
        return [0x71, t]

    def _dtc_page(self, t, page):
        current = t == 0x74
        codes = [c for c, cur, past in self.dtcs if (cur if current else past)]
        chunk = codes[(page - 1) * 3:page * 3]
        out = [t, page, len(chunk)]
        for i in range(3):
            if i < len(chunk):
                a, b = chunk[i].split("-")
                out += [int(a), int(b)]
            else:
                out += [0, 0]
        return out

    def _mode_normal(self, mtype, data):
        m = mtype[0]
        if m == 0xFE:
            return [data[0]] if data else []
        if m == 0x72 and len(data) == 2:
            if data[0] == 0x71:
                return self._tables(data[1])
            if data[0] in (0x73, 0x74):
                return self._dtc_page(data[0], data[1])
            if data == [0x60, 0x03]:
                self.dtcs = []
                return [0x60, 0x00]
            if data[0] == 0x00:
                return data
            return None
        if m == 0x7D and data[:2] == [0x01, 0x01]:
            return [0x01, 0x01, 0x03, 0x00, self.flashcount]
        if m == 0x7D and data[:2] == [0x01, 0x03]:
            self.mode = "flash"
            return data[:2]
        if m == 0x7D:
            return data[:2]
        if m == 0x27 and data and data[0] == 0xE0:
            self.password_parts.append(data[1:])
            if len(self.password_parts) == 2:
                if self.password_parts[0] + self.password_parts[1] == SIM_PASSWORD:
                    self.mode = "secure"
                self.password_parts = []
            return [0xE0]
        return None

    def _mode_secure(self, mtype, data):
        if len(mtype) != 3:
            return None
        cmd = mtype[2]
        if cmd == 0x00:
            loc = (data[0] << 16) | (data[2] << 8) | data[1]
            size = data[3]
            if loc + size > len(self.rom):
                return None
            return list(self.rom[loc:loc + size])
        if cmd == 0x10:
            loc = (data[0] * 2) % len(self.eeprom)
            return list(self.eeprom[loc:loc + 2])
        if cmd == 0x14:
            loc = (data[0] * 2) % len(self.eeprom)
            self.eeprom[loc:loc + 2] = bytes(data[1:3])
            return []
        if cmd in (0x18, 0x19):
            self.eeprom[:] = bytes([0xFF if cmd == 0x18 else 0x00]) * len(self.eeprom)
            return []
        return None

    def _mode_recover_new(self, mtype, data):
        m = mtype[0]
        if m == 0x72 and data == [0x71, 0x00]:
            return [0x71, 0x00] + [0x00] * 13
        if m == 0x7B:
            return data[:2]
        if m == 0x72 and data == [0x00, 0xF1]:
            return data
        if m == 0x27:
            self.mode = "flash"
            return data[:1]
        return None

    def _mode_flash(self, mtype, data):
        if mtype[0] != 0x7E or len(data) < 2:
            return None
        cmd = data[1]
        if cmd == 0x01:
            return [0x01, self.write_status]
        if cmd == 0x04:
            self.rom_valid = False
            self.erase_polls = 5
            return [0x01, 0x00]
        if cmd == 0x05:
            if self.erase_polls > 0:
                self.erase_polls -= 1
                return [0x01, 0x01]
            self.rom[:] = b"\xff" * len(self.rom)
            return [0x01, 0x00]
        if cmd == 0x06:
            x = data[2:-2]
            if checksum8bit(x) != data[-2] or checksum8bitHonda(x) != data[-1]:
                return None
            start = struct.unpack(">H", bytes(x[:2]))[0] * 16
            block = bytes(x[2:-2])
            self.rom[start:start + len(block)] = block
            self.written[start] = len(block)
            return [0x01, 0x06]
        if cmd == 0x0C:
            self.write_status = 0x0F
            return [0x01, 0x00]
        if cmd == 0x0D:
            if checksum8bitHonda(self.rom) == 0:
                self.rom_valid = True
                self.flashcount += 1
                self.mode = "normal"
                self.write_status = 0x00
                return [0x01, 0x0F]
            return [0x01, 0x00]
        return [0x01, 0x00]


class SimulatedAdapter(KlineMixin):
    """Drop-in replacement for KlineAdapter backed by a SimulatedECU."""

    def __init__(self, ecu, **kline_settings):
        self._setup_kline(**kline_settings)
        self.ecu = ecu
        self.bitmode = Ftdi.BitMode.RESET
        self.rx = bytearray()
        self.closed = False

    def set_bitmode(self, bitmask, mode):
        self.bitmode = mode

    def purge_buffers(self):
        self.rx.clear()

    def _write(self, data):
        if self.bitmode != Ftdi.BitMode.RESET:
            return len(data)
        if self.ecu.powered:
            self.rx += data
            self.rx += self.ecu.handle(bytes(data))
        return len(data)

    def _read(self):
        chunk = bytes(self.rx[:self.packet_size - 2])
        del self.rx[:len(chunk)]
        return STATUS + chunk

    def close(self):
        self.closed = True

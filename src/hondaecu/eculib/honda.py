"""Honda K-line protocol."""

import logging
import struct
import time
from enum import Enum, auto

from pyftdi.ftdi import Ftdi, FtdiError

from .adapter import BUSY_ERRNOS, FATAL_ERRNOS, MAX_BUSY_RETRIES, busy_wait, ftdi_errno

log = logging.getLogger(__name__)


class ECUSTATE(Enum):
    OFF = auto()
    UNKNOWN = auto()
    OK = auto()
    FLASH = auto()
    SECURE = auto()
    RECOVER_OLD = auto()
    RECOVER_NEW = auto()


DTC = {
    "01-01": "MAP sensor circuit low voltage",
    "01-02": "MAP sensor circuit high voltage",
    "02-01": "MAP sensor performance problem",
    "07-01": "ECT sensor circuit low voltage",
    "07-02": "ECT sensor circuit high voltage",
    "08-01": "TP sensor circuit low voltage",
    "08-02": "TP sensor circuit high voltage",
    "09-01": "IAT sensor circuit low voltage",
    "09-02": "IAT sensor circuit high voltage",
    "11-01": "VS sensor no signal",
    "12-01": "No.1 primary injector circuit malfunction",
    "13-01": "No.2 primary injector circuit malfunction",
    "14-01": "No.3 primary injector circuit malfunction",
    "15-01": "No.4 primary injector circuit malfunction",
    "16-01": "No.1 secondary injector circuit malfunction",
    "17-01": "No.2 secondary injector circuit malfunction",
    "18-01": "CMP sensor no signal",
    "19-01": "CKP sensor no signal",
    "21-01": "O₂ sensor low voltage",
    "21-02": "O₂ sensor high voltage",
    "23-01": "O₂ sensor heater malfunction",
    "25-02": "Knock sensor circuit malfunction",
    "25-03": "Knock sensor circuit malfunction",
    "29-01": "IACV circuit malfunction",
    "33-02": "ECM EEPROM malfunction",
    "34-01": "ECV POT low voltage malfunction",
    "34-02": "ECV POT high voltage malfunction",
    "35-01": "EGCA malfunction",
    "36-01": "A/F sensor malfunction",
    "38-01": "A/F sensor heater malfunction",
    "48-01": "No.3 secondary injector circuit malfunction",
    "49-01": "No.4 secondary injector circuit malfunction",
    "51-01": "HESD linear solenoid malfunction",
    "54-01": "Bank angle sensor circuit low voltage",
    "54-02": "Bank angle sensor circuit high voltage",
    "56-01": "Knock sensor IC malfunction",
    "82-01": "Fast idle solenoid valve malfunction",
    "86-01": "Serial communication malfunction",
    "88-01": "EVAP purge control solenoid valve malfunction",
    "91-01": "Ignition coil primary circuit malfunction",
}


def format_read(location):
    tmp = struct.unpack(">4B", struct.pack(">I", location))
    return [tmp[1], tmp[3], tmp[2]]


def checksum8bitHonda(data):
    return ((sum(bytearray(data)) ^ 0xFF) + 1) & 0xFF


def checksum8bit(data):
    return 0xFF - ((sum(bytearray(data)) - 1) >> 8)


def validate_checksums(byts, nbyts, cksum):
    """Check the 8-bit sum of `byts`, first correcting the byte at `cksum`
    (if given). `fixed` is True only if that byte actually had to change."""
    fixed = False
    if 0 <= cksum < nbyts:
        value = checksum8bitHonda(byts[:cksum] + byts[cksum + 1:])
        if byts[cksum] != value:
            byts[cksum] = value
            fixed = True
    ret = checksum8bitHonda(byts) == 0
    return ret, fixed, byts


def do_validation(byts, nbyts, cksum=-1):
    status = "good"
    ret, fixed, byts = validate_checksums(byts, nbyts, cksum)
    if not ret:
        status = "bad"
    elif fixed:
        status = "fixed"
    return ret, status, byts


def format_message(mtype, data):
    ml = len(mtype)
    dl = len(data)
    msgsize = 2 + ml + dl
    msg = mtype + [msgsize] + data
    msg += [checksum8bitHonda(msg)]
    assert msg[ml] == len(msg)
    return msg, ml, dl


def _hex(byts):
    return ", ".join("%02x" % b for b in byts)


class ECU:

    def __init__(self, klineadapter):
        self.dev = klineadapter


class HondaECU(ECU):

    def init(self):
        """Wake-up pulse: hold the line low for 70ms using bitbang mode."""
        busy = 0
        while True:
            try:
                self.dev.set_bitmode(1, Ftdi.BitMode.BITBANG)
                self.dev._write(b"\x00")
                time.sleep(0.07)
                self.dev._write(b"\x01")
                self.dev.set_bitmode(0, Ftdi.BitMode.RESET)
                time.sleep(0.2)
                self.dev._read()
                break
            except FtdiError as e:
                code = ftdi_errno(e)
                if code in BUSY_ERRNOS and busy < MAX_BUSY_RETRIES:
                    busy += 1
                    busy_wait(self.dev)
                elif code is None or code in FATAL_ERRNOS:
                    raise
                else:
                    log.debug("USB error during wake-up pulse: %s", e)
                    # Never leave the adapter in bitbang mode
                    self.dev.set_bitmode(0, Ftdi.BitMode.RESET)
                    break

    def send(self, buf, ml):
        """Send one message and return the ECU's reply frame (without our
        echo), or None on timeout."""
        timeout = self.dev.timeout
        msg = bytes(buf)
        mlen = len(msg)
        busy = 0
        while True:
            try:
                # Drop anything left from an earlier attempt, such as a reply
                # that arrived after its timeout, so it can't shift this frame.
                self.dev.purge_buffers()
                if self.dev._write(msg) != mlen:
                    return None
                readbuffer = bytearray()
                r = mlen + ml + 1
                starttime = time.time()
                while len(readbuffer) < r:
                    readbuffer += self.dev.payload(self.dev._read())
                    if time.time() - starttime > timeout:
                        return None
                r = mlen + readbuffer[r - 1]
                while len(readbuffer) < r:
                    readbuffer += self.dev.payload(self.dev._read())
                    if time.time() - starttime > timeout:
                        return None
                if readbuffer[:mlen] != msg:
                    log.debug("K-line echo differs from what was sent: [%s]", _hex(readbuffer[:mlen]))
                return bytes(readbuffer[mlen:r])
            except FtdiError as e:
                code = ftdi_errno(e)
                if code in BUSY_ERRNOS and busy < MAX_BUSY_RETRIES:
                    busy += 1
                    busy_wait(self.dev)
                elif code is None or code in FATAL_ERRNOS:
                    raise
                else:
                    # Timeouts and transient I/O errors: report no reply so
                    # send_command retries, as the original eculib did.
                    log.debug("USB error, treating as no reply: %s", e)
                    return None

    def send_command(self, mtype, data=None):
        retries = self.dev.retries
        msg, ml, dl = format_message(mtype, data if data is not None else [])
        ret = None
        for r in range(retries + 1):
            log.debug("%d > [%s]", r, _hex(msg))
            resp = self.send(msg, ml)
            if resp:
                if checksum8bitHonda(resp[:-1]) == resp[-1]:
                    log.debug("%d < [%s]", r, _hex(resp))
                    rmtype = resp[:ml]
                    valid = False
                    if ml == 3:
                        valid = rmtype[:2] == bytes(x | 0x10 for x in mtype[:2])
                    elif ml == 2:
                        valid = list(rmtype) == mtype
                    elif ml == 1:
                        valid = rmtype == bytes(x & 0xF for x in mtype)
                    if valid:
                        rml = resp[ml:ml + 1]
                        rdl = ord(rml) - 2 - len(rmtype)
                        rdata = resp[ml + 1:-1]
                        ret = (rmtype, rml, rdata, rdl)
                        break
                else:
                    self.dev.stats["checksum_errors"] += 1
            self.dev.stats["retries"] += 1
        return ret

    def ping(self, mode=0x72):
        return self.send_command([0xFE], [mode]) is not None

    def diag(self, mode=0xF0):
        return self.send_command([0x72], [0x00, mode]) is not None

    def detect_ecu_state(self):
        _retries = self.dev.retries
        self.dev.retries = 0
        try:
            state = ECUSTATE.OFF
            if self.dev.kline():
                state = ECUSTATE.UNKNOWN
                self.init()
                self.init()
                self.ping()
                t0 = self.send_command([0x72], [0x71, 0x00])
                if t0 is not None:
                    if bytes(t0[2][5:7]) == b"\x00\x00":
                        if self.send_command([0x7D], [0x01, 0x01, 0x03]) is not None:
                            state = ECUSTATE.RECOVER_OLD
                        elif self.send_command([0x7B], [0x00, 0x01, 0x04]) is not None:
                            state = ECUSTATE.RECOVER_NEW
                    else:
                        state = ECUSTATE.OK
                else:
                    if self.send_command([0x7E], [0x01, 0x01, 0x00]) is not None:
                        state = ECUSTATE.FLASH
                    elif self.send_command([0x82, 0x82, 0x10], [0x00]) is not None:
                        state = ECUSTATE.SECURE
            return state
        finally:
            self.dev.retries = _retries

    def probe_tables(self, tables=None):
        _retries = self.dev.retries
        self.dev.retries = 0
        if not tables:
            # 0x16 is the main table on ride-by-wire ECUs (VFR1200F)
            tables = [0x10, 0x11, 0x13, 0x16, 0x17, 0x20, 0x21, 0x60, 0x61, 0x63, 0x67, 0x70, 0x71, 0xD0, 0xD1]
        ret = {}
        try:
            for t in tables:
                info = self.send_command([0x72], [0x71, t])
                if info:
                    if info[3] > 2:
                        ret[t] = [info[3], info[2]]
                else:
                    ret = {}
                    break
        finally:
            self.dev.retries = _retries
        return ret

    def do_init_recover(self):
        self.send_command([0x7B], [0x00, 0x02, 0x76, 0x03, 0x17])
        self.send_command([0x7B], [0x00, 0x03, 0x75, 0x05, 0x13])

    def do_init_write(self):
        self.send_command([0x7D], [0x01, 0x02, 0x50, 0x47, 0x4D])
        self.send_command([0x7D], [0x01, 0x03, 0x2D, 0x46, 0x49])

    def get_write_status(self):
        status = None
        info = self.send_command([0x7E], [0x01, 0x01, 0x00])
        if info:
            status = info[2][1]
        return status

    def do_erase(self):
        ret = False
        self.send_command([0x7E], [0x01, 0x02])
        self.send_command([0x7E], [0x01, 0x03, 0x00, 0x00])
        self.get_write_status()
        self.send_command([0x7E], [0x01, 0x0B, 0x00, 0x00, 0x00, 0xFF, 0xFF, 0xFF])
        self.get_write_status()
        self.send_command([0x7E], [0x01, 0x0E, 0x01, 0x90])
        time.sleep(0.04)
        info = self.send_command([0x7E], [0x01, 0x04, 0xFF])
        if info:
            if info[2][1] == 0x00:
                ret = True
        return ret

    def do_erase_wait(self):
        cont = 1
        while cont:
            time.sleep(0.1)
            info = self.send_command([0x7E], [0x01, 0x05])
            if info:
                if info[2][1] == 0x00:
                    cont = 0
            else:
                cont = -1
        if cont == 0:
            self.get_write_status()

    def do_post_write(self):
        ret = False
        self.send_command([0x7E], [0x01, 0x08])
        time.sleep(0.5)
        self.get_write_status()
        self.send_command([0x7E], [0x01, 0x09])
        time.sleep(0.5)
        self.get_write_status()
        self.send_command([0x7E], [0x01, 0x0A])
        time.sleep(0.5)
        self.get_write_status()
        self.send_command([0x7E], [0x01, 0x0C])
        time.sleep(0.5)
        if self.get_write_status() == 0x0F:
            info = self.send_command([0x7E], [0x01, 0x0D])
            if info:
                ret = info[2][1] == 0x0F
        return ret

    def get_faults(self):
        faults = {"past": [], "current": []}
        for key, t in (("current", 0x74), ("past", 0x73)):
            for i in range(1, 0x0C):
                info = self.send_command([0x72], [t, i])
                if info is None:
                    break
                data = info[2]
                for j in (3, 5, 7):
                    if data[j] != 0:
                        faults[key].append("%02d-%02d" % (data[j], data[j + 1]))
                if data[2] == 0:
                    break
        return faults

    def pgmfi_read_flash_bytes(self, location, size=12):
        if size <= 12:
            info = self.send_command([0x82, 0x82, 0x00], format_read(location) + [size])
            if info:
                if struct.unpack("<B", info[1])[0] == size + 5:
                    return True, info[2]
        return False, None

    def pgmfi_read_ram_bytes(self, location, size=12):
        if size <= 12:
            info = self.send_command([0x82, 0x82, 0x04], list(struct.unpack("<2B", struct.pack("<H", location))) + [size])
            if info:
                if struct.unpack("<B", info[1])[0] == size + 5:
                    return True, struct.unpack("<%sB" % size, info[2])
        return False, None

    def pgmfi_read_ram_words(self, location, size=6):
        size2 = size * 2
        if size % 2 == 0 and size <= 6:
            info = self.send_command([0x82, 0x82, 0x05], list(struct.unpack("<2B", struct.pack("<H", location))) + [size])
            if info:
                if struct.unpack("<B", info[1])[0] == size2 + 5:
                    words = struct.unpack(">%sH" % size, info[2])
                    return True, struct.unpack("<%sB" % size2, struct.pack("<%sH" % size, *words))
        return False, None

    def pgmfi_write_ram_bytes(self, location, data):
        size = len(data)
        if size <= 12:
            info = self.send_command(
                [0x82, 0x82, 0x08],
                list(struct.unpack("<2B", struct.pack("<H", location))) + list(struct.unpack("<%sB" % size, data)) + [size],
            )
            if info:
                if struct.unpack("<B", info[1])[0] == 5:
                    return True, info[2]
        return False, None

    def pgmfi_write_ram_words(self, location, data):
        size = len(data)
        if size % 2 == 0 and size / 2 <= 6:
            info = self.send_command(
                [0x82, 0x82, 0x09],
                list(struct.unpack("<2B", struct.pack("<H", location))) + list(struct.unpack("<%sB" % size, data)) + [size],
            )
            if info:
                if struct.unpack("<B", info[1])[0] == 5:
                    return True, info[2]
        return False, None

    def pgmfi_read_eeprom_word(self, location):
        info = self.send_command([0x82, 0x82, 0x10], [location])
        if info:
            if struct.unpack("<B", info[1])[0] == 7:
                return True, struct.unpack("<2B", info[2])
        return False, None

    def pgmfi_write_eeprom_word(self, location, data):
        info = self.send_command([0x82, 0x82, 0x14], [location] + list(struct.unpack("<2B", data)))
        if info:
            if struct.unpack("<B", info[1])[0] == 5:
                return True, info[2]
        return False, None

    def pgmfi_format_eeprom_FF(self):
        info = self.send_command([0x82, 0x82, 0x18])
        if info:
            if struct.unpack("<B", info[1])[0] == 5:
                return True, info[2]
        return False, None

    def pgmfi_format_eeprom_00(self):
        info = self.send_command([0x82, 0x82, 0x19])
        if info:
            if struct.unpack("<B", info[1])[0] == 5:
                return True, info[2]
        return False, None

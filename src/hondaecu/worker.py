"""Background thread that owns the K-line adapter and talks to the ECU.

The GUI never touches the adapter directly: it posts requests through the
public methods below and receives results through the `emit(event, value)`
callback, which is called from this thread.
"""

import logging
import struct
import threading
import time

from pyftdi.ftdi import FtdiError
from usb.core import USBError

from .eculib import ECUSTATE, HondaECU, checksum8bit, checksum8bitHonda, do_validation

log = logging.getLogger(__name__)

REOPEN_DELAY = 2.0

FLASH_BLOCK = 128               # write_flash sends 128-byte (or 64-byte) blocks
FLASH_ADDR_LIMIT = 0x100000     # block addresses are 16-bit, in 16-byte units


def flash_image_problem(data, offset):
    """Why `data` can't be written at `offset`, or None. These are checked
    before the ECU is erased: write_flash would otherwise silently drop the
    tail of the image or fail part way through."""
    if not data:
        return "the file is empty"
    if offset is None or offset < 0 or offset % 16:
        return "the start offset must be a multiple of 0x10"
    if len(data) % FLASH_BLOCK:
        return "the size (%d bytes) is not a multiple of %d bytes" % (len(data), FLASH_BLOCK)
    if offset + len(data) > FLASH_ADDR_LIMIT:
        return "it would end past 0x%X, the highest address the flash protocol can reach" % FLASH_ADDR_LIMIT
    if checksum8bitHonda(data) != 0:
        return "its checksum is bad"
    return None


def _rate(rate):
    return "%.02fB/s" % rate if rate > 0 else "---"


class Cancelled(Exception):
    pass


class KlineWorker(threading.Thread):

    def __init__(self, emit, settings):
        super().__init__(name="KlineWorker", daemon=True)
        self.emit = emit
        self._settings = dict(settings)
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._running = True
        self._opener = None
        self._active_opener = None
        self._open_failed_at = None
        self._settings_dirty = False
        self._cancel = False
        self.ecu = None
        self.update_errors = True
        self.update_tables = True
        self.__clear_data()

    # ---------------------------------------------------------------- requests
    # Called from the GUI thread.

    def stop(self):
        self._running = False
        self._cancel = True
        self._wake.set()

    def set_device(self, opener):
        """Use `opener(**kline_settings)` to open the adapter, or None to close it."""
        with self._lock:
            self._opener = opener
            self._open_failed_at = None
        self._wake.set()

    def apply_settings(self, settings):
        with self._lock:
            self._settings = dict(settings)
            self._settings_dirty = True
        self._wake.set()

    def request_password(self, passwd):
        if self.state != ECUSTATE.SECURE:
            self.password = list(passwd)
            self.sendpassword = True

    def cancel_password(self):
        self.sendpassword = False

    def request_read_flash(self, path, offset):
        self._cancel = False
        self.readinfo = [path, offset, None]

    def request_write_flash(self, data, offset):
        self.writeinfo = [bytes(data), offset, None]

    def request_eeprom(self, cmd, data):
        self._cancel = False
        self.eeprominfo = [cmd, data, None]

    def request_clear_codes(self):
        self.clear_codes = True

    def set_dtc_polling(self, enabled):
        self.update_errors = enabled

    def set_datalog(self, enabled):
        self.update_tables = enabled

    def clear_requests(self):
        """Drop requests that have not started yet."""
        self.readinfo = None
        self.writeinfo = None
        self.eeprominfo = None

    def cancel(self):
        """Cancel a running read (flash writes cannot be cancelled)."""
        self._cancel = True

    def stats(self):
        if self.ecu is not None:
            return dict(self.ecu.dev.stats)
        return None

    # ------------------------------------------------------------------ state

    def __clear_data(self):
        self.password = None
        self.ready = False
        self.sendpassword = False
        self.readinfo = None
        self.writeinfo = None
        self.eeprominfo = None
        self.state = ECUSTATE.UNKNOWN
        self.reset_state()

    def reset_state(self):
        self.ecmid = b""
        self.errorcodes = {}
        self.clear_codes = False
        self.flashcount = -1
        self.dtccount = -1
        self.tables = None
        self.emit("ecmid", self.ecmid)
        self.emit("flashcount", self.flashcount)
        self.emit("state", self.state)

    def __close(self):
        if self.ecu is not None:
            try:
                self.ecu.dev.close()
            except (FtdiError, USBError, OSError, ValueError):
                pass
            self.ecu = None
        self._active_opener = None
        self.__clear_data()

    def __open(self, opener):
        s = self._settings
        try:
            adapter = opener(
                retries=int(s["retries"]),
                timeout=float(s["timeout"]),
                kline_timeout=float(s["kline_timeout"]),
                kline_wait=float(s["kline_wait"]),
                kline_testbytes=int(s["kline_testbytes"]),
            )
        except Exception as e:
            log.warning("Unable to open adapter: %s", e)
            self._open_failed_at = time.monotonic()
            self.emit("adapter.error", str(e))
            return
        self.__clear_data()
        self.ecu = HondaECU(adapter)
        self._active_opener = opener
        self.ready = True
        self.emit("adapter.open", None)

    def __apply_settings(self):
        if self.ecu is None:
            return
        s = self._settings
        dev = self.ecu.dev
        dev.retries = int(s["retries"])
        dev.timeout = float(s["timeout"])
        dev.kline_timeout = float(s["kline_timeout"])
        dev.kline_wait = float(s["kline_wait"])
        dev.kline_testbytes = int(s["kline_testbytes"])

    def __service_requests(self):
        with self._lock:
            opener = self._opener
            dirty = self._settings_dirty
            self._settings_dirty = False
        if opener is not self._active_opener:
            if self.ecu is not None:
                self.__close()
                self.emit("adapter.closed", None)
            if opener is not None:
                if self._open_failed_at is None or time.monotonic() - self._open_failed_at > REOPEN_DELAY:
                    self.__open(opener)
        elif dirty:
            self.__apply_settings()

    def set_busy(self, busy):
        self.emit("busy", busy)

    def progress(self, event, pct, text):
        self.emit(event, (pct, text))

    # ------------------------------------------------------------------ eeprom

    def read_eeprom(self, binfile):
        ret = "good"
        rom = bytearray()
        offset = 0
        while offset <= 0xFF:
            if not self._running or self._cancel:
                return "interrupted"
            status, data = self.ecu.pgmfi_read_eeprom_word(offset)
            if status:
                rom += bytearray(data)
                offset += 1
                self.progress("read_eeprom.progress", offset / 256 * 100.0, None)
            else:
                ret = "bad"
                break
        if not self.ecu.dev.kline():
            return "interrupted"
        if ret == "good":
            end = 512
            if rom[:256] == rom[256:]:
                end = 256
            with open(binfile, "wb") as eeprom:
                eeprom.write(rom[:end])
        return ret

    def write_eeprom(self, byts):
        maxi = len(byts) // 2
        for i in range(maxi):
            if not self._running:
                return "interrupted"
            status, _ = self.ecu.pgmfi_write_eeprom_word(i, byts[2 * i:2 * i + 2])
            if not status:
                return "bad"
            self.progress("write_eeprom.progress", (i + 1) / maxi * 100, None)
        return "good"

    # ------------------------------------------------------------------- flash

    def read_flash(self, binfile, offset):
        readsize = 12
        location = offset
        with open(binfile, "wb") as fbin:
            t = time.time()
            size = location
            rate = 0
            while True:
                if not self._running or self._cancel:
                    return "interrupted"
                status, data = self.ecu.pgmfi_read_flash_bytes(location, readsize)
                if status:
                    fbin.write(data)
                    location += readsize
                    n = time.time()
                    self.progress("read.progress", -1, "%.02fKB @ %s" % ((location - offset) / 1024.0, _rate(rate)))
                    if n - t > 1:
                        rate = (location - size) / (n - t)
                        t = n
                        size = location
                else:
                    readsize -= 1
                    if readsize < 1:
                        break
            if not self.ecu.dev.kline():
                return "interrupted"
            self.progress("read.progress", -1, "%.02fKB @ %s" % ((location - offset) / 1024.0, _rate(rate)))
        with open(binfile, "rb") as fbin:
            byts = bytearray(fbin.read())
        if not byts:
            return "bad"
        _, status, _ = do_validation(byts, len(byts))
        return status

    def write_flash(self, byts, offset=0):
        ossize = len(byts)
        offseti = int(offset / 16)
        writesize = 128
        z = int(writesize / 16)
        maxi = int(ossize / writesize)
        i = 0
        w = 0
        t = time.time()
        rate = 0
        size = 0
        while i < maxi:
            bytstart = list(struct.pack(">H", offseti + (z * i)))
            if i + 1 == maxi:
                bytend = list(struct.pack(">H", 0))
            else:
                bytend = list(struct.pack(">H", offseti + (z * (i + 1))))
            d = list(byts[(i * writesize):((i + 1) * writesize)])
            x = bytstart + d + bytend
            c1 = checksum8bit(x)
            c2 = checksum8bitHonda(x)
            x = [0x01, 0x06] + x + [c1, c2]
            info = self.ecu.send_command([0x7E], x)
            if info is not None:
                ilen = ord(info[1])
                if ilen != 5:
                    if ilen == 7:
                        if struct.unpack(">H", info[2][2:4])[0] != offseti + (z * (i + 1)):
                            self.progress("write.progress", 0, "unexpected return")
                            return 1
                        else:
                            self.ecu.dev.stats["unneeded_retry"] += 1
            else:
                if i == 0:
                    if writesize == 128:
                        writesize = 64
                        z = int(writesize / 16)
                        maxi = int(ossize / writesize)
                        continue
                    else:
                        self.progress("write.progress", 0, "failed")
                        return 2
                else:
                    self.progress("write.progress", 0, "max retries")
                    return 3
            n = time.time()
            self.progress("write.progress", i / maxi * 100,
                          "%.02fKB of %.02fKB @ %s" % (w / 1024.0, ossize / 1024.0, _rate(rate)))
            if n - t > 1:
                rate = (w - size) / (n - t)
                t = n
                size = w
            i += 1
            if i % 2 == 0:
                if writesize == 64:
                    self.ecu.send_command([0x7E], [0x01, 0x07])
                    time.sleep(0.200)
            w = i * writesize
        self.progress("write.progress", 100, "%.02fKB of %.02fKB @ %s" % (w / 1024.0, ossize / 1024.0, _rate(rate)))
        return 0

    def do_init_write(self, recover=False):
        self.do_update_state()
        if recover:
            self.ecu.do_init_recover()
            self.ecu.send_command([0x72], [0x00, 0xF1])
            time.sleep(1)
            self.ecu.send_command([0x27], [0x00, 0x01, 0x00])
        else:
            self.ecu.do_init_write()
        self.do_update_state()
        time.sleep(0.100)

    def do_erase(self, wait=11):
        self.do_update_state()
        ret = 1
        self.emit("erase", None)
        self.ecu.get_write_status()
        for i in range(wait):
            w = wait - i
            self.progress("write.progress", w / wait * 100, "waiting for %d seconds" % w)
            time.sleep(1)
        self.progress("write.progress", 0, "erasing ECU")
        if self.ecu.do_erase():
            time.sleep(2)
            e = 0
            while True:
                self.progress("write.progress", min(e / 35 * 100, 100), "erasing ECU")
                time.sleep(0.1)
                e += 1
                info = self.ecu.send_command([0x7E], [0x01, 0x05])
                if info:
                    if info[2][1] == 0x00:
                        self.ecu.get_write_status()
                        ret = 0
                        break
                    elif info[2][1] == 0xFA:
                        self.progress("write.progress", 0, "erase block error")
                        ret = 2
                        break
                else:
                    self.progress("write.progress", 0, "erase failed")
                    break
        else:
            self.progress("write.progress", 0, "erase failed")
        self.do_update_state()
        return ret

    def do_write(self, data, offset):
        self.do_update_state()
        ret = 1
        self.emit("write", None)
        if self.write_flash(data, offset=offset) == 0:
            self.emit("write.result", "good" if self.ecu.do_post_write() else "bad")
            ret = 0
        else:
            self.emit("write.result", "failed")
        self.do_update_state()
        return ret

    # ---------------------------------------------------------------- helpers

    def _run_op(self, start_event, result_event, func, *args):
        self.do_update_state()
        self.emit(start_event, None)
        try:
            result = func(*args)
        except OSError as e:
            # File errors (e.g. unwritable output path) are not adapter errors
            if isinstance(e, (FtdiError, USBError)):
                raise
            result = "error: %s" % e
        self.emit(result_event, result)
        self.do_update_state()
        return result

    # Each helper takes ownership of its request up front so that a new
    # request made in response to a result event is never lost.

    def write_helper(self, init=False, recover=False):
        data, offset, _ = self.writeinfo
        self.writeinfo = None
        ret = 1
        self.set_busy(True)
        try:
            problem = flash_image_problem(data, offset)
            if problem:
                self.emit("write.result", "not written: %s" % problem)
                return ret
            if init:
                self.do_init_write(recover=recover)
                time.sleep(0.100)
            if self.do_erase() == 0:
                ret = self.do_write(data, offset)
            else:
                self.emit("write.result", "erase failed")
        except Exception as e:
            # run() closes the adapter after this; make sure the user hears
            # that the write stopped part way, not just that the adapter reset.
            self.emit("write.result", "failed: %s" % e)
            raise
        finally:
            self.set_busy(False)
        return ret

    def read_helper(self):
        path, offset, _ = self.readinfo
        self.readinfo = None
        self.set_busy(True)
        try:
            return self._run_op("read", "read.result", self.read_flash, path, offset)
        finally:
            self.set_busy(False)

    def eeprom_helper(self):
        cmd, data, _ = self.eeprominfo
        self.eeprominfo = None
        self.set_busy(True)
        try:
            if cmd == "read":
                return self._run_op("read_eeprom", "read_eeprom.result", self.read_eeprom, data)
            elif cmd == "write":
                return self._run_op("write_eeprom", "write_eeprom.result", self.write_eeprom, data)
            elif cmd == "format":
                return self._run_op("format_eeprom", "format_eeprom.result", self.format_eeprom, data)
        finally:
            self.set_busy(False)

    def format_eeprom(self, mode):
        if mode == 1:
            status, _ = self.ecu.pgmfi_format_eeprom_FF()
        else:
            status, _ = self.ecu.pgmfi_format_eeprom_00()
        return "good" if status else "bad"

    # -------------------------------------------------------------- idle tasks

    def do_get_ecmid(self):
        ret = 1
        info = self.ecu.send_command([0x72], [0x71, 0x00])
        if info:
            self.ecmid = bytes(info[2][2:7])
            self.emit("ecmid", self.ecmid)
            ret = 0
        return ret

    def do_get_flashcount(self):
        ret = 1
        info = self.ecu.send_command([0x7D], [0x01, 0x01, 0x03])
        if info:
            self.flashcount = int(info[2][4])
            self.emit("flashcount", self.flashcount)
            ret = 0
        return ret

    def do_clear_codes(self):
        ret = 1
        while self.clear_codes:
            info = self.ecu.send_command([0x72], [0x60, 0x03])
            if info and info[2][1] == 0x00:
                ret = 0
            self.dtccount = -1
            self.errorcodes = {}
            self.clear_codes = False
        return ret

    def do_get_dtcs(self):
        errorcodes = {}
        for t in [0x74, 0x73]:
            errorcodes[hex(t)] = []
            for i in range(1, 0x0C):
                info = self.ecu.send_command([0x72], [t, i])
                if not info:
                    return 1
                for j in [3, 5, 7]:
                    if info[2][j] != 0:
                        errorcodes[hex(t)].append("%02d-%02d" % (info[2][j], info[2][j + 1]))
        dtccount = sum(len(c) for c in errorcodes.values())
        if self.dtccount != dtccount:
            self.dtccount = dtccount
            self.emit("dtccount", self.dtccount)
        if self.errorcodes != errorcodes:
            self.errorcodes = errorcodes
            self.emit("dtc", self.errorcodes)
        return 0

    def do_probe_tables(self):
        tables = self.ecu.probe_tables()
        if len(tables) > 0:
            self.tables = tables
            for t, d in self.tables.items():
                self.emit("data", (t, d[0], d[1]))
            return 0
        return 1

    def do_update_tables(self):
        for t in self.tables:
            info = self.ecu.send_command([0x72], [0x71, t])
            if info and info[3] > 2:
                self.tables[t] = [info[3], info[2]]
                self.emit("data", (t, info[3], info[2]))
            else:
                return 1
        return 0

    def do_basic_tasks(self):
        ret = 0
        if not self.ecmid:
            ret += self.do_get_ecmid()
        return ret

    def do_idle_tasks(self):
        ret = self.do_basic_tasks()
        if self.flashcount < 0:
            ret += self.do_get_flashcount()
        if self.clear_codes:
            ret += self.do_clear_codes()
        if self.update_errors or self.dtccount < 0:
            ret += self.do_get_dtcs()
        if not self.tables:
            ret += self.do_probe_tables()
        elif self.update_tables:
            ret += self.do_update_tables()
        return ret

    def do_update_state(self):
        state = self.ecu.detect_ecu_state()
        if state != self.state:
            self.state = state
            self.emit("state", self.state)
            if self.state == ECUSTATE.OFF:
                self.reset_state()

    def do_password(self):
        p1 = self.ecu.send_command([0x27], [0xE0] + self.password[:7])
        p2 = self.ecu.send_command([0x27], [0xE0] + self.password[7:])
        passok = (p1 is not None) and (p2 is not None)
        self.emit("password", passok)
        return not passok

    def do_on_power(self):
        ret = 0
        if self.sendpassword:
            ret += self.do_password()
            self.sendpassword = False
        return ret

    def do_secure(self):
        ret = 1
        if self.readinfo is not None:
            ret = self.read_helper()
        elif self.eeprominfo is not None:
            ret = self.eeprom_helper()
        return ret

    # -------------------------------------------------------------------- loop

    def step(self):
        """One iteration of the state machine."""
        if self.state in [ECUSTATE.UNKNOWN, ECUSTATE.OFF]:
            self.do_update_state()
            if self.state == ECUSTATE.OK:
                self.do_on_power()
                self.do_update_state()
        elif self.state == ECUSTATE.SECURE:
            self.do_secure()
            self.do_update_state()
        elif self.state == ECUSTATE.OK:
            if self.writeinfo is not None:
                self.write_helper(init=True)
                self.do_update_state()
            elif self.do_idle_tasks() > 0:
                self.do_update_state()
        elif self.state == ECUSTATE.RECOVER_OLD:
            self.do_basic_tasks()
            if self.writeinfo is not None:
                self.write_helper(init=True)
            self.do_update_state()
        elif self.state == ECUSTATE.RECOVER_NEW:
            self.do_basic_tasks()
            if self.writeinfo is not None:
                self.write_helper(init=True, recover=True)
            self.do_update_state()
        elif self.state == ECUSTATE.FLASH:
            if self.writeinfo is not None:
                self.write_helper()
            self.do_update_state()

    def run(self):
        while self._running:
            self.__service_requests()
            if not self.ready:
                self._wake.wait(0.25)
                self._wake.clear()
                continue
            try:
                self.step()
            except (FtdiError, USBError, OSError) as e:
                log.warning("Adapter error: %s", e)
                self.emit("adapter.error", str(e))
                self.__close()
                self._open_failed_at = time.monotonic()
            except Exception:
                log.exception("Unexpected error in K-line worker")
                self.emit("adapter.error", "internal error (see debug log)")
                self.__close()
                self._open_failed_at = time.monotonic()
        if self.ecu is not None:
            try:
                self.ecu.dev.close()
            except Exception:
                pass

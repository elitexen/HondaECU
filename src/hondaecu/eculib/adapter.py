"""FTDI based K-line adapter."""

import errno
import logging
import re
import time

from pyftdi.ftdi import Ftdi, FtdiError

log = logging.getLogger(__name__)

_ERRNO_RE = re.compile(r"\[Errno (-?\d+)\]")

# libusb errors that just mean "try again" (LIBUSB_ERROR_NOT_FOUND / _BUSY)
BUSY_ERRNOS = {errno.ENOENT, errno.EBUSY}
MAX_BUSY_RETRIES = 100
BUSY_DELAY = 0.005
# Errors that mean the adapter is gone; anything else is treated as a lost
# message and retried, like the original eculib did.
FATAL_ERRNOS = {errno.ENODEV, errno.EACCES}


def busy_wait(dev):
    dev.stats["usb_busy"] += 1
    time.sleep(BUSY_DELAY)


def ftdi_errno(exc):
    """Extract the errno from an FtdiError/USBError, or None."""
    code = getattr(exc, "errno", None)
    if code is not None:
        return code
    m = _ERRNO_RE.search(str(exc))
    return int(m.group(1)) if m else None


class KlineMixin:
    """K-line behaviour shared by the real FTDI adapter and the simulator.

    Subclasses provide the raw FTDI primitives `_write`, `_read`,
    `purge_buffers`, `set_bitmode` and `close`. `_read` returns raw USB packets,
    each prefixed with the two FTDI modem status bytes.
    """

    packet_size = 64

    def _setup_kline(self, retries=1, timeout=0.1, kline_timeout=0.1, kline_wait=0.002, kline_testbytes=1):
        self.retries = retries
        self.timeout = timeout
        self.kline_timeout = kline_timeout
        self.kline_wait = kline_wait
        self.kline_testbytes = kline_testbytes
        self.kline = self.kline_loopback_ping
        self.stats = {
            "retries": 0,
            "checksum_errors": 0,
            "unneeded_retry": 0,
            "usb_busy": 0,
        }

    def payload(self, raw):
        """Strip the modem status bytes from every packet in a raw read."""
        out = bytearray()
        n = self.packet_size
        if len(raw) > 2:
            for i in range(0, len(raw), n):
                out += raw[i + 2:i + n]
        return out

    def kline_loopback_ping(self):
        """The K-line is a single wire, so anything we send is echoed back
        when the ECU is powered. No echo means the ECU (or the line) is off."""
        ret = False
        starttime = time.time()
        msg = b"\xff" * self.kline_testbytes
        nbytes = 2 + self.kline_testbytes
        busy = 0
        while True:
            try:
                self.purge_buffers()
                if self._write(msg) == self.kline_testbytes:
                    time.sleep(self.kline_wait)
                    tmp = self._read()
                    if len(tmp) == nbytes:
                        ret = True
                        break
            except FtdiError as e:
                code = ftdi_errno(e)
                if code in BUSY_ERRNOS and busy < MAX_BUSY_RETRIES:
                    busy += 1
                    busy_wait(self)
                elif code is None or code in FATAL_ERRNOS:
                    raise
                else:
                    log.debug("USB error during K-line check: %s", e)
            if time.time() - starttime > self.kline_timeout:
                break
        self.purge_buffers()
        return ret


class KlineAdapter(KlineMixin, Ftdi):

    def __init__(self, device, baudrate=10400, **kline_settings):
        Ftdi.__init__(self)
        self._setup_kline(**kline_settings)
        self.open_from_device(device)
        self.packet_size = self._max_packet_size or 64
        self.set_baudrate(baudrate)
        self.set_line_property(8, 1, "N")

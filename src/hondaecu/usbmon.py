"""FTDI adapter discovery."""

import logging
import sys
import threading
from dataclasses import dataclass, field
from functools import partial
from typing import Callable, Optional

import usb.backend.libusb1
import usb.core
import usb.util

from .eculib import KlineAdapter

log = logging.getLogger(__name__)

FTDI_VENDOR = 0x0403

if sys.platform == "win32":
    ACCESS_HINT = ("Windows is using the FTDI serial driver for this adapter. Use Zadig to install the "
                   "WinUSB (or libusbK) driver for it, then unplug and replug it.")
elif sys.platform == "darwin":
    ACCESS_HINT = "macOS could not open this adapter. Make sure no other program is using it."
else:
    ACCESS_HINT = ("Permission denied. Install the udev rule (see Help > USB Setup), then unplug and "
                   "replug the adapter.")


@dataclass
class AdapterInfo:
    key: str
    description: str
    open: Optional[Callable] = field(default=None, compare=False, repr=False)
    problem: Optional[str] = None

    @property
    def usable(self):
        return self.problem is None and self.open is not None


_backend = None


def get_backend():
    """System libusb when available, otherwise the copy bundled by libusb-package."""
    global _backend
    if _backend is None:
        _backend = usb.backend.libusb1.get_backend()
        if _backend is None:
            try:
                import libusb_package
                _backend = libusb_package.get_libusb1_backend()
            except ImportError:
                pass
    return _backend


def _describe(dev):
    parts = []
    for idx in (dev.iManufacturer, dev.iProduct, dev.iSerialNumber):
        if idx:
            parts.append(usb.util.get_string(dev, idx) or "")
    return " ".join(p for p in parts if p) or "FTDI device %04x:%04x" % (dev.idVendor, dev.idProduct)


def _open_adapter(dev, **kline_settings):
    return KlineAdapter(dev, **kline_settings)


class USBMonitor(threading.Thread):
    """Polls for FTDI devices and calls `on_change(list[AdapterInfo])` from
    this thread whenever the set of devices changes."""

    def __init__(self, on_change, interval=1.0):
        super().__init__(name="USBMonitor", daemon=True)
        self.on_change = on_change
        self.interval = interval
        self._quit = threading.Event()
        self._known = {}
        self._backend_warned = False

    def stop(self):
        self._quit.set()

    def scan(self):
        backend = get_backend()
        if backend is None:
            if not self._backend_warned:
                self._backend_warned = True
                self.on_change([AdapterInfo("nobackend", "libusb not found",
                                            problem="libusb-1.0 is not installed on this system.")])
            return
        try:
            found = list(usb.core.find(find_all=True, idVendor=FTDI_VENDOR, backend=backend))
        except usb.core.USBError as e:
            log.debug("USB enumeration failed: %s", e)
            return
        current = {}
        for dev in found:
            key = "%03d:%03d" % (dev.bus, dev.address)
            info = self._known.get(key)
            if info is None or not info.usable:
                # Only query string descriptors for new devices; on Windows the
                # device can't be opened a second time while we are using it.
                try:
                    desc = _describe(dev)
                    info = AdapterInfo(key, "Bus %03d Device %03d: %s" % (dev.bus, dev.address, desc),
                                       open=partial(_open_adapter, dev))
                except (ValueError, NotImplementedError, usb.core.USBError) as e:
                    log.debug("Cannot access FTDI device %s: %s", key, e)
                    info = AdapterInfo(key, "Bus %03d Device %03d: FTDI %04x:%04x (no access)"
                                       % (dev.bus, dev.address, dev.idVendor, dev.idProduct),
                                       problem=ACCESS_HINT)
                finally:
                    usb.util.dispose_resources(dev)
            current[key] = info
        if current != self._known:
            self._known = current
            self.on_change(list(current.values()))

    def run(self):
        first = True
        while not self._quit.is_set():
            self.scan()
            if first:
                first = False
                if not self._known:
                    self.on_change([])
            self._quit.wait(self.interval)


class SimulatedMonitor(threading.Thread):
    """Reports a single simulated adapter."""

    def __init__(self, on_change, ecu):
        super().__init__(name="SimulatedMonitor", daemon=True)
        self.on_change = on_change
        self.ecu = ecu

    def stop(self):
        pass

    def run(self):
        from .sim import SimulatedAdapter
        self.on_change([AdapterInfo("sim", "Simulated K-line adapter (no hardware)",
                                    open=partial(SimulatedAdapter, self.ecu))])

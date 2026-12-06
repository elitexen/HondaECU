import logging
import struct

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontDatabase, QKeySequence, QShortcut
from PySide6.QtWidgets import QGridLayout, QGroupBox, QHBoxLayout, QLabel, QScrollArea, QVBoxLayout, QWidget

from ..eculib import ECUSTATE

log = logging.getLogger(__name__)

# name: (unit, index into the decoded table)
MAIN = {
    "Engine speed": ("rpm", 0),
    "TPS sensor": ("%", 2),
    "ECT sensor": ("°C", 4),
    "IAT sensor": ("°C", 6),
    "MAP sensor": ("mBar", 8),
    "Battery voltage": ("V", 11),
    "Vehicle speed": ("km/h", 12),
    "Injector duration": ("ms", 13),
    "Ignition advance": ("°", 14),
    "IACV pulse count": ("", 15),
    "IACV command": ("", 16),
    "Throttle grip": ("%", 17),
}
MAIN_TABLES = (0x10, 0x11, 0x13, 0x16, 0x17)
TBW_TABLE = 0x16
SWITCHES = {
    "Gear": ("", 0),
    "Neutral switch": ("", 1),
    "Clutch in or stand up": ("", 2),
}
O2 = {
    0x20: {"O2 sensor #1": ("V", 0), "O2 heater #1": ("V", 2), "STFT #1": ("", 1)},
    0x21: {"O2 sensor #2": ("V", 0), "O2 heater #2": ("V", 2), "STFT #2": ("", 1)},
}
D0 = {
    "EGCV current": ("V", 5),
    "EGCV target": ("V", 6),
    "EGCV load": ("%", 7),
    "HESD current": ("A", 8),
    "HESD target": ("A", 9),
    "HESD load": ("%", 10),
}
SCALES = [1.0, 1.25, 1.5, 1.75, 2.0]


def prepare_data1(data, t):
    if t in [0x13, 0x17]:
        data = data[:9] + [0xFF, 0xFF] + data[9:]
    data[1] = round(data[1] / 0xFF * 5.0, 2)
    data[2] = round(data[2] / 1.6, 2)
    data[3] = round(data[3] / 0xFF * 5.0, 2)
    data[4] = -40 + data[4]
    data[5] = round(data[5] / 0xFF * 5.0, 2)
    data[6] = -40 + data[6]
    data[7] = round(data[7] / 0xFF * 5.0, 2)
    data[8] = 10 * data[8]
    data[11] = round(data[11] / 10, 2)
    data[13] = round(data[13] / 0xFFFF * 265.5, 2)
    data[14] = round(-64 + data[14] / 0xFF * 127.5, 2)
    if t in [0x11]:
        data[16] = round(data[16] / 0xFFFF * 8.0, 4)
    return data


def decode_tbw(d):
    """Table 0x16 on ride-by-wire ECUs, mapped on a 2010 VFR1200F (MGE-773).
    The usual fields, but with two grip (APS) and two throttle-valve sensors
    ahead of the temperatures. Returned in decode_main's layout, with the
    throttle-valve opening as the TPS and the grip opening at index 17."""
    (rpm, _aps1_v, _aps2_v, aps, _aps2, tp_v, _tp2_v, tp, _tp2, _target,
     ect_v, ect, iat_v, iat, map_v, map_kpa, _, _, batt, speed, inj, ign) = struct.unpack(">H9B6B2B2BHB", d[:24])
    return [rpm, round(tp_v / 0xFF * 5.0, 2), round(tp / 1.6, 2), round(ect_v / 0xFF * 5.0, 2), ect - 40,
            round(iat_v / 0xFF * 5.0, 2), iat - 40, round(map_v / 0xFF * 5.0, 2), 10 * map_kpa, None, None,
            round(batt / 10, 2), speed, round(inj / 0xFFFF * 265.5, 2), round(-64 + ign / 0xFF * 127.5, 2),
            None, None, round(aps / 1.6, 2)]


def decode_switches(d):
    """Table 0xD1 on the VFR1200F: gear position and switch inputs. Only
    neutral (0x20) and 1st gear were observed; other gears are assumed to
    read as their number. Clutch-in and side-stand-up clear the same bit."""
    return ["N" if d[2] == 0x20 else str(d[2]), "on" if d[0] & 0x01 else "off", "no" if d[0] & 0x02 else "yes"]


def decode_main(t, d):
    if t == TBW_TABLE:
        return decode_tbw(d)
    u = ">H12B"
    if t != 0x13:
        u += "HB"
        if t == 0x11:
            u += "BH"
        elif t == 0x17:
            u += "BB"
    return prepare_data1(list(struct.unpack(u, d)), t)


def decode_o2(d):
    data = list(struct.unpack(">3B", d))
    data[0] = round(data[0] / 0xFF * 5, 2)
    data[1] = round(data[1] / 0xFF * 2, 4)
    data[2] = round(data[2] / 0xFF * 5, 2)
    return data


def decode_d0(length, d):
    data = list(struct.unpack(">7Bb%dB" % (length - 10), d))
    data[5] = round(data[5] / 0xFF * 5, 3)
    data[6] = round(data[6] / 0xFF * 5, 3)
    data[8] = round(data[8] / 0xFF * 5, 3)
    data[9] = round(data[9] / 0xFF * 5, 3)
    return data


class SensorGroup(QGroupBox):

    def __init__(self, title, sensors):
        super().__init__(title)
        self.sensors = sensors
        self.rows = {}
        grid = QGridLayout(self)
        grid.setHorizontalSpacing(12)
        mono = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        for i, (name, (unit, _)) in enumerate(sensors.items()):
            label = QLabel(name + ":")
            value = QLabel("---")
            value.setFont(mono)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            value.setMinimumWidth(value.fontMetrics().horizontalAdvance("0000.0000"))
            unitl = QLabel(unit)
            grid.addWidget(label, i, 0, Qt.AlignRight)
            grid.addWidget(value, i, 1)
            grid.addWidget(unitl, i, 2)
            self.rows[name] = (label, value, unitl)
        grid.setColumnStretch(3, 1)
        grid.setRowStretch(len(sensors), 1)

    def update_values(self, data):
        for name, (_, idx) in self.sensors.items():
            if idx < len(data) and data[idx] is not None:
                self.rows[name][1].setText(str(data[idx]))

    def clear(self):
        for _, value, _ in self.rows.values():
            value.setText("---")

    def show_row(self, name, visible):
        for w in self.rows[name]:
            w.setVisible(visible)


class DataPage(QWidget):

    title = "Data Logging"
    icon = "monitor.png"

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.maintable = None
        self.scale = 0
        self.basefont = self.font()

        self.main_group = SensorGroup("Table 0x??", MAIN)
        self.o2_groups = {t: SensorGroup("Table 0x%x" % t, s) for t, s in O2.items()}
        self.d0_group = SensorGroup("Table 0xd0", D0)
        self.switch_group = SensorGroup("Table 0xd1", SWITCHES)

        inner = QWidget()
        cols = QHBoxLayout(inner)
        cols.addWidget(self.main_group, 3)
        mid = QVBoxLayout()
        for g in self.o2_groups.values():
            mid.addWidget(g)
        mid.addStretch()
        cols.addLayout(mid, 2)
        right = QVBoxLayout()
        right.addWidget(self.d0_group)
        right.addWidget(self.switch_group)
        right.addStretch()
        cols.addLayout(right, 2)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.NoFrame)
        scroll.setWidget(inner)
        self.inner = inner
        tip = QLabel("Ctrl + / Ctrl − to change text size")
        tip.setEnabled(False)
        lay = QVBoxLayout(self)
        lay.addWidget(scroll, 1)
        lay.addWidget(tip, 0, Qt.AlignRight)

        for i in range(len(SCALES)):
            QShortcut(QKeySequence("Ctrl+%d" % (i + 1)), self, lambda i=i: self.set_scale(i))
        QShortcut(QKeySequence.ZoomIn, self, lambda: self.set_scale(self.scale + 1))
        QShortcut(QKeySequence("Ctrl+="), self, lambda: self.set_scale(self.scale + 1))
        QShortcut(QKeySequence.ZoomOut, self, lambda: self.set_scale(self.scale - 1))
        self.reset()

    def set_scale(self, i):
        self.scale = max(0, min(len(SCALES) - 1, i))
        f = self.inner.font()
        f.setPointSizeF(self.basefont.pointSizeF() * SCALES[self.scale])
        f.setBold(self.scale > 0)
        for w in self.inner.findChildren(QWidget):
            wf = w.font()
            wf.setPointSizeF(f.pointSizeF())
            wf.setBold(f.bold())
            w.setFont(wf)

    def reset(self):
        self.maintable = None
        self.main_group.setTitle("Table 0x??")
        for g in [self.main_group, self.d0_group, self.switch_group] + list(self.o2_groups.values()):
            g.clear()
        for g in [self.d0_group, self.switch_group] + list(self.o2_groups.values()):
            g.setEnabled(False)
        for s in ("IACV pulse count", "IACV command"):
            self.main_group.show_row(s, True)
        self.main_group.show_row("Throttle grip", False)

    def on_state(self, state):
        self.main.worker.set_datalog(state == ECUSTATE.OK)
        if state != ECUSTATE.OK:
            self.reset()

    def set_busy(self, busy):
        pass

    def on_event(self, event, value):
        if event == "adapter.closed":
            self.reset()
        if event != "data":
            return
        t, length, rdata = value
        d = bytes(rdata[2:])
        try:
            if t in MAIN_TABLES:
                data = decode_main(t, d)
                self.main_group.update_values(data)
                if self.maintable is None:
                    self.maintable = t
                    self.main_group.setTitle("Table 0x%x" % t)
                    for s in ("IACV pulse count", "IACV command"):
                        self.main_group.show_row(s, t == 0x11)
                    self.main_group.show_row("Throttle grip", t == TBW_TABLE)
            elif t in self.o2_groups:
                self.o2_groups[t].update_values(decode_o2(d))
                self.o2_groups[t].setEnabled(True)
            elif self.maintable == TBW_TABLE:
                # The D0/D1 layouts differ on ride-by-wire ECUs: D1 holds the
                # gear and switches, and D0 is not decoded yet.
                if t == 0xD1:
                    self.switch_group.update_values(decode_switches(d))
                    self.switch_group.setEnabled(True)
            elif t == 0xD0:
                self.d0_group.update_values(decode_d0(length, d))
                self.d0_group.setEnabled(True)
        except (struct.error, IndexError) as e:
            log.debug("Unexpected length for table 0x%02x: %s", t, e)

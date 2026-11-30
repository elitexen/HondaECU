import os

from PySide6.QtCore import QByteArray, QObject, QSize, Qt, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__
from ..ecmids import ECM_IDs, lookup
from ..eculib import ECUSTATE, checksum8bitHonda
from ..worker import KlineWorker
from .common import STATE_INFO, icon, pixmap, scaled_font
from .datapage import DataPage
from .dialogs import LogWindow, PasswordDialog, SettingsDialog, usb_help_dialog
from .dtcpage import DTCPage
from .eeprompage import EEPROMPage
from .flashpage import FlashPage


class Bridge(QObject):
    """Carries events from the background threads to the GUI thread."""

    event = Signal(str, object)
    devices = Signal(list)


class MainWindow(QMainWindow):

    def __init__(self, config, monitor_factory, log_bridge=None, simulator=None):
        super().__init__()
        self.config = config
        self.simulator = simulator
        self.devices = []
        self.active_key = None
        self.busy = False
        self.state = ECUSTATE.UNKNOWN
        self.adapter_error = None

        self.setWindowTitle("HondaECU %s%s" % (__version__, " (simulator)" if simulator else ""))
        self.setWindowIcon(icon("honda.ico"))

        self.bridge = Bridge()
        self.worker = KlineWorker(self.bridge.event.emit, config.kline)

        # Adapter row
        self.adapters = QComboBox()
        self.adapters.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.adapters.setMinimumContentsLength(30)
        self.securebutton = QPushButton(icon("cog.png"), "Security Access…")
        self.securebutton.setEnabled(False)
        top = QHBoxLayout()
        top.addWidget(QLabel("Adapter:"))
        top.addWidget(self.adapters, 1)
        top.addWidget(self.securebutton)

        # Problem banner
        self.banner = QFrame()
        self.banner.setObjectName("banner")
        self.banner.setStyleSheet("#banner { background: rgba(240, 173, 78, 0.18); "
                                  "border: 1px solid rgba(240, 173, 78, 0.6); border-radius: 6px; }")
        self.bannertext = QLabel()
        self.bannertext.setWordWrap(True)
        self.bannerhelp = QPushButton("USB Setup Help")
        bl = QHBoxLayout(self.banner)
        warn = QLabel()
        warn.setPixmap(pixmap("warning.png", 24))
        bl.addWidget(warn, 0, Qt.AlignTop)
        bl.addWidget(self.bannertext, 1)
        bl.addWidget(self.bannerhelp, 0, Qt.AlignTop)
        self.banner.hide()

        # ECU header
        header = QFrame()
        header.setFrameShape(QFrame.StyledPanel)
        self.stateicon = QLabel()
        self.modell = QLabel()
        self.modell.setFont(scaled_font(self, 1.7, bold=True))
        self.pnl = QLabel()
        self.pnl.setFont(scaled_font(self, 1.15))
        self.statel = QLabel()
        self.statel.setFont(scaled_font(self, 1.15, bold=True))
        names = QVBoxLayout()
        names.setSpacing(0)
        names.addWidget(self.modell)
        names.addWidget(self.pnl)
        hl = QHBoxLayout(header)
        hl.addWidget(self.stateicon)
        hl.addLayout(names, 1)
        hl.addWidget(self.statel)

        # Pages
        self.nav = QListWidget()
        self.nav.setIconSize(QSize(24, 24))
        self.nav.setSpacing(2)
        self.nav.setFixedWidth(170)
        self.stack = QStackedWidget()
        self.pages = [FlashPage(self), EEPROMPage(self), DataPage(self), DTCPage(self)]
        for p in self.pages:
            QListWidgetItem(icon(p.icon), p.title, self.nav)
            self.stack.addWidget(p)
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.nav.setCurrentRow(0)
        body = QHBoxLayout()
        body.addWidget(self.nav)
        body.addWidget(self.stack, 1)

        central = QWidget()
        lay = QVBoxLayout(central)
        lay.addLayout(top)
        lay.addWidget(self.banner)
        lay.addWidget(header)
        lay.addLayout(body, 1)
        self.setCentralWidget(central)

        # Status bar
        self.ecmidl = QLabel()
        self.flashcountl = QLabel()
        self.dtccountl = QLabel()
        for w in (self.ecmidl, self.flashcountl, self.dtccountl):
            self.statusBar().addPermanentWidget(w)

        self.passwordd = PasswordDialog(self)
        self.settingsd = SettingsDialog(self)
        self.logwindow = LogWindow(self)
        if log_bridge is not None:
            log_bridge.message.connect(self.logwindow.append)

        self._build_menus()
        self.securebutton.clicked.connect(self.passwordd.start)
        self.bannerhelp.clicked.connect(lambda: usb_help_dialog(self).exec())
        self.adapters.currentIndexChanged.connect(self.on_adapter_selected)

        self.resize(940, 640)
        geom = config.get_ui("geometry")
        if geom:
            self.restoreGeometry(QByteArray.fromBase64(geom.encode()))

        self.on_state(ECUSTATE.UNKNOWN)
        self.bridge.event.connect(self.on_event)
        self.bridge.devices.connect(self.on_devices)
        self.monitor = monitor_factory(self.bridge.devices.emit)
        self.worker.start()
        self.monitor.start()

    def _action(self, menu, text, slot, shortcut=None):
        act = QAction(text, self)
        if shortcut is not None:
            act.setShortcut(shortcut)
        act.triggered.connect(slot)
        menu.addAction(act)
        return act

    def _build_menus(self):
        mb = self.menuBar()
        m = mb.addMenu("&File")
        self._action(m, "&Settings…", self.settingsd.exec, QKeySequence.Preferences)
        m.addSeparator()
        self._action(m, "&Quit", self.close, QKeySequence.Quit)
        m = mb.addMenu("&Tools")
        self._action(m, "Detect &map ID…", self.on_detect_map)
        self._action(m, "Validate bin &checksum…", self.on_bin_checksum)
        m = mb.addMenu("&Help")
        self._action(m, "&Debug log", self.logwindow.show, "Ctrl+L")
        self._action(m, "&Adapter statistics", self.on_stats)
        self._action(m, "&USB setup…", lambda: usb_help_dialog(self).exec())
        m.addSeparator()
        self._action(m, "&About HondaECU", self.on_about)
        if self.simulator is not None:
            m = mb.addMenu("Si&mulator")
            power = self._action(m, "ECU powered", lambda: None, "Ctrl+P")
            power.setCheckable(True)
            power.setChecked(True)
            power.toggled.connect(self.simulator.set_power)

    # ---------------------------------------------------------------- devices

    def on_devices(self, devices):
        self.devices = devices
        self.adapters.blockSignals(True)
        self.adapters.clear()
        for d in devices:
            self.adapters.addItem(icon("bullet_green.png" if d.usable else "bullet_red.png"), d.description)
        keys = [d.key for d in devices]
        if self.active_key in keys and devices[keys.index(self.active_key)].usable:
            self.adapters.setCurrentIndex(keys.index(self.active_key))
        else:
            usable = [i for i, d in enumerate(devices) if d.usable]
            self.adapters.setCurrentIndex(usable[0] if usable else (0 if devices else -1))
        self.adapters.blockSignals(False)
        self.on_adapter_selected(self.adapters.currentIndex())

    def on_adapter_selected(self, index):
        dev = self.devices[index] if 0 <= index < len(self.devices) else None
        key = dev.key if dev and dev.usable else None
        if key != self.active_key:
            self.active_key = key
            self.adapter_error = None
            self.worker.set_device(dev.open if key else None)
        self.update_banner()

    def update_banner(self):
        text = None
        index = self.adapters.currentIndex()
        dev = self.devices[index] if 0 <= index < len(self.devices) else None
        if not self.devices:
            text = "No FTDI adapter found. Plug in your K-line adapter."
        elif dev is not None and dev.problem:
            text = "<b>This adapter can't be opened.</b> " + dev.problem
        elif self.adapter_error:
            text = "<b>Adapter error:</b> %s<br>Retrying…" % self.adapter_error
        self.banner.setVisible(text is not None)
        self.bannertext.setText(text or "")
        self.bannerhelp.setVisible(bool(self.devices) and dev is not None and bool(dev.problem)
                                   or bool(self.adapter_error))

    # ----------------------------------------------------------------- events

    def on_event(self, event, value):
        if event == "state":
            self.on_state(value)
        elif event == "busy":
            self.busy = value
            self.adapters.setEnabled(not value)
            self.update_secure_button()
            for p in self.pages:
                p.set_busy(value)
        elif event == "ecmid":
            self.on_ecmid(value)
        elif event == "flashcount":
            self.flashcountl.setText("Flash count: %d" % value if value >= 0 else "")
        elif event == "dtccount":
            self.dtccountl.setText("DTCs: 0" if value == 0 else "")
        elif event == "dtc":
            self.dtccountl.setText("DTCs: %d" % len(set(c for codes in value.values() for c in codes)))
        elif event == "adapter.error":
            self.adapter_error = value
            self.update_banner()
        elif event == "adapter.open":
            self.adapter_error = None
            self.update_banner()
            self.statusBar().showMessage("Adapter opened", 3000)
        self.passwordd.on_event(event, value)
        for p in self.pages:
            p.on_event(event, value)

    def on_state(self, state):
        self.state = state
        text, img = STATE_INFO[state]
        self.stateicon.setPixmap(pixmap(img, 32))
        self.statel.setText(text)
        self.statel.setToolTip("state: %s" % state.name)
        if state in (ECUSTATE.OFF, ECUSTATE.UNKNOWN):
            self.modell.setText("No ECU" if state == ECUSTATE.OFF else "Waiting for ECU")
            self.pnl.setText("Connect the adapter and switch the ECU on" if self.active_key else "No adapter selected")
            for w in (self.ecmidl, self.flashcountl, self.dtccountl):
                w.setText("")
        elif state == ECUSTATE.SECURE:
            self.modell.setText("Unknown Model")
            self.pnl.setText("~ Security Access Mode ~")
        self.update_secure_button()
        self.passwordd.on_state(state)
        for p in self.pages:
            p.on_state(state)

    def update_secure_button(self):
        self.securebutton.setEnabled(self.state == ECUSTATE.OK and not self.busy)

    def on_ecmid(self, ecmid):
        self.pages[0].set_ecmid(ecmid)
        if not ecmid:
            return
        self.ecmidl.setText("ECM ID: %s" % " ".join("%02x" % b for b in ecmid))
        model, pn = lookup(ecmid)
        self.modell.setText(model)
        self.pnl.setText(pn)

    # ------------------------------------------------------------------ tools

    def _open_bin(self, caption):
        start = self.config.get_ui("lastdir", os.path.expanduser("~"))
        path, _ = QFileDialog.getOpenFileName(self, caption, start, "ECU dump (*.bin)")
        if path:
            self.config.set_ui("lastdir", os.path.dirname(path))
        return path

    def on_detect_map(self):
        path = self._open_bin("Open ECU dump file")
        if not path:
            return
        ecupn = os.path.splitext(os.path.basename(path))[0]
        for i in ECM_IDs.values():
            if ecupn == i["pn"] and "keihinaddr" in i:
                with open(path, "rb") as f:
                    byts = f.read()
                idadr = int(i["keihinaddr"], 16)
                mapid = byts[idadr:idadr + 7].decode("ascii", errors="replace")
                QMessageBox.information(self, "Map ID", "Map ID: %s" % mapid)
                return
        QMessageBox.information(self, "Map ID", "Map ID: unknown\n\nThe file name must be the ECU part number, "
                                                "e.g. 38770-MEL-D21.bin")

    def on_bin_checksum(self):
        path = self._open_bin("Open ECU dump file")
        if not path:
            return
        with open(path, "rb") as f:
            byts = f.read()
        good = checksum8bitHonda(byts) == 0
        QMessageBox.information(self, "Checksum", "%s\n\nChecksum: %s" % (os.path.basename(path),
                                                                           "good" if good else "bad"))

    def on_stats(self):
        stats = self.worker.stats()
        if stats is None:
            QMessageBox.information(self, "Adapter statistics", "No adapter is open.")
            return
        text = "\n".join("%s: %d" % (k.replace("_", " ").capitalize(), v) for k, v in stats.items())
        QMessageBox.information(self, "Adapter statistics", text)

    def on_about(self):
        QMessageBox.about(self, "About HondaECU",
                          "<h3>HondaECU %s</h3><p>A diagnostic and flashing tool for Honda ECUs.</p>"
                          "<p>Originally by Ryan Hope and contributors. Licensed under the GPL v3.</p>"
                          % __version__)

    # ------------------------------------------------------------------ close

    def closeEvent(self, event):
        if self.busy:
            if QMessageBox.warning(
                    self, "Operation in progress",
                    "The ECU is still being read or written. Quitting now may leave it needing recovery.\n\n"
                    "Quit anyway?", QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                event.ignore()
                return
        self.config.set_ui("geometry", bytes(self.saveGeometry().toBase64()).decode())
        self.config.save()
        self.monitor.stop()
        self.worker.stop()
        self.worker.join(3)
        self.logwindow.close()
        event.accept()

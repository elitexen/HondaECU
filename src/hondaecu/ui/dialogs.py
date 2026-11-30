import sys
import time
from collections import deque

from PySide6.QtCore import QRegularExpression, Qt, QTimer
from PySide6.QtGui import QAction, QFontDatabase, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..config import DEFAULTS
from ..eculib import ECUSTATE
from .common import scaled_font

DEFAULT_PASSWORD = b"HelloHowAreYou"


class PasswordDialog(QDialog):
    """Sends the security password, then walks the user through the power
    cycle that puts the ECU into security access (read) mode."""

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.waiting = False
        self.setWindowTitle("Security Access")

        self.fields = []
        grid = QGridLayout()
        grid.setHorizontalSpacing(4)
        mono = QFontDatabase.systemFont(QFontDatabase.FixedFont)
        hexval = QRegularExpressionValidator(QRegularExpression("[0-9A-Fa-f]{0,2}"), self)
        for i in range(len(DEFAULT_PASSWORD)):
            edit = QLineEdit()
            edit.setFont(mono)
            edit.setMaxLength(2)
            edit.setValidator(hexval)
            edit.setAlignment(Qt.AlignCenter)
            edit.setFixedWidth(edit.fontMetrics().horizontalAdvance("WWW") + 8)
            char = QLabel()
            char.setAlignment(Qt.AlignCenter)
            char.setEnabled(False)
            edit.textChanged.connect(lambda text, c=char: c.setText(self._char(text)))
            grid.addWidget(edit, 0, i)
            grid.addWidget(char, 1, i)
            self.fields.append(edit)
        self.set_password(DEFAULT_PASSWORD)
        box = QGroupBox("Password (hex bytes)")
        box.setLayout(grid)

        reset = QPushButton("Default")
        reset.clicked.connect(lambda: self.set_password(DEFAULT_PASSWORD))
        self.error = QLabel()
        self.error.setStyleSheet("color: #d33")
        entry = QWidget()
        el = QVBoxLayout(entry)
        el.setContentsMargins(0, 0, 0, 0)
        intro = QLabel("The password is sent the next time the ECU is switched on, which "
                       "puts it into security access mode for reading flash and EEPROM.")
        intro.setWordWrap(True)
        el.addWidget(intro)
        el.addWidget(box)
        row = QHBoxLayout()
        row.addWidget(self.error, 1)
        row.addWidget(reset)
        el.addLayout(row)

        self.instruction = QLabel()
        self.instruction.setAlignment(Qt.AlignCenter)
        self.instruction.setFont(scaled_font(self, 1.6, bold=True))
        self.instruction.setMinimumHeight(120)

        self.stack = QStackedWidget()
        self.stack.addWidget(entry)
        self.stack.addWidget(self.instruction)

        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self.on_ok)
        self.buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(self.stack)
        lay.addWidget(self.buttons)

    @staticmethod
    def _char(text):
        try:
            v = int(text, 16)
        except ValueError:
            return ""
        return chr(v) if 0x20 <= v < 0x7F else "·"

    def set_password(self, pw):
        for edit, b in zip(self.fields, pw):
            edit.setText("%02X" % b)

    def start(self):
        self.waiting = False
        self.error.setText("")
        self.stack.setCurrentIndex(0)
        self.buttons.button(QDialogButtonBox.Ok).show()
        self.show()
        self.raise_()

    def on_ok(self):
        try:
            passwd = [int(f.text(), 16) for f in self.fields]
        except ValueError:
            self.error.setText("Every byte needs a hex value (00–FF).")
            return
        self.waiting = True
        self.main.worker.request_password(passwd)
        self.instruction.setText("Turn OFF the ECU")
        self.stack.setCurrentIndex(1)
        self.buttons.button(QDialogButtonBox.Ok).hide()

    def reject(self):
        if self.waiting:
            self.main.worker.cancel_password()
        self.waiting = False
        super().reject()

    def on_state(self, state):
        if not self.waiting:
            return
        if state == ECUSTATE.SECURE:
            self.waiting = False
            self.accept()
            self.main.statusBar().showMessage("Security access granted", 5000)
        elif state == ECUSTATE.OFF:
            self.instruction.setText("Turn ON the ECU")

    def on_event(self, event, value):
        if event == "password" and self.waiting and not value:
            self.instruction.setText("The ECU did not accept the password.\nTurn it OFF and try again.")


class SettingsDialog(QDialog):

    def __init__(self, main):
        super().__init__(main)
        self.main = main
        self.setWindowTitle("Settings")

        self.retries = QSpinBox()
        self.retries.setRange(0, 20)
        self.retries.setSuffix(" attempts")
        self.timeout = self._seconds(0.01, 5.0, 3)
        self.kline_timeout = self._seconds(0.01, 5.0, 3)
        self.kline_wait = self._seconds(0.0, 1.0, 4)
        self.kline_testbytes = QSpinBox()
        self.kline_testbytes.setRange(1, 16)
        self.kline_testbytes.setSuffix(" bytes")

        form = QFormLayout()
        form.addRow("Retries:", self.retries)
        form.addRow("Response timeout:", self.timeout)
        form.addRow(QLabel("<b>K-line detection</b>"))
        form.addRow("Detection timeout:", self.kline_timeout)
        form.addRow("Echo wait:", self.kline_wait)
        form.addRow("Test bytes:", self.kline_testbytes)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel | QDialogButtonBox.RestoreDefaults)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        buttons.button(QDialogButtonBox.RestoreDefaults).clicked.connect(lambda: self.load(DEFAULTS))

        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(buttons)

    @staticmethod
    def _seconds(lo, hi, decimals):
        sb = QDoubleSpinBox()
        sb.setRange(lo, hi)
        sb.setDecimals(decimals)
        sb.setSingleStep(10 ** -(decimals - 1))
        sb.setSuffix(" s")
        return sb

    def load(self, values):
        self.retries.setValue(int(values["retries"]))
        self.timeout.setValue(float(values["timeout"]))
        self.kline_timeout.setValue(float(values["kline_timeout"]))
        self.kline_wait.setValue(float(values["kline_wait"]))
        self.kline_testbytes.setValue(int(values["kline_testbytes"]))

    def values(self):
        return {
            "retries": self.retries.value(),
            "timeout": round(self.timeout.value(), 3),
            "klinemethod": "loopback_ping",
            "kline_timeout": round(self.kline_timeout.value(), 3),
            "kline_wait": round(self.kline_wait.value(), 4),
            "kline_testbytes": self.kline_testbytes.value(),
        }

    def exec(self):
        self.load(self.main.config.kline)
        return super().exec()

    def accept(self):
        self.main.config.set_kline(self.values())
        self.main.worker.apply_settings(self.main.config.kline)
        super().accept()


class LogWindow(QMainWindow):

    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("HondaECU — Debug Log")
        self.resize(760, 480)
        self.starttime = time.time()
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setMaximumBlockCount(50000)
        self.text.setFont(QFontDatabase.systemFont(QFontDatabase.FixedFont))
        self.setCentralWidget(self.text)

        tb = self.addToolBar("Log")
        tb.setMovable(False)
        save = QAction("Save As…", self, shortcut="Ctrl+S", triggered=self.save)
        clear = QAction("Clear", self, triggered=lambda: (self.pending.clear(), self.text.clear()))
        tb.addAction(save)
        tb.addAction(clear)
        self.autoscroll = QCheckBox("Auto scroll")
        self.autoscroll.setChecked(True)
        tb.addSeparator()
        tb.addWidget(self.autoscroll)

        # Protocol logging can produce thousands of lines per second, so
        # buffer them and flush in batches while the window is visible.
        self.pending = deque(maxlen=50000)
        self.timer = QTimer(self, interval=150)
        self.timer.timeout.connect(self.flush)
        self.timer.start()

    def append(self, msg):
        self.pending.append("[%.4f] %s" % (time.time() - self.starttime, msg))

    def flush(self):
        if not self.pending or not self.isVisible():
            return
        lines = list(self.pending)
        self.pending.clear()
        bar = self.text.verticalScrollBar()
        pos = bar.value()
        self.text.appendPlainText("\n".join(lines))
        bar.setValue(bar.maximum() if self.autoscroll.isChecked() else pos)

    def save(self):
        path, _ = QFileDialog.getSaveFileName(self, "Save debug log", "hondaecu-log.txt", "Text files (*.txt)")
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(self.text.toPlainText())
            except OSError as e:
                QMessageBox.warning(self, "Save failed", str(e))


UDEV_RULE = 'SUBSYSTEM=="usb", ATTRS{idVendor}=="0403", MODE="0660", TAG+="uaccess"'

LINUX_HELP = """
<h3>Linux USB access</h3>
<p>HondaECU talks to the FTDI chip directly through libusb. Your user needs permission to
open the device. Install the udev rule (included as
<code>packaging/linux/70-hondaecu-ftdi.rules</code>) and reload:</p>
<pre>echo '%s' | sudo tee /etc/udev/rules.d/70-hondaecu-ftdi.rules
sudo udevadm control --reload-rules &amp;&amp; sudo udevadm trigger</pre>
<p>Then unplug and replug the adapter. The kernel's <code>ftdi_sio</code> serial driver is
detached automatically while HondaECU is using the adapter.</p>
""" % UDEV_RULE

WINDOWS_HELP = """
<h3>Windows USB driver</h3>
<p>HondaECU talks to the FTDI chip directly through libusb, so the adapter needs the
<b>WinUSB</b> (or libusbK) driver instead of the FTDI serial (VCP) driver:</p>
<ol>
<li>Download <a href="https://zadig.akeo.ie/">Zadig</a> and run it.</li>
<li>Choose <i>Options &gt; List All Devices</i> and select your FTDI / K-line adapter.</li>
<li>Pick <b>WinUSB</b> as the target driver and click <i>Replace Driver</i>.</li>
<li>Unplug and replug the adapter.</li>
</ol>
<p>To use the adapter as a COM port again later, reinstall the FTDI VCP driver from
Device Manager.</p>
"""


def usb_help_dialog(parent):
    dlg = QDialog(parent)
    dlg.setWindowTitle("USB Setup")
    dlg.resize(620, 400)
    text = QTextBrowser()
    text.setOpenExternalLinks(True)
    text.setHtml(WINDOWS_HELP if sys.platform == "win32" else LINUX_HELP)
    buttons = QDialogButtonBox(QDialogButtonBox.Close)
    buttons.rejected.connect(dlg.reject)
    lay = QVBoxLayout(dlg)
    lay.addWidget(text)
    if sys.platform.startswith("linux"):
        copy = buttons.addButton("Copy udev rule", QDialogButtonBox.ActionRole)
        from PySide6.QtWidgets import QApplication
        copy.clicked.connect(lambda: QApplication.clipboard().setText(UDEV_RULE))
    lay.addWidget(buttons)
    return dlg

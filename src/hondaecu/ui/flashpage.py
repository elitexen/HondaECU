import json
import os
import tarfile

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ..ecmids import ECM_IDs
from ..eculib import ECUSTATE, do_validation
from .common import WRITE_STATES, FilePicker, HexLineEdit, ProgressPanel

READ_FILTER = "ECU dump (*.bin)"
WRITE_FILTER = "HondaECU supported files (*.htf *.bin);;HondaECU tune file (*.htf);;ECU dump (*.bin)"


def load_htf(path):
    """Load a HondaECU tune file. Returns (bytes, offset or None, status)."""
    with tarfile.open(path, "r:xz") as tar:
        binmod = None
        metainfo = None
        for f in tar.getnames():
            if f == "metainfo.json":
                metainfo = json.load(tar.extractfile(f))
            else:
                b, e = os.path.splitext(f)
                if e == ".bin" and os.path.splitext(b)[1] == ".mod":
                    binmod = bytearray(tar.extractfile(f).read())
    if binmod is None or metainfo is None:
        raise ValueError("missing metainfo.json or .mod.bin")
    ea = int(metainfo["ecmidaddr"], 16)
    ka = int(metainfo["keihinaddr"], 16)
    if metainfo.get("rid") is not None:
        for i in range(5):
            binmod[ea + i] ^= 0xFF
        for i in range(7):
            binmod[ka + i] = ord(metainfo["rid"][i])
    _, status, byts = do_validation(binmod, len(binmod), int(metainfo["checksum"], 16))
    return byts, metainfo.get("offset"), status


class FlashPage(QWidget):

    title = "Flash"
    icon = "chip2.png"

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.state = None
        self.busy = False
        self.running = False
        self.pending = False
        self.byts = None
        self.htfoffset = None
        self.file_status = ""

        self.read_radio = QRadioButton("Read from ECU")
        self.write_radio = QRadioButton("Write to ECU")
        self.read_radio.setChecked(True)
        self.modes = QButtonGroup(self)
        self.modes.addButton(self.read_radio, 0)
        self.modes.addButton(self.write_radio, 1)
        moderow = QHBoxLayout()
        moderow.addWidget(self.read_radio)
        moderow.addWidget(self.write_radio)
        moderow.addStretch()

        self.picker = FilePicker(main.config, "Save ECU dump", READ_FILTER, save=True)
        self.offset = HexLineEdit("0x0")
        self.fixchecksum = QCheckBox("Fix checksum at")
        self.checksum = HexLineEdit(placeholder="e.g. 0x3FFF8")
        self.checksum.setEnabled(False)
        self.checksumrow = QWidget()
        cl = QHBoxLayout(self.checksumrow)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(self.fixchecksum)
        cl.addWidget(self.checksum)
        cl.addStretch()
        self.fileinfo = QLabel()
        self.fileinfo.setWordWrap(True)

        form = QFormLayout()
        form.addRow("Mode:", moderow)
        form.addRow("File:", self.picker)
        form.addRow("", self.fileinfo)
        form.addRow("Start offset:", self.offset)
        self.offsetlabel = form.labelForField(self.offset)
        form.addRow("Checksum:", self.checksumrow)
        self.checksumlabel = form.labelForField(self.checksumrow)
        box = QGroupBox("Flash memory")
        box.setLayout(form)

        self.progress = ProgressPanel()
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setEnabled(False)
        self.cancelbutton = QPushButton("Cancel")
        self.cancelbutton.hide()
        self.gobutton = QPushButton("Read")
        self.gobutton.setDefault(True)
        self.gobutton.setMinimumWidth(110)
        buttons = QHBoxLayout()
        buttons.addWidget(self.hint, 1)
        buttons.addWidget(self.cancelbutton)
        buttons.addWidget(self.gobutton)

        lay = QVBoxLayout(self)
        lay.addWidget(box)
        lay.addStretch()
        lay.addWidget(self.progress)
        lay.addLayout(buttons)

        self.debounce = QTimer(self, singleShot=True, interval=250)
        self.debounce.timeout.connect(self.validate_file)
        self.modes.idToggled.connect(self.on_mode)
        self.picker.changed.connect(lambda _: self.debounce.start())
        self.offset.textChanged.connect(lambda _: self.debounce.start())
        self.checksum.textChanged.connect(lambda _: self.debounce.start())
        self.fixchecksum.toggled.connect(self.on_fix)
        self.gobutton.clicked.connect(self.on_go)
        self.cancelbutton.clicked.connect(self.main.worker.cancel)
        self.on_mode()

    def is_read(self):
        return self.read_radio.isChecked()

    def on_mode(self, *_):
        read = self.is_read()
        self.picker.configure("Save ECU dump" if read else "Open ECU dump or tune file",
                              READ_FILTER if read else WRITE_FILTER, save=read)
        self.picker.set_path("")
        self.gobutton.setText("Read" if read else "Write")
        self.progress.reset()
        self.validate_file()

    def on_fix(self, checked):
        self.checksum.setEnabled(checked)
        self.validate_file()

    def set_ecmid(self, ecmid):
        cs = ECM_IDs.get(ecmid, {}).get("checksum")
        self.checksum.setPlaceholderText("%s for this ECU" % cs if cs else "e.g. 0x3FFF8")

    def validate_file(self):
        """Load and check the selected file once, when the inputs change."""
        self.byts = None
        self.htfoffset = None
        self.file_status = ""
        path = self.picker.path()
        read = self.is_read()
        htf = path.lower().endswith(".htf")
        self.offset.setVisible(not htf)
        self.offsetlabel.setVisible(not htf)
        self.checksumrow.setVisible(not read and not htf)
        self.checksumlabel.setVisible(not read and not htf)
        if read:
            if path and os.path.isdir(path):
                self.file_status = "That is a folder; choose a file name."
            self.fileinfo.setText(self.file_status)
            self.fileinfo.setVisible(bool(self.file_status))
            self.refresh()
            return
        if not path:
            self.fileinfo.setText("")
        elif not os.path.isfile(path):
            self.fileinfo.setText("File not found.")
        elif htf:
            try:
                byts, self.htfoffset, status = load_htf(path)
            except (tarfile.TarError, ValueError, KeyError, OSError, IndexError, TypeError) as e:
                self.fileinfo.setText("Not a valid HondaECU tune file (%s)." % e)
            else:
                self._set_validated(byts, status)
        else:
            checksum = -1
            if self.fixchecksum.isChecked():
                checksum = self.checksum.value()
                if checksum is None:
                    checksum = -1
            with open(path, "rb") as f:
                byts = bytearray(f.read())
            if checksum >= len(byts):
                self.fileinfo.setText("Checksum location is beyond the end of the file (%d bytes)." % len(byts))
            else:
                _, status, byts = do_validation(byts, len(byts), checksum)
                self._set_validated(byts, status)
        self.fileinfo.setVisible(bool(self.fileinfo.text()))
        self.refresh()

    def _set_validated(self, byts, status):
        size = "%s bytes (%.0f KB)" % (format(len(byts), ","), len(byts) / 1024)
        if status == "bad":
            self.fileinfo.setText("<span style='color:#d33'>✗ %s, checksum is <b>bad</b></span>. "
                                  "Enable <i>Fix checksum</i> and enter its location to correct it." % size)
        else:
            self.byts = byts
            self.fileinfo.setText("<span style='color:#2a2'>✓</span> %s, checksum %s" % (size, status))

    def requirement(self):
        """Why the action button is disabled, or None if it can run."""
        if self.busy or self.pending:
            return "Busy…"
        if self.is_read():
            if self.state != ECUSTATE.SECURE:
                return "Reading requires Security Access mode. Use the Security Access button first."
            if not self.picker.path() or os.path.isdir(self.picker.path()):
                return "Choose where to save the dump."
            if self.offset.value() is None:
                return "Enter a valid start offset."
        else:
            if self.state not in WRITE_STATES:
                return "Writing requires the ECU to be on (or in recovery/flash mode)."
            if self.byts is None:
                return "Choose a valid file to write."
            if self.htfoffset is None and self.offset.value() is None:
                return "Enter a valid start offset."
        return None

    def refresh(self):
        req = self.requirement()
        self.gobutton.setEnabled(req is None)
        self.hint.setText(req or "")
        idle = not (self.busy or self.pending)
        for w in (self.read_radio, self.write_radio, self.picker, self.offset, self.fixchecksum):
            w.setEnabled(idle)
        self.checksum.setEnabled(idle and self.fixchecksum.isChecked())

    def on_state(self, state):
        self.state = state
        if self.pending and not self.busy:
            # The ECU changed state before the worker started our request
            self.pending = self.running = False
            self.cancelbutton.hide()
            self.main.worker.clear_requests()
            self.progress.reset("Cancelled: the ECU state changed")
        self.refresh()

    def set_busy(self, busy):
        self.busy = busy
        self.pending = False
        if not busy:
            self.running = False
            self.cancelbutton.hide()
        self.refresh()

    def on_go(self):
        if self.is_read():
            path = self.picker.path()
            if self.picker.needs_overwrite_confirmation() and QMessageBox.question(
                    self, "Overwrite file?", "%s already exists. Overwrite it?" % os.path.basename(path)) \
                    != QMessageBox.Yes:
                return
            self.running = True
            self.cancelbutton.show()
            self.progress.reset("Starting read…")
            self.main.worker.request_read_flash(path, self.offset.value())
        else:
            offset = int(self.htfoffset, 16) if self.htfoffset is not None else self.offset.value()
            if not self.confirm_write(offset):
                return
            self.running = True
            self.progress.reset("Preparing to write…")
            self.main.worker.request_write_flash(self.byts, offset)
        self.pending = True
        self.refresh()

    def confirm_write(self, offset):
        msg = QMessageBox(QMessageBox.Warning, "Write ECU flash",
                          "Write %s (%d bytes) to the ECU at offset 0x%X?" % (
                              os.path.basename(self.picker.path()), len(self.byts), offset),
                          QMessageBox.Cancel, self)
        msg.setInformativeText("This erases the ECU first. Do not turn off the ECU or unplug the adapter "
                               "until the write has finished, or the ECU may need recovery.")
        write = msg.addButton("Erase and Write", QMessageBox.DestructiveRole)
        msg.setDefaultButton(QMessageBox.Cancel)
        msg.exec()
        return msg.clickedButton() is write

    def on_event(self, event, value):
        if not self.running:
            return
        if event in ("read.progress", "write.progress"):
            self.progress.update_progress(value[0], ("Read: " if event == "read.progress" else "Write: ")
                                          + (value[1] or ""), force=value[0] == 100)
        elif event == "read.result":
            self.progress.reset("Read: %s" % value)
            self._report("Read", value)
        elif event == "write.result":
            self.progress.update_progress(100 if value == "good" else 0, "Write: %s" % value, force=True)
            self._report("Write", value)

    def _report(self, what, result):
        if result in ("good", "fixed"):
            QMessageBox.information(self, what + " complete", "%s complete (checksum %s)." % (what, result))
        elif result == "interrupted":
            QMessageBox.warning(self, what + " interrupted", "%s was interrupted." % what)
        else:
            QMessageBox.warning(self, what + " failed", "%s finished with result: %s" % (what, result))

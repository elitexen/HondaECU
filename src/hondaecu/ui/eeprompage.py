import os

from PySide6.QtWidgets import (
    QButtonGroup,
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

from ..eculib import ECUSTATE
from .common import FilePicker, ProgressPanel

FILTER = "EEPROM dump (*.bin)"
MODES = ("Read", "Write", "Format")


class EEPROMPage(QWidget):

    title = "EEPROM"
    icon = "save.png"

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.state = None
        self.busy = False
        self.pending = False
        self.running = False
        self.byts = None

        self.modes = QButtonGroup(self)
        moderow = QHBoxLayout()
        for i, m in enumerate(MODES):
            rb = QRadioButton(m)
            self.modes.addButton(rb, i)
            moderow.addWidget(rb)
        moderow.addStretch()
        self.modes.button(0).setChecked(True)

        self.picker = FilePicker(main.config, "Save EEPROM dump", FILTER, save=True)
        self.fileinfo = QLabel()
        self.fill00 = QRadioButton("0x00")
        self.fillff = QRadioButton("0xFF")
        self.fill00.setChecked(True)
        self.fills = QButtonGroup(self)
        self.fills.addButton(self.fill00, 0)
        self.fills.addButton(self.fillff, 1)
        self.fillrow = QWidget()
        fl = QHBoxLayout(self.fillrow)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.addWidget(self.fill00)
        fl.addWidget(self.fillff)
        fl.addStretch()

        form = QFormLayout()
        form.addRow("Mode:", moderow)
        form.addRow("File:", self.picker)
        self.filelabel = form.labelForField(self.picker)
        form.addRow("", self.fileinfo)
        form.addRow("Fill byte:", self.fillrow)
        self.filllabel = form.labelForField(self.fillrow)
        box = QGroupBox("EEPROM")
        box.setLayout(form)

        self.progress = ProgressPanel()
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setEnabled(False)
        self.gobutton = QPushButton("Read")
        self.gobutton.setMinimumWidth(110)
        buttons = QHBoxLayout()
        buttons.addWidget(self.hint, 1)
        buttons.addWidget(self.gobutton)

        lay = QVBoxLayout(self)
        lay.addWidget(box)
        lay.addStretch()
        lay.addWidget(self.progress)
        lay.addLayout(buttons)

        self.modes.idToggled.connect(self.on_mode)
        self.picker.changed.connect(self.validate_file)
        self.gobutton.clicked.connect(self.on_go)
        self.on_mode()

    def mode(self):
        return self.modes.checkedId()

    def on_mode(self, *_):
        m = self.mode()
        self.picker.configure("Save EEPROM dump" if m == 0 else "Open EEPROM dump", FILTER, save=m == 0)
        self.picker.set_path("")
        for w in (self.picker, self.filelabel):
            w.setVisible(m != 2)
        self.fillrow.setVisible(m == 2)
        self.filllabel.setVisible(m == 2)
        self.gobutton.setText(MODES[m])
        self.progress.reset()
        self.validate_file()

    def validate_file(self, *_):
        self.byts = None
        self.fileinfo.setText("")
        path = self.picker.path()
        if self.mode() == 1 and path:
            if not os.path.isfile(path):
                self.fileinfo.setText("File not found.")
            else:
                size = os.path.getsize(path)
                if size in (256, 512):
                    with open(path, "rb") as f:
                        self.byts = f.read()
                    self.fileinfo.setText("%d bytes" % size)
                else:
                    self.fileinfo.setText("EEPROM dumps must be 256 or 512 bytes (this file is %d)." % size)
        self.fileinfo.setVisible(self.mode() != 2 and bool(self.fileinfo.text()))
        self.refresh()

    def requirement(self):
        if self.busy or self.pending:
            return "Busy…"
        if self.state != ECUSTATE.SECURE:
            return "EEPROM access requires Security Access mode. Use the Security Access button first."
        m = self.mode()
        if m == 0 and (not self.picker.path() or os.path.isdir(self.picker.path())):
            return "Choose where to save the dump."
        if m == 1 and self.byts is None:
            return "Choose a valid EEPROM dump to write."
        return None

    def refresh(self):
        req = self.requirement()
        self.gobutton.setEnabled(req is None)
        self.hint.setText(req or "")
        idle = not (self.busy or self.pending)
        for b in self.modes.buttons() + self.fills.buttons() + [self.picker]:
            b.setEnabled(idle)

    def on_state(self, state):
        self.state = state
        if self.pending and not self.busy:
            self.pending = self.running = False
            self.main.worker.clear_requests()
            self.progress.reset("Cancelled: the ECU state changed")
        self.refresh()

    def set_busy(self, busy):
        self.busy = busy
        self.pending = False
        if not busy:
            self.running = False
        self.refresh()

    def on_go(self):
        m = self.mode()
        if m == 0:
            path = self.picker.path()
            if self.picker.needs_overwrite_confirmation() and QMessageBox.question(
                    self, "Overwrite file?", "%s already exists. Overwrite it?" % os.path.basename(path)) \
                    != QMessageBox.Yes:
                return
            self.main.worker.request_eeprom("read", path)
        else:
            if m == 1:
                text = "Write %s to the ECU EEPROM?" % os.path.basename(self.picker.path())
            else:
                text = "Erase the ECU EEPROM, filling it with %s?" % ("0xFF" if self.fillff.isChecked() else "0x00")
            if QMessageBox.warning(self, MODES[m] + " EEPROM", text, QMessageBox.Yes | QMessageBox.Cancel,
                                   QMessageBox.Cancel) != QMessageBox.Yes:
                return
            if m == 1:
                self.main.worker.request_eeprom("write", self.byts)
            else:
                self.main.worker.request_eeprom("format", self.fills.checkedId())
        self.pending = self.running = True
        self.progress.reset("Starting…")
        self.refresh()

    def on_event(self, event, value):
        if not self.running:
            return
        what = {"read_eeprom": "Read", "write_eeprom": "Write", "format_eeprom": "Format"}
        base, _, kind = event.partition(".")
        if base not in what:
            return
        if kind == "progress":
            self.progress.update_progress(value[0], "%s EEPROM: %d%%" % (what[base], value[0]))
        elif kind == "result":
            ok = value == "good"
            self.progress.update_progress(100 if ok else 0, "%s EEPROM: %s" % (what[base], value), force=True)
            if ok:
                QMessageBox.information(self, "EEPROM", "%s EEPROM complete." % what[base])
            else:
                QMessageBox.warning(self, "EEPROM", "%s EEPROM finished with result: %s" % (what[base], value))

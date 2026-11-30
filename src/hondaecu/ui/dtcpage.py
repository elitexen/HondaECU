from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..eculib import DTC, ECUSTATE


class DTCPage(QWidget):

    title = "Trouble Codes"
    icon = "warning.png"

    def __init__(self, main):
        super().__init__()
        self.main = main
        self.state = None
        self.busy = False
        self.count = -1
        self.codes = 0
        self.current = 0

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["DTC", "Description", "Current", "Past"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setAlternatingRowColors(True)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(1, QHeaderView.Stretch)
        hh.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(3, QHeaderView.ResizeToContents)

        self.summary = QLabel()
        self.clearbutton = QPushButton("Clear Codes")
        row = QHBoxLayout()
        row.addWidget(self.summary, 1)
        row.addWidget(self.clearbutton)

        lay = QVBoxLayout(self)
        lay.addWidget(self.table, 1)
        lay.addLayout(row)

        self.clearbutton.clicked.connect(self.on_clear)
        self.refresh()

    def refresh(self):
        ok = self.state == ECUSTATE.OK
        self.clearbutton.setEnabled(ok and not self.busy and self.count > 0)
        if not ok:
            self.summary.setText("Turn the ECU on to read trouble codes.")
        elif self.count < 0:
            self.summary.setText("Reading trouble codes…")
        elif self.count == 0:
            self.summary.setText("No trouble codes stored.")
        else:
            self.summary.setText("%d trouble code%s, %d current." % (
                self.codes, "" if self.codes == 1 else "s", self.current))

    def on_clear(self):
        if QMessageBox.question(self, "Clear trouble codes",
                                "Clear all stored trouble codes from the ECU?") == QMessageBox.Yes:
            self.clearbutton.setEnabled(False)
            self.main.worker.request_clear_codes()

    def on_state(self, state):
        self.state = state
        self.main.worker.set_dtc_polling(state == ECUSTATE.OK)
        if state != ECUSTATE.OK:
            self.table.setRowCount(0)
            self.count = -1
        self.refresh()

    def set_busy(self, busy):
        self.busy = busy
        self.refresh()

    def on_event(self, event, value):
        if event == "dtccount":
            self.count = value
            if value <= 0:
                self.table.setRowCount(0)
            self.refresh()
        elif event == "dtc":
            codes = {}
            for code in value.get(hex(0x74), []):
                codes.setdefault(code, [DTC.get(code, "Unknown"), False, False])[1] = True
            for code in value.get(hex(0x73), []):
                codes.setdefault(code, [DTC.get(code, "Unknown"), False, False])[2] = True
            self.codes = len(codes)
            self.current = sum(1 for c in codes.values() if c[1])
            self.refresh()
            self.table.setRowCount(len(codes))
            for r, (code, (desc, cur, past)) in enumerate(sorted(codes.items())):
                for c, text in enumerate([code, desc, "●" if cur else "", "●" if past else ""]):
                    item = QTableWidgetItem(text)
                    if c != 1:
                        item.setTextAlignment(Qt.AlignCenter)
                    self.table.setItem(r, c, item)

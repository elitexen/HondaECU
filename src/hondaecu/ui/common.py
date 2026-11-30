import os
import time
from pathlib import Path

from PySide6.QtCore import QObject, QRegularExpression, Qt, Signal
from PySide6.QtGui import QFont, QIcon, QPixmap, QRegularExpressionValidator
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..eculib import ECUSTATE

IMAGES = Path(__file__).resolve().parent.parent / "images"

STATE_INFO = {
    ECUSTATE.OFF: ("ECU off", "bullet_black.png"),
    ECUSTATE.UNKNOWN: ("No response", "bullet_black.png"),
    ECUSTATE.OK: ("Connected", "bullet_green.png"),
    ECUSTATE.FLASH: ("Flash mode", "bullet_blue.png"),
    ECUSTATE.SECURE: ("Security access", "bullet_purple.png"),
    ECUSTATE.RECOVER_OLD: ("Recovery mode", "bullet_yellow.png"),
    ECUSTATE.RECOVER_NEW: ("Recovery mode", "bullet_yellow.png"),
}

WRITE_STATES = (ECUSTATE.OK, ECUSTATE.RECOVER_NEW, ECUSTATE.RECOVER_OLD, ECUSTATE.FLASH)


def asset(name):
    return str(IMAGES / name)


def icon(name):
    return QIcon(asset(name))


def pixmap(name, size=None):
    pm = QPixmap(asset(name))
    if size:
        pm = pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return pm


def scaled_font(widget, factor, bold=False):
    f = QFont(widget.font())
    f.setPointSizeF(f.pointSizeF() * factor)
    f.setBold(bold)
    return f


def parse_hex(text):
    """Parse '0x1F', '1f' or '' (None). Raises ValueError on garbage."""
    text = text.strip()
    if not text:
        return None
    return int(text, 16)


class HexLineEdit(QLineEdit):

    def __init__(self, text="", placeholder="", parent=None):
        super().__init__(text, parent)
        self.setValidator(QRegularExpressionValidator(QRegularExpression(r"(0[xX])?[0-9A-Fa-f]{0,8}"), self))
        self.setPlaceholderText(placeholder)
        self.setMaximumWidth(140)

    def value(self):
        try:
            return parse_hex(self.text())
        except ValueError:
            return None


class FilePicker(QWidget):
    """A path field with a Browse button. `save` selects a save dialog."""

    changed = Signal(str)

    def __init__(self, config, caption, filters, save=False, parent=None):
        super().__init__(parent)
        self.config = config
        self.caption = caption
        self.filters = filters
        self.save = save
        self.dialog_path = None
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Choose a file…")
        self.edit.setClearButtonEnabled(True)
        self.button = QPushButton(icon("folder.png"), "Browse…")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.edit, 1)
        lay.addWidget(self.button)
        self.button.clicked.connect(self.browse)
        self.edit.textChanged.connect(self.changed)

    def configure(self, caption, filters, save):
        self.caption, self.filters, self.save = caption, filters, save

    def path(self):
        return self.edit.text().strip()

    def set_path(self, path):
        self.edit.setText(path)

    def needs_overwrite_confirmation(self):
        """True if saving would silently replace a file the user typed in
        (the save dialog already asks when a file is chosen with Browse)."""
        path = self.path()
        return os.path.exists(path) and path != self.dialog_path

    def browse(self):
        start = self.path() or self.config.get_ui("lastdir", os.path.expanduser("~"))
        if self.save:
            path, _ = QFileDialog.getSaveFileName(self, self.caption, start, self.filters)
            if path and not os.path.splitext(path)[1]:
                path += ".bin"
        else:
            path, _ = QFileDialog.getOpenFileName(self, self.caption, start, self.filters)
        if path:
            self.config.set_ui("lastdir", os.path.dirname(path))
            self.dialog_path = path
            self.set_path(path)


class ProgressPanel(QWidget):
    """Progress bar plus status line. A negative percentage means
    'unknown length' and shows a busy indicator. Updates are throttled."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(False)
        self.label = QLabel(" ")
        self.label.setAlignment(Qt.AlignCenter)
        self.label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.bar)
        lay.addWidget(self.label)
        self._last = 0.0

    def update_progress(self, pct, text, force=False):
        now = time.monotonic()
        if not force and now - self._last < 0.05:
            return
        self._last = now
        if pct is None:
            pass
        elif pct < 0:
            self.bar.setRange(0, 0)
        else:
            self.bar.setRange(0, 100)
            self.bar.setValue(int(pct))
        if text is not None:
            self.label.setText(text)

    def reset(self, text=" "):
        self.bar.setRange(0, 100)
        self.bar.setValue(0)
        self.label.setText(text)


class LogBridge(QObject):
    """Thread-safe bridge from the `logging` module to the GUI."""

    message = Signal(str)

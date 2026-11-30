import argparse
import logging
import sys
import traceback

from . import __version__


class _QtLogHandler(logging.Handler):

    def __init__(self, bridge):
        super().__init__()
        self.bridge = bridge

    def emit(self, record):
        try:
            self.bridge.message.emit(self.format(record))
        except RuntimeError:
            pass    # bridge already destroyed during shutdown


def main(argv=None):
    parser = argparse.ArgumentParser(prog="hondaecu", description="A diagnostic and flashing tool for Honda ECUs")
    parser.add_argument("--simulate", action="store_true", help="use a simulated ECU instead of real hardware")
    parser.add_argument("--debug", action="store_true", help="also print the debug log to the console")
    parser.add_argument("-V", "--version", action="version", version=__version__)
    args, qt_args = parser.parse_known_args(argv)

    from PySide6.QtWidgets import QApplication, QMessageBox

    from .config import Config
    from .ui.common import LogBridge
    from .ui.mainwindow import MainWindow
    from .usbmon import SimulatedMonitor, USBMonitor

    logging.basicConfig(level=logging.DEBUG if args.debug else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    for h in logging.getLogger().handlers:
        h.setLevel(logging.DEBUG if args.debug else logging.WARNING)
    logging.getLogger("hondaecu").setLevel(logging.DEBUG)

    app = QApplication([sys.argv[0]] + qt_args)
    app.setApplicationName("HondaECU")
    app.setOrganizationName("MCUInnovationsInc")
    app.setApplicationVersion(__version__)
    if sys.platform.startswith("linux"):
        app.setStyle("Fusion")

    log_bridge = LogBridge()
    handler = _QtLogHandler(log_bridge)
    handler.setFormatter(logging.Formatter("%(message)s"))
    handler.setLevel(logging.DEBUG)
    logging.getLogger("hondaecu").addHandler(handler)

    def excepthook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        logging.getLogger("hondaecu").error(text)
        QMessageBox.critical(None, "Unexpected error", "An unexpected error occurred:\n\n%s" % value)

    sys.excepthook = excepthook

    simulator = None
    if args.simulate:
        from .sim import SimulatedECU
        simulator = SimulatedECU()
        def monitor(cb):
            return SimulatedMonitor(cb, simulator)
    else:
        monitor = USBMonitor

    window = MainWindow(Config(), monitor, log_bridge=log_bridge, simulator=simulator)
    window.show()
    return app.exec()

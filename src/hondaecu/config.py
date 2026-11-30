"""Persistent user settings (an INI file in the platform config directory)."""

import configparser
import os

from platformdirs import user_config_dir

DEFAULTS = {
    "retries": "3",
    "timeout": "0.2",
    "klinemethod": "loopback_ping",
    "kline_timeout": "0.1",
    "kline_wait": "0.002",
    "kline_testbytes": "1",
}


class Config:

    def __init__(self, path=None):
        if path is None:
            path = os.path.join(user_config_dir("HondaECU", "MCUInnovationsInc", roaming=True), "hondaecu.ini")
        self.path = path
        self.parser = configparser.ConfigParser()
        if os.path.isfile(path):
            try:
                self.parser.read(path, encoding="utf-8")
            except configparser.Error:
                pass
        for k, v in DEFAULTS.items():
            self.parser["DEFAULT"].setdefault(k, v)
        # poll_modem_status was removed from eculib
        self.parser["DEFAULT"]["klinemethod"] = "loopback_ping"
        if "ui" not in self.parser:
            self.parser["ui"] = {}

    @property
    def kline(self):
        return {k: self.parser["DEFAULT"][k] for k in DEFAULTS}

    def set_kline(self, values):
        for k, v in values.items():
            self.parser["DEFAULT"][k] = str(v)
        self.save()

    def get_ui(self, key, fallback=""):
        return self.parser["ui"].get(key, fallback)

    def set_ui(self, key, value):
        self.parser["ui"][key] = str(value)

    def save(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as f:
            self.parser.write(f)

"""K-line communication library for Honda ECUs.

Vendored from eculib 1.0.37 (Ryan Hope / MCU Innovations, GPL-3). The upstream
repository no longer exists and the only surviving copies of that release are
decompiled bytecode, so this is a cleaned-up reconstruction. Protocol bytes and
timing are unchanged; control flow mangled by the decompiler was restored using
the earlier, original-source releases as a reference.
"""

from .adapter import KlineAdapter, KlineMixin, ftdi_errno
from .honda import (
    DTC,
    ECU,
    ECUSTATE,
    HondaECU,
    checksum8bit,
    checksum8bitHonda,
    do_validation,
    format_message,
    format_read,
    validate_checksums,
)

__all__ = [
    "DTC",
    "ECU",
    "ECUSTATE",
    "HondaECU",
    "KlineAdapter",
    "KlineMixin",
    "checksum8bit",
    "checksum8bitHonda",
    "do_validation",
    "format_message",
    "format_read",
    "ftdi_errno",
    "validate_checksums",
]

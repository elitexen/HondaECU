"""HondaECU: a diagnostic and flashing tool for Honda ECUs."""

try:
    from importlib.metadata import PackageNotFoundError, version

    __version__ = version("hondaecu")
except PackageNotFoundError:
    __version__ = "2.0.0.dev0"

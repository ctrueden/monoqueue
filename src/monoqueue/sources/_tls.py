#
# This is free and unencumbered software released into the public domain.
# See the UNLICENSE file for details.
#
# ------------------------------------------------------------------------
# sources/_tls.py
# ------------------------------------------------------------------------

"""
TLS options shared by several sources.
"""

from pathlib import Path


def tls_verify(value):
    """
    Interpret a source's verify option: true, false, or a CA bundle's path.
    """
    if value.lower() in ("false", "no", "off", "0"):
        return False
    if value.lower() in ("true", "yes", "on", "1"):
        return True
    if Path(value).expanduser().exists():
        return str(Path(value).expanduser())  # A CA bundle or directory.
    raise ValueError(
        f"verify must be true, false, or the path of a CA bundle or directory, not: {value!r}"
    )

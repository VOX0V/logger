"""Safeguards for uploaded Excel files: an .xlsx is a ZIP archive, so a decompression bomb is possible."""
import io
import re
import zipfile

MAX_UNCOMPRESSED = 200 * 1024 * 1024      # total uncompressed size
MAX_ENTRIES = 2000
MAX_RATIO = 200                            # uncompressed / compressed


def check_xlsx(source):
    """`source`: bytes or path. Raises ValueError if the archive is invalid or suspicious."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(source) if isinstance(source, (bytes, bytearray)) else source)
    except (zipfile.BadZipFile, OSError):
        raise ValueError("The Excel file is unreadable or corrupted.")
    with archive:
        infos = archive.infolist()
        total = sum(i.file_size for i in infos)
        packed = sum(i.compress_size for i in infos) or 1
        if len(infos) > MAX_ENTRIES or total > MAX_UNCOMPRESSED or (total > 20 * 1024 * 1024 and total / packed > MAX_RATIO):
            raise ValueError("Excel file rejected: excessive uncompressed content.")


_NUMBER = re.compile(r"^[+-]?\d+([.,]\d+)?$")


def neutralize_formula(value):
    """Formula injection (CSV/Excel): a text cell starting with = + - @ would be executed on opening."""
    if isinstance(value, str) and value:
        first = value[0]
        if first in "=@\t\r" or (first in "+-" and not _NUMBER.match(value.strip())):
            return "'" + value
    return value

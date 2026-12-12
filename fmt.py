"""Human-readable size formatting.

RAM is shown in binary units (what dmidecode reports, and what people call "16 GB").
Disks are shown in decimal units (what the box says: "512 GB SSD").
"""


def _trim(x: float, digits: int = 1) -> str:
    s = f"{x:.{digits}f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def bytes_bin(n):
    if n is None:
        return None
    if n >= 1 << 30:
        return f"{_trim(n / (1 << 30))} GB"
    return f"{_trim(n / (1 << 20), 0)} MB"


def bytes_dec(n):
    if n is None:
        return None
    if n >= 10**12:
        return f"{_trim(n / 10**12, 2)} TB"
    if n >= 10**9:
        return f"{_trim(n / 10**9, 0)} GB"
    return f"{_trim(n / 10**6, 0)} MB"

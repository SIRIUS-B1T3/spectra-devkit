"""Linux: /proc/self/statm → ANLIK yerleşik bellek."""
import os

KIND = "current"


def rss_bytes():
    try:
        with open("/proc/self/statm") as f: return int(f.read().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, ValueError, IndexError): return None

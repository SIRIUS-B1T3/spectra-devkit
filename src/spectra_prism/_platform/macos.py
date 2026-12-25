"""macOS: getrusage(ru_maxrss) → TEPE bellek (anlık değil; ucuz anlık okuma için Mach API gerekir). ⚠ Gerçek macOS'ta doğrulanmadı."""
KIND = "peak"


def rss_bytes():
    try:
        import resource
        return int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)       # macOS'ta bayt cinsinden
    except Exception: return None

"""Uçuş kayıt kutusu: hem SÜRE (varsayılan 60 sn) hem ADET sınırlı dairesel tampon — bellek her durumda sınırlıdır."""
from __future__ import annotations

import time
from collections import deque


class Ring:
    def __init__(self, seconds: float = 60.0, maxlen: int = 20000):
        self.seconds, self._d = seconds, deque(maxlen=maxlen)

    def append(self, ev: dict) -> None:
        self._d.append(ev)                                   # deque.append atomiktir → yakalama yolunda kilit yok
        cutoff = time.perf_counter() - self.seconds
        while self._d and self._d[0].get("mono", cutoff) < cutoff:
            try: self._d.popleft()
            except IndexError: break

    def window(self, seconds: float | None = None, limit: int | None = None) -> list[dict]:
        items = list(self._d)
        if seconds is not None:
            cutoff = time.perf_counter() - seconds
            items = [e for e in items if e.get("mono", cutoff) >= cutoff]
        return items[-limit:] if limit else items

    def __len__(self) -> int: return len(self._d)

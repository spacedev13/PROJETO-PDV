from __future__ import annotations

from threading import Lock
from time import monotonic
from urllib.error import URLError
from urllib.request import Request, urlopen

from pdv.config import settings

_cache_lock = Lock()
_last_checked_at = 0.0
_last_result = False


def internet_available() -> bool:
    """Retorna se o servidor local alcança um destino público conhecido.

    O resultado é curto em cache para não criar uma chamada externa a cada
    atualização da interface. Isso mede conectividade de internet, não a
    disponibilidade fiscal da SEFAZ.
    """

    global _last_checked_at, _last_result
    now = monotonic()
    with _cache_lock:
        if now - _last_checked_at < settings.internet_probe_cache_seconds:
            return _last_result
        try:
            request = Request(settings.internet_probe_url, method="HEAD")
            with urlopen(request, timeout=settings.internet_probe_timeout_seconds) as response:
                result = 200 <= int(response.status) < 400
        except (OSError, URLError, ValueError):
            result = False
        _last_checked_at = now
        _last_result = result
        return result

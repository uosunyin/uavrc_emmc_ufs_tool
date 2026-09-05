"""HTTPS helpers: use OS trust (truststore) and certifi fallback for frozen/desktop builds."""

from __future__ import annotations

import os
import ssl
import sys
import threading
import urllib.error
import urllib.request
from typing import Any, List, Optional, Tuple

_chain_lock = threading.Lock()
_context_chain: Optional[List[Tuple[str, ssl.SSLContext]]] = None
_https_preferred: Optional[Tuple[str, ssl.SSLContext]] = None


def _is_https(url_or_req: Any) -> bool:
    if isinstance(url_or_req, urllib.request.Request):
        u = url_or_req.full_url or ""
    else:
        u = str(url_or_req)
    return u.lower().startswith("https:")


def _build_context_chain() -> List[Tuple[str, ssl.SSLContext]]:
    out: List[Tuple[str, ssl.SSLContext]] = []
    try:
        import truststore

        out.append(("truststore", truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)))
    except Exception:
        pass
    try:
        import certifi

        cafile = certifi.where()
        if cafile and os.path.isfile(cafile):
            out.append(("certifi", ssl.create_default_context(cafile=cafile)))
    except Exception:
        pass
    out.append(("default", ssl.create_default_context()))
    return out


def ssl_context_chain() -> List[Tuple[str, ssl.SSLContext]]:
    """Ordered (label, SSLContext) for HTTPS: truststore, certifi, then platform default."""
    global _context_chain
    with _chain_lock:
        if _context_chain is None:
            _context_chain = _build_context_chain()
        return list(_context_chain)


def ssl_diag_snapshot() -> str:
    """Single-line, non-sensitive diagnostics for support logs."""
    parts = [f"python={sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"]
    chain_labels = [name for name, _ in ssl_context_chain()]
    parts.append(f"ssl_chain={'+'.join(chain_labels)}")
    try:
        import certifi

        p = certifi.where()
        parts.append(f"certifi_path={'ok' if p and os.path.isfile(p) else 'missing'}")
    except Exception as e:
        parts.append(f"certifi_path=err:{type(e).__name__}")
    pref = _https_preferred[0] if _https_preferred else "none"
    parts.append(f"https_preferred={pref}")
    return "; ".join(parts)


def urlopen_verified(
    url: Any,
    data: Optional[bytes] = None,
    timeout: Optional[float] = None,
    *,
    cadefault: bool = False,
    cafile: Optional[str] = None,
    capath: Optional[str] = None,
    context: Optional[ssl.SSLContext] = None,
) -> Any:
    """
    urllib.request.urlopen compatible entry for str/Request.
    For https://, applies truststore → certifi → default contexts (with fast path after first success).
    """
    if context is not None or cafile is not None or capath is not None or cadefault:
        return urllib.request.urlopen(
            url,
            data=data,
            timeout=timeout,
            cadefault=cadefault,
            cafile=cafile,
            capath=capath,
            context=context,
        )
    if not _is_https(url):
        return urllib.request.urlopen(url, data=data, timeout=timeout)

    global _https_preferred
    chain = ssl_context_chain()
    order: List[Tuple[str, ssl.SSLContext]] = []
    if _https_preferred is not None:
        order.append(_https_preferred)
        for item in chain:
            if item[0] != _https_preferred[0]:
                order.append(item)
    else:
        order = chain

    last_ssl: Optional[BaseException] = None
    for name, ctx in order:
        try:
            resp = urllib.request.urlopen(url, data=data, timeout=timeout, context=ctx)
            _https_preferred = (name, ctx)
            return resp
        except urllib.error.URLError as e:
            if isinstance(e.reason, ssl.SSLError):
                last_ssl = e.reason
                continue
            raise
        except ssl.SSLError as e:
            last_ssl = e
            continue
    _https_preferred = None
    if last_ssl is not None:
        raise urllib.error.URLError(last_ssl)
    raise urllib.error.URLError("urlopen_verified: no SSL context succeeded")

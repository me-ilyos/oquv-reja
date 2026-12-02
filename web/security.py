"""Cache-based login rate limiting and trusted-proxy IP resolution."""

import hashlib
import logging

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_ipv46_address
from django.http import HttpRequest

from accounts.phone import normalize_phone

_LOGGER = logging.getLogger(__name__)


def _toza_ip(nomzod: str | None) -> str | None:
    if not nomzod:
        return None
    qiymat = nomzod.strip()
    try:
        validate_ipv46_address(qiymat)
        return qiymat
    except ValidationError:
        return None


def sorovdan_ip(request: HttpRequest) -> str | None:
    """Resolve client IP from request, honoring configured trusted proxies."""
    remote_ip = _toza_ip(request.META.get("REMOTE_ADDR"))
    if not getattr(settings, "TRUST_X_FORWARDED_FOR", False):
        return remote_ip
    ishonchli_proksilar = {
        ip.strip() for ip in getattr(settings, "TRUSTED_PROXY_IPS", ()) if ip.strip()
    }
    if not ishonchli_proksilar or remote_ip not in ishonchli_proksilar:
        return remote_ip
    x_forwarded_for = request.META.get("HTTP_X_FORWARDED_FOR")
    if x_forwarded_for:
        for qism in reversed(x_forwarded_for.split(",")):
            ip = _toza_ip(qism)
            if ip is not None and ip not in ishonchli_proksilar:
                return ip
    return remote_ip


def _kalit(turi: str, qiymat: str) -> str:
    xesh = hashlib.sha256(qiymat.encode("utf-8")).hexdigest()[:24]
    return f"kirish_cheklov:{turi}:{xesh}"


def _cheklov_kalitlari(
    request: HttpRequest, telefon: str, *, chegara: int
) -> list[tuple[str, int]]:
    # Key by (ip, phone) + (ip) only; a phone-only bucket lets any attacker
    # lock out an arbitrary user from another IP.
    ip = sorovdan_ip(request) or "lokal"
    kalitlar: list[tuple[str, int]] = []
    toza_tel = normalize_phone(telefon) if telefon else ""
    if toza_tel:
        kalitlar.append((_kalit("iptel", f"{ip}:{toza_tel}"), chegara))
    kalitlar.append((_kalit("ip", ip), max(chegara * 4, 20)))
    return kalitlar


def _max_urinish() -> int:
    return int(getattr(settings, "LOGIN_MAX_URINISH", 5))


def _blok_soniya() -> int:
    return max(60, int(getattr(settings, "LOGIN_BLOK_SONIYA", 300)))


def kesh_hisoblagichni_oshir(kalit: str, muddat: int) -> int:
    """Atomically initialize and increment a cache counter within the given TTL."""
    cache.add(kalit, 0, timeout=muddat)
    try:
        return int(cache.incr(kalit))
    except ValueError:
        cache.set(kalit, 1, timeout=muddat)
        return 1


def kirish_bloklanganmi(request: HttpRequest, telefon: str = "") -> tuple[bool, int]:
    """Return (blocked, block_duration_seconds) when attempts exceed threshold."""
    chegara = _max_urinish()
    if chegara <= 0:
        return False, 0
    for kalit, limit in _cheklov_kalitlari(request, telefon, chegara=chegara):
        if int(cache.get(kalit, 0)) >= limit:
            return True, _blok_soniya()
    return False, 0


def kirish_xatosini_qayd_et(request: HttpRequest, telefon: str = "") -> int:
    """Increment failed-login counters atomically across IP and (IP, phone) buckets."""
    chegara = _max_urinish()
    if chegara <= 0:
        return 0
    muddat = _blok_soniya()
    eng_katta = 0
    blok_bormi = False
    for kalit, limit in _cheklov_kalitlari(request, telefon, chegara=chegara):
        yangi = kesh_hisoblagichni_oshir(kalit, muddat)
        eng_katta = max(eng_katta, yangi)
        if yangi >= limit:
            blok_bormi = True
    if blok_bormi:
        _LOGGER.warning(
            "Kirish vaqtincha bloklandi (ip=%s, urinishlar=%s)",
            sorovdan_ip(request),
            eng_katta,
        )
    return eng_katta


def kirish_muvaffaqiyatini_tozala(request: HttpRequest, telefon: str = "") -> None:
    """Clear per-(IP, phone) failed-login counter after successful login."""
    chegara = max(1, _max_urinish())
    for kalit, _limit in _cheklov_kalitlari(request, telefon, chegara=chegara):
        if not kalit.startswith("kirish_cheklov:ip:"):
            cache.delete(kalit)

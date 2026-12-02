"""Role-based access control for the web UI."""

from collections.abc import Callable
from functools import wraps

from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from accounts.models import Department, Rol


def _htmx_sorovmi(request: HttpRequest) -> bool:
    return request.headers.get("HX-Request") == "true"


def _rad_javobi(
    request: HttpRequest, xabar: str | None, manzil: str, *, status: int = 403
) -> HttpResponse:
    if xabar:
        messages.error(request, xabar)
    if _htmx_sorovmi(request):
        return HttpResponse(status=status, headers={"HX-Redirect": reverse(manzil)})
    return redirect(manzil)


def _foydalanuvchini_tekshir(
    request: HttpRequest, ruxsat_etilgan_rollar: tuple[str, ...]
) -> HttpResponse | None:
    if not request.user.is_authenticated:
        return _rad_javobi(request, None, "kirish", status=401)
    if not request.user.is_active:
        logout(request)
        return _rad_javobi(
            request, "Hisobingiz faolsizlantirilgan.", "kirish", status=401
        )
    if request.user.rol not in ruxsat_etilgan_rollar:
        return _rad_javobi(
            request, "Bu sahifaga kirish huquqingiz yo'q.", "bosh_sahifa", status=403
        )
    return None


class RolTalabMixin(LoginRequiredMixin):
    """Allow only the listed roles; others are sent back with a message."""

    ruxsat_etilgan_rollar: tuple[str, ...] = ()

    def handle_no_permission(self) -> HttpResponse:
        if _htmx_sorovmi(self.request):
            return HttpResponse(status=401, headers={"HX-Redirect": reverse("kirish")})
        return super().handle_no_permission()

    def dispatch(
        self, request: HttpRequest, *args: object, **kwargs: object
    ) -> HttpResponse:
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)
        rad = _foydalanuvchini_tekshir(request, self.ruxsat_etilgan_rollar)
        if rad is not None:
            return rad
        return super().dispatch(request, *args, **kwargs)


class OfficeAdminTalabMixin(RolTalabMixin):
    ruxsat_etilgan_rollar = (Rol.OFFICE_ADMIN, Rol.SUPERADMIN)


class OqituvchiTalabMixin(RolTalabMixin):
    """Own-workload pages: teachers, and department heads (who also teach)."""

    ruxsat_etilgan_rollar = (Rol.TEACHER, Rol.DEPARTMENT_ADMIN)


class KafedraMudiriTalabMixin(RolTalabMixin):
    """Resolves the head's own kafedra; it is the only tenancy source.

    Views under /kafedra/ must read scope from self.kafedra, never from
    URL parameters — that is what keeps one mudir out of another's data.
    """

    ruxsat_etilgan_rollar = (Rol.DEPARTMENT_ADMIN, Rol.SUPERADMIN)

    def dispatch(
        self, request: HttpRequest, *args: object, **kwargs: object
    ) -> HttpResponse:
        if not request.user.is_authenticated:
            return super().dispatch(request, *args, **kwargs)
        rad = _foydalanuvchini_tekshir(request, self.ruxsat_etilgan_rollar)
        if rad is not None:
            return rad
        kafedra = _boshqarayotgan_kafedra(request)
        if kafedra is None:
            return _rad_javobi(
                request, "Sizga kafedra biriktirilmagan.", "bosh_sahifa", status=403
            )
        self.kafedra = kafedra
        return super().dispatch(request, *args, **kwargs)


def _boshqarayotgan_kafedra(request: HttpRequest) -> Department | None:
    profil = getattr(request.user, "oqituvchi_profil", None)
    if profil is None:
        return None
    return getattr(profil, "boshqarayotgan_kafedra", None)


def office_admin_talab(
    view: Callable[..., HttpResponse],
) -> Callable[..., HttpResponse]:
    """Function-view counterpart of OfficeAdminTalabMixin for HTMX endpoints."""

    @wraps(view)
    def wrapper(request: HttpRequest, *args: object, **kwargs: object) -> HttpResponse:
        rad = _foydalanuvchini_tekshir(request, (Rol.OFFICE_ADMIN, Rol.SUPERADMIN))
        if rad is not None:
            return rad
        return view(request, *args, **kwargs)

    return wrapper


def musbat_int_yoki_none(qiymat: str | None) -> int | None:
    """Parse an ASCII non-negative integer string, returning None otherwise."""
    if not qiymat:
        return None
    toza = qiymat.strip()
    return int(toza) if toza.isascii() and toza.isdigit() else None


def xavfsiz_qaytish(request: HttpRequest, standart_nom: str) -> HttpResponse:
    """Redirect to POST/GET 'next' if on the same host, else standart_nom."""
    qaytish_url = (request.POST.get("next") or request.GET.get("next") or "").strip()
    if qaytish_url and url_has_allowed_host_and_scheme(
        qaytish_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(qaytish_url)
    return redirect(standart_nom)

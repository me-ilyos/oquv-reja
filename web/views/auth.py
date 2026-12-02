"""Login, logout and the role-based landing dispatch."""

from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import LoginView
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect

from accounts.models import Rol
from web.forms.auth import TelefonKirishForm
from web.mixins import _boshqarayotgan_kafedra
from web.security import (
    kirish_bloklanganmi,
    kirish_muvaffaqiyatini_tozala,
    kirish_xatosini_qayd_et,
)

ROL_SAHIFALARI = {
    Rol.SUPERADMIN: "office:dashboard",
    Rol.OFFICE_ADMIN: "office:dashboard",
    Rol.DEPARTMENT_ADMIN: "kafedra:dashboard",
    Rol.TEACHER: "men:yuklamalar",
}


class KirishView(LoginView):
    template_name = "web/auth/kirish.html"
    form_class = TelefonKirishForm
    redirect_authenticated_user = True

    def post(
        self, request: HttpRequest, *args: object, **kwargs: object
    ) -> HttpResponse:
        telefon = str(request.POST.get("username", ""))
        bloklangan, soniya = kirish_bloklanganmi(request, telefon)
        if bloklangan:
            daqiqa = max(1, (soniya + 59) // 60)
            form = self.get_form()
            form.add_error(
                None,
                (
                    f"Juda ko'p noto'g'ri urinish. {daqiqa} daqiqadan so'ng "
                    "qayta urinib ko'ring."
                ),
            )
            return self.render_to_response(self.get_context_data(form=form), status=429)
        return super().post(request, *args, **kwargs)

    def form_valid(self, form: TelefonKirishForm) -> HttpResponse:
        kirish_muvaffaqiyatini_tozala(
            self.request, str(form.cleaned_data.get("username", ""))
        )
        return super().form_valid(form)

    def form_invalid(self, form: TelefonKirishForm) -> HttpResponse:
        kirish_xatosini_qayd_et(
            self.request, str(self.request.POST.get("username", ""))
        )
        return super().form_invalid(form)


@login_required
def bosh_sahifa(request: HttpRequest) -> HttpResponse:
    if (
        request.user.rol == Rol.DEPARTMENT_ADMIN
        and _boshqarayotgan_kafedra(request) is None
    ):
        return redirect("men:yuklamalar")
    return redirect(ROL_SAHIFALARI.get(request.user.rol, "kirish"))

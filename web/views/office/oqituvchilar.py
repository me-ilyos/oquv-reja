"""Office-wide teacher administration, Excel import and one-time password reset."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import FileResponse, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST
from django.views.generic import FormView, TemplateView

from accounts.excel_import import (
    oqituvchilar_excel_import,
    oqituvchilar_namuna_excel,
)
from accounts.models import Department, OqituvchiProfil, Rol
from accounts.services import vaqtinchalik_parol_yarat
from plans import dashboard, services
from web.forms.oqituvchi import OqituvchiTahrirForm, OqituvchiYaratishForm
from web.mixins import OfficeAdminTalabMixin, office_admin_talab
from web.views.office.dashboard import yilni_tanlash


def _no_store_render(
    request: HttpRequest, shablon: str, kontekst: dict[str, object]
) -> HttpResponse:
    javob = render(request, shablon, kontekst)
    javob["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0, private"
    javob["Pragma"] = "no-cache"
    return javob


class OqituvchiListView(OfficeAdminTalabMixin, TemplateView):
    template_name = "web/office/oqituvchilar/list.html"

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        yillar, yil = yilni_tanlash(self.request.GET.get("yil"))
        yil = yil or dashboard.joriy_akademik_yil()
        kafedra = self._tanlangan_kafedra()
        context.update(
            {
                "yillar": yillar,
                "yil": yil,
                "kafedralar": Department.objects.order_by("nomi"),
                "kafedra": kafedra,
                "holatlar": services.yuklama_kamomadi(yil, kafedra=kafedra),
            }
        )
        return context

    def _tanlangan_kafedra(self) -> Department | None:
        kafedra_id = self.request.GET.get("kafedra")
        if not kafedra_id or not kafedra_id.isdigit():
            return None
        return Department.objects.filter(pk=kafedra_id).first()


class OqituvchiYangiView(OfficeAdminTalabMixin, FormView):
    template_name = "web/office/oqituvchilar/form.html"
    form_class = OqituvchiYaratishForm

    def form_valid(self, form: OqituvchiYaratishForm) -> HttpResponse:
        profil = form.saqlash()
        messages.success(self.request, f"{profil} yaratildi.")
        return redirect("office:oqituvchi_list")


class OqituvchiTahrirView(OfficeAdminTalabMixin, FormView):
    template_name = "web/office/oqituvchilar/form.html"
    form_class = OqituvchiTahrirForm

    def get_form_kwargs(self) -> dict[str, object]:
        kwargs = super().get_form_kwargs()
        kwargs["profil"] = get_object_or_404(
            OqituvchiProfil.objects.select_related("foydalanuvchi"),
            pk=self.kwargs["pk"],
        )
        return kwargs

    def form_valid(self, form: OqituvchiTahrirForm) -> HttpResponse:
        form.saqlash()
        messages.success(self.request, f"{form.profil} saqlandi.")
        return redirect("office:oqituvchi_list")


@require_POST
@office_admin_talab
def oqituvchi_ochirish(request: HttpRequest, pk: int) -> HttpResponse:
    profil = get_object_or_404(
        OqituvchiProfil.objects.select_related("foydalanuvchi"), pk=pk
    )
    if profil.yuklamalar.exists():
        foydalanuvchi = profil.foydalanuvchi
        foydalanuvchi.is_active = False
        foydalanuvchi.save(update_fields=["is_active"])
        messages.warning(
            request,
            f"{profil} yuklamalarga ega — hisob o'chirilmasdan faolsizlantirildi.",
        )
    else:
        profil.foydalanuvchi.delete()
        messages.success(request, f"{profil} o'chirildi.")
    return redirect("office:oqituvchi_list")


@require_POST
@never_cache
@office_admin_talab
def oqituvchi_vaqtinchalik_parol(request: HttpRequest, pk: int) -> HttpResponse:
    profil = get_object_or_404(
        OqituvchiProfil.objects.select_related("foydalanuvchi", "kafedra"),
        pk=pk,
    )
    target = profil.foydalanuvchi
    if target.pk == request.user.pk:
        messages.error(request, "O'z parolingizni Parol sahifasidan o'zgartiring.")
        return redirect("office:oqituvchi_list")
    if target.rol == Rol.SUPERADMIN and request.user.rol != Rol.SUPERADMIN:
        messages.error(request, "Superadmin parolini tiklashga ruxsat yo'q.")
        return redirect("office:oqituvchi_list")
    parol = vaqtinchalik_parol_yarat(target)
    return _no_store_render(
        request,
        "web/office/oqituvchilar/vaqtinchalik_parol.html",
        {
            "profil": profil,
            "telefon": target.telefon,
            "parol": parol,
        },
    )


@method_decorator(never_cache, name="dispatch")
class OqituvchiImportView(OfficeAdminTalabMixin, View):
    template_name = "web/office/oqituvchilar/import.html"

    def get(self, request: HttpRequest) -> HttpResponse:
        return _no_store_render(request, self.template_name, {})

    def post(self, request: HttpRequest) -> HttpResponse:
        fayl = request.FILES.get("fayl")
        if fayl is None:
            return _no_store_render(
                request,
                self.template_name,
                {"xatolar": ["Excel (.xlsx) faylini tanlang."]},
            )
        try:
            natija = oqituvchilar_excel_import(fayl)
        except ValidationError as exc:
            return _no_store_render(
                request, self.template_name, {"xatolar": exc.messages}
            )
        messages.success(
            request,
            (
                f"{len(natija.yaratilganlar)} ta o'qituvchi qo'shildi, "
                f"{len(natija.otkazildi_mavjud)} ta mavjud raqam o'tkazib yuborildi."
            ),
        )
        return _no_store_render(
            request,
            self.template_name,
            {"natija": natija, "yaratilganlar_json": natija.yaratilganlar},
        )


@office_admin_talab
def oqituvchi_namuna_excel_view(request: HttpRequest) -> HttpResponse:
    return FileResponse(
        oqituvchilar_namuna_excel(),
        as_attachment=True,
        filename="oqituvchilar_namuna.xlsx",
    )

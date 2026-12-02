"""Office-wide teacher administration and coverage list."""

from django.contrib import messages
from django.db import transaction
from django.db.models import ProtectedError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST
from django.views.generic import FormView, TemplateView

from accounts.models import Department, OqituvchiProfil, Rol
from accounts.services import mudir_tayinlash
from plans import dashboard, services
from web.forms.oqituvchi import OqituvchiTahrirForm, OqituvchiYaratishForm
from web.mixins import (
    OfficeAdminTalabMixin,
    musbat_int_yoki_none,
    office_admin_talab,
    xavfsiz_qaytish,
)
from web.views.office.dashboard import yilni_tanlash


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
        kafedra_id = musbat_int_yoki_none(self.request.GET.get("kafedra"))
        if kafedra_id is None:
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
        qs = OqituvchiProfil.objects.select_related("foydalanuvchi")
        if self.request.user.rol != Rol.SUPERADMIN:
            qs = qs.exclude(foydalanuvchi__rol=Rol.SUPERADMIN)
        kwargs["profil"] = get_object_or_404(qs, pk=self.kwargs["pk"])
        return kwargs

    def form_valid(self, form: OqituvchiTahrirForm) -> HttpResponse:
        form.saqlash()
        messages.success(self.request, f"{form.profil} saqlandi.")
        return redirect("office:oqituvchi_list")


def _oqituvchini_faolsizlantir(
    request: HttpRequest, profil: OqituvchiProfil, nom: str
) -> None:
    boshqa_kafedra = getattr(profil, "boshqarayotgan_kafedra", None)
    if boshqa_kafedra is not None:
        mudir_tayinlash(boshqa_kafedra, None)
    foydalanuvchi = profil.foydalanuvchi
    foydalanuvchi.is_active = False
    foydalanuvchi.save(update_fields=["is_active"])
    messages.warning(
        request,
        f"{nom} yuklama yoki fan dasturi topshirig'iga ega — "
        "hisob o'chirilmasdan faolsizlantirildi.",
    )


@require_POST
@office_admin_talab
def oqituvchi_ochirish(request: HttpRequest, pk: int) -> HttpResponse:
    with transaction.atomic():
        profil = get_object_or_404(
            OqituvchiProfil.objects.select_related("foydalanuvchi").select_for_update(),
            pk=pk,
        )
        if profil.foydalanuvchi_id == request.user.pk:
            messages.error(request, "O'z hisobingizni o'chira olmaysiz.")
            return xavfsiz_qaytish(request, "office:oqituvchi_list")
        if (
            profil.foydalanuvchi.rol == Rol.SUPERADMIN
            and request.user.rol != Rol.SUPERADMIN
        ):
            messages.error(request, "Superadmin hisobini o'chirishga ruxsat yo'q.")
            return xavfsiz_qaytish(request, "office:oqituvchi_list")
        nom = str(profil)
        bogliq_bormi = (
            profil.yuklamalar.exists() or profil.dastur_topshirishlari.exists()
        )
        if bogliq_bormi:
            _oqituvchini_faolsizlantir(request, profil, nom)
            return xavfsiz_qaytish(request, "office:oqituvchi_list")
        try:
            with transaction.atomic():
                profil.foydalanuvchi.delete()
        except ProtectedError:
            _oqituvchini_faolsizlantir(request, profil, nom)
            return xavfsiz_qaytish(request, "office:oqituvchi_list")
        messages.success(request, f"{nom} o'chirildi.")
    return xavfsiz_qaytish(request, "office:oqituvchi_list")

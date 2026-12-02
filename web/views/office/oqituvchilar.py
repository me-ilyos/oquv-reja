"""Office-wide teacher administration, coverage list and search/pagination."""

from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import ProtectedError
from django.http import HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.decorators.http import require_POST
from django.views.generic import FormView, TemplateView

from accounts.models import Department, OqituvchiProfil, Rol
from plans import services
from web.forms.oqituvchi import OqituvchiTahrirForm, OqituvchiYaratishForm
from web.mixins import (
    OfficeAdminTalabMixin,
    YilTanlovMixin,
    musbat_int_yoki_none,
    office_admin_talab,
    xavfsiz_qaytish,
)


def _tanlangan_kafedra(sorov: HttpRequest) -> Department | None:
    kafedra_pk = musbat_int_yoki_none(sorov.GET.get("kafedra"))
    if kafedra_pk is None:
        return None
    return Department.objects.filter(pk=kafedra_pk).first()


class OqituvchiListView(OfficeAdminTalabMixin, YilTanlovMixin, TemplateView):
    template_name = "web/office/oqituvchilar/list.html"

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        kafedra = _tanlangan_kafedra(self.request)
        q = self.request.GET.get("q", "").strip()
        barcha = services.yuklama_kamomadi(self.yil, kafedra=kafedra, q=q)
        page_obj = Paginator(barcha, 30).get_page(self.request.GET.get("page"))
        paramlar: dict[str, str] = {"yil": str(self.yil)}
        if kafedra:
            paramlar["kafedra"] = str(kafedra.pk)
        if q:
            paramlar["q"] = q
        context.update(
            {
                "kafedralar": Department.objects.order_by("nomi"),
                "kafedra": kafedra,
                "holatlar": page_obj.object_list,
                "page_obj": page_obj,
                "qidiruv_q": q,
                "query_prefix": urlencode(paramlar),
            }
        )
        return context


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


def _oqituvchini_faolsizlantir(
    request: HttpRequest, profil: OqituvchiProfil, nom: str
) -> None:
    foydalanuvchi = profil.foydalanuvchi
    foydalanuvchi.is_active = False
    foydalanuvchi.save(update_fields=["is_active"])
    messages.warning(
        request,
        f"{nom} yuklamalarga ega — hisob o'chirilmasdan faolsizlantirildi.",
    )


@require_POST
@office_admin_talab
def oqituvchi_ochirish(request: HttpRequest, pk: int) -> HttpResponse:
    with transaction.atomic():
        profil = get_object_or_404(
            OqituvchiProfil.objects.select_for_update().select_related("foydalanuvchi"),
            pk=pk,
        )
        if (
            profil.foydalanuvchi.rol == Rol.SUPERADMIN
            and request.user.rol != Rol.SUPERADMIN
        ):
            messages.error(request, "Superadmin hisobini o'chirishga ruxsat yo'q.")
            return xavfsiz_qaytish(request, "office:oqituvchi_list")
        if profil.foydalanuvchi_id == request.user.pk:
            messages.error(request, "O'z hisobingizni o'chira olmaysiz.")
            return xavfsiz_qaytish(request, "office:oqituvchi_list")
        nom = str(profil)
        bogliq_bormi = (
            profil.yuklamalar.exists() or profil.dastur_topshirishlari.exists()
        )
        if bogliq_bormi:
            _oqituvchini_faolsizlantir(request, profil, nom)
            return xavfsiz_qaytish(request, "office:oqituvchi_list")
        try:
            profil.foydalanuvchi.delete()
        except ProtectedError:
            _oqituvchini_faolsizlantir(request, profil, nom)
            return xavfsiz_qaytish(request, "office:oqituvchi_list")
        messages.success(request, f"{nom} o'chirildi.")
    return xavfsiz_qaytish(request, "office:oqituvchi_list")

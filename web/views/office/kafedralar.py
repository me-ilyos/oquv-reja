"""Department administration: CRUD, coverage overview and mudir assignment."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import ProtectedError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse_lazy
from django.views.decorators.http import require_POST
from django.views.generic import CreateView, TemplateView, UpdateView

from accounts.models import Department, OqituvchiProfil
from accounts.services import mudir_tayinlash
from plans import dashboard
from plans.dashboard import yilni_tanlash
from web.forms.kafedra import KafedraForm
from web.mixins import (
    OfficeAdminTalabMixin,
    YilTanlovMixin,
    musbat_int_yoki_none,
    office_admin_talab,
    xato_matni,
    xavfsiz_qaytish,
)


class KafedraListView(OfficeAdminTalabMixin, YilTanlovMixin, TemplateView):
    template_name = "web/office/kafedralar/list.html"

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        context["qamrovlar"] = dashboard.kafedra_qamrovi(self.yil)
        return context


class KafedraYangiView(OfficeAdminTalabMixin, CreateView):
    template_name = "web/office/kafedralar/form.html"
    form_class = KafedraForm
    success_url = reverse_lazy("office:kafedra_list")

    def form_valid(self, form: KafedraForm) -> HttpResponse:
        messages.success(self.request, "Kafedra yaratildi.")
        return super().form_valid(form)


class KafedraTahrirView(OfficeAdminTalabMixin, UpdateView):
    template_name = "web/office/kafedralar/form.html"
    form_class = KafedraForm
    queryset = Department.objects.all()
    success_url = reverse_lazy("office:kafedra_list")

    def form_valid(self, form: KafedraForm) -> HttpResponse:
        messages.success(self.request, "Kafedra saqlandi.")
        return super().form_valid(form)


@require_POST
@office_admin_talab
def kafedra_ochirish(request: HttpRequest, pk: int) -> HttpResponse:
    kafedra = get_object_or_404(Department, pk=pk)
    try:
        with transaction.atomic():
            kafedra = get_object_or_404(Department.objects.select_for_update(), pk=pk)
            nomi = kafedra.nomi
            kafedra.delete()
        messages.success(request, f"{nomi} o'chirildi.")
    except ProtectedError:
        messages.error(
            request,
            f"{kafedra.nomi} kafedrasida o'qituvchilar yoki fanlar bor — "
            "avval ularni boshqa kafedraga ko'chiring.",
        )
    return xavfsiz_qaytish(request, "office:kafedra_list")


@require_POST
@office_admin_talab
def kafedra_mudir(request: HttpRequest, pk: int) -> HttpResponse:
    kafedra = get_object_or_404(Department, pk=pk)
    xom_profil = request.POST.get("profil")
    if xom_profil:
        profil_pk = musbat_int_yoki_none(xom_profil)
        if profil_pk is None:
            raise Http404
        profil = get_object_or_404(
            OqituvchiProfil.objects.select_related("foydalanuvchi", "kafedra"),
            pk=profil_pk,
        )
    else:
        profil = None
    try:
        with transaction.atomic():
            mudir_tayinlash(kafedra, profil)
        if profil is None:
            messages.success(request, f"{kafedra.nomi}: mudir bekor qilindi.")
        else:
            messages.success(
                request, f"{kafedra.nomi}: {profil} mudir etib tayinlandi."
            )
    except ValidationError as xato:
        messages.error(request, xato_matni(xato))
    _, yil = yilni_tanlash(request.POST.get("yil"))
    if yil and request.POST.get("yil"):
        return redirect(f"{reverse_lazy('office:kafedra_list')}?yil={yil}")
    return xavfsiz_qaytish(request, "office:kafedra_list")

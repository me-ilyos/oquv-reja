"""Mudir's own-department teacher list, search/pagination and CRUD."""

from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.views.generic import FormView, TemplateView

from accounts.models import OqituvchiProfil, Rol
from plans import services
from web.forms.oqituvchi import (
    KafedraOqituvchiTahrirForm,
    KafedraOqituvchiYaratishForm,
)
from web.mixins import KafedraMudiriTalabMixin, YilTanlovMixin


def _kafedra_oqit_mosmi(
    holat: services.YuklamaHolati, q: str, faqat_kamomad: bool
) -> bool:
    if faqat_kamomad and holat.kamomad <= 0:
        return False
    if not q:
        return True
    o = holat.oqituvchi
    foy = o.foydalanuvchi
    matn = f"{o} {foy.last_name} {foy.first_name} {foy.telefon} {o.turi.nomi}".lower()
    return q.lower() in matn


class KafedraOqituvchiListView(KafedraMudiriTalabMixin, YilTanlovMixin, TemplateView):
    template_name = "web/kafedra/oqituvchilar/list.html"

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        barcha = services.yuklama_kamomadi(self.yil, kafedra=self.kafedra)
        q = self.request.GET.get("q", "").strip()
        faqat_kamomad = self.request.GET.get("kamomad") == "1"
        filtrlangan = [h for h in barcha if _kafedra_oqit_mosmi(h, q, faqat_kamomad)]
        page_obj = Paginator(filtrlangan, 30).get_page(self.request.GET.get("page"))
        paramlar: dict[str, str] = {"yil": str(self.yil)}
        if q:
            paramlar["q"] = q
        if faqat_kamomad:
            paramlar["kamomad"] = "1"
        context.update(
            {
                "kafedra": self.kafedra,
                "holatlar": page_obj.object_list,
                "page_obj": page_obj,
                "oqituvchilar_soni": len(barcha),
                "qidiruv_q": q,
                "faqat_kamomad": faqat_kamomad,
                "query_prefix": urlencode(paramlar),
                "jami_yuklama": sum(h.jami_soat for h in barcha),
                "jami_min": sum(h.min_soat for h in barcha),
                "kamomadli_soni": sum(1 for h in barcha if h.kamomad > 0),
            }
        )
        return context


class KafedraOqituvchiYangiView(KafedraMudiriTalabMixin, FormView):
    template_name = "web/kafedra/oqituvchilar/form.html"
    form_class = KafedraOqituvchiYaratishForm

    def get_form_kwargs(self) -> dict[str, object]:
        kwargs = super().get_form_kwargs()
        kwargs["kafedra"] = self.kafedra
        return kwargs

    def form_valid(self, form: KafedraOqituvchiYaratishForm) -> HttpResponse:
        profil = form.saqlash()
        messages.success(self.request, f"{profil} yaratildi.")
        return redirect("kafedra:oqituvchi_list")


class KafedraOqituvchiTahrirView(KafedraMudiriTalabMixin, FormView):
    template_name = "web/kafedra/oqituvchilar/form.html"
    form_class = KafedraOqituvchiTahrirForm

    def get_form_kwargs(self) -> dict[str, object]:
        kwargs = super().get_form_kwargs()
        qs = OqituvchiProfil.objects.select_related("foydalanuvchi").filter(
            kafedra=self.kafedra
        )
        if self.request.user.rol != Rol.SUPERADMIN:
            qs = qs.exclude(foydalanuvchi__rol__in=(Rol.OFFICE_ADMIN, Rol.SUPERADMIN))
        kwargs["profil"] = get_object_or_404(qs, pk=self.kwargs["pk"])
        return kwargs

    def form_valid(self, form: KafedraOqituvchiTahrirForm) -> HttpResponse:
        form.saqlash()
        messages.success(self.request, f"{form.profil} saqlandi.")
        return redirect("kafedra:oqituvchi_list")

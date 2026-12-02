"""Shared base views and helpers for teacher 1-shakl workload sheet."""

from django.urls import reverse
from django.views.generic import TemplateView

from accounts.models import OqituvchiProfil
from plans import dashboard
from plans.models import SoatTuri
from plans.shakl1 import oqituvchi_yuklamalari, shakl1_satrlarini_yigish
from web.views.office.dashboard import yilni_tanlash


def oqituvchi_yuklama_konteksti(
    profil: OqituvchiProfil, sorov_yil: str | None, *, orqaga_url: str
) -> dict[str, object]:
    """Shared workload sheet context for a single teacher."""
    yillar, yil = yilni_tanlash(sorov_yil)
    yil = yil or dashboard.joriy_akademik_yil()
    yuklamalar = oqituvchi_yuklamalari(profil, yil)
    shakl1_satrlar, tur_jami = shakl1_satrlarini_yigish(yuklamalar)
    jami_soat = sum(y.soat for y in yuklamalar)
    return {
        "profil": profil,
        "yillar": yillar,
        "yil": yil,
        "yuklamalar": yuklamalar,
        "shakl1_satrlar": shakl1_satrlar,
        "jami_soat": jami_soat,
        "kamomad": max(0, profil.turi.min_soat - jami_soat),
        "tur_jami": [(SoatTuri(t).label, s) for t, s in tur_jami.items()],
        "orqaga_url": orqaga_url,
    }


class OqituvchiYuklamaAsosView(TemplateView):
    template_name = "web/parts/oqituvchi_yuklama.html"
    orqaga_url: str = ""
    docx_url_name: str = ""

    def profil_olish(self) -> OqituvchiProfil:
        raise NotImplementedError

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        profil = self.profil_olish()
        malumot = oqituvchi_yuklama_konteksti(
            profil,
            self.request.GET.get("yil"),
            orqaga_url=self.orqaga_url,
        )
        context.update(malumot)
        if self.docx_url_name:
            base_url = reverse(self.docx_url_name, args=[profil.pk])
            context["docx_url"] = f"{base_url}?yil={malumot['yil']}"
        return context

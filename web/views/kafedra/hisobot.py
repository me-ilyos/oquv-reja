"""Printable coverage report and Excel/1-shakl ZIP exports for one kafedra."""

from django.http import FileResponse, HttpRequest, HttpResponse
from django.views import View
from django.views.generic import TemplateView

from plans import dashboard, eksport, services
from plans.shakl1_doc import shakl1_zip_yarat
from web.mixins import KafedraMudiriTalabMixin
from web.views.office.dashboard import yilni_tanlash


class HisobotView(KafedraMudiriTalabMixin, TemplateView):
    template_name = "web/kafedra/hisobot.html"

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        yillar, yil = yilni_tanlash(self.request.GET.get("yil"))
        yil = yil or dashboard.joriy_akademik_yil()
        holatlar = services.yuklama_kamomadi(yil, kafedra=self.kafedra)
        jami_yuklama = sum(h.jami_soat for h in holatlar)
        jami_min = sum(h.min_soat for h in holatlar)
        context.update(
            {
                "yillar": yillar,
                "yil": yil,
                "kafedra": self.kafedra,
                "holatlar": holatlar,
                "jami_yuklama": jami_yuklama,
                "jami_min": jami_min,
            }
        )
        return context


class HisobotExcelView(KafedraMudiriTalabMixin, View):
    def get(self, request: HttpRequest) -> HttpResponse:
        _, yil = yilni_tanlash(request.GET.get("yil"))
        yil = yil or dashboard.joriy_akademik_yil()
        fayl_nomi = f"kafedra_hisobot_{yil}_{yil + 1}.xlsx"
        return FileResponse(
            eksport.oqituvchilar_excel(yil, kafedra=self.kafedra),
            as_attachment=True,
            filename=fayl_nomi,
        )


class HisobotZipView(KafedraMudiriTalabMixin, View):
    def get(self, request: HttpRequest) -> HttpResponse:
        _, yil = yilni_tanlash(request.GET.get("yil"))
        yil = yil or dashboard.joriy_akademik_yil()
        return FileResponse(
            shakl1_zip_yarat(yil, kafedra=self.kafedra),
            as_attachment=True,
            filename=f"kafedra_1shakl_{yil}_{yil + 1}.zip",
        )

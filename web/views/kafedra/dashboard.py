"""Kafedra head's dashboard: own-department demand and delegation rows."""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import HttpRequest, HttpResponse
from django.shortcuts import redirect
from django.urls import reverse
from django.views.decorators.http import require_POST
from django.views.generic import TemplateView

from plans import dashboard, delegation, services
from plans.audit import audit_yoz
from plans.bildirishnoma import kafedra_yubordi_xabari
from plans.dashboard import yilni_tanlash
from plans.models import AuditAmali
from web.mixins import (
    KafedraMudiriTalabMixin,
    _boshqarayotgan_kafedra,
    kafedra_mudiri_talab,
    xato_matni,
)


class KafedraDashboardView(KafedraMudiriTalabMixin, TemplateView):
    template_name = "web/kafedra/dashboard.html"

    def get_context_data(self, **kwargs: object) -> dict[str, object]:
        context = super().get_context_data(**kwargs)
        yillar, yil = yilni_tanlash(self.request.GET.get("yil"))
        yil = yil or dashboard.joriy_akademik_yil()
        tasdiq = services.kafedra_tasdiq_oqish(self.kafedra, yil)
        taqsimot = services.kafedra_taqsimoti(self.kafedra, yil)
        context.update(
            {
                "yillar": yillar,
                "yil": yil,
                "kafedra": self.kafedra,
                "tasdiq": tasdiq,
                "qulflangan": services.tasdiq_qulflanganmi(tasdiq),
                "stat": dashboard.statlarni_hisoblash(taqsimot),
                "fs_satrlar": delegation.kafedra_fs_satrlari(self.kafedra, yil),
            }
        )
        return context


@require_POST
@kafedra_mudiri_talab
def tasdiqqa_yuborish_view(request: HttpRequest) -> HttpResponse:
    kafedra = _boshqarayotgan_kafedra(request)
    assert kafedra is not None
    _, yil = yilni_tanlash(request.POST.get("yil"))
    yil = yil or dashboard.joriy_akademik_yil()
    izoh = request.POST.get("izoh", "").strip()
    try:
        with transaction.atomic():
            tasdiq = services.yuklamani_tasdiqqa_yuborish(kafedra, yil, izoh)
            audit_yoz(
                AuditAmali.TASDIQ_YUBORILDI,
                (
                    f"{kafedra.nomi}: {yil}/{yil + 1} o'quv yili "
                    "yuklamasi tasdiqqa yuborildi."
                ),
                model_nomi="KafedraYuklamaTasdiq",
                obyekt_id=tasdiq.pk,
                request=request,
            )
            kafedra_yubordi_xabari(kafedra, yil)
        messages.success(request, "Yuklama o'quv bo'limiga tasdiqlash uchun yuborildi.")
    except ValidationError as e:
        messages.error(request, xato_matni(e))
    return redirect(f"{reverse('kafedra:dashboard')}?yil={yil}")

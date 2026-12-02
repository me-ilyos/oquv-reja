from django.urls import path

from web.views.office.dashboard import (
    DashboardView,
    kafedra_biriktirish,
    svod_excel_view,
    variant_tanlash,
)
from web.views.office.dastur import (
    DasturTopshirishlarView,
    dastur_fayl,
    dastur_qabul,
    dastur_rad,
    dastur_tarixi,
)
from web.views.office.kafedralar import (
    KafedraListView,
    KafedraTahrirView,
    KafedraYangiView,
    kafedra_mudir,
    kafedra_ochirish,
    kafedra_shakl1_zip_view,
)
from web.views.office.oqituvchilar import (
    OqituvchiListView,
    OqituvchiTahrirView,
    OqituvchiYangiView,
    OqituvchiYuklamaView,
    oqituvchi_ochirish,
    oqituvchi_shakl1_docx_view,
    oqituvchilar_excel_view,
)
from web.views.office.rejalar import (
    RejaDetailView,
    RejaImportView,
    RejaListView,
    RejaTahrirView,
    semestrovka_saqlash,
)

urlpatterns = [
    path("", DashboardView.as_view(), name="dashboard"),
    path("fan/<int:pk>/variant/", variant_tanlash, name="variant_tanlash"),
    path("variant/<int:pk>/kafedra/", kafedra_biriktirish, name="kafedra_biriktirish"),
    path("svod/excel/", svod_excel_view, name="svod_excel"),
    path("rejalar/", RejaListView.as_view(), name="reja_list"),
    path("rejalar/yangi/", RejaImportView.as_view(), name="reja_yangi"),
    path("rejalar/<int:pk>/", RejaDetailView.as_view(), name="reja_detail"),
    path("rejalar/<int:pk>/tahrir/", RejaTahrirView.as_view(), name="reja_tahrir"),
    path(
        "rejalar/<int:pk>/semestrovka/",
        semestrovka_saqlash,
        name="semestrovka_saqlash",
    ),
    path("dasturlar/", DasturTopshirishlarView.as_view(), name="dastur_topshirishlar"),
    path("dasturlar/<int:pk>/qabul/", dastur_qabul, name="dastur_qabul"),
    path("dasturlar/<int:pk>/rad/", dastur_rad, name="dastur_rad"),
    path("dasturlar/<int:pk>/fayl/", dastur_fayl, name="dastur_fayl"),
    path("dasturlar/<int:variant_id>/tarixi/", dastur_tarixi, name="dastur_tarixi"),
    path("kafedralar/", KafedraListView.as_view(), name="kafedra_list"),
    path("kafedralar/yangi/", KafedraYangiView.as_view(), name="kafedra_yangi"),
    path(
        "kafedralar/<int:pk>/tahrir/",
        KafedraTahrirView.as_view(),
        name="kafedra_tahrir",
    ),
    path("kafedralar/<int:pk>/ochirish/", kafedra_ochirish, name="kafedra_ochirish"),
    path("kafedralar/<int:pk>/mudir/", kafedra_mudir, name="kafedra_mudir"),
    path(
        "kafedralar/shakl1-zip/",
        kafedra_shakl1_zip_view,
        name="oqituvchi_shakl1_zip",
    ),
    path(
        "kafedralar/<int:pk>/shakl1-zip/",
        kafedra_shakl1_zip_view,
        name="kafedra_shakl1_zip",
    ),
    path("oqituvchilar/", OqituvchiListView.as_view(), name="oqituvchi_list"),
    path("oqituvchilar/excel/", oqituvchilar_excel_view, name="oqituvchi_excel"),
    path("oqituvchilar/yangi/", OqituvchiYangiView.as_view(), name="oqituvchi_yangi"),
    path(
        "oqituvchilar/<int:pk>/yuklama/",
        OqituvchiYuklamaView.as_view(),
        name="oqituvchi_yuklama",
    ),
    path(
        "oqituvchilar/<int:pk>/shakl1-docx/",
        oqituvchi_shakl1_docx_view,
        name="oqituvchi_shakl1_docx",
    ),
    path(
        "oqituvchilar/<int:pk>/tahrir/",
        OqituvchiTahrirView.as_view(),
        name="oqituvchi_tahrir",
    ),
    path(
        "oqituvchilar/<int:pk>/ochirish/", oqituvchi_ochirish, name="oqituvchi_ochirish"
    ),
]

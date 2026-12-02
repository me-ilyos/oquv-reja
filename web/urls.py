from django.contrib.auth.views import LogoutView
from django.urls import include, path

from web.views.auth import KirishView, bosh_sahifa
from web.views.bildirishnoma import (
    BildirishnomaListView,
    bildirishnoma_barchasi_oqildi,
    bildirishnoma_oqish,
)

urlpatterns = [
    path("", bosh_sahifa, name="bosh_sahifa"),
    path("kirish/", KirishView.as_view(), name="kirish"),
    path("chiqish/", LogoutView.as_view(), name="chiqish"),
    path(
        "bildirishnomalar/",
        BildirishnomaListView.as_view(),
        name="bildirishnoma_list",
    ),
    path(
        "bildirishnomalar/<int:pk>/oqish/",
        bildirishnoma_oqish,
        name="bildirishnoma_oqish",
    ),
    path(
        "bildirishnomalar/barchasi-oqildi/",
        bildirishnoma_barchasi_oqildi,
        name="bildirishnoma_barchasi_oqildi",
    ),
    path("office/", include(("web.urls_office", "office"))),
    path("kafedra/", include(("web.urls_kafedra", "kafedra"))),
    path("men/", include(("web.urls_men", "men"))),
    path("dev/", include(("web.urls_dev", "dev"))),
]

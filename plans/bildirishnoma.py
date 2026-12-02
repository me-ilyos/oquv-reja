"""Persistent in-app notification delivery service."""

from collections.abc import Iterable

from django.urls import reverse

from accounts.models import Department, Foydalanuvchi, Rol
from plans.models import (
    Bildirishnoma,
    BildirishnomaTuri,
    DasturTopshirish,
    KafedraTasdiqHolati,
    KafedraYuklamaTasdiq,
)


def ofis_adminlar() -> list[Foydalanuvchi]:
    """Return active office and superadmin accounts."""
    return list(
        Foydalanuvchi.objects.filter(
            is_active=True,
            rol__in=(Rol.OFFICE_ADMIN, Rol.SUPERADMIN),
        ).order_by("pk")
    )


def bildirishnoma_yubor(
    qabul_qiluvchilar: Iterable[Foydalanuvchi],
    sarlavha: str,
    matn: str = "",
    *,
    havola: str = "",
    turi: str = BildirishnomaTuri.INFO,
) -> list[Bildirishnoma]:
    """Create persistent in-app notifications for active users."""
    noyoblar: dict[int, Foydalanuvchi] = {}
    for user in qabul_qiluvchilar:
        if user.pk and user.is_active:
            noyoblar[user.pk] = user
    if not noyoblar:
        return []
    qatorlar = [
        Bildirishnoma(
            qabul_qiluvchi=u,
            sarlavha=sarlavha[:200],
            matn=matn,
            havola=havola[:255],
            turi=turi,
        )
        for u in noyoblar.values()
    ]
    return Bildirishnoma.objects.bulk_create(qatorlar)


def dastur_topshirildi_xabari(topshirish: DasturTopshirish) -> None:
    variant = topshirish.variant
    oqituvchi = topshirish.oqituvchi
    bildirishnoma_yubor(
        ofis_adminlar(),
        f"Yangi o'quv dasturi: {variant.nomi}",
        f"{oqituvchi} tomonidan {topshirish.urinish_raqami}-urinish topshirildi.",
        havola=reverse("office:dastur_topshirishlar"),
        turi=BildirishnomaTuri.INFO,
    )


def dastur_korildi_xabari(topshirish: DasturTopshirish) -> None:
    variant = topshirish.variant
    if topshirish.holat == "QABUL_QILINDI":
        sarlavha = f"O'quv dasturi qabul qilindi: {variant.nomi}"
        matn = "O'quv bo'limi tomonidan tasdiqlandi."
        turi = BildirishnomaTuri.MUVAFFAQIYAT
    else:
        sarlavha = f"O'quv dasturi rad etildi: {variant.nomi}"
        matn = (
            f"Sabab: {topshirish.izoh}" if topshirish.izoh else "Qayta ko'rib chiqing."
        )
        turi = BildirishnomaTuri.XATO
    bildirishnoma_yubor(
        [topshirish.oqituvchi.foydalanuvchi],
        sarlavha,
        matn,
        havola=reverse("men:yuklamalar"),
        turi=turi,
    )


def kafedra_yubordi_xabari(kafedra: Department, yil: int) -> None:
    bildirishnoma_yubor(
        ofis_adminlar(),
        f"Yuklama tasdiqqa yuborildi: {kafedra.nomi}",
        f"{yil}/{yil + 1} o'quv yili kafedra yuklamasi ko'rib chiqishga yuborildi.",
        havola=f"{reverse('office:kafedra_list')}?yil={yil}",
        turi=BildirishnomaTuri.INFO,
    )


def kafedra_javobi_xabari(
    kafedra: Department, yil: int, tasdiq: KafedraYuklamaTasdiq
) -> None:
    mudir = getattr(kafedra, "mudir", None)
    if mudir is None:
        return
    if tasdiq.holat == KafedraTasdiqHolati.TASDIQLANGAN:
        sarlavha = f"Kafedra yuklamasi tasdiqlandi ({yil}/{yil + 1})"
        matn = (
            tasdiq.izoh
            or f"{kafedra.nomi} yuklamasi o'quv bo'limi tomonidan qabul qilindi."
        )
        turi = BildirishnomaTuri.MUVAFFAQIYAT
    else:
        sarlavha = f"Kafedra yuklamasi qaytarildi ({yil}/{yil + 1})"
        matn = f"Sabab: {tasdiq.izoh}" if tasdiq.izoh else "Tuzatish uchun qaytarildi."
        turi = BildirishnomaTuri.XATO
    bildirishnoma_yubor(
        [mudir.foydalanuvchi],
        sarlavha,
        matn,
        havola=f"{reverse('kafedra:dashboard')}?yil={yil}",
        turi=turi,
    )

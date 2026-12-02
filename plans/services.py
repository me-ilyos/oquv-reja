"""Demand, allocation and workload calculations over the plans schema."""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum
from django.utils import timezone

from accounts.models import Department, Foydalanuvchi, OqituvchiProfil
from plans.managers import FanSemestrQuerySet
from plans.models import (
    KURS_ISHI_SOAT_TALABAGA,
    PER_GURUH_TURLAR,
    Fan,
    FanSemestr,
    FanTuri,
    FanVariant,
    Guruh,
    KafedraTasdiqHolati,
    KafedraYuklamaTasdiq,
    OquvReja,
    SoatTuri,
    Yuklama,
)


@dataclass(frozen=True)
class TalabSatri:
    """Demand vs allocation for one (fan-semester, hour type) line."""

    fan_semestr: FanSemestr
    tur: str
    talab_soat: int | None  # None until talabalar/guruhlar soni is entered
    taqsimlangan_soat: int

    @property
    def qoldiq_soat(self) -> int | None:
        if self.talab_soat is None:
            return None
        return self.talab_soat - self.taqsimlangan_soat


@dataclass(frozen=True)
class YuklamaHolati:
    """One teacher's annual standing against the position minimum."""

    oqituvchi: OqituvchiProfil
    jami_soat: int
    min_soat: int

    @property
    def kamomad(self) -> int:
        return max(0, self.min_soat - self.jami_soat)


def guruhlarni_sinxronlash(reja: OquvReja) -> list[Guruh]:
    """Grow/shrink named groups to match guruhlar_soni.

    Surplus groups carrying yuklamalar are kept — deleting them would orphan
    real delegation work; the admin sees them until assignments move.
    """
    soni = reja.guruhlar_soni or 0
    prefiks = reja.guruh_prefiksi or reja.yonalish_kodi
    for raqam in range(1, soni + 1):
        Guruh.objects.get_or_create(
            reja=reja,
            raqam=raqam,
            defaults={"nomi": f"{prefiks}-{reja.boshlanish_yili}-{raqam}"},
        )
    reja.guruhlar.filter(raqam__gt=soni, yuklamalar__isnull=True).delete()
    return list(reja.guruhlar.all())


def fan_semestr_talabi(fs: FanSemestr, reja: OquvReja) -> dict[str, int | None]:
    """Hour demand per type: lecture x1, per-group types x groups, kurs ishi
    2h x students. Types with no hours are omitted."""
    talab: dict[str, int | None] = {}
    if fs.maruza_soat:
        talab[SoatTuri.MARUZA] = fs.maruza_soat
    for tur in PER_GURUH_TURLAR:
        soat = fs.tur_soat(tur)
        if soat:
            talab[tur] = soat * reja.guruhlar_soni if reja.guruhlar_soni else None
    if fs.kurs_ishi_bor:
        talab[SoatTuri.KURS_ISHI] = (
            KURS_ISHI_SOAT_TALABAGA * reja.talabalar_soni
            if reja.talabalar_soni
            else None
        )
    return talab


def taqsimot_hisoboti(
    reja: OquvReja,
    *,
    kurs: int | None = None,
    kafedra: Department | None = None,
) -> list[TalabSatri]:
    semestrlar = FanSemestr.objects.reja_uchun(reja).effektiv()
    if kurs is not None:
        semestrlar = semestrlar.oquv_yilida(kurs)
    if kafedra is not None:
        semestrlar = semestrlar.filter(variant__kafedra=kafedra)
    return _talab_satrlari(semestrlar)


def kafedra_taqsimoti(kafedra: Department, akademik_yil: int) -> list[TalabSatri]:
    semestrlar = (
        FanSemestr.objects.effektiv()
        .akademik_yilda(akademik_yil)
        .filter(variant__kafedra=kafedra)
    )
    return _talab_satrlari(semestrlar)


def ofis_taqsimoti(akademik_yil: int) -> list[TalabSatri]:
    """Institution-wide demand vs allocation for one academic year."""
    return _talab_satrlari(FanSemestr.objects.effektiv().akademik_yilda(akademik_yil))


def _talab_satrlari(semestrlar: FanSemestrQuerySet) -> list[TalabSatri]:
    semestrlar = semestrlar.select_related("variant__fan__reja")
    taqsimlangan = taqsimlangan_soatlar(semestrlar)
    return [
        TalabSatri(
            fan_semestr=fs,
            tur=tur,
            talab_soat=talab,
            taqsimlangan_soat=taqsimlangan.get((fs.pk, tur), 0),
        )
        for fs in semestrlar
        for tur, talab in fan_semestr_talabi(fs, fs.variant.fan.reja).items()
    ]


def taqsimlangan_soatlar(
    semestrlar: FanSemestrQuerySet,
) -> dict[tuple[int, str], int]:
    """Allocated hours grouped by (fan_semestr, tur); reused by dashboards."""
    qatorlar = (
        Yuklama.objects.filter(fan_semestr__in=semestrlar)
        .values("fan_semestr_id", "tur")
        .annotate(jami=Sum("soat"))
    )
    return {(q["fan_semestr_id"], q["tur"]): q["jami"] for q in qatorlar}


def oqituvchi_yillik_yuklamasi(oqituvchi: OqituvchiProfil, akademik_yil: int) -> int:
    jami = (
        Yuklama.objects.filter(oqituvchi=oqituvchi)
        .akademik_yilda(akademik_yil)
        .aggregate(jami=Sum("soat"))["jami"]
    )
    return jami or 0


def yuklama_kamomadi(
    akademik_yil: int, *, kafedra: Department | None = None
) -> list[YuklamaHolati]:
    """Every teacher's annual hours vs min_soat; zero-hour teachers included."""
    oqituvchilar = OqituvchiProfil.objects.select_related("foydalanuvchi", "turi")
    if kafedra is not None:
        oqituvchilar = oqituvchilar.filter(kafedra=kafedra)
    soatlar = dict(
        Yuklama.objects.akademik_yilda(akademik_yil)
        .values_list("oqituvchi_id")
        .annotate(jami=Sum("soat"))
    )
    holatlar = [
        YuklamaHolati(
            oqituvchi=o, jami_soat=soatlar.get(o.pk, 0), min_soat=o.turi.min_soat
        )
        for o in oqituvchilar
    ]
    return sorted(holatlar, key=lambda h: h.kamomad, reverse=True)


@dataclass(frozen=True)
class SemestrTahrir:
    """One office edit to a FanSemestr's classroom-hour split."""

    fan_semestr_id: int
    maruza_soat: int
    amaliyot_soat: int
    laboratoriya_soat: int
    seminar_soat: int
    kurs_ishi_bor: bool


_TAHRIR_MAYDONLARI = {
    SoatTuri.MARUZA: "maruza_soat",
    SoatTuri.AMALIYOT: "amaliyot_soat",
    SoatTuri.LABORATORIYA: "laboratoriya_soat",
    SoatTuri.SEMINAR: "seminar_soat",
}


def _kafedralarni_qulflash(kafedra_idlar: set[int]) -> None:
    if not kafedra_idlar:
        return
    list(
        Department.objects.select_for_update()
        .filter(pk__in=sorted(kafedra_idlar))
        .order_by("pk")
    )


def _variant_yillari(variant_idlar: list[int]) -> dict[int, set[int]]:
    natija: dict[int, set[int]] = {}
    if not variant_idlar:
        return natija
    qatorlar = (
        FanSemestr.objects.filter(variant_id__in=variant_idlar)
        .values_list("variant_id", "variant__fan__reja__boshlanish_yili", "semestr")
        .distinct()
    )
    for v_id, bosh, sem in qatorlar:
        natija.setdefault(v_id, set()).add(bosh + (sem - 1) // 2)
    return natija


def _qulflangan_juftliklarni_tekshir(juftliklar: set[tuple[int, int]]) -> None:
    if not juftliklar:
        return
    kaf_ids = {k for k, _ in juftliklar}
    yillar = {y for _, y in juftliklar}
    tasdiqlar = (
        KafedraYuklamaTasdiq.objects.select_for_update()
        .filter(
            kafedra_id__in=kaf_ids,
            akademik_yil__in=yillar,
            holat__in=[
                KafedraTasdiqHolati.TASDIQDA,
                KafedraTasdiqHolati.TASDIQLANGAN,
            ],
        )
        .values_list("kafedra_id", "akademik_yil")
    )
    if any((k, y) in juftliklar for k, y in tasdiqlar):
        raise ValidationError(
            "Kafedra yuklamasi tasdiqqa yuborilgan yoki tasdiqlangan — qulflangan."
        )


@transaction.atomic
def semestrovka_yangilash(reja: OquvReja, tahrirlar: list[SemestrTahrir]) -> None:
    """Persist office edits to a reja's per-semester hour split."""
    idlar = [t.fan_semestr_id for t in tahrirlar]
    kaf_idlar = set(
        FanSemestr.objects.filter(
            pk__in=idlar, variant__fan__reja=reja, variant__kafedra__isnull=False
        ).values_list("variant__kafedra_id", flat=True)
    )
    _kafedralarni_qulflash(kaf_idlar)
    semestrlar = {
        fs.pk: fs
        for fs in FanSemestr.objects.select_for_update()
        .filter(pk__in=idlar, variant__fan__reja=reja)
        .select_related("variant__fan__reja", "variant__kafedra")
        .order_by("pk")
    }
    for tahrir in tahrirlar:
        fs = semestrlar.get(tahrir.fan_semestr_id)
        if fs is None:
            raise ValidationError("Semestr bu rejaga tegishli emas.")
        if _semestr_ozgardimi(fs, tahrir):
            kaf = fs.variant.kafedra
            if kaf is not None:
                _qulflangan_juftliklarni_tekshir({(kaf.pk, fs.akademik_yil)})
        _semestrni_tahrirlash(fs, tahrir)


def _semestr_ozgardimi(fs: FanSemestr, tahrir: SemestrTahrir) -> bool:
    return (
        fs.maruza_soat != tahrir.maruza_soat
        or fs.amaliyot_soat != tahrir.amaliyot_soat
        or fs.laboratoriya_soat != tahrir.laboratoriya_soat
        or fs.seminar_soat != tahrir.seminar_soat
        or fs.kurs_ishi_bor != tahrir.kurs_ishi_bor
    )


def _semestrni_tahrirlash(fs: FanSemestr, tahrir: SemestrTahrir) -> None:
    yangi = {
        SoatTuri.MARUZA: tahrir.maruza_soat,
        SoatTuri.AMALIYOT: tahrir.amaliyot_soat,
        SoatTuri.LABORATORIYA: tahrir.laboratoriya_soat,
        SoatTuri.SEMINAR: tahrir.seminar_soat,
    }
    _band_soatni_himoyalash(fs, yangi, tahrir.kurs_ishi_bor)
    for tur, maydon in _TAHRIR_MAYDONLARI.items():
        setattr(fs, maydon, yangi[tur])
    fs.kurs_ishi_bor = tahrir.kurs_ishi_bor
    fs.save(update_fields=[*_TAHRIR_MAYDONLARI.values(), "kurs_ishi_bor"])
    for yuklama in fs.yuklamalar.all():
        yuklama.save(update_fields=["soat"])


def _band_soatni_himoyalash(
    fs: FanSemestr, yangi: dict[str, int], kurs_ishi_bor: bool
) -> None:
    """Refuse edits that would strip hours a teacher is already delegated."""
    band_turlar = set(fs.yuklamalar.values_list("tur", flat=True))
    for tur in _TAHRIR_MAYDONLARI:
        if yangi[tur] == 0 and tur in band_turlar:
            raise ValidationError(
                f"{SoatTuri(tur).label}: soat 0 ga o'zgartirilmaydi — "
                "yuklama taqsimlangan."
            )
    if not kurs_ishi_bor and SoatTuri.KURS_ISHI in band_turlar:
        raise ValidationError("Kurs ishi olib tashlanmaydi — yuklama taqsimlangan.")


@transaction.atomic
def variantni_tanlash(fan: Fan, variant: FanVariant) -> None:
    """Office head picks the taught alternative of a selective slot."""
    kaf_idlar = set(
        FanVariant.objects.filter(fan_id=fan.pk, kafedra__isnull=False).values_list(
            "kafedra_id", flat=True
        )
    )
    _kafedralarni_qulflash(kaf_idlar)
    fan = (
        Fan.objects.select_for_update()
        .select_related("tanlangan_variant")
        .get(pk=fan.pk)
    )
    if fan.turi != FanTuri.TANLOV:
        raise ValidationError("Faqat tanlov fanlari uchun variant tanlanadi.")
    if variant.fan_id != fan.pk:
        raise ValidationError("Variant boshqa fanga tegishli.")
    if fan.tanlangan_variant_id != variant.pk:
        if (
            fan.tanlangan_variant_id is not None
            and Yuklama.objects.filter(
                fan_semestr__variant_id=fan.tanlangan_variant_id
            ).exists()
        ):
            raise ValidationError("Fanda yuklamalar bor — avval ularni bekor qiling.")
        variant = FanVariant.objects.select_for_update().get(pk=variant.pk)
        variant_idlar = [
            vid for vid in (fan.tanlangan_variant_id, variant.pk) if vid is not None
        ]
        yillar_map = _variant_yillari(variant_idlar)
        juftliklar = {
            (v.kafedra_id, y)
            for v in (fan.tanlangan_variant, variant)
            if v is not None and v.kafedra_id is not None
            for y in yillar_map.get(v.pk, set())
        }
        _qulflangan_juftliklarni_tekshir(juftliklar)
    fan.tanlangan_variant = variant
    fan.save(update_fields=["tanlangan_variant"])


@transaction.atomic
def kafedraga_biriktirish(variant: FanVariant, kafedra: Department | None) -> None:
    """Office head delegates (or re-delegates) a course to a department."""
    eski_kaf_id = (
        FanVariant.objects.filter(pk=variant.pk)
        .values_list("kafedra_id", flat=True)
        .first()
    )
    _kafedralarni_qulflash(
        {k for k in (eski_kaf_id, kafedra.pk if kafedra else None) if k is not None}
    )
    Fan.objects.select_for_update().filter(pk=variant.fan_id).first()
    variant = (
        FanVariant.objects.select_for_update()
        .select_related("fan", "kafedra")
        .get(pk=variant.pk)
    )
    if variant.fan.tanlangan_variant_id != variant.pk:
        raise ValidationError("Avval fan variantini tanlang.")
    yangi_kaf_id = kafedra.pk if kafedra else None
    if variant.kafedra_id != yangi_kaf_id:
        if (
            variant.kafedra_id is not None
            and Yuklama.objects.filter(fan_semestr__variant=variant).exists()
        ):
            raise ValidationError("Fanda yuklamalar bor — avval ularni bekor qiling.")
        yillar = _variant_yillari([variant.pk]).get(variant.pk, set())
        juftliklar = {
            (k, y)
            for k in (variant.kafedra_id, yangi_kaf_id)
            if k is not None
            for y in yillar
        }
        _qulflangan_juftliklarni_tekshir(juftliklar)
    variant.kafedra = kafedra
    variant.save(update_fields=["kafedra"])


def eng_kop_kurs_ishi_talabasi(reja: OquvReja) -> int:
    """Return the highest assigned KURS_ISHI student count in any semester of reja."""
    return (
        Yuklama.objects.filter(
            fan_semestr__variant__fan__reja=reja,
            tur=SoatTuri.KURS_ISHI,
        )
        .values("fan_semestr_id")
        .annotate(jami=Sum("talabalar_soni"))
        .order_by("-jami")
        .values_list("jami", flat=True)
        .first()
        or 0
    )


def eng_katta_band_guruh(reja: OquvReja) -> int:
    """Return the highest group number in `reja` that holds any Yuklama."""
    return (
        Yuklama.objects.filter(
            fan_semestr__variant__fan__reja=reja,
            guruh__isnull=False,
        )
        .order_by("-guruh__raqam")
        .values_list("guruh__raqam", flat=True)
        .first()
        or 0
    )


def reja_qulflanganmi(reja: OquvReja) -> bool:
    """Return True if any kafedra teaching an effective course in `reja` is locked."""
    fslar = (
        FanSemestr.objects.reja_uchun(reja)
        .effektiv()
        .filter(variant__kafedra__isnull=False)
        .values_list("variant__kafedra_id", "semestr")
    )
    juftlar = {
        (kafedra_id, reja.boshlanish_yili + (semestr - 1) // 2)
        for kafedra_id, semestr in fslar
    }
    if not juftlar:
        return False
    shart = Q()
    for kafedra_id, yil in juftlar:
        shart |= Q(kafedra_id=kafedra_id, akademik_yil=yil)
    return KafedraYuklamaTasdiq.objects.filter(
        shart,
        holat__in=(
            KafedraTasdiqHolati.TASDIQDA,
            KafedraTasdiqHolati.TASDIQLANGAN,
        ),
    ).exists()


def kafedra_tasdiq_oqish(
    kafedra: Department, akademik_yil: int
) -> KafedraYuklamaTasdiq | None:
    """Return the existing approval record without writing to the database."""
    return KafedraYuklamaTasdiq.objects.filter(
        kafedra=kafedra, akademik_yil=akademik_yil
    ).first()


def tasdiq_qulflanganmi(tasdiq: KafedraYuklamaTasdiq | None) -> bool:
    """Return True if an approval record locks teacher workload modifications."""
    return tasdiq is not None and tasdiq.holat in (
        KafedraTasdiqHolati.TASDIQDA,
        KafedraTasdiqHolati.TASDIQLANGAN,
    )


def kafedra_tasdiq_holati(
    kafedra: Department, akademik_yil: int
) -> KafedraYuklamaTasdiq:
    """Return or initialize the approval record for a department-year."""
    tasdiq, _ = KafedraYuklamaTasdiq.objects.get_or_create(
        kafedra=kafedra,
        akademik_yil=akademik_yil,
        defaults={"holat": KafedraTasdiqHolati.QORALAMA},
    )
    return tasdiq


def kafedra_yuklama_qulflanganmi(kafedra: Department, akademik_yil: int) -> bool:
    """Check if the department's workload is locked against teacher modifications."""
    return tasdiq_qulflanganmi(kafedra_tasdiq_oqish(kafedra, akademik_yil))


@transaction.atomic
def yuklamani_tasdiqqa_yuborish(
    kafedra: Department, akademik_yil: int, izoh: str = ""
) -> KafedraYuklamaTasdiq:
    """Submit department workload to office administration for review."""
    Department.objects.select_for_update().filter(pk=kafedra.pk).first()
    tasdiq = kafedra_tasdiq_holati(kafedra, akademik_yil)
    tasdiq = KafedraYuklamaTasdiq.objects.select_for_update().get(pk=tasdiq.pk)
    if tasdiq.holat == KafedraTasdiqHolati.TASDIQLANGAN:
        raise ValidationError("Yuklama allaqachon tasdiqlangan.")
    if tasdiq.holat == KafedraTasdiqHolati.TASDIQDA:
        raise ValidationError("Yuklama allaqachon tasdiqqa yuborilgan.")
    tasdiq.holat = KafedraTasdiqHolati.TASDIQDA
    tasdiq.yuborilgan_vaqt = timezone.now()
    tasdiq.tasdiqlagan = None
    tasdiq.tasdiqlangan_vaqt = None
    tasdiq.izoh = izoh
    tasdiq.save()
    return tasdiq


@transaction.atomic
def yuklamani_tasdiqlash(
    kafedra: Department,
    akademik_yil: int,
    admin: Foydalanuvchi,
    izoh: str = "",
) -> KafedraYuklamaTasdiq:
    """Office administrator approves and locks department workload."""
    Department.objects.select_for_update().filter(pk=kafedra.pk).first()
    tasdiq = kafedra_tasdiq_holati(kafedra, akademik_yil)
    tasdiq = KafedraYuklamaTasdiq.objects.select_for_update().get(pk=tasdiq.pk)
    if tasdiq.holat == KafedraTasdiqHolati.TASDIQLANGAN:
        raise ValidationError("Yuklama allaqachon tasdiqlangan.")
    if tasdiq.holat != KafedraTasdiqHolati.TASDIQDA:
        raise ValidationError(
            "Tasdiqlash uchun yuklama avval kafedra tomonidan yuborilishi kerak."
        )
    tasdiq.holat = KafedraTasdiqHolati.TASDIQLANGAN
    tasdiq.tasdiqlangan_vaqt = timezone.now()
    tasdiq.tasdiqlagan = admin
    tasdiq.izoh = izoh
    tasdiq.save()
    return tasdiq


@transaction.atomic
def yuklamani_qaytarish(
    kafedra: Department,
    akademik_yil: int,
    admin: Foydalanuvchi,
    izoh: str = "",
) -> KafedraYuklamaTasdiq:
    """Office administrator returns department workload for corrections."""
    Department.objects.select_for_update().filter(pk=kafedra.pk).first()
    tasdiq = kafedra_tasdiq_holati(kafedra, akademik_yil)
    tasdiq = KafedraYuklamaTasdiq.objects.select_for_update().get(pk=tasdiq.pk)
    if tasdiq.holat not in (
        KafedraTasdiqHolati.TASDIQDA,
        KafedraTasdiqHolati.TASDIQLANGAN,
    ):
        raise ValidationError(
            "Qaytarib yuborish uchun avval yuklama tasdiqqa yuborilgan bo'lishi kerak."
        )
    tasdiq.holat = KafedraTasdiqHolati.QAYTARILGAN
    tasdiq.tasdiqlagan = admin
    tasdiq.tasdiqlangan_vaqt = None
    tasdiq.izoh = izoh
    tasdiq.save()
    return tasdiq

"""Demand, allocation and workload calculations over the plans schema."""

import sys
from dataclasses import dataclass

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Q, Sum

from accounts.models import Department, OqituvchiProfil
from plans.managers import FanSemestrQuerySet
from plans.models import (
    KURS_ISHI_SOAT_TALABAGA,
    PER_GURUH_TURLAR,
    Fan,
    FanSemestr,
    FanTuri,
    FanVariant,
    Guruh,
    OquvReja,
    SoatTuri,
    Yuklama,
)

JONLI_KESH_KALITI = "jonli_holat_versiyasi"
JONLI_EPOCH_KALITI = "jonli_holat_epoch"


def _keshni_darhol_tozala() -> None:
    if not cache.add(JONLI_EPOCH_KALITI, 1, timeout=None):
        try:
            cache.incr(JONLI_EPOCH_KALITI)
        except ValueError:
            cache.set(JONLI_EPOCH_KALITI, 1, timeout=None)
    cache.delete(JONLI_KESH_KALITI)


def keshni_tozala(**_kwargs: object) -> None:
    """Bump epoch and invalidate live-polling version hash after commit."""
    if connection.in_atomic_block and "test" not in sys.argv:
        transaction.on_commit(_keshni_darhol_tozala)
        return
    _keshni_darhol_tozala()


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
    keshni_tozala()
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
    akademik_yil: int, *, kafedra: Department | None = None, q: str = ""
) -> list[YuklamaHolati]:
    """Every teacher's annual hours vs min_soat; zero-hour teachers included."""
    oqituvchilar = OqituvchiProfil.objects.select_related(
        "foydalanuvchi", "turi", "kafedra"
    )
    if kafedra is not None:
        oqituvchilar = oqituvchilar.filter(kafedra=kafedra)
    qidiruv = q.strip()
    if qidiruv:
        oqituvchilar = oqituvchilar.filter(
            Q(foydalanuvchi__first_name__icontains=qidiruv)
            | Q(foydalanuvchi__last_name__icontains=qidiruv)
            | Q(foydalanuvchi__telefon__icontains=qidiruv)
            | Q(kafedra__nomi__icontains=qidiruv)
            | Q(turi__nomi__icontains=qidiruv)
        )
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


@transaction.atomic
def semestrovka_yangilash(reja: OquvReja, tahrirlar: list[SemestrTahrir]) -> None:
    """Persist office edits to a reja's per-semester hour split.

    Only the four classroom-hour fields and the kurs-ishi flag change; weekly
    hours and credits stay as parsed. A type cannot be zeroed (nor the kurs-ishi
    flag cleared) while a teacher is delegated that work; every touched yuklama's
    cached hours are refreshed to the new figures.
    """
    idlar = [t.fan_semestr_id for t in tahrirlar]
    semestrlar = {
        fs.pk: fs
        for fs in FanSemestr.objects.filter(pk__in=idlar, variant__fan__reja=reja)
    }
    for tahrir in tahrirlar:
        fs = semestrlar.get(tahrir.fan_semestr_id)
        if fs is None:
            raise ValidationError("Semestr bu rejaga tegishli emas.")
        _semestrni_tahrirlash(fs, tahrir)
    keshni_tozala()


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


def variantni_tanlash(fan: Fan, variant: FanVariant) -> None:
    """Office head picks the taught alternative of a selective slot."""
    if fan.turi != FanTuri.TANLOV:
        raise ValidationError("Faqat tanlov fanlari uchun variant tanlanadi.")
    if variant.fan_id != fan.pk:
        raise ValidationError("Variant boshqa fanga tegishli.")
    fan.tanlangan_variant = variant
    fan.save(update_fields=["tanlangan_variant"])
    keshni_tozala()


def kafedraga_biriktirish(variant: FanVariant, kafedra: Department | None) -> None:
    """Office head delegates (or re-delegates) a course to a department."""
    if variant.fan.tanlangan_variant_id != variant.pk:
        raise ValidationError("Avval fan variantini tanlang.")
    if variant.kafedra_id is not None and kafedra != variant.kafedra:
        # Moving or clearing the kafedra would orphan its teachers' delegations.
        if Yuklama.objects.filter(fan_semestr__variant=variant).exists():
            raise ValidationError("Fanda yuklamalar bor — avval ularni bekor qiling.")
    variant.kafedra = kafedra
    variant.save(update_fields=["kafedra"])
    keshni_tozala()


@transaction.atomic
def kafedraga_ommaviy_biriktirish(
    variant_idlar: list[int], kafedra: Department | None
) -> int:
    """Assign (or clear) one department across multiple selected FanVariant rows."""
    noyob_idlar = sorted(set(variant_idlar))
    if not noyob_idlar:
        return 0
    fan_ids = sorted(
        set(
            FanVariant.objects.filter(pk__in=noyob_idlar).values_list(
                "fan_id", flat=True
            )
        )
    )
    list(Fan.objects.select_for_update().filter(pk__in=fan_ids).order_by("pk"))
    variantlar = list(
        FanVariant.objects.select_for_update()
        .select_related("fan")
        .filter(pk__in=noyob_idlar)
        .order_by("pk")
    )
    if len(variantlar) != len(noyob_idlar):
        raise ValidationError("Tanlangan fanlarning ayrimlari topilmadi.")
    return _ommaviy_biriktirish_qolla(variantlar, noyob_idlar, kafedra)


def _ommaviy_biriktirish_qolla(
    variantlar: list[FanVariant], noyob_idlar: list[int], kafedra: Department | None
) -> int:
    band_variantlar = set(
        Yuklama.objects.filter(fan_semestr__variant_id__in=noyob_idlar).values_list(
            "fan_semestr__variant_id", flat=True
        )
    )
    yangi_kaf_id = kafedra.pk if kafedra else None
    yangilanadigan: list[FanVariant] = []
    for variant in variantlar:
        if variant.fan.tanlangan_variant_id != variant.pk:
            raise ValidationError("Tanlangan fanlar orasida varianti tanlanmagani bor.")
        if (
            variant.kafedra_id is not None
            and variant.kafedra_id != yangi_kaf_id
            and variant.pk in band_variantlar
        ):
            raise ValidationError(
                f"«{variant.nomi}» fanida yuklamalar bor — avval bekor qiling."
            )
        if variant.kafedra_id != yangi_kaf_id:
            variant.kafedra = kafedra
            yangilanadigan.append(variant)
    if yangilanadigan:
        FanVariant.objects.bulk_update(yangilanadigan, ["kafedra"])
        keshni_tozala()
    return len(yangilanadigan)


def _bosh_guruhlar_tanlash(
    fs: FanSemestr, tur: str, reja_guruhlar: list[Guruh]
) -> list[Guruh]:
    band_guruh_idlar = set(
        Yuklama.objects.select_for_update()
        .filter(fan_semestr=fs, tur=tur)
        .values_list("guruh_id", flat=True)
    )
    bosh_guruhlar = [g for g in reja_guruhlar if g.pk not in band_guruh_idlar]
    if not bosh_guruhlar:
        raise ValidationError("Barcha guruhlar allaqachon taqsimlangan.")
    return bosh_guruhlar


def _guruh_yuklamalarini_yarat(
    fs: FanSemestr, oqituvchi: OqituvchiProfil, tur: str, bosh_guruhlar: list[Guruh]
) -> list[Yuklama]:
    namuna = Yuklama(
        fan_semestr=fs, tur=tur, oqituvchi=oqituvchi, guruh=bosh_guruhlar[0]
    )
    namuna.full_clean()
    soat = namuna.hisoblangan_soat()
    yangi_yuklamalar = [
        Yuklama(
            fan_semestr=fs,
            tur=tur,
            oqituvchi=oqituvchi,
            guruh=guruh,
            soat=soat,
        )
        for guruh in bosh_guruhlar
    ]
    Yuklama.objects.bulk_create(yangi_yuklamalar)
    keshni_tozala()
    return yangi_yuklamalar


@transaction.atomic
def guruhlarga_ommaviy_taqsimlash(
    fs: FanSemestr, oqituvchi: OqituvchiProfil, tur: str
) -> list[Yuklama]:
    """Assign `oqituvchi` to all unassigned groups of `fs` for `tur`."""
    if not tur or tur not in PER_GURUH_TURLAR:
        raise ValidationError("O'qituvchi yoki mashg'ulot turi tanlanmadi.")
    if not oqituvchi.foydalanuvchi.is_active:
        raise ValidationError("Faolsizlantirilgan o'qituvchiga yuklama berilmaydi.")
    fs = (
        FanSemestr.objects.select_for_update()
        .select_related("variant__fan__reja", "variant__kafedra")
        .get(pk=fs.pk)
    )
    reja_guruhlar = list(
        fs.variant.fan.reja.guruhlar.select_for_update().order_by("raqam")
    )
    bosh_guruhlar = _bosh_guruhlar_tanlash(fs, tur, reja_guruhlar)
    return _guruh_yuklamalarini_yarat(fs, oqituvchi, tur, bosh_guruhlar)

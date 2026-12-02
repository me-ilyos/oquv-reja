"""Demand, allocation and workload calculations over the plans schema."""

from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q, Sum

from accounts.models import Department, OqituvchiProfil
from plans.managers import FanSemestrQuerySet
from plans.models import (
    AUDITORIYA_MAYDONLARI,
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


@transaction.atomic
def guruhlarni_sinxronlash(reja: OquvReja) -> list[Guruh]:
    """Grow/shrink named groups to match guruhlar_soni.

    Surplus groups carrying yuklamalar are kept — deleting them would orphan
    real delegation work; the admin sees them until assignments move.
    """
    soni = reja.guruhlar_soni or 0
    prefiks = reja.guruh_prefiksi or reja.yonalish_kodi
    mavjud = {g.raqam: g for g in reja.guruhlar.all()}
    yangi_guruhlar: list[Guruh] = []
    ozgargan_guruhlar: list[Guruh] = []
    for raqam in range(1, soni + 1):
        nomi = f"{prefiks}-{reja.boshlanish_yili}-{raqam}"
        guruh = mavjud.get(raqam)
        if guruh is None:
            yangi_guruhlar.append(Guruh(reja=reja, raqam=raqam, nomi=nomi))
        elif guruh.nomi != nomi:
            guruh.nomi = nomi
            ozgargan_guruhlar.append(guruh)
    if yangi_guruhlar:
        Guruh.objects.bulk_create(yangi_guruhlar)
    if ozgargan_guruhlar:
        Guruh.objects.bulk_update(ozgargan_guruhlar, ["nomi"])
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
            talab[tur] = (
                soat * reja.guruhlar_soni
                if reja.guruhlar_soni is not None and reja.guruhlar_soni > 0
                else None
            )
    if fs.kurs_ishi_bor:
        talab[SoatTuri.KURS_ISHI] = (
            KURS_ISHI_SOAT_TALABAGA * reja.talabalar_soni
            if reja.talabalar_soni is not None and reja.talabalar_soni > 0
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


def _oqituvchi_qidiruv_sharti(q: str) -> Q:
    shart = Q()
    for soz in q.split():
        shart &= (
            Q(foydalanuvchi__first_name__icontains=soz)
            | Q(foydalanuvchi__last_name__icontains=soz)
            | Q(foydalanuvchi__telefon__icontains=soz)
            | Q(kafedra__nomi__icontains=soz)
            | Q(turi__nomi__icontains=soz)
        )
    return shart


def yuklama_kamomadi(
    akademik_yil: int,
    *,
    kafedra: Department | None = None,
    q: str = "",
) -> list[YuklamaHolati]:
    """Active teachers plus inactive teachers who hold hours in this academic year."""
    yuklama_qs = Yuklama.objects.akademik_yilda(akademik_yil)
    if kafedra is not None:
        yuklama_qs = yuklama_qs.filter(oqituvchi__kafedra=kafedra)
    soatlar = dict(yuklama_qs.values_list("oqituvchi_id").annotate(jami=Sum("soat")))
    oqituvchilar = OqituvchiProfil.objects.filter(
        Q(foydalanuvchi__is_active=True) | Q(pk__in=soatlar.keys())
    ).select_related("foydalanuvchi", "turi", "kafedra")
    if kafedra is not None:
        oqituvchilar = oqituvchilar.filter(kafedra=kafedra)
    if q.strip():
        oqituvchilar = oqituvchilar.filter(_oqituvchi_qidiruv_sharti(q.strip()))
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


_TAHRIR_MAYDONLARI = AUDITORIYA_MAYDONLARI


@transaction.atomic
def semestrovka_yangilash(reja: OquvReja, tahrirlar: list[SemestrTahrir]) -> None:
    """Persist office edits to a reja's per-semester hour split."""
    idlar = [t.fan_semestr_id for t in tahrirlar]
    semestrlar = {
        fs.pk: fs
        for fs in FanSemestr.objects.select_for_update()
        .filter(pk__in=idlar, variant__fan__reja=reja)
        .select_related("variant__fan__reja", "variant__kafedra")
        .prefetch_related("yuklamalar")
        .order_by("pk")
    }
    ozgargan_fs, variantlar, ozgargan_yuklama = _semestrovka_yigish(
        tahrirlar, semestrlar
    )
    if ozgargan_fs:
        FanSemestr.objects.bulk_update(
            ozgargan_fs, [*_TAHRIR_MAYDONLARI.values(), "kurs_ishi_bor"]
        )
    if ozgargan_yuklama:
        Yuklama.objects.bulk_update(ozgargan_yuklama, ["soat"])
    _variantlar_soatini_yangila(variantlar)


def _semestrovka_yigish(
    tahrirlar: list[SemestrTahrir],
    semestrlar: dict[int, FanSemestr],
) -> tuple[list[FanSemestr], dict[int, FanVariant], list[Yuklama]]:
    ozgargan_fs: list[FanSemestr] = []
    ozgargan_yuklama: list[Yuklama] = []
    variantlar: dict[int, FanVariant] = {}
    for tahrir in tahrirlar:
        fs = semestrlar.get(tahrir.fan_semestr_id)
        if fs is None:
            raise ValidationError("Semestr bu rejaga tegishli emas.")
        if not _semestr_ozgardimi(fs, tahrir):
            continue
        _semestrni_ozgartir(fs, tahrir, ozgargan_yuklama)
        ozgargan_fs.append(fs)
        variantlar[fs.variant_id] = fs.variant
    return ozgargan_fs, variantlar, ozgargan_yuklama


def _semestrni_ozgartir(
    fs: FanSemestr, tahrir: SemestrTahrir, ozgargan_yuklama: list[Yuklama]
) -> None:
    yangi = {
        SoatTuri.MARUZA: tahrir.maruza_soat,
        SoatTuri.AMALIYOT: tahrir.amaliyot_soat,
        SoatTuri.LABORATORIYA: tahrir.laboratoriya_soat,
        SoatTuri.SEMINAR: tahrir.seminar_soat,
    }
    yuklamalar = list(fs.yuklamalar.all())
    _band_soatni_himoyalash(yuklamalar, yangi, tahrir.kurs_ishi_bor)
    for tur, maydon in _TAHRIR_MAYDONLARI.items():
        setattr(fs, maydon, yangi[tur])
    fs.kurs_ishi_bor = tahrir.kurs_ishi_bor
    for yuklama in yuklamalar:
        yuklama.fan_semestr = fs
        yuklama.soat = yuklama.hisoblangan_soat()
        ozgargan_yuklama.append(yuklama)


def _variantlar_soatini_yangila(variantlar: dict[int, FanVariant]) -> None:
    if not variantlar:
        return
    sem_guruh: dict[int, list[FanSemestr]] = {}
    for fs in FanSemestr.objects.filter(variant_id__in=variantlar):
        sem_guruh.setdefault(fs.variant_id, []).append(fs)
    for vid, variant in variantlar.items():
        fslar = sem_guruh.get(vid, [])
        variant.maruza_soat = sum(fs.maruza_soat for fs in fslar)
        variant.amaliyot_soat = sum(fs.amaliyot_soat for fs in fslar)
        variant.laboratoriya_soat = sum(fs.laboratoriya_soat for fs in fslar)
        variant.seminar_soat = sum(fs.seminar_soat for fs in fslar)
        variant.auditoriya_soat = (
            variant.maruza_soat
            + variant.amaliyot_soat
            + variant.laboratoriya_soat
            + variant.seminar_soat
        )
        if not any(fs.kurs_ishi_bor for fs in fslar):
            variant.kurs_ishi_soat = 0
        elif variant.kurs_ishi_soat == 0:
            variant.kurs_ishi_soat = KURS_ISHI_SOAT_TALABAGA
    FanVariant.objects.bulk_update(
        list(variantlar.values()),
        [
            "maruza_soat",
            "amaliyot_soat",
            "laboratoriya_soat",
            "seminar_soat",
            "auditoriya_soat",
            "kurs_ishi_soat",
        ],
    )


def _semestr_ozgardimi(fs: FanSemestr, tahrir: SemestrTahrir) -> bool:
    return (
        fs.maruza_soat != tahrir.maruza_soat
        or fs.amaliyot_soat != tahrir.amaliyot_soat
        or fs.laboratoriya_soat != tahrir.laboratoriya_soat
        or fs.seminar_soat != tahrir.seminar_soat
        or fs.kurs_ishi_bor != tahrir.kurs_ishi_bor
    )


def _band_soatni_himoyalash(
    yuklamalar: list[Yuklama], yangi: dict[str, int], kurs_ishi_bor: bool
) -> None:
    """Refuse edits that would strip hours a teacher is already delegated."""
    band_turlar = {y.tur for y in yuklamalar}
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
    fan = (
        Fan.objects.select_for_update()
        .select_related("tanlangan_variant")
        .get(pk=fan.pk)
    )
    if fan.turi != FanTuri.TANLOV:
        raise ValidationError("Faqat tanlov fanlari uchun variant tanlanadi.")
    if variant.fan_id != fan.pk:
        raise ValidationError("Variant boshqa fanga tegishli.")
    if (
        fan.tanlangan_variant_id is not None
        and fan.tanlangan_variant_id != variant.pk
        and Yuklama.objects.filter(
            fan_semestr__variant_id=fan.tanlangan_variant_id
        ).exists()
    ):
        raise ValidationError("Fanda yuklamalar bor — avval ularni bekor qiling.")
    fan.tanlangan_variant = variant
    fan.save(update_fields=["tanlangan_variant"])


@transaction.atomic
def kafedraga_biriktirish(variant: FanVariant, kafedra: Department | None) -> None:
    """Office head delegates (or re-delegates) a course to a department."""
    Fan.objects.select_for_update().filter(pk=variant.fan_id).first()
    variant = (
        FanVariant.objects.select_for_update()
        .select_related("fan", "kafedra")
        .get(pk=variant.pk)
    )
    if variant.fan.tanlangan_variant_id != variant.pk:
        raise ValidationError("Avval fan variantini tanlang.")
    if variant.kafedra_id is not None and kafedra != variant.kafedra:
        # Moving or clearing the kafedra would orphan its teachers' delegations.
        if Yuklama.objects.filter(fan_semestr__variant=variant).exists():
            raise ValidationError("Fanda yuklamalar bor — avval ularni bekor qiling.")
    variant.kafedra = kafedra
    variant.save(update_fields=["kafedra"])

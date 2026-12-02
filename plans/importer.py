"""Persist a parsed o'quv reja into the plans schema."""

import math
from dataclasses import dataclass, field
from pathlib import Path

from django.db import transaction
from django.utils import timezone

from parser.models import Alternative, Course, ParseError, SelectiveSlot
from parser.parser import parse_workbook
from plans.models import (
    Fan,
    FanSemestr,
    FanTuri,
    FanVariant,
    OquvReja,
    TalimYonalishi,
    Yuklama,
)
from plans.services import reja_qulflanganmi
from plans.split import split_breakdown


class ImportXato(Exception):
    """A file cannot be imported; the message is user-facing."""


@dataclass(frozen=True)
class ParsedReja:
    yonalish_kodi: str
    boshlanish_yili: int
    daraja: str
    davomiylik_yil: int
    talim_shakli: str
    fayl_nomi: str
    core: list[Course]
    slots: list[SelectiveSlot]
    ogohlantirishlar: list[str] = field(default_factory=list)


@dataclass
class ImportNatija:
    reja: OquvReja
    fan_soni: int
    variant_soni: int
    yaratildi: bool
    ogohlantirishlar: list[str]


def parse_xlsx(path: Path, boshlanish_yili: int | None = None) -> ParsedReja:
    try:
        natija = parse_workbook(path)
    except ParseError as exc:
        raise ImportXato(str(exc)) from exc

    if not natija.direction_code:
        raise ImportXato("yo'nalish kodi topilmadi — reja identifikatsiya qilinmaydi")
    if boshlanish_yili is None:
        if not natija.start_year:
            raise ImportXato(
                "o'quv yili topilmadi — boshlanish yilini --yil bilan ko'rsating"
            )
        boshlanish_yili = int(natija.start_year)

    ogohlantirishlar = list(natija.warnings)
    davomiylik_yil = math.ceil(natija.duration_years)
    if davomiylik_yil != natija.duration_years:
        ogohlantirishlar.append(
            f"o'qish muddati {natija.duration_years:g} yil —"
            f" {davomiylik_yil} yilga yaxlitlandi"
        )

    return ParsedReja(
        yonalish_kodi=natija.direction_code,
        boshlanish_yili=boshlanish_yili,
        daraja=_bir_qatorga(natija.degree, 100),
        davomiylik_yil=davomiylik_yil,
        talim_shakli=_bir_qatorga(natija.edu_type, 100),
        fayl_nomi=path.name,
        core=natija.core,
        slots=natija.slots,
        ogohlantirishlar=ogohlantirishlar,
    )


def _bir_qatorga(matn: str, uzunlik: int) -> str:
    # Some sheets merge several metadata labels into one multi-line cell;
    # store a single-line, field-length-safe version.
    return " ".join(matn.split())[:uzunlik]


@transaction.atomic
def import_reja(parsed: ParsedReja, *, replace: bool = False) -> ImportNatija:
    try:
        yonalish = TalimYonalishi.objects.get(kodi=parsed.yonalish_kodi)
    except TalimYonalishi.DoesNotExist as exc:
        raise ImportXato(
            f"{parsed.yonalish_kodi} yo'nalishi klassifikatorda topilmadi — "
            "avval admin panelda bilim/ta'lim sohasini qo'shing"
        ) from exc
    reja, yaratildi, holat = _rejani_tayyorlash(parsed, yonalish, replace)
    ogohlantirishlar: list[str] = list(parsed.ogohlantirishlar)
    for course in parsed.core:
        ogohlantirishlar += _majburiy_fan_yaratish(reja, course)
    for slot in parsed.slots:
        ogohlantirishlar += _tanlov_fan_yaratish(reja, slot)
    if holat is not None:
        ogohlantirishlar += _manual_holatni_tiklash(reja, holat)
    return ImportNatija(
        reja=reja,
        fan_soni=reja.fanlar.count(),
        variant_soni=FanVariant.objects.filter(fan__reja=reja).count(),
        yaratildi=yaratildi,
        ogohlantirishlar=ogohlantirishlar,
    )


def _qayta_importni_tekshir(reja: OquvReja, replace: bool) -> None:
    if not replace:
        raise ImportXato(
            f"{reja} allaqachon import qilingan; --replace bilan qayta yuklang"
        )
    if reja_qulflanganmi(reja):
        raise ImportXato(
            f"{reja} bo'yicha kafedra yuklamasi qulflangan; "
            "avval tasdiqni qaytarib oling"
        )
    yuklamalar = Yuklama.objects.filter(fan_semestr__variant__fan__reja=reja).count()
    if yuklamalar:
        raise ImportXato(
            f"{reja} bo'yicha {yuklamalar} ta yuklama taqsimlangan; "
            "avval yuklamalarni o'chiring"
        )


def _rejani_tayyorlash(
    parsed: ParsedReja,
    yonalish: TalimYonalishi,
    replace: bool,
) -> tuple[OquvReja, bool, dict | None]:
    """Create the reja or, on re-import, empty it while keeping manual state."""
    yangilanadigan = {
        "bilim_sohasi_kodi": yonalish.bilim_sohasi_kodi,
        "bilim_sohasi_nomi": yonalish.bilim_sohasi_nomi,
        "talim_sohasi_kodi": yonalish.talim_sohasi_kodi,
        "talim_sohasi_nomi": yonalish.talim_sohasi_nomi,
        "yonalish_nomi": yonalish.nomi,
        "daraja": parsed.daraja,
        "davomiylik_yil": parsed.davomiylik_yil,
        "manba_fayl": parsed.fayl_nomi,
        "import_vaqti": timezone.now(),
    }
    reja, yaratildi = OquvReja.objects.get_or_create(
        yonalish_kodi=parsed.yonalish_kodi,
        boshlanish_yili=parsed.boshlanish_yili,
        talim_shakli=parsed.talim_shakli,
        defaults=yangilanadigan,
    )
    if yaratildi:
        return reja, True, None
    _qayta_importni_tekshir(reja, replace)
    holat = _manual_holatni_saqlash(reja)
    reja.fanlar.all().delete()
    for maydon, qiymat in yangilanadigan.items():
        setattr(reja, maydon, qiymat)
    reja.save()
    return reja, False, holat


def _noyob_raqam(reja: OquvReja, raqam: str) -> tuple[str, str | None]:
    """Disambiguate a raqam that the sheet repeats by mistake.

    Ministry sheets occasionally number two or three unrelated courses with
    the same value (a copy-paste slip, not a merged cell). Losing or
    overwriting that data is worse than a suffixed number, so we append an
    ordinal and warn instead of letting the DB's uniqueness constraint crash
    the import.
    """
    if not Fan.objects.filter(reja=reja, raqam=raqam).exists():
        return raqam, None
    n = 2
    while Fan.objects.filter(reja=reja, raqam=f"{raqam}.{n}").exists():
        n += 1
    yangi = f"{raqam}.{n}"
    return yangi, f"{raqam}: varaqda takroriy raqam; {yangi} sifatida saqlandi"


def _majburiy_fan_yaratish(reja: OquvReja, course: Course) -> list[str]:
    raqam, raqam_ogohlantirishi = _noyob_raqam(reja, course.num)
    fan = Fan.objects.create(
        reja=reja, raqam=raqam, turi=FanTuri.MAJBURIY, jami_soat=course.hours
    )
    variant = _variant_yaratish(fan, course.code, course.name, course)
    ogohlantirishlar = _variant_semestrlari(
        variant, course.semester_credits, course.semester_weekly_hours
    )
    fan.tanlangan_variant = variant
    fan.save(update_fields=["tanlangan_variant"])
    natija = [f"{fan.raqam} {course.name}: {o}" for o in ogohlantirishlar]
    if raqam_ogohlantirishi:
        natija.insert(0, raqam_ogohlantirishi)
    return natija


def _tanlov_fan_yaratish(reja: OquvReja, slot: SelectiveSlot) -> list[str]:
    raqam, raqam_ogohlantirishi = _noyob_raqam(reja, slot.num)
    fan = Fan.objects.create(
        reja=reja, raqam=raqam, turi=FanTuri.TANLOV, jami_soat=slot.hours
    )
    if raqam_ogohlantirishi:
        return [raqam_ogohlantirishi] + _tanlov_variantlarini_yaratish(fan, slot)
    return _tanlov_variantlarini_yaratish(fan, slot)


def _tanlov_variantlarini_yaratish(fan: Fan, slot: SelectiveSlot) -> list[str]:
    ogohlantirishlar: list[str] = []
    if not slot.alternatives:
        return [f"{fan.raqam}: tanlov slotida variantlar topilmadi"]
    for alt in slot.alternatives:
        if fan.variantlar.filter(kodi=alt.code, nomi=alt.name).exists():
            ogohlantirishlar.append(
                f"{fan.raqam} {alt.name}: takroriy variant tashlab yuborildi"
            )
            continue
        variant = _variant_yaratish(fan, alt.code, alt.name, alt)
        # Alternatives share the slot's semester distribution by format design.
        semestr_ogohlantirishlari = _variant_semestrlari(
            variant, slot.semester_credits, slot.semester_weekly_hours
        )
        ogohlantirishlar += [
            f"{fan.raqam} {alt.name}: {o}" for o in semestr_ogohlantirishlari
        ]
    return ogohlantirishlar


def _variant_yaratish(
    fan: Fan, kodi: str, nomi: str, soatlar: Course | Alternative
) -> FanVariant:
    return FanVariant.objects.create(
        fan=fan,
        kodi=kodi or "",
        nomi=nomi,
        auditoriya_soat=soatlar.classroom,
        maruza_soat=soatlar.lecture,
        amaliyot_soat=soatlar.practice,
        laboratoriya_soat=soatlar.lab,
        seminar_soat=soatlar.seminar,
        kurs_ishi_soat=soatlar.course_proj,
    )


def _variant_semestrlari(
    variant: FanVariant, credits: dict[int, int], weekly: dict[int, int]
) -> list[str]:
    satrlar, ogohlantirishlar = split_breakdown(
        variant.maruza_soat,
        variant.amaliyot_soat,
        variant.laboratoriya_soat,
        variant.seminar_soat,
        weekly,
        credits,
    )
    semestrlar = [
        FanSemestr(
            variant=variant,
            semestr=semestr,
            kredit=credits.get(semestr, 0),
            haftalik_soat=weekly.get(semestr, 0),
            **maydonlar,
        )
        for semestr, maydonlar in sorted(satrlar.items())
    ]
    if variant.kurs_ishi_soat > 0 and semestrlar:
        # Owner's rule: the course project lands in the course's final semester.
        semestrlar[-1].kurs_ishi_bor = True
    FanSemestr.objects.bulk_create(semestrlar)
    return ogohlantirishlar


def _manual_holatni_saqlash(reja: OquvReja) -> dict:
    """Snapshot kafedra links and tanlov selections keyed by stable identity."""
    kafedralar = {
        (v.fan.raqam, v.kodi, v.nomi): v.kafedra_id
        for v in FanVariant.objects.filter(
            fan__reja=reja, kafedra__isnull=False
        ).select_related("fan")
    }
    tanlovlar = {
        fan.raqam: (fan.tanlangan_variant.kodi, fan.tanlangan_variant.nomi)
        for fan in reja.fanlar.filter(
            turi=FanTuri.TANLOV, tanlangan_variant__isnull=False
        ).select_related("tanlangan_variant")
    }
    return {"kafedralar": kafedralar, "tanlovlar": tanlovlar}


def _manual_holatni_tiklash(reja: OquvReja, holat: dict) -> list[str]:
    ogohlantirishlar = []
    for (raqam, kodi, nomi), kafedra_id in holat["kafedralar"].items():
        soni = FanVariant.objects.filter(
            fan__reja=reja, fan__raqam=raqam, kodi=kodi, nomi=nomi
        ).update(kafedra_id=kafedra_id)
        if not soni:
            ogohlantirishlar.append(
                f"{raqam} {nomi}: kafedra biriktirmasi tiklanmadi (fan o'zgargan)"
            )
    for raqam, (kodi, nomi) in holat["tanlovlar"].items():
        variant = FanVariant.objects.filter(
            fan__reja=reja, fan__raqam=raqam, kodi=kodi, nomi=nomi
        ).first()
        if variant is None:
            ogohlantirishlar.append(
                f"{raqam} {nomi}: tanlov qarori tiklanmadi (variant o'zgargan)"
            )
        else:
            Fan.objects.filter(reja=reja, raqam=raqam).update(tanlangan_variant=variant)
    return ogohlantirishlar

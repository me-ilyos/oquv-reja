"""Orchestrate a browser-uploaded reja file into the importer."""

import uuid
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from zipfile import BadZipFile, ZipFile

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction

from plans.importer import ImportNatija, ImportXato, import_reja, parse_xlsx
from plans.services import guruhlarni_sinxronlash

YUKLASH_KATALOGI = "rejalar"
MAX_ZIP_CHIQARILGAN_HAJM = 50 * 1024 * 1024
MAX_ZIP_FAYL_SONI = 2000


def xavfsiz_fayl_nomi(xom_nom: str | None) -> str:
    """Return a clean cross-OS basename or empty string if invalid."""
    if not xom_nom or "\x00" in xom_nom:
        return ""
    return PureWindowsPath(PurePosixPath(xom_nom).name).name


def _arxiv_tarkibini_tekshir(
    fayl: UploadedFile,
    *,
    kengaytma: str,
    max_chiqarilgan_hajm: int,
    max_fayl_soni: int,
    zarur_fayl: str | None,
) -> None:
    try:
        with ZipFile(fayl) as arxiv:
            yozuvlar = arxiv.infolist()
            if len(yozuvlar) > max_fayl_soni:
                raise ValidationError(
                    "Arxivdagi fayllar soni ruxsat etilgan chegaradan oshdi."
                )
            if sum(y.file_size for y in yozuvlar) > max_chiqarilgan_hajm:
                raise ValidationError(
                    "Faylning ochilgan hajmi xavfsiz chegaradan oshdi."
                )
            if zarur_fayl and zarur_fayl not in arxiv.namelist():
                raise ValidationError(f"Fayl yaroqli {kengaytma} hujjati emas.")
    except (BadZipFile, EOFError, OSError, RuntimeError) as xato:
        raise ValidationError(
            f"Fayl {kengaytma} formatida emas yoki buzilgan."
        ) from xato


def zip_faylini_tekshir(
    fayl: UploadedFile,
    *,
    kutilgan_kengaytma: str,
    max_hajm: int,
    max_chiqarilgan_hajm: int = MAX_ZIP_CHIQARILGAN_HAJM,
    max_fayl_soni: int = MAX_ZIP_FAYL_SONI,
    zarur_fayl: str | None = None,
) -> str:
    """Validate uploaded OOXML archive against extension, size, and zip-bomb limits."""
    toza_nom = xavfsiz_fayl_nomi(getattr(fayl, "name", ""))
    kengaytma = kutilgan_kengaytma.lower()
    if not toza_nom.lower().endswith(kengaytma):
        raise ValidationError(f"Fayl {kengaytma} formatida bo'lishi kerak.")
    hajm = getattr(fayl, "size", None)
    if not hajm:
        raise ValidationError("Bo'sh fayl yuklab bo'lmaydi.")
    if hajm > max_hajm:
        limit_mb = max_hajm // (1024 * 1024)
        raise ValidationError(f"Fayl hajmi {limit_mb} MB dan oshmasligi kerak.")
    fayl.seek(0)
    try:
        _arxiv_tarkibini_tekshir(
            fayl,
            kengaytma=kengaytma,
            max_chiqarilgan_hajm=max_chiqarilgan_hajm,
            max_fayl_soni=max_fayl_soni,
            zarur_fayl=zarur_fayl,
        )
    finally:
        fayl.seek(0)
    return toza_nom


@dataclass(frozen=True)
class YuklashParametrlari:
    talabalar_soni: int
    guruhlar_soni: int
    guruh_prefiksi: str
    boshlanish_yili: int | None
    replace: bool


def fayldan_import_qilish(
    fayl: UploadedFile, parametrlar: YuklashParametrlari
) -> ImportNatija:
    """Save the upload, parse it and persist reja + counts atomically.

    ImportXato propagates with its user-facing Uzbek message; the saved file
    is kept either way so a failed sheet can be inspected.
    """
    yol = _faylni_saqlash(fayl)
    try:
        parsed = parse_xlsx(yol, parametrlar.boshlanish_yili)
    except BadZipFile as xato:
        raise ImportXato("fayl .xlsx formatida emas yoki buzilgan") from xato
    with transaction.atomic():
        natija = import_reja(parsed, replace=parametrlar.replace)
        reja = natija.reja
        reja.talabalar_soni = parametrlar.talabalar_soni
        reja.guruhlar_soni = parametrlar.guruhlar_soni
        reja.guruh_prefiksi = parametrlar.guruh_prefiksi
        reja.save(update_fields=["talabalar_soni", "guruhlar_soni", "guruh_prefiksi"])
        guruhlarni_sinxronlash(reja)
    return natija


def _faylni_saqlash(fayl: UploadedFile) -> Path:
    katalog = Path(settings.MEDIA_ROOT) / YUKLASH_KATALOGI
    katalog.mkdir(parents=True, exist_ok=True)
    yol = katalog / f"{uuid.uuid4().hex[:8]}_{Path(fayl.name).name}"
    with open(yol, "wb") as nishon:
        for parcha in fayl.chunks():
            nishon.write(parcha)
    return yol

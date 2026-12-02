"""Staff management actions: teacher accounts and department heads."""

import secrets

from django.contrib.auth.hashers import PBKDF2PasswordHasher, get_hasher, make_password
from django.core.exceptions import ValidationError
from django.db import transaction

from accounts.models import (
    Department,
    Foydalanuvchi,
    OqituvchiProfil,
    OqituvchiTuri,
    Rol,
    Universitet,
)
from accounts.phone import normalize_phone

_VAQTINCHALIK_ALIFBO = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_VAQTINCHALIK_PBKDF2_ITERATSIYA = 20_000


def vaqtinchalik_parol_tasodifiy(uzunlik: int = 12) -> str:
    """Generate a high-entropy readable cryptographic one-time password."""
    return "".join(secrets.choice(_VAQTINCHALIK_ALIFBO) for _ in range(uzunlik))


def vaqtinchalik_parol_xeshla(parol: str) -> str:
    """Hash a single-use forced-reset password quickly without blocking requests."""
    hasher = get_hasher()
    if isinstance(hasher, PBKDF2PasswordHasher):
        return hasher.encode(
            parol, hasher.salt(), iterations=_VAQTINCHALIK_PBKDF2_ITERATSIYA
        )
    return make_password(parol)


@transaction.atomic
def vaqtinchalik_parol_yarat(foydalanuvchi: Foydalanuvchi) -> str:
    """Assign a one-time temporary password requiring immediate change on login."""
    parol = vaqtinchalik_parol_tasodifiy()
    foydalanuvchi.password = vaqtinchalik_parol_xeshla(parol)
    foydalanuvchi.parol_ozgartirish_kerak = True
    foydalanuvchi.save(update_fields=["password", "parol_ozgartirish_kerak"])
    return parol


def universitet_olish() -> Universitet | None:
    """The single institution row, or None until an admin creates it."""
    return Universitet.objects.first()


@transaction.atomic
def oqituvchi_yaratish(
    *,
    telefon: str,
    first_name: str,
    last_name: str,
    parol: str,
    kafedra: Department,
    turi: OqituvchiTuri,
) -> OqituvchiProfil:
    foydalanuvchi = Foydalanuvchi.objects.create_user(
        telefon=telefon,
        password=parol,
        first_name=first_name,
        last_name=last_name,
        rol=Rol.TEACHER,
    )
    return OqituvchiProfil.objects.create(
        foydalanuvchi=foydalanuvchi, kafedra=kafedra, turi=turi
    )


@transaction.atomic
def oqituvchi_yangilash(
    profil: OqituvchiProfil,
    *,
    telefon: str,
    first_name: str,
    last_name: str,
    kafedra: Department,
    turi: OqituvchiTuri,
    yangi_parol: str | None = None,
) -> None:
    foydalanuvchi = profil.foydalanuvchi
    foydalanuvchi.telefon = normalize_phone(telefon)
    foydalanuvchi.first_name = first_name
    foydalanuvchi.last_name = last_name
    yangilanadigan = ["telefon", "first_name", "last_name"]
    if yangi_parol:
        foydalanuvchi.set_password(yangi_parol)
        foydalanuvchi.parol_ozgartirish_kerak = False
        yangilanadigan.extend(["password", "parol_ozgartirish_kerak"])
    foydalanuvchi.full_clean(exclude=["password"])
    foydalanuvchi.save(update_fields=yangilanadigan)
    profil.kafedra = kafedra
    profil.turi = turi
    profil.save(update_fields=["kafedra", "turi"])


@transaction.atomic
def mudir_tayinlash(kafedra: Department, profil: OqituvchiProfil | None) -> None:
    """Set (or clear, with profil=None) the department head, syncing roles."""
    if profil is not None:
        if profil.kafedra_id != kafedra.pk:
            raise ValidationError("O'qituvchi boshqa kafedraga tegishli.")
        boshqa = getattr(profil, "boshqarayotgan_kafedra", None)
        if boshqa is not None and boshqa.pk != kafedra.pk:
            raise ValidationError(f"{profil} allaqachon {boshqa} mudiri.")
    _mudirlikdan_tushirish(kafedra, profil)
    kafedra.mudir = profil
    kafedra.save(update_fields=["mudir"])
    if profil is not None:
        _rolni_ornatish(profil.foydalanuvchi, Rol.DEPARTMENT_ADMIN)


def _mudirlikdan_tushirish(kafedra: Department, yangi: OqituvchiProfil | None) -> None:
    eski = kafedra.mudir
    if eski is not None and eski != yangi:
        _rolni_ornatish(eski.foydalanuvchi, Rol.TEACHER)


def _rolni_ornatish(foydalanuvchi: Foydalanuvchi, rol: str) -> None:
    # Superadmin/ofis admin hisoblari mudirlik bilan rolini o'zgartirmaydi.
    if foydalanuvchi.rol in (Rol.SUPERADMIN, Rol.OFFICE_ADMIN):
        return
    foydalanuvchi.rol = rol
    foydalanuvchi.save(update_fields=["rol"])

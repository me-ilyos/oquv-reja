"""Tests for security hardening, rate-limiting, upload checks, and deploy config."""

from io import BytesIO
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from docx import Document

from accounts.models import Department, Foydalanuvchi, OqituvchiProfil, OqituvchiTuri
from plans.dastur.service import dastur_render
from plans.models import SoatTuri, Yuklama
from plans.tests.factories import (
    make_fan,
    make_fan_semestr,
    make_oqituvchi,
    make_reja,
)
from plans.uploads import xavfsiz_fayl_nomi, zip_faylini_tekshir
from web.forms.dastur import DasturTopshirishForm
from web.forms.reja import RejaImportForm
from web.security import sorovdan_ip
from web.tests.helpers import (
    PAROL,
    login,
    mudir_yarat,
    office_admin_yarat,
    oqituvchi_yarat,
)


def _zip_baytlar(fayllar: dict[str, bytes]) -> bytes:
    bufer = BytesIO()
    with ZipFile(bufer, "w") as arxiv:
        for nom, mazmun in fayllar.items():
            arxiv.writestr(nom, mazmun)
    return bufer.getvalue()


class LoginRateLimitTests(TestCase):
    def setUp(self) -> None:
        cache.clear()
        self.user = oqituvchi_yarat()

    def tearDown(self) -> None:
        cache.clear()

    @override_settings(LOGIN_MAX_URINISH=3, LOGIN_BLOK_SONIYA=120)
    def test_attacker_ip_does_not_lock_out_legitimate_ip(self) -> None:
        url = reverse("kirish")
        for _ in range(3):
            self.client.post(
                url,
                {"username": self.user.telefon, "password": "wrong-password"},
                REMOTE_ADDR="1.2.3.4",
            )
        blocked = self.client.post(
            url,
            {"username": self.user.telefon, "password": PAROL},
            REMOTE_ADDR="1.2.3.4",
        )
        self.assertEqual(blocked.status_code, 429)

        # Legitimate user from another IP must still be able to log in.
        allowed = self.client.post(
            url,
            {"username": self.user.telefon, "password": PAROL},
            REMOTE_ADDR="5.6.7.8",
        )
        self.assertEqual(allowed.status_code, 302)
        self.assertEqual(allowed["Location"], reverse("bosh_sahifa"))

    @override_settings(
        TRUST_X_FORWARDED_FOR=True,
        TRUSTED_PROXY_IPS=["127.0.0.1"],
    )
    def test_trusted_proxy_ip_resolution(self) -> None:
        rf = RequestFactory()
        trusted_req = rf.get(
            "/",
            REMOTE_ADDR="127.0.0.1",
            HTTP_X_FORWARDED_FOR="203.0.113.10, 127.0.0.1",
        )
        self.assertEqual(sorovdan_ip(trusted_req), "203.0.113.10")

        spoofed_req = rf.get(
            "/",
            REMOTE_ADDR="198.51.100.99",
            HTTP_X_FORWARDED_FOR="203.0.113.10",
        )
        self.assertEqual(sorovdan_ip(spoofed_req), "198.51.100.99")


class ConfigAndDeployTests(SimpleTestCase):
    def test_redis_package_available_and_in_requirements(self) -> None:
        import redis  # noqa: F401

        req_text = (Path(settings.BASE_DIR) / "requirements.txt").read_text(
            encoding="utf-8"
        )
        self.assertIn("redis==", req_text)

    def test_settings_env_does_not_overwrite_real_env(self) -> None:
        settings_text = (
            Path(settings.BASE_DIR) / "oquv_reja" / "settings.py"
        ).read_text(encoding="utf-8")
        self.assertNotIn("overwrite=True", settings_text)
        self.assertNotIn("HEMIS_", settings_text)


class MiddlewareAndAccessTests(TestCase):
    def test_deactivated_user_logged_out_immediately(self) -> None:
        user = oqituvchi_yarat()
        login(self.client, user)
        user.is_active = False
        user.save(update_fields=["is_active"])

        javob = self.client.get(reverse("men:yuklamalar"))
        self.assertEqual(javob.status_code, 302)
        self.assertIn(reverse("kirish"), javob["Location"])

    def test_htmx_unauthenticated_and_forbidden_return_hx_redirect(self) -> None:
        anon_resp = self.client.get(reverse("office:dashboard"), HTTP_HX_REQUEST="true")
        self.assertEqual(anon_resp.status_code, 401)
        self.assertEqual(anon_resp["HX-Redirect"], reverse("kirish"))

        login(self.client, oqituvchi_yarat())
        forb_resp = self.client.get(reverse("office:dashboard"), HTTP_HX_REQUEST="true")
        self.assertEqual(forb_resp.status_code, 403)
        self.assertEqual(forb_resp["HX-Redirect"], reverse("bosh_sahifa"))

    @override_settings(DEBUG=True)
    def test_dev_switcher_denies_teacher_even_in_debug(self) -> None:
        login(self.client, oqituvchi_yarat())
        self.assertEqual(self.client.get(reverse("dev:panel")).status_code, 403)
        target = mudir_yarat()
        resp = self.client.post(
            reverse("dev:almashtirish"), {"foydalanuvchi": target.pk}
        )
        self.assertEqual(resp.status_code, 403)

    def test_office_admin_cannot_delete_self_or_superadmin(self) -> None:
        admin = office_admin_yarat()
        kaf = Department.objects.create(nomi="Kaf")
        turi = OqituvchiTuri.objects.create(nomi="Prof", min_soat=400)
        super_user = Foydalanuvchi.objects.create_superuser(
            telefon="+998901119988",
            password=PAROL,
            first_name="Super",
            last_name="Admin",
        )
        super_prof = OqituvchiProfil.objects.create(
            foydalanuvchi=super_user, kafedra=kaf, turi=turi
        )
        admin_prof = OqituvchiProfil.objects.create(
            foydalanuvchi=admin, kafedra=kaf, turi=turi
        )

        login(self.client, admin)
        self.client.post(reverse("office:oqituvchi_ochirish", args=[admin_prof.pk]))
        self.assertTrue(Foydalanuvchi.objects.filter(pk=admin.pk).exists())

        self.client.post(
            reverse("office:oqituvchi_ochirish", args=[super_prof.pk]),
            {"next": "https://evil.example/phish"},
        )
        self.assertTrue(Foydalanuvchi.objects.filter(pk=super_user.pk).exists())
        resp = self.client.post(
            reverse("office:oqituvchi_ochirish", args=[super_prof.pk]),
            {"next": "https://evil.example/phish"},
        )
        self.assertEqual(resp["Location"], reverse("office:oqituvchi_list"))


class UploadAndDocxSecurityTests(TestCase):
    def test_path_traversal_sanitized(self) -> None:
        self.assertEqual(xavfsiz_fayl_nomi("../../etc/passwd.xlsx"), "passwd.xlsx")
        self.assertEqual(xavfsiz_fayl_nomi("C:\\fakepath\\test.docx"), "test.docx")
        self.assertEqual(xavfsiz_fayl_nomi("bad\x00.docx"), "")

    def test_zip_bomb_rejected(self) -> None:
        bomb = _zip_baytlar({"word/document.xml": b"A" * (120 * 1024)})
        fayl = SimpleUploadedFile("bomb.docx", bomb)
        with self.assertRaises(ValidationError):
            zip_faylini_tekshir(
                fayl,
                kutilgan_kengaytma=".docx",
                max_hajm=10 * 1024 * 1024,
                max_chiqarilgan_hajm=64 * 1024,
                zarur_fayl="word/document.xml",
            )

    def test_forms_reject_invalid_zip_archives(self) -> None:
        bad_docx = SimpleUploadedFile("x.docx", b"not a zip")
        dastur_form = DasturTopshirishForm(files={"fayl": bad_docx})
        self.assertFalse(dastur_form.is_valid())

        bad_xlsx = SimpleUploadedFile("x.xlsx", _zip_baytlar({"foo.txt": b"1"}))
        reja_form = RejaImportForm(
            data={"talabalar_soni": 25, "guruhlar_soni": 1},
            files={"fayl": bad_xlsx},
        )
        self.assertFalse(reja_form.is_valid())

    def test_dastur_render_autoescapes_xml(self) -> None:
        reja = make_reja(yonalish_nomi="IT & <Security>")
        fan = make_fan(reja=reja, raqam="1.01", jami_soat=60)
        variant = fan.variantlar.create(
            nomi="Kiber <Xavf> & Himoya",
            kodi="KX-1",
            maruza_soat=30,
            amaliyot_soat=0,
            laboratoriya_soat=0,
            seminar_soat=0,
            auditoriya_soat=30,
            kafedra=Department.objects.create(nomi="AX & T"),
        )
        fan.tanlangan_variant = variant
        fan.save(update_fields=["tanlangan_variant"])
        fs = make_fan_semestr(
            variant=variant,
            semestr=1,
            maruza_soat=30,
            amaliyot_soat=0,
            laboratoriya_soat=0,
        )
        Yuklama.objects.create(
            fan_semestr=fs,
            oqituvchi=make_oqituvchi(),
            tur=SoatTuri.MARUZA,
            soat=30,
        )
        buf = dastur_render(variant)
        doc = Document(buf)
        self.assertEqual(len(doc.tables), 4)
        muqova = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("Kiber <Xavf> & Himoya".upper(), muqova)


class HealthcheckTests(TestCase):
    def test_healthcheck_ok_and_degraded(self) -> None:
        ok = self.client.get(reverse("healthcheck"))
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["status"], "ok")

        with patch("web.views.health._baza_tekshir", return_value=False):
            err = self.client.get(reverse("healthcheck"))
        self.assertEqual(err.status_code, 503)
        self.assertEqual(err.json()["db"], "error")

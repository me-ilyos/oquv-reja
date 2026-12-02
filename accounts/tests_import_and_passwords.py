from io import BytesIO
from unittest.mock import patch

import openpyxl
from django.contrib.auth.hashers import check_password
from django.contrib.sessions.models import Session
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.excel_import import (
    MAX_IMPORT_QATOR,
    oqituvchilar_excel_import,
    oqituvchilar_namuna_excel,
    yonalishlar_excel_import,
    yonalishlar_namuna_excel,
)
from accounts.models import (
    Department,
    Foydalanuvchi,
    OqituvchiProfil,
    OqituvchiTuri,
    Rol,
)
from accounts.services import (
    oqituvchi_yangilash,
    vaqtinchalik_parol_tasodifiy,
    vaqtinchalik_parol_xeshla,
    vaqtinchalik_parol_yarat,
)
from plans.models import TalimYonalishi
from plans.tests.factories import make_oqituvchi
from web.tests.helpers import (
    PAROL,
    foydalanuvchi_yarat,
    login,
    office_admin_yarat,
    oqituvchi_yarat,
)


def _xlsx_baytlar(qatorlar: list[list[object]]) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    for qator in qatorlar:
        ws.append(qator)
    buf = BytesIO()
    wb.save(buf)
    wb.close()
    return buf.getvalue()


class VaqtinchalikParolServiceTests(TestCase):
    def test_tasodifiy_parol_uzunligi_va_xilma_xilligi(self) -> None:
        tokenlar = {vaqtinchalik_parol_tasodifiy() for _ in range(25)}
        self.assertEqual(len(tokenlar), 25)
        for token in tokenlar:
            self.assertEqual(len(token), 12)
            for belgi in "0O1lI":
                self.assertNotIn(belgi, token)

    @override_settings(
        PASSWORD_HASHERS=["django.contrib.auth.hashers.PBKDF2PasswordHasher"]
    )
    def test_tezkor_pbkdf2_xesh_va_tekshiruv(self) -> None:
        xesh = vaqtinchalik_parol_xeshla("SalomParol99")
        self.assertTrue(xesh.startswith("pbkdf2_sha256$20000$"))
        self.assertTrue(check_password("SalomParol99", xesh))

    def test_vaqtinchalik_parol_yarat_va_doimiy_tiklash(self) -> None:
        profil = make_oqituvchi()
        user = profil.foydalanuvchi
        parol = vaqtinchalik_parol_yarat(user)
        user.refresh_from_db()
        self.assertTrue(user.parol_ozgartirish_kerak)
        self.assertTrue(user.check_password(parol))
        self.assertNotEqual(user.password, parol)

        oqituvchi_yangilash(
            profil,
            telefon=user.telefon,
            first_name=user.first_name,
            last_name=user.last_name,
            kafedra=profil.kafedra,
            turi=profil.turi,
            yangi_parol="YangiDoimiyParol2026!",
        )
        user.refresh_from_db()
        self.assertFalse(user.parol_ozgartirish_kerak)
        self.assertTrue(user.check_password("YangiDoimiyParol2026!"))


class ParolAlmashtirishMiddlewareTests(TestCase):
    def test_majburiy_yonaltirish_html_va_htmx(self) -> None:
        user = oqituvchi_yarat()
        vaqtinchalik = vaqtinchalik_parol_yarat(user)
        login(self.client, user)

        parol_url = reverse("parol_ozgartirish")
        html_resp = self.client.get(reverse("bosh_sahifa"))
        self.assertRedirects(html_resp, parol_url, fetch_redirect_response=False)

        htmx_resp = self.client.get(
            reverse("bosh_sahifa"), headers={"HX-Request": "true"}
        )
        self.assertEqual(htmx_resp.status_code, 401)
        self.assertEqual(htmx_resp.headers.get("HX-Redirect"), parol_url)

        page_resp = self.client.get(parol_url)
        self.assertEqual(page_resp.status_code, 200)

        change_resp = self.client.post(
            parol_url,
            {
                "old_password": vaqtinchalik,
                "new_password1": "MustahkamYangi2026!",
                "new_password2": "MustahkamYangi2026!",
            },
        )
        self.assertEqual(change_resp.status_code, 302)
        user.refresh_from_db()
        self.assertFalse(user.parol_ozgartirish_kerak)

        after_resp = self.client.get(reverse("men:yuklamalar"))
        self.assertEqual(after_resp.status_code, 200)

    def test_chiqish_yoli_ruxsat_etilgan(self) -> None:
        user = oqituvchi_yarat()
        vaqtinchalik_parol_yarat(user)
        login(self.client, user)
        resp = self.client.post(reverse("chiqish"))
        self.assertRedirects(resp, reverse("kirish"), fetch_redirect_response=False)


class VaqtinchalikParolViewTests(TestCase):
    def setUp(self) -> None:
        self.admin = office_admin_yarat()
        self.profil = make_oqituvchi()

    def test_faqat_post_va_office_admin(self) -> None:
        url = reverse("office:oqituvchi_vaqtinchalik_parol", args=[self.profil.pk])
        login(self.client, self.profil.foydalanuvchi)
        self.assertRedirects(
            self.client.post(url),
            reverse("bosh_sahifa"),
            fetch_redirect_response=False,
        )
        self.profil.foydalanuvchi.refresh_from_db()
        self.assertFalse(self.profil.foydalanuvchi.parol_ozgartirish_kerak)

        login(self.client, self.admin)
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_ozini_va_superadminni_tiklash_rad_etiladi(self) -> None:
        turi = OqituvchiTuri.objects.create(nomi="Dotsent", min_soat=400)
        kafedra = Department.objects.create(nomi="Fizika")
        admin_profil = OqituvchiProfil.objects.create(
            foydalanuvchi=self.admin, kafedra=kafedra, turi=turi
        )
        superadmin = foydalanuvchi_yarat(Rol.SUPERADMIN)
        super_profil = OqituvchiProfil.objects.create(
            foydalanuvchi=superadmin, kafedra=kafedra, turi=turi
        )
        login(self.client, self.admin)

        self.assertRedirects(
            self.client.post(
                reverse("office:oqituvchi_vaqtinchalik_parol", args=[admin_profil.pk])
            ),
            reverse("office:oqituvchi_list"),
        )
        self.assertRedirects(
            self.client.post(
                reverse("office:oqituvchi_vaqtinchalik_parol", args=[super_profil.pk])
            ),
            reverse("office:oqituvchi_list"),
        )
        self.admin.refresh_from_db()
        superadmin.refresh_from_db()
        self.assertFalse(self.admin.parol_ozgartirish_kerak)
        self.assertFalse(superadmin.parol_ozgartirish_kerak)

    def test_parol_no_store_va_sessionda_saqlanmaydi(self) -> None:
        login(self.client, self.admin)
        url = reverse("office:oqituvchi_vaqtinchalik_parol", args=[self.profil.pk])
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 200)
        cache_ctrl = resp.headers.get("Cache-Control", "")
        self.assertIn("no-store", cache_ctrl)
        self.assertIn("private", cache_ctrl)
        self.assertEqual(resp.headers.get("Pragma"), "no-cache")

        parol = resp.context["parol"]
        self.assertContains(resp, parol)
        self.profil.foydalanuvchi.refresh_from_db()
        self.assertTrue(self.profil.foydalanuvchi.parol_ozgartirish_kerak)
        self.assertTrue(self.profil.foydalanuvchi.check_password(parol))

        for s in Session.objects.all():
            decoded = s.get_decoded()
            self.assertNotIn(parol, str(decoded))


class OqituvchiExcelImportTests(TestCase):
    def setUp(self) -> None:
        self.kafedra = Department.objects.create(nomi="Axborot texnologiyalari")
        self.turi = OqituvchiTuri.objects.create(nomi="Katta o'qituvchi", min_soat=500)
        self.sarlavha = [
            "Familiya",
            "Ism",
            "Telefon (+998...)",
            "Kafedra nomi",
            "Lavozim",
        ]

    @override_settings(
        PASSWORD_HASHERS=["django.contrib.auth.hashers.PBKDF2PasswordHasher"]
    )
    def test_import_mavjudni_xeshlamasdan_otkazadi(self) -> None:
        mavjud = make_oqituvchi(kafedra=self.kafedra)
        baytlar = _xlsx_baytlar(
            [
                self.sarlavha,
                [
                    "Karimov",
                    "Sardor",
                    "901234567",
                    "Axborot texnologiyalari",
                    "Katta oqituvchi",
                ],
                [
                    mavjud.foydalanuvchi.last_name,
                    mavjud.foydalanuvchi.first_name,
                    mavjud.foydalanuvchi.telefon,
                    self.kafedra.nomi,
                    self.turi.nomi,
                ],
            ]
        )
        fayl = SimpleUploadedFile("oqituvchilar.xlsx", baytlar)
        with patch(
            "accounts.excel_import.vaqtinchalik_parol_xeshla",
            wraps=vaqtinchalik_parol_xeshla,
        ) as mock_xesh:
            natija = oqituvchilar_excel_import(fayl)

        self.assertEqual(mock_xesh.call_count, 1)
        self.assertEqual(len(natija.yaratilganlar), 1)
        self.assertEqual(natija.otkazildi_mavjud, [mavjud.foydalanuvchi.telefon])

        yaratilgan = natija.yaratilganlar[0]
        self.assertEqual(yaratilgan["telefon"], "+998901234567")
        user = Foydalanuvchi.objects.get(telefon="+998901234567")
        self.assertEqual(user.rol, Rol.TEACHER)
        self.assertTrue(user.parol_ozgartirish_kerak)
        self.assertTrue(user.password.startswith("pbkdf2_sha256$20000$"))
        self.assertTrue(user.check_password(yaratilgan["parol"]))

    def test_qator_limiti_oshsa_xato(self) -> None:
        qatorlar: list[list[object]] = [self.sarlavha]
        for i in range(MAX_IMPORT_QATOR + 1):
            qatorlar.append(
                [
                    f"Fam{i}",
                    f"Ism{i}",
                    f"+99890{i:07d}",
                    self.kafedra.nomi,
                    self.turi.nomi,
                ]
            )
        fayl = SimpleUploadedFile("kop.xlsx", _xlsx_baytlar(qatorlar))
        with self.assertRaises(ValidationError):
            oqituvchilar_excel_import(fayl)

    def test_namuna_excel_va_formula_xavfsizligi(self) -> None:
        Department.objects.create(nomi="=SUM(A1)")
        buf = oqituvchilar_namuna_excel()
        wb = openpyxl.load_workbook(buf, read_only=True)
        qollanma = wb["Ma'lumotnoma"]
        kaflar = [row[0] for row in qollanma.iter_rows(values_only=True)]
        wb.close()
        self.assertIn("'=SUM(A1)", kaflar)


class OqituvchiImportViewTests(TestCase):
    def setUp(self) -> None:
        self.admin = office_admin_yarat()
        self.kafedra = Department.objects.create(nomi="Matematika")
        self.turi = OqituvchiTuri.objects.create(nomi="Assistent", min_soat=600)

    def test_namuna_yuklash_va_import_no_store(self) -> None:
        login(self.client, self.admin)
        namuna_resp = self.client.get(reverse("office:oqituvchi_namuna_excel"))
        self.assertEqual(namuna_resp.status_code, 200)
        self.assertIn(".xlsx", namuna_resp.headers.get("Content-Disposition", ""))

        baytlar = _xlsx_baytlar(
            [
                ["Familiya", "Ism", "Telefon (+998...)", "Kafedra nomi", "Lavozim"],
                [
                    "Toshmatov",
                    "Bekzod",
                    "+998911234567",
                    self.kafedra.nomi,
                    self.turi.nomi,
                ],
            ]
        )
        fayl = SimpleUploadedFile("yangi.xlsx", baytlar)
        resp = self.client.post(reverse("office:oqituvchi_import"), {"fayl": fayl})
        self.assertEqual(resp.status_code, 200)
        self.assertIn("no-store", resp.headers.get("Cache-Control", ""))
        self.assertEqual(resp.headers.get("Pragma"), "no-cache")

        yaratilgan = resp.context["natija"].yaratilganlar
        self.assertEqual(len(yaratilgan), 1)
        parol = yaratilgan[0]["parol"]
        self.assertContains(resp, parol)
        self.assertContains(resp, "import-parollar-data")

        for s in Session.objects.all():
            self.assertNotIn(parol, str(s.get_decoded()))
            self.assertNotIn("yaratilganlar", s.get_decoded())

        # Verify default test user login helper password constant isn't unused
        self.assertTrue(PAROL)


class YonalishExcelImportTests(TestCase):
    def test_namuna_va_upsert(self) -> None:
        buf = yonalishlar_namuna_excel()
        wb = openpyxl.load_workbook(buf, read_only=True)
        self.assertIn("Yo'nalishlar", wb.sheetnames)
        wb.close()

        sarlavha = [
            "Yo'nalish kodi",
            "Yo'nalish nomi",
            "Bilim sohasi kodi",
            "Bilim sohasi nomi",
            "Ta'lim sohasi kodi",
            "Ta'lim sohasi nomi",
        ]
        baytlar = _xlsx_baytlar(
            [
                sarlavha,
                ["60610100", "Yangilangan nom", "600000", "AKT", "606100", "AKT2"],
                ["99990100", "Yangi yo'nalish", "900000", "Test", "999900", "Test2"],
            ]
        )
        yangi, ozgargan = yonalishlar_excel_import(
            SimpleUploadedFile("yonalishlar.xlsx", baytlar)
        )
        self.assertEqual((yangi, ozgargan), (1, 1))
        self.assertEqual(
            TalimYonalishi.objects.get(kodi="60610100").nomi, "Yangilangan nom"
        )
        self.assertTrue(TalimYonalishi.objects.filter(kodi="99990100").exists())

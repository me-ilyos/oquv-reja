from io import BytesIO
from zipfile import ZipFile

import openpyxl
from django.test import TestCase
from django.urls import reverse
from docx import Document

from accounts.models import Department, Foydalanuvchi, OqituvchiProfil, OqituvchiTuri
from accounts.services import mudir_tayinlash
from plans import dashboard
from plans.eksport import svod_excel
from plans.models import SoatTuri, Yuklama
from plans.shakl1 import shakl1_satrlarini_yigish
from plans.shakl1_doc import shakl1_docx_render, shakl1_zip_yarat
from plans.tests.factories import (
    make_fan,
    make_fan_semestr,
    make_oqituvchi,
    make_reja,
)
from web.tests.helpers import login, office_admin_yarat


class EksportXavfsizlikTests(TestCase):
    def test_formula_va_nazorat_belgilari_ekranlanadi_ikkinchi_varaq_keng(self) -> None:
        yil = dashboard.joriy_akademik_yil()
        kafedra = Department.objects.create(nomi="@EvilDept")
        turi = OqituvchiTuri.objects.create(nomi="+Prof", min_soat=300)
        foyd = Foydalanuvchi.objects.create_user(
            telefon="+998901234567",
            password="parol-123",
            first_name="=SUM(1,2)",
            last_name="cmd\x00\x07Test",
        )
        profil = OqituvchiProfil.objects.create(
            foydalanuvchi=foyd, kafedra=kafedra, turi=turi
        )
        reja = make_reja(boshlanish_yili=yil)
        fan = make_fan(reja, kafedra=kafedra, nomi='=HYPERLINK("http://x")')
        fs = make_fan_semestr(fan.tanlangan_variant, semestr=1)
        Yuklama.objects.create(fan_semestr=fs, tur=SoatTuri.MARUZA, oqituvchi=profil)

        login(self.client, office_admin_yarat())
        javob = self.client.get(reverse("office:oqituvchi_excel"), {"yil": yil})
        self.assertEqual(javob.status_code, 200)

        xlsx_baytlar = b"".join(javob.streaming_content)
        wb = openpyxl.load_workbook(BytesIO(xlsx_baytlar))
        ws1, ws2 = wb.worksheets[0], wb.worksheets[1]
        matnlar1 = [
            v
            for row in ws1.iter_rows(values_only=True)
            for v in row
            if isinstance(v, str)
        ]
        self.assertIn("'=SUM(1,2) cmdTest", matnlar1)
        self.assertIn("'+Prof", matnlar1)
        self.assertIn("'@EvilDept", matnlar1)
        self.assertNotIn("\x00", "".join(matnlar1))

        matnlar2 = [v for row in ws2.iter_rows(values_only=True) for v in row if v]
        self.assertTrue(
            any(isinstance(v, str) and v.startswith("'=HYPERLINK") for v in matnlar2)
        )
        for col_letter in ("A", "B", "C", "D", "E", "F", "G"):
            kenglik = ws2.column_dimensions[col_letter].width
            self.assertIsNotNone(kenglik)
            self.assertGreaterEqual(kenglik, 10)

    def test_svod_excel_uch_varaq_yaratadi(self) -> None:
        yil = dashboard.joriy_akademik_yil()
        kaf = Department.objects.create(nomi="Fizika", fakultet="Aniq fanlar")
        reja = make_reja(boshlanish_yili=yil)
        fan = make_fan(reja, kafedra=kaf)
        fs = make_fan_semestr(fan.tanlangan_variant, semestr=1)
        oqituvchi = make_oqituvchi(kafedra=kaf)
        Yuklama.objects.create(fan_semestr=fs, tur=SoatTuri.MARUZA, oqituvchi=oqituvchi)

        wb = openpyxl.load_workbook(svod_excel(yil))
        self.assertEqual(
            wb.sheetnames,
            ["Kafedralar kesimi", "O'qituvchilar kesimi", "Yo'nalishlar kesimi"],
        )


class Shakl1VaWordZipTests(TestCase):
    def setUp(self) -> None:
        self.yil = dashboard.joriy_akademik_yil()
        self.kaf1 = Department.objects.create(nomi="Dasturlash")
        self.kaf2 = Department.objects.create(nomi="Matematika")
        self.mudir1 = make_oqituvchi(kafedra=self.kaf1)
        mudir_tayinlash(self.kaf1, self.mudir1)
        self.oqit1 = make_oqituvchi(kafedra=self.kaf1)
        self.oqit2 = make_oqituvchi(kafedra=self.kaf2)
        reja = make_reja(boshlanish_yili=self.yil)
        fan = make_fan(reja, kafedra=self.kaf1)
        self.fs = make_fan_semestr(fan.tanlangan_variant, semestr=1, kurs_ishi_bor=True)
        Yuklama.objects.create(
            fan_semestr=self.fs, tur=SoatTuri.MARUZA, oqituvchi=self.oqit1
        )
        Yuklama.objects.create(
            fan_semestr=self.fs,
            tur=SoatTuri.KURS_ISHI,
            oqituvchi=self.oqit1,
            talabalar_soni=25,
        )

    def test_shakl1_talaba_soni_ikki_marta_qoshilmaydi(self) -> None:
        yuklamalar = list(
            Yuklama.objects.filter(oqituvchi=self.oqit1).select_related(
                "fan_semestr__variant__fan__reja", "guruh"
            )
        )
        satrlar, _ = shakl1_satrlarini_yigish(yuklamalar)
        self.assertEqual(len(satrlar), 1)
        self.assertEqual(satrlar[0]["_talabalar_soni"], 25)
        self.assertEqual(satrlar[0]["maruza"], 24)
        self.assertEqual(satrlar[0]["kurs_ishi"], 50)
        self.assertEqual(satrlar[0]["jami"], 74)

    def test_docx_va_zip_generatsiya_va_kafedra_cheklovi(self) -> None:
        doc = Document(shakl1_docx_render(self.oqit1, self.yil))
        matn = "\n".join(p.text for p in doc.paragraphs)
        self.assertIn("1-SHAKL", matn)
        self.assertIn(str(self.oqit1), matn)

        with ZipFile(shakl1_zip_yarat(self.yil, kafedra=self.kaf1)) as zf:
            nomlar = zf.namelist()
            self.assertTrue(any(n.endswith("_1shakl.docx") for n in nomlar))
            self.assertEqual(len(nomlar), 2)

        with ZipFile(
            shakl1_zip_yarat(self.yil, kafedra=Department.objects.create(nomi="Bosh"))
        ) as bosh_zf:
            self.assertEqual(bosh_zf.namelist(), ["README.txt"])

        login(self.client, self.mudir1.foydalanuvchi)
        self.assertEqual(
            self.client.get(
                reverse("kafedra:oqituvchi_yuklama", args=[self.oqit2.pk])
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                reverse("kafedra:oqituvchi_yuklama", args=[self.oqit1.pk])
            ).status_code,
            200,
        )

        login(self.client, self.oqit1.foydalanuvchi)
        javob_men = self.client.get(reverse("men:shakl1_docx"), {"yil": self.yil})
        self.assertEqual(javob_men.status_code, 200)

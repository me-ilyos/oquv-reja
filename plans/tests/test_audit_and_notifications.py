from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse

from accounts.models import Department
from accounts.services import mudir_tayinlash
from plans import dashboard, services
from plans.audit import audit_yoz
from plans.importer import ImportXato, ParsedReja, import_reja
from plans.models import (
    AuditAmali,
    AuditYozuvi,
    Bildirishnoma,
    FanTuri,
    KafedraTasdiqHolati,
    SoatTuri,
    TalimYonalishi,
    Yuklama,
)
from plans.services import SemestrTahrir, semestrovka_yangilash
from plans.tests.factories import (
    make_fan,
    make_fan_semestr,
    make_oqituvchi,
    make_reja,
    make_yonalish,
)
from plans.tests.test_importer import make_course, make_slot
from web.forms.reja import RejaTahrirForm
from web.tests.helpers import login, office_admin_yarat, oqituvchi_yarat


class AuditLogTests(TestCase):
    def setUp(self) -> None:
        self.rf = RequestFactory()

    def test_ishonchsiz_xff_e_tiborga_olinmaydi(self) -> None:
        req = self.rf.post("/", REMOTE_ADDR="10.0.0.5", HTTP_X_FORWARDED_FOR="1.2.3.4")
        req.user = AnonymousUser()
        yozuv = audit_yoz(AuditAmali.YARATILDI, "Sinov", request=req)
        self.assertEqual(yozuv.ip_manzil, "10.0.0.5")

    @override_settings(TRUST_X_FORWARDED_FOR=True, TRUSTED_PROXY_IPS=["127.0.0.1"])
    def test_ishonchli_va_begona_proksi_ajratiladi(self) -> None:
        ishonchli = self.rf.post(
            "/",
            REMOTE_ADDR="127.0.0.1",
            HTTP_X_FORWARDED_FOR="8.8.8.8, 203.0.113.9, 127.0.0.1",
        )
        ishonchli.user = AnonymousUser()
        self.assertEqual(
            audit_yoz(AuditAmali.YARATILDI, "A", request=ishonchli).ip_manzil,
            "203.0.113.9",
        )
        begona = self.rf.post(
            "/", REMOTE_ADDR="10.9.9.9", HTTP_X_FORWARDED_FOR="8.8.8.8"
        )
        begona.user = AnonymousUser()
        self.assertEqual(
            audit_yoz(AuditAmali.YARATILDI, "B", request=begona).ip_manzil,
            "10.9.9.9",
        )

    def test_obyekt_id_nol_va_uzun_nom_qisqartiriladi(self) -> None:
        yozuv = audit_yoz(
            AuditAmali.TAHRIRLANDI,
            "Nol id sinovi",
            model_nomi="M" * 80,
            obyekt_id=0,
        )
        self.assertEqual(yozuv.obyekt_id, "0")
        self.assertEqual(len(yozuv.model_nomi), 60)

    def test_audit_royxati_va_filtri(self) -> None:
        admin = office_admin_yarat()
        audit_yoz(AuditAmali.YARATILDI, "Kafedra yaratildi", foydalanuvchi=admin)
        audit_yoz(AuditAmali.TASDIQLANDI, "Yuklama tasdiqlandi", foydalanuvchi=admin)

        login(self.client, oqituvchi_yarat())
        self.assertEqual(self.client.get(reverse("office:audit_list")).status_code, 302)

        login(self.client, admin)
        javob = self.client.get(
            reverse("office:audit_list"), {"amal": AuditAmali.TASDIQLANDI}
        )
        self.assertEqual(javob.status_code, 200)
        self.assertContains(javob, "Yuklama tasdiqlandi")
        self.assertNotContains(javob, "Kafedra yaratildi")


class KafedraTasdiqVaQulfTests(TestCase):
    def setUp(self) -> None:
        self.yil = dashboard.joriy_akademik_yil()
        self.kafedra = Department.objects.create(nomi="Dasturlash")
        self.mudir = make_oqituvchi(kafedra=self.kafedra)
        mudir_tayinlash(self.kafedra, self.mudir)
        self.admin = office_admin_yarat()
        self.reja = make_reja(boshlanish_yili=self.yil)
        self.fan = make_fan(self.reja, kafedra=self.kafedra)
        self.variant = self.fan.tanlangan_variant
        self.fs = make_fan_semestr(self.variant, semestr=1)

    def test_tasdiqqa_yuborilganda_qulflanadi_va_qaytarilganda_ochiladi(self) -> None:
        oqituvchi = make_oqituvchi(kafedra=self.kafedra)
        login(self.client, self.mudir.foydalanuvchi)
        self.client.post(
            reverse("kafedra:tasdiqqa_yuborish"),
            {"yil": self.yil, "izoh": "Tayyor"},
        )
        self.assertTrue(services.kafedra_yuklama_qulflanganmi(self.kafedra, self.yil))
        self.assertTrue(
            Bildirishnoma.objects.filter(qabul_qiluvchi=self.admin).exists()
        )

        # Locked kafedra blocks Yuklama creation in view
        javob = self.client.post(
            reverse("kafedra:maruza_yaratish", args=[self.fs.pk]),
            {"oqituvchi": oqituvchi.pk},
        )
        self.assertEqual(javob.status_code, 200)
        self.assertContains(javob, "qulflangan")
        self.assertEqual(Yuklama.objects.count(), 0)

        # Locked kafedra blocks office semestrovka and kafedra re-delegation
        with self.assertRaises(ValidationError):
            semestrovka_yangilash(
                self.reja,
                [
                    SemestrTahrir(
                        fan_semestr_id=self.fs.pk,
                        maruza_soat=30,
                        amaliyot_soat=24,
                        laboratoriya_soat=24,
                        seminar_soat=0,
                        kurs_ishi_bor=False,
                    )
                ],
            )
        with self.assertRaises(ValidationError):
            services.kafedraga_biriktirish(self.variant, None)

        # RejaTahrirForm refuses count edits while locked
        form = RejaTahrirForm(
            instance=self.reja,
            data={
                "bilim_sohasi_kodi": self.reja.bilim_sohasi_kodi,
                "bilim_sohasi_nomi": self.reja.bilim_sohasi_nomi,
                "talim_sohasi_kodi": self.reja.talim_sohasi_kodi,
                "talim_sohasi_nomi": self.reja.talim_sohasi_nomi,
                "yonalish_kodi": self.reja.yonalish_kodi,
                "yonalish_nomi": self.reja.yonalish_nomi,
                "talim_shakli": self.reja.talim_shakli,
                "daraja": self.reja.daraja,
                "talabalar_soni": 100,
                "guruhlar_soni": 4,
                "guruh_prefiksi": "DI",
            },
        )
        self.assertFalse(form.is_valid())

        # Office returns workload -> notifies mudir and unlocks
        login(self.client, self.admin)
        self.client.post(
            reverse("office:kafedra_qaytarish", args=[self.kafedra.pk]),
            {"yil": self.yil, "izoh": "Qayta ko'ring"},
        )
        self.assertFalse(services.kafedra_yuklama_qulflanganmi(self.kafedra, self.yil))
        self.assertTrue(
            Bildirishnoma.objects.filter(
                qabul_qiluvchi=self.mudir.foydalanuvchi
            ).exists()
        )
        tasdiq = services.kafedra_tasdiq_oqish(self.kafedra, self.yil)
        self.assertEqual(tasdiq.holat, KafedraTasdiqHolati.QAYTARILGAN)

        # Re-submit then approve
        login(self.client, self.mudir.foydalanuvchi)
        self.client.post(reverse("kafedra:tasdiqqa_yuborish"), {"yil": self.yil})
        login(self.client, self.admin)
        self.client.post(
            reverse("office:kafedra_tasdiqlash", args=[self.kafedra.pk]),
            {"yil": self.yil},
        )
        tasdiq.refresh_from_db()
        self.assertEqual(tasdiq.holat, KafedraTasdiqHolati.TASDIQLANGAN)
        self.assertTrue(
            AuditYozuvi.objects.filter(amal=AuditAmali.TASDIQLANDI).exists()
        )

    def test_qulflangan_reja_replace_rad_etiladi(self) -> None:
        if not TalimYonalishi.objects.filter(kodi="60610100").exists():
            make_yonalish(kodi="60610100")
        parsed = ParsedReja(
            yonalish_kodi="60610100",
            boshlanish_yili=self.yil,
            daraja="Bakalavr",
            davomiylik_yil=4,
            talim_shakli="Kunduzgi",
            fayl_nomi="r.xlsx",
            core=[make_course()],
            slots=[make_slot()],
        )
        natija = import_reja(parsed)
        tanlov = natija.reja.fanlar.get(turi=FanTuri.TANLOV)
        v1 = tanlov.variantlar.first()
        services.variantni_tanlash(tanlov, v1)
        services.kafedraga_biriktirish(v1, self.kafedra)
        v1_yil = self.yil + 1
        services.yuklamani_tasdiqqa_yuborish(self.kafedra, v1_yil)

        with self.assertRaises(ImportXato):
            import_reja(parsed, replace=True)


class BildirishnomaViewTests(TestCase):
    def setUp(self) -> None:
        self.user1 = oqituvchi_yarat()
        self.user2 = oqituvchi_yarat()
        self.xabar1 = Bildirishnoma.objects.create(
            qabul_qiluvchi=self.user1,
            sarlavha="Yangi topshiriq",
            havola=reverse("men:yuklamalar"),
        )
        self.xabar_tashqi = Bildirishnoma.objects.create(
            qabul_qiluvchi=self.user1,
            sarlavha="Tashqi havola",
            havola="https://evil.example.com/phish",
        )

    def test_faqat_oz_xabarini_oqiy_oladi_va_open_redirect_bloklanadi(self) -> None:
        login(self.client, self.user2)
        self.assertEqual(
            self.client.post(
                reverse("bildirishnoma_oqish", args=[self.xabar1.pk])
            ).status_code,
            404,
        )

        login(self.client, self.user1)
        javob_list = self.client.get(reverse("bildirishnoma_list"))
        self.assertContains(javob_list, "Yangi topshiriq")
        self.assertEqual(javob_list.context["oqilmagan_xabarlar_soni"], 2)

        javob_ext = self.client.post(
            reverse("bildirishnoma_oqish", args=[self.xabar_tashqi.pk])
        )
        self.assertRedirects(javob_ext, reverse("bildirishnoma_list"))

        self.client.post(reverse("bildirishnoma_barchasi_oqildi"))
        self.xabar1.refresh_from_db()
        self.assertTrue(self.xabar1.oqilgan)

    def test_dastur_topshirish_va_korish_xabar_yaratadi(self) -> None:
        yil = dashboard.joriy_akademik_yil()
        kaf = Department.objects.create(nomi="Biologiya")
        reja = make_reja(yonalish_kodi="60610177", boshlanish_yili=yil)
        fan = make_fan(reja, kafedra=kaf)
        variant = fan.tanlangan_variant
        fs = make_fan_semestr(variant, semestr=1)
        egasi = make_oqituvchi(kafedra=kaf)
        Yuklama.objects.create(fan_semestr=fs, tur=SoatTuri.MARUZA, oqituvchi=egasi)
        admin = office_admin_yarat()

        login(self.client, egasi.foydalanuvchi)
        self.client.post(
            reverse("men:dastur_topshirish", args=[variant.pk]),
            {"fayl": SimpleUploadedFile("d.docx", b"mazmun")},
        )
        self.assertTrue(Bildirishnoma.objects.filter(qabul_qiluvchi=admin).exists())
        topshirish = variant.dastur_topshirishlari.first()

        login(self.client, admin)
        self.client.post(reverse("office:dastur_qabul", args=[topshirish.pk]))
        self.assertTrue(
            Bildirishnoma.objects.filter(qabul_qiluvchi=egasi.foydalanuvchi).exists()
        )

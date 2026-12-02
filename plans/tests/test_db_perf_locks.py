from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models.deletion import ProtectedError
from django.test import TestCase

from accounts.models import Department, Rol
from accounts.services import mudir_tayinlash, oqituvchi_yangilash
from plans import dashboard
from plans.dastur.topshirish import (
    dastur_qabul_qilish,
    dastur_rad_etish,
    dastur_topshirish,
    joriy_topshirishlar,
)
from plans.importer import ImportXato, ParsedReja, import_reja
from plans.models import (
    Fan,
    FanTuri,
    SoatTuri,
    TalimYonalishi,
    TopshirishHolati,
    Yuklama,
)
from plans.services import SemestrTahrir, semestrovka_yangilash, variantni_tanlash
from plans.split import semester_weights
from plans.tests.factories import (
    make_fan,
    make_fan_semestr,
    make_oqituvchi,
    make_reja,
    make_yonalish,
)
from plans.tests.test_importer import make_course, make_slot
from web.tests.helpers import office_admin_yarat


class SplitWeightsTest(TestCase):
    def test_nol_haftalik_soat_kredit_vaznini_oladi(self) -> None:
        vaznlar = semester_weights({1: 0, 2: 2}, {1: 4, 2: 4})
        self.assertEqual(vaznlar[1], 4)
        self.assertEqual(vaznlar[2], 2)


class AccountsServicesLockTest(TestCase):
    def test_yuklamali_oqituvchini_kafedradan_kochirish_rad_etiladi(self) -> None:
        yil = dashboard.joriy_akademik_yil()
        kaf1 = Department.objects.create(nomi="Fizika")
        kaf2 = Department.objects.create(nomi="Kimyo")
        oqituvchi = make_oqituvchi(kafedra=kaf1)
        reja = make_reja(boshlanish_yili=yil)
        fan = make_fan(reja, kafedra=kaf1)
        fs = make_fan_semestr(fan.tanlangan_variant, semestr=1)
        Yuklama.objects.create(fan_semestr=fs, tur=SoatTuri.MARUZA, oqituvchi=oqituvchi)

        with self.assertRaises(ValidationError):
            oqituvchi_yangilash(
                oqituvchi,
                telefon=oqituvchi.foydalanuvchi.telefon,
                first_name="Ali",
                last_name="Valiyev",
                kafedra=kaf2,
                turi=oqituvchi.turi,
            )

    def test_faolsizlantirilgan_oqituvchi_mudir_bola_olmaydi(self) -> None:
        kaf = Department.objects.create(nomi="Matematika")
        oqituvchi = make_oqituvchi(kafedra=kaf)
        oqituvchi.foydalanuvchi.is_active = False
        oqituvchi.foydalanuvchi.save(update_fields=["is_active"])

        with self.assertRaises(ValidationError):
            mudir_tayinlash(kaf, oqituvchi)

    def test_kafedrani_almashtirganda_eski_mudirlik_olib_tashlanadi(self) -> None:
        kaf1 = Department.objects.create(nomi="Dasturlash")
        kaf2 = Department.objects.create(nomi="Tarmoqlar")
        oqituvchi = make_oqituvchi(kafedra=kaf1)
        mudir_tayinlash(kaf1, oqituvchi)

        oqituvchi_yangilash(
            oqituvchi,
            telefon=oqituvchi.foydalanuvchi.telefon,
            first_name=oqituvchi.foydalanuvchi.first_name,
            last_name=oqituvchi.foydalanuvchi.last_name,
            kafedra=kaf2,
            turi=oqituvchi.turi,
        )
        kaf1.refresh_from_db()
        oqituvchi.foydalanuvchi.refresh_from_db()
        self.assertIsNone(kaf1.mudir)
        self.assertEqual(oqituvchi.foydalanuvchi.rol, Rol.TEACHER)


class PlansLocksAndValidationTest(TestCase):
    def test_yuklama_boshqa_kafedra_oqituvchisini_rad_etadi(self) -> None:
        yil = dashboard.joriy_akademik_yil()
        kaf1 = Department.objects.create(nomi="IT")
        kaf2 = Department.objects.create(nomi="Iqtisod")
        reja = make_reja(boshlanish_yili=yil)
        fan = make_fan(reja, kafedra=kaf1)
        fs = make_fan_semestr(fan.tanlangan_variant, semestr=1)
        begona = make_oqituvchi(kafedra=kaf2)
        yuklama = Yuklama(fan_semestr=fs, tur=SoatTuri.MARUZA, oqituvchi=begona)
        with self.assertRaises(ValidationError):
            yuklama.full_clean()

    def test_variant_yuklamalar_bilan_almashtirilmaydi(self) -> None:
        if not TalimYonalishi.objects.filter(kodi="60610100").exists():
            make_yonalish(kodi="60610100")
        parsed = ParsedReja(
            yonalish_kodi="60610100",
            boshlanish_yili=2025,
            daraja="Bakalavr",
            davomiylik_yil=4,
            talim_shakli="Kunduzgi",
            fayl_nomi="t.xlsx",
            core=[],
            slots=[make_slot()],
        )
        natija = import_reja(parsed)
        tanlov = natija.reja.fanlar.get(turi=FanTuri.TANLOV)
        v1, v2 = list(tanlov.variantlar.order_by("pk"))
        variantni_tanlash(tanlov, v1)
        fs = v1.semestrlar.first()
        oqituvchi = make_oqituvchi()
        Yuklama.objects.create(fan_semestr=fs, tur=SoatTuri.MARUZA, oqituvchi=oqituvchi)

        with self.assertRaises(ValidationError):
            variantni_tanlash(tanlov, v2)

    def test_semestrovka_variant_jami_soatini_yangilaydi(self) -> None:
        reja = make_reja(boshlanish_yili=dashboard.joriy_akademik_yil())
        fan = make_fan(reja)
        variant = fan.tanlangan_variant
        fs = make_fan_semestr(variant, semestr=1, maruza_soat=30, amaliyot_soat=30)

        semestrovka_yangilash(
            reja,
            [
                SemestrTahrir(
                    fan_semestr_id=fs.pk,
                    maruza_soat=40,
                    amaliyot_soat=20,
                    laboratoriya_soat=10,
                    seminar_soat=0,
                    kurs_ishi_bor=True,
                )
            ],
        )
        variant.refresh_from_db()
        self.assertEqual(variant.maruza_soat, 40)
        self.assertEqual(variant.amaliyot_soat, 20)
        self.assertEqual(variant.laboratoriya_soat, 10)
        self.assertEqual(variant.auditoriya_soat, 70)
        self.assertEqual(variant.kurs_ishi_soat, 2)

    def test_effektiv_variant_prefetch_qoshimcha_sorovsiz(self) -> None:
        reja = make_reja(boshlanish_yili=dashboard.joriy_akademik_yil())
        make_fan(reja, turi=FanTuri.TANLOV)
        fanlar = list(Fan.objects.filter(reja=reja).prefetch_related("variantlar"))
        with self.assertNumQueries(0):
            _ = [f.effektiv_variant for f in fanlar]


class DasturTopshirishLocksTest(TestCase):
    def setUp(self) -> None:
        yil = dashboard.joriy_akademik_yil()
        kaf = Department.objects.create(nomi="Filologiya")
        self.admin = office_admin_yarat()
        self.egasi = make_oqituvchi(kafedra=kaf)
        self.reja = make_reja(yonalish_kodi="60610155", boshlanish_yili=yil)
        fan = make_fan(self.reja, kafedra=kaf)
        self.variant = fan.tanlangan_variant
        fs = make_fan_semestr(self.variant, semestr=1)
        Yuklama.objects.create(
            fan_semestr=fs, tur=SoatTuri.MARUZA, oqituvchi=self.egasi
        )
        self.fayl = SimpleUploadedFile("d.docx", b"mazmun")

    def test_qayta_korib_chiqish_rad_etiladi(self) -> None:
        t1 = dastur_topshirish(self.variant, self.egasi, self.fayl)
        dastur_qabul_qilish(t1, self.admin)
        with self.assertRaises(ValidationError):
            dastur_rad_etish(t1, self.admin, "Kech")

    def test_eski_urinishni_tasdiqlash_rad_etiladi(self) -> None:
        t1 = dastur_topshirish(self.variant, self.egasi, self.fayl)
        dastur_rad_etish(t1, self.admin, "Qayta yuboring")
        dastur_topshirish(self.variant, self.egasi, SimpleUploadedFile("v2.docx", b"m"))
        with self.assertRaises(ValidationError):
            dastur_qabul_qilish(t1, self.admin)

    def test_joriy_topshirishlar_sql_holat_filtri(self) -> None:
        t1 = dastur_topshirish(self.variant, self.egasi, self.fayl)
        dastur_rad_etish(t1, self.admin, "Izoh")
        self.assertEqual(joriy_topshirishlar(holat=TopshirishHolati.KUTILMOQDA), [])
        self.assertEqual(
            [t.pk for t in joriy_topshirishlar(holat=TopshirishHolati.RAD_ETILDI)],
            [t1.pk],
        )

    def test_topshirishli_variant_protect_bilan_ochirilmaydi(self) -> None:
        dastur_topshirish(self.variant, self.egasi, self.fayl)
        with self.assertRaises(ProtectedError):
            self.variant.delete()

    def test_replace_dastur_topshirigi_borida_rad_etiladi(self) -> None:
        if not TalimYonalishi.objects.filter(kodi="60610100").exists():
            make_yonalish(kodi="60610100")
        parsed = ParsedReja(
            yonalish_kodi="60610100",
            boshlanish_yili=2025,
            daraja="Bakalavr",
            davomiylik_yil=4,
            talim_shakli="Kunduzgi",
            fayl_nomi="r.xlsx",
            core=[make_course()],
            slots=[],
        )
        natija = import_reja(parsed)
        variant = natija.reja.fanlar.get().tanlangan_variant
        fs = variant.semestrlar.first()
        oqituvchi = make_oqituvchi()
        Yuklama.objects.create(fan_semestr=fs, tur=SoatTuri.MARUZA, oqituvchi=oqituvchi)
        dastur_topshirish(variant, oqituvchi, self.fayl)
        Yuklama.objects.filter(fan_semestr=fs).delete()

        with self.assertRaises(ImportXato):
            import_reja(parsed, replace=True)

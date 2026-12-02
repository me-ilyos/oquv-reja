from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import Department, OqituvchiTuri, Universitet
from plans.dashboard import joriy_akademik_yil
from plans.dastur.topshirish import dastur_topshirish
from plans.models import SoatTuri, TalimYonalishi, Yuklama
from plans.services import guruhlarni_sinxronlash
from plans.tests.factories import (
    make_fan,
    make_fan_semestr,
    make_oqituvchi,
    make_reja,
)
from web.tests.helpers import login, mudir_yarat, office_admin_yarat, oqituvchi_yarat


class JonliPollingTests(TestCase):
    def setUp(self) -> None:
        cache.clear()
        self.user = office_admin_yarat()

    def test_anonim_va_nofaol_401(self) -> None:
        resp = self.client.get(reverse("jonli_holat"))
        self.assertEqual(resp.status_code, 401)

        self.user.is_active = False
        self.user.save(update_fields=["is_active"])
        login(self.client, self.user)
        resp2 = self.client.get(reverse("jonli_holat"))
        self.assertEqual(resp2.status_code, 401)

    def test_versiya_ozgarishi_va_last_login_ignori(self) -> None:
        login(self.client, self.user)
        r1 = self.client.get(reverse("jonli_holat"))
        self.assertEqual(r1.status_code, 200)
        v1 = r1.json()["versiya"]

        # last_login update alone should keep the cached hash unchanged
        self.user.save(update_fields=["last_login"])
        r_login = self.client.get(reverse("jonli_holat"))
        self.assertEqual(r_login.json()["versiya"], v1)

        Department.objects.create(nomi="Yangi kafedra")
        r2 = self.client.get(reverse("jonli_holat"))
        self.assertNotEqual(r2.json()["versiya"], v1)

    def test_rate_limit_429(self) -> None:
        login(self.client, self.user)
        cache.set(f"jonli_rl:{self.user.pk}:127.0.0.1", 60, timeout=10)
        resp = self.client.get(reverse("jonli_holat"))
        self.assertEqual(resp.status_code, 429)


class OmmaviyKafedraBiriktirishTests(TestCase):
    def setUp(self) -> None:
        cache.clear()
        self.joriy = joriy_akademik_yil()
        self.reja = make_reja(boshlanish_yili=self.joriy)
        self.kaf1 = Department.objects.create(nomi="Dasturiy")
        self.kaf2 = Department.objects.create(nomi="Axborot")
        self.f1 = make_fan(self.reja, raqam="1.01", nomi="Fan 1")
        self.f2 = make_fan(self.reja, raqam="1.02", nomi="Fan 2")
        self.fs1 = make_fan_semestr(self.f1.tanlangan_variant, semestr=1)
        make_fan_semestr(self.f2.tanlangan_variant, semestr=1)
        login(self.client, office_admin_yarat())

    def test_ommaviy_biriktirish_va_bekor_qilish(self) -> None:
        resp = self.client.post(
            reverse("office:ommaviy_kafedra_biriktirish"),
            {
                "yil": self.joriy,
                "kafedra": self.kaf1.pk,
                "variantlar": [
                    self.f1.tanlangan_variant.pk,
                    self.f2.tanlangan_variant.pk,
                ],
            },
            HTTP_HX_REQUEST="true",
        )
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "analitika-kartochka")
        self.f1.tanlangan_variant.refresh_from_db()
        self.f2.tanlangan_variant.refresh_from_db()
        self.assertEqual(self.f1.tanlangan_variant.kafedra, self.kaf1)
        self.assertEqual(self.f2.tanlangan_variant.kafedra, self.kaf1)

        oqit = make_oqituvchi(kafedra=self.kaf1)
        Yuklama.objects.create(
            fan_semestr=self.fs1, tur=SoatTuri.MARUZA, oqituvchi=oqit
        )
        resp_err = self.client.post(
            reverse("office:ommaviy_kafedra_biriktirish"),
            {
                "yil": self.joriy,
                "kafedra": self.kaf2.pk,
                "variantlar": [self.f1.tanlangan_variant.pk],
            },
        )
        self.assertRedirects(
            resp_err, f"{reverse('office:dashboard')}?yil={self.joriy}"
        )
        self.f1.tanlangan_variant.refresh_from_db()
        self.assertEqual(self.f1.tanlangan_variant.kafedra, self.kaf1)

    def test_oqituvchi_kira_olmaydi(self) -> None:
        login(self.client, oqituvchi_yarat())
        resp = self.client.post(
            reverse("office:ommaviy_kafedra_biriktirish"),
            {"variantlar": [self.f1.tanlangan_variant.pk]},
        )
        self.assertRedirects(
            resp, reverse("bosh_sahifa"), fetch_redirect_response=False
        )


class KafedraOmmaviyGuruhTests(TestCase):
    def setUp(self) -> None:
        self.joriy = joriy_akademik_yil()
        self.mudir = mudir_yarat()
        self.kafedra = self.mudir.oqituvchi_profil.kafedra
        self.oqit1 = make_oqituvchi(kafedra=self.kafedra)
        self.oqit2 = make_oqituvchi(kafedra=self.kafedra)
        self.reja = make_reja(boshlanish_yili=self.joriy, guruhlar_soni=3)
        self.guruhlar = guruhlarni_sinxronlash(self.reja)
        self.fan = make_fan(self.reja, kafedra=self.kafedra)
        self.fs = make_fan_semestr(self.fan.tanlangan_variant, semestr=1)
        login(self.client, self.mudir)

    def test_ommaviy_guruh_va_tozalash(self) -> None:
        Yuklama.objects.create(
            fan_semestr=self.fs,
            tur=SoatTuri.AMALIYOT,
            oqituvchi=self.oqit1,
            guruh=self.guruhlar[0],
        )
        r = self.client.post(
            reverse("kafedra:ommaviy_guruh_yaratish", args=[self.fs.pk]),
            {"oqituvchi": self.oqit2.pk, "tur": SoatTuri.AMALIYOT},
        )
        self.assertEqual(r.status_code, 200)
        self.assertEqual(
            Yuklama.objects.filter(
                fan_semestr=self.fs, tur=SoatTuri.AMALIYOT, oqituvchi=self.oqit2
            ).count(),
            2,
        )
        self.assertEqual(
            Yuklama.objects.filter(
                fan_semestr=self.fs, tur=SoatTuri.AMALIYOT, oqituvchi=self.oqit1
            ).count(),
            1,
        )

        r_clear = self.client.post(
            reverse("kafedra:guruhlarni_tozalash", args=[self.fs.pk]),
            {"tur": SoatTuri.AMALIYOT},
        )
        self.assertEqual(r_clear.status_code, 200)
        self.assertFalse(
            Yuklama.objects.filter(fan_semestr=self.fs, tur=SoatTuri.AMALIYOT).exists()
        )

    def test_begona_kafedra_404(self) -> None:
        boshqa_kaf = Department.objects.create(nomi="Boshqa")
        boshqa_fan = make_fan(self.reja, raqam="1.99", kafedra=boshqa_kaf)
        boshqa_fs = make_fan_semestr(boshqa_fan.tanlangan_variant, semestr=1)
        resp = self.client.post(
            reverse("kafedra:ommaviy_guruh_yaratish", args=[boshqa_fs.pk]),
            {"oqituvchi": self.oqit1.pk, "tur": SoatTuri.AMALIYOT},
        )
        self.assertEqual(resp.status_code, 404)


class SozlamalarCrudTests(TestCase):
    def setUp(self) -> None:
        login(self.client, office_admin_yarat())

    def test_universitet_va_lavozim_crud(self) -> None:
        self.client.post(
            reverse("office:universitet_saqlash"),
            {"rasmiy_nomi": "Yangi Universitet"},
        )
        self.assertEqual(Universitet.objects.get().rasmiy_nomi, "Yangi Universitet")

        self.client.post(
            reverse("office:lavozim_yangi"),
            {"nomi": "Stajyor", "min_soat": 500},
        )
        lavozim = OqituvchiTuri.objects.get(nomi="Stajyor")
        self.client.post(
            reverse("office:lavozim_tahrir", args=[lavozim.pk]),
            {"nomi": "Katta stajyor", "min_soat": 550},
        )
        lavozim.refresh_from_db()
        self.assertEqual(lavozim.min_soat, 550)

        self.client.post(reverse("office:lavozim_ochirish", args=[lavozim.pk]))
        self.assertFalse(OqituvchiTuri.objects.filter(pk=lavozim.pk).exists())

    def test_yonalish_crud_va_qidiruv_sahifalash(self) -> None:
        for i in range(30):
            TalimYonalishi.objects.create(
                kodi=f"7700{i:04d}",
                nomi=f"Yo'nalish {i}",
                bilim_sohasi_kodi="700000",
                bilim_sohasi_nomi="Test BS",
                talim_sohasi_kodi="770000",
                talim_sohasi_nomi="Test TS",
            )
        r_p2 = self.client.get(reverse("office:sozlamalar"), {"page": 2})
        self.assertEqual(r_p2.status_code, 200)
        self.assertGreater(r_p2.context["page_obj"].paginator.num_pages, 1)

        r_search = self.client.get(reverse("office:sozlamalar"), {"q": "77000015"})
        self.assertContains(r_search, "Yo&#x27;nalish 15")

        yonalish = TalimYonalishi.objects.get(kodi="77000000")
        make_reja(yonalish_kodi=yonalish.kodi)
        self.client.post(
            reverse("office:yonalish_ochirish", args=[yonalish.pk]),
            follow=True,
        )
        self.assertTrue(TalimYonalishi.objects.filter(pk=yonalish.pk).exists())


class TopshirilmaganDasturlarTests(TestCase):
    def setUp(self) -> None:
        self.joriy = joriy_akademik_yil()
        self.kaf = Department.objects.create(nomi="Fizika")
        self.reja = make_reja(boshlanish_yili=self.joriy)
        self.fan = make_fan(self.reja, kafedra=self.kaf, nomi="Kvant")
        self.variant = self.fan.tanlangan_variant
        self.fs = make_fan_semestr(self.variant, semestr=1)
        self.oqit = make_oqituvchi(kafedra=self.kaf)
        Yuklama.objects.create(
            fan_semestr=self.fs, tur=SoatTuri.MARUZA, oqituvchi=self.oqit
        )
        login(self.client, office_admin_yarat())

    def test_topshirilmagan_royxati_va_topshirishdan_keyin_yoqolishi(self) -> None:
        r1 = self.client.get(
            reverse("office:dastur_topshirishlar"), {"holat": "TOPSHIRILMAGAN"}
        )
        self.assertEqual(r1.context["topshirilmagan_soni"], 1)
        self.assertContains(r1, "Kvant")

        dastur_topshirish(self.variant, self.oqit, SimpleUploadedFile("d.docx", b"x"))
        r2 = self.client.get(
            reverse("office:dastur_topshirishlar"), {"holat": "TOPSHIRILMAGAN"}
        )
        self.assertEqual(r2.context["topshirilmagan_soni"], 0)


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class PaginationVaRejaDeleteTests(TestCase):
    def test_office_va_kafedra_oqituvchilar_sahifalash(self) -> None:
        mudir = mudir_yarat()
        kaf = mudir.oqituvchi_profil.kafedra
        for _ in range(32):
            make_oqituvchi(kafedra=kaf)

        login(self.client, office_admin_yarat())
        r_off = self.client.get(reverse("office:oqituvchi_list"), {"page": 2})
        self.assertEqual(r_off.status_code, 200)
        self.assertEqual(r_off.context["page_obj"].number, 2)

        login(self.client, mudir)
        r_kaf = self.client.get(reverse("kafedra:oqituvchi_list"), {"page": 2})
        self.assertEqual(r_kaf.status_code, 200)
        self.assertEqual(r_kaf.context["page_obj"].number, 2)

    def test_reja_ochirish_himoyalari(self) -> None:
        login(self.client, office_admin_yarat())
        reja = make_reja(yonalish_kodi="88880100")
        fan = make_fan(reja)
        fs = make_fan_semestr(fan.tanlangan_variant, semestr=1)
        oqit = make_oqituvchi()
        y = Yuklama.objects.create(fan_semestr=fs, tur=SoatTuri.MARUZA, oqituvchi=oqit)

        r_blocked = self.client.post(
            reverse("office:reja_ochirish", args=[reja.pk]), follow=True
        )
        self.assertTrue(reja.__class__.objects.filter(pk=reja.pk).exists())
        self.assertContains(r_blocked, "yuklamalar bor")

        y.delete()
        self.client.post(reverse("office:reja_ochirish", args=[reja.pk]))
        self.assertFalse(reja.__class__.objects.filter(pk=reja.pk).exists())

    def test_kafedra_ochirish_next_parametri(self) -> None:
        login(self.client, office_admin_yarat())
        k1 = Department.objects.create(nomi="Filtrlash")
        qaytish = f"{reverse('office:kafedra_list')}?yil=2025"
        r = self.client.post(
            reverse("office:kafedra_ochirish", args=[k1.pk]), {"next": qaytish}
        )
        self.assertRedirects(r, qaytish, fetch_redirect_response=False)

        k2 = Department.objects.create(nomi="Xavfsiz")
        r_bad = self.client.post(
            reverse("office:kafedra_ochirish", args=[k2.pk]),
            {"next": "https://evil.example/phish"},
        )
        self.assertRedirects(
            r_bad, reverse("office:kafedra_list"), fetch_redirect_response=False
        )

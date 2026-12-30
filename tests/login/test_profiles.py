from datetime import UTC, datetime, timedelta
from importlib import import_module
from unittest.mock import patch

from django.contrib.auth import authenticate, get_user_model
from django.db import IntegrityError, connection, transaction
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.login.forms import SignUpForm
from apps.login.models import AuthRateBucket, FoodPreference, UserProfile
from apps.login.rate_limits import AuthLimited, client_ip, reserve_auth_attempt


class IdentityTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            "Penakar", "dina@example.com", "Password!827"
        )

    def test_username_and_email_authenticate_case_insensitively(self):
        for name in ("penakar", "PENAKAR", "DINA@EXAMPLE.COM"):
            self.assertEqual(authenticate(username=name, password="Password!827"), self.user)
        self.assertIsNone(authenticate(username="penakar", password="wrong"))
        self.user.is_active = False
        self.user.save()
        self.assertIsNone(authenticate(username="penakar", password="Password!827"))

    def test_email_username_legacy_is_preserved_and_can_log_in(self):
        user = get_user_model().objects.create_user("legacy@example.com", "", "Password!827")
        self.assertEqual(authenticate(username="LEGACY@EXAMPLE.COM", password="Password!827"), user)
        user.refresh_from_db()
        self.assertEqual(user.username, "legacy@example.com")

    def test_database_enforces_both_case_insensitive_indexes(self):
        for username, email in (("pENAKAR", "other@example.com"), ("other", "DINA@EXAMPLE.COM")):
            with (
                self.subTest(username=username),
                self.assertRaises(IntegrityError),
                transaction.atomic(),
            ):
                get_user_model().objects.create_user(username, email)
        get_user_model().objects.create_user("blank-one")
        get_user_model().objects.create_user("blank-two")

    def test_new_username_requires_ascii_and_no_at_sign(self):
        for name in ("someone@example.com", "ab", "nama spasi", "alfredó"):
            form = SignUpForm(
                {
                    "username": name,
                    "full_name": "Dina",
                    "email": "new@example.com",
                    "password1": "Password!827",
                    "password2": "Password!827",
                }
            )
            self.assertFalse(form.is_valid())
            self.assertIn("username", form.errors)

    def test_migration_preflight_stops_without_mutating_users(self):
        migration = import_module("apps.login.migrations.0002_case_insensitive_identity")
        from django.apps import apps

        with connection.cursor() as cursor:
            cursor.execute("DROP INDEX accounts_user_username_ci")
        get_user_model().objects.create_user("pENAKAR", "other@example.com")
        with self.assertRaisesRegex(RuntimeError, "tidak ada akun digabung"):
            migration.check_conflicts(apps, connection.schema_editor())
        self.assertEqual(get_user_model().objects.count(), 2)

    def test_migration_email_conflicts_stop_without_deleting_records(self):
        from django.apps import apps

        migration = import_module("apps.login.migrations.0002_case_insensitive_identity")
        with connection.cursor() as cursor:
            cursor.execute("DROP INDEX accounts_user_email_ci")
        get_user_model().objects.create_user("other", "DINA@example.com")
        with self.assertRaisesRegex(RuntimeError, "email ganda"):
            migration.check_conflicts(apps, connection.schema_editor())
        self.assertEqual(get_user_model().objects.count(), 2)

    def test_migration_rejects_legacy_username_email_shadowing(self):
        from django.apps import apps

        migration = import_module("apps.login.migrations.0002_case_insensitive_identity")
        get_user_model().objects.create_user("dina@example.com")
        with self.assertRaisesRegex(RuntimeError, "bertabrakan"):
            migration.check_conflicts(apps, connection.schema_editor())


class ProfileTests(TestCase):
    def test_avatar_selection_is_owned_versioned_and_visible_in_header(self):
        other = UserProfile.objects.create(user=self.other, avatar="leaf")
        payload = self.details(avatar="rice", user_id=self.other.pk)
        self.assertRedirects(self.client.post(reverse("login:show_profile"), payload), reverse("login:show_profile"))
        self.assertEqual(UserProfile.objects.get(user=self.user).avatar, "rice")
        other.refresh_from_db()
        self.assertEqual(other.avatar, "leaf")
        self.assertEqual(self.client.post(reverse("login:show_profile"), payload).status_code, 409)
        page = self.client.get(reverse("login:show_profile"))
        self.assertEqual(page.context["account_form"]["avatar"].value(), "rice")
        self.assertContains(page, "login/avatars/rice.svg")
        self.assertRedirects(
            self.client.post(reverse("login:show_profile"), self.details(avatar="initials")), reverse("login:show_profile")
        )
        self.assertEqual(UserProfile.objects.get(user=self.user).avatar, "initials")

    def test_avatar_rejects_unknown_values_and_preserves_selection_for_old_forms(self):
        profile = UserProfile.objects.create(user=self.user, avatar="chef")
        for value in ("unknown", "../../outside.svg", "https://example.com/avatar.svg"):
            response = self.client.post(reverse("login:show_profile"), self.details(avatar=value))
            self.assertEqual(response.status_code, 400)
            self.assertIn("avatar", response.context["account_form"].errors)
        profile.refresh_from_db()
        self.assertEqual(profile.avatar, "chef")
        self.assertRedirects(
            self.client.post(reverse("login:show_profile"), self.details()), reverse("login:show_profile")
        )
        profile.refresh_from_db()
        self.assertEqual(profile.avatar, "chef")
        with self.assertRaises(IntegrityError), transaction.atomic():
            UserProfile.objects.filter(pk=profile.pk).update(avatar="invalid")

    def test_settings_pages_share_navigation_with_the_current_page_marked(self):
        for route, label in (
            ("login:show_profile", "Edit Profil"), ("login:change_password", "Keamanan Akun"),
            ("login:food_preferences", "Preferensi Makanan &amp; Alergi"),
        ):
            with self.subTest(route=route):
                response = self.client.get(reverse(route))
                self.assertContains(response, "<h1>Pengaturan</h1>", html=True)
                self.assertContains(response, 'aria-label="Pengaturan"')
                self.assertContains(
                    response, f'<a href="{reverse(route)}" aria-current="page">{label}</a>', html=True
                )

    def test_preferences_have_a_separate_protected_page(self):
        url = reverse("login:food_preferences")
        response = self.client.get(reverse("login:show_profile"))
        self.assertContains(response, f'href="{url}"')
        for name in ("targets", "meal_types", "allergens", "avoided_ingredients"):
            self.assertNotContains(response, f'name="{name}"')
        response = self.client.get(url)
        self.assertTemplateUsed(response, "login/food_preferences.html")
        self.assertContains(response, 'id="ingredient-search"')
        self.assertIn("no-store", response["Cache-Control"])
        self.assertRedirects(Client().get(url), f"{reverse('login:login')}?next={url}")
        self.assertRedirects(Client().post(url, {}), f"{reverse('login:login')}?next={url}")
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user)
        self.assertEqual(csrf_client.post(url, {}).status_code, 403)

    def test_profile_rejects_old_preferences_action(self):
        response = self.client.post(reverse("login:show_profile"), {
            "action": "preferences", "targets": ["tinggi_protein"],
            "meal_types": ["sarapan"], "servings": 3,
        })
        self.assertEqual(response.status_code, 400)
        self.assertFalse(FoodPreference.objects.filter(user=self.user).exists())

    def test_preferences_update_invalidates_an_old_account_tab(self):
        old_account_data = self.details()
        response = self.client.post(reverse("login:food_preferences"), {
            "targets": ["seimbang"], "meal_types": ["sarapan"], "servings": 3,
            "version": old_account_data["version"],
        })
        self.assertRedirects(response, reverse("login:food_preferences"))
        self.assertEqual(
            self.client.post(reverse("login:show_profile"), old_account_data).status_code, 409
        )
        self.assertEqual(FoodPreference.objects.get(user=self.user).servings, 3)

    def test_password_form_is_separate_from_profile_and_requires_login(self):
        url = reverse("login:change_password")
        response = self.client.get(reverse("login:show_profile"))
        self.assertContains(response, f'href="{url}"')
        self.assertNotContains(response, 'name="old_password"')
        self.assertNotContains(response, 'name="new_password1"')
        page = self.client.get(url)
        self.assertTemplateUsed(page, "login/password_change.html")
        self.assertContains(page, 'name="old_password"')
        self.assertIn("no-store", page["Cache-Control"])
        self.assertRedirects(Client().get(url), f"{reverse('login:login')}?next={url}")
        self.assertRedirects(Client().post(url, {}), f"{reverse('login:login')}?next={url}")

    def test_profile_rejects_old_password_action(self):
        response = self.client.post(reverse("login:show_profile"), {
            "action": "password", "old_password": "Password!827",
            "new_password1": "NewPassword!938", "new_password2": "NewPassword!938",
        })
        self.assertEqual(response.status_code, 400)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Password!827"))

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            "penakar", "dina@example.com", "Password!827"
        )
        self.other = get_user_model().objects.create_user(
            "other", "other@example.com", "Password!827"
        )
        self.client.force_login(self.user)

    def details(self, **changes):
        profile, _ = UserProfile.objects.get_or_create(user=self.user)
        return {
            "action": "account",
            "full_name": "Dina Putri",
            "username": "penakar",
            "email": "dina@example.com",
            "version": profile.version,
            **changes,
        }

    def test_profile_is_created_lazily_for_old_accounts(self):
        self.assertFalse(UserProfile.objects.filter(user=self.user).exists())
        self.assertEqual(self.client.get(reverse("login:show_profile")).status_code, 200)
        self.assertEqual(UserProfile.objects.filter(user=self.user).count(), 1)
        self.client.get(reverse("login:show_profile"))
        self.assertEqual(UserProfile.objects.filter(user=self.user).count(), 1)
        self.assertEqual(Client().get(reverse("login:show_profile")).status_code, 302)

    def test_email_change_requires_old_password(self):
        data = self.details(email="new@example.com")
        self.assertEqual(self.client.post(reverse("login:show_profile"), data).status_code, 400)
        self.assertRedirects(
            self.client.post(reverse("login:show_profile"), {**data, "current_password": "Password!827"}),
            reverse("login:show_profile"),
        )
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, "new@example.com")
        self.assertEqual(
            authenticate(username="new@example.com", password="Password!827"), self.user
        )

    def test_wrong_password_for_email_change_is_shown_on_the_password_field(self):
        for password, message in (
            ("", "Masukkan kata sandi saat ini untuk mengganti email."),
            ("Salah!827", "Kata sandi saat ini salah."),
        ):
            with self.subTest(password=password):
                data = self.details(email="new@example.com", current_password=password)
                response = self.client.post(reverse("login:show_profile"), data)
                self.assertEqual(response.status_code, 400)
                self.assertEqual(
                    response.context["account_form"].errors, {"current_password": [message]}
                )

    def test_account_edit_is_scoped_and_requires_fresh_version(self):
        data = self.details(username="PENAKAR_BARU", user_id=self.other.pk)
        self.assertEqual(self.client.post(reverse("login:show_profile"), data).status_code, 302)
        self.user.refresh_from_db()
        self.other.refresh_from_db()
        self.assertEqual(self.user.username, "penakar_baru")
        self.assertEqual(self.other.username, "other")
        self.assertEqual(self.client.post(reverse("login:show_profile"), data).status_code, 409)
        data.pop("version")
        self.assertEqual(self.client.post(reverse("login:show_profile"), data).status_code, 400)

    def test_duplicate_identity_is_rejected(self):
        for change in (
            {"username": "OTHER"},
            {"email": "OTHER@EXAMPLE.COM", "current_password": "Password!827"},
        ):
            self.assertEqual(
                self.client.post(reverse("login:show_profile"), self.details(**change)).status_code, 400
            )

    def test_preferences_validate_targets_allergens_and_servings(self):
        profile, _ = UserProfile.objects.get_or_create(user=self.user)
        data = {
            "action": "preferences",
            "halal_only": "yes",
            "targets": ["tinggi_protein"],
            "meal_types": ["sarapan"],
            "servings": 3,
            "allergens": ["telur", "moluska"],
            "version": profile.version,
        }
        self.assertRedirects(self.client.post(reverse("login:food_preferences"), data), reverse("login:food_preferences"))
        profile.refresh_from_db()
        self.assertEqual(FoodPreference.objects.get(user=self.user).allergens, ["telur", "moluska"])
        for changes in (
            {"allergens": ["invented"]},
            {"servings": 11},
            {"targets": ["seimbang", "tinggi_protein"]},
        ):
            self.assertEqual(
                self.client.post(
                    reverse("login:food_preferences"), {**data, "version": profile.version, **changes}
                ).status_code,
                400,
            )

    def test_password_change_keeps_current_session_but_revokes_other_device(self):
        other_device = Client()
        other_device.force_login(self.user)
        data = {
            "old_password": "Password!827",
            "new_password1": "NewPassword!938",
            "new_password2": "NewPassword!938",
        }
        self.assertRedirects(self.client.post(reverse("login:change_password"), data), reverse("login:show_profile"))
        self.assertEqual(self.client.get(reverse("login:show_profile")).status_code, 200)
        self.assertEqual(other_device.get(reverse("login:show_profile")).status_code, 302)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("NewPassword!938"))

    def test_preferences_are_owned_and_require_fresh_version(self):
        self.client.get(reverse("login:food_preferences"))
        profile = UserProfile.objects.get(user=self.user)
        other = FoodPreference.objects.create(user=self.other)
        data = {
            "action": "preferences", "targets": ["seimbang"],
            "meal_types": ["makan_siang"], "servings": 4, "halal_only": "no",
            "version": profile.version, "user_id": self.other.pk,
        }
        self.assertRedirects(self.client.post(reverse("login:food_preferences"), data), reverse("login:food_preferences"))
        self.assertTrue(FoodPreference.objects.get(user=self.user).halal_only)
        other.refresh_from_db()
        self.assertTrue(other.halal_only)
        self.assertEqual(other.servings, 2)
        self.assertEqual(self.client.post(reverse("login:food_preferences"), data).status_code, 409)
        response = self.client.get(reverse("login:food_preferences"))
        self.assertNotIn("halal_only", response.context["preference_form"].fields)
        self.assertNotContains(response, "Preferensi halal")

    def test_avoided_ingredients_show_names_and_can_be_cleared(self):
        from apps.catalog.models import Ingredient

        ingredient = Ingredient.objects.create(
            ingredient_code="TEST-BAYAM", name="Bayam", category="sayur", base_unit="g"
        )
        response = self.client.get(reverse("login:food_preferences"))
        self.assertContains(response, 'value="TEST-BAYAM"')
        self.assertContains(response, "Bayam")
        self.assertNotContains(response, '<select name="avoided_ingredients"')
        self.assertNotContains(response, "Ingredient object")
        profile = UserProfile.objects.get(user=self.user)
        data = {
            "action": "preferences", "targets": ["seimbang"],
            "meal_types": ["sarapan"], "servings": 2, "halal_only": "yes",
            "version": profile.version, "avoided_ingredients": [ingredient.pk],
        }
        self.assertRedirects(self.client.post(reverse("login:food_preferences"), data), reverse("login:food_preferences"))
        preference = FoodPreference.objects.get(user=self.user)
        self.assertEqual(list(preference.avoided_ingredients.all()), [ingredient])
        profile.refresh_from_db()
        data.update(version=profile.version, avoided_ingredients=[])
        self.assertRedirects(self.client.post(reverse("login:food_preferences"), data), reverse("login:food_preferences"))
        self.assertFalse(preference.avoided_ingredients.exists())

    def test_password_old_confirmation_and_strength_are_enforced(self):
        for changes in (
            {"old_password": "wrong"},
            {"new_password2": "Mismatch!827"},
            {"new_password1": "weak", "new_password2": "weak"},
        ):
            data = {
                    "old_password": "Password!827",
                "new_password1": "NewPassword!938",
                "new_password2": "NewPassword!938",
                **changes,
            }
            self.assertEqual(self.client.post(reverse("login:change_password"), data).status_code, 400)

    def test_profile_write_requires_csrf(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)
        self.assertEqual(client.post(reverse("login:show_profile"), self.details()).status_code, 403)

    def test_password_attempts_share_account_quota_across_devices(self):
        other_device = Client()
        other_device.force_login(self.user)
        payload = {"old_password": "wrong"}
        with patch("apps.login.rate_limits.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 10, 26, 9, 1, tzinfo=UTC)
            for _ in range(5):
                self.assertEqual(self.client.post(reverse("login:change_password"), payload).status_code, 400)
            with patch("apps.login.views.PasswordChangeForm") as validator:
                response = other_device.post(reverse("login:change_password"), payload)
            self.assertEqual(response.status_code, 429)
            self.assertGreater(int(response["Retry-After"]), 0)
            self.assertIn("no-store", response["Cache-Control"])
            validator.assert_not_called()
            self.user.refresh_from_db()
            self.assertTrue(self.user.check_password("Password!827"))
            self.assertEqual(self.client.get(reverse("login:show_profile")).status_code, 200)
            self.assertRedirects(
                self.client.post(reverse("login:show_profile"), self.details()), reverse("login:show_profile")
            )
            clock.now.return_value = datetime(2026, 10, 26, 9, 16, tzinfo=UTC)
            self.assertEqual(self.client.post(reverse("login:change_password"), payload).status_code, 400)

    def test_password_csrf_rejection_does_not_consume_attempt(self):
        device = Client(enforce_csrf_checks=True)
        device.force_login(self.user)
        self.assertEqual(
            device.post(reverse("login:change_password"), {}).status_code, 403
        )
        self.assertFalse(AuthRateBucket.objects.exists())

    def test_preference_limit_is_enforced_without_javascript(self):
        from apps.catalog.models import Ingredient

        ingredients = [Ingredient.objects.create(
            ingredient_code=f"CHOICE-{index}", name=f"Bahan {index}", category="sayur", base_unit="g"
        ) for index in range(11)]
        self.client.get(reverse("login:food_preferences"))
        response = self.client.post(reverse("login:food_preferences"), {
            "action": "preferences", "targets": ["seimbang"], "meal_types": ["sarapan"],
            "servings": 2, "halal_only": "yes", "version": UserProfile.objects.get(user=self.user).version,
            "avoided_ingredients": [item.pk for item in ingredients],
        })
        self.assertEqual(response.status_code, 400)
        self.assertContains(response, "Pilih maksimal 10 bahan", status_code=400)
        self.assertFalse(FoodPreference.objects.get(user=self.user).avoided_ingredients.exists())

    def test_account_pages_have_one_title_and_profile_has_searchable_choices(self):
        for name in ("login:register", "login:login"):
            response = Client().get(reverse(name))
            self.assertContains(response, "<title>", count=1)
            self.assertNotContains(response, "TAKARKUY — TAKARKUY")
        response = self.client.get(reverse("login:show_profile"))
        self.assertContains(response, "<title>", count=1)
        self.assertNotContains(response, 'class="back-home"')
        response = self.client.get(reverse("login:food_preferences"))
        self.assertContains(response, "<title>", count=1)
        self.assertContains(response, 'id="ingredient-search"')
        self.assertContains(response, "preference-chips")


class RateLimitTests(TestCase):
    def request(self, ip="192.0.2.1", forwarded=None):
        data = {"REMOTE_ADDR": ip}
        if forwarded is not None:
            data["HTTP_X_FORWARDED_FOR"] = forwarded
        return RequestFactory().post("/login/", **data)

    def test_identity_limit_shared_between_browsers_and_counter_is_hashed(self):
        now = timezone.now()
        for i in range(10):
            reserve_auth_attempt(
                self.request(f"192.0.2.{i + 1}"), "login", "Private@Example.com", now=now
            )
        with self.assertRaises(AuthLimited):
            reserve_auth_attempt(
                self.request("198.51.100.1"), "login", "PRIVATE@example.com", now=now
            )
        self.assertTrue(
            all(
                len(key) == 64 and "Private" not in key
                for key in AuthRateBucket.objects.values_list("key", flat=True)
            )
        )
        reserve_auth_attempt(
            self.request(), "login", "private@example.com", now=now + timedelta(minutes=16)
        )

    def test_email_and_username_share_the_same_account_counter(self):
        get_user_model().objects.create_user("penakar", "dina@example.com")
        for i in range(10):
            reserve_auth_attempt(
                self.request(), "login", "penakar" if i % 2 else "DINA@example.com"
            )
        with self.assertRaises(AuthLimited):
            reserve_auth_attempt(self.request(), "login", "PENAKAR")

    def test_ip_limit_remains_even_when_identity_changes(self):
        for i in range(30):
            reserve_auth_attempt(self.request(), "signup", f"different{i}@example.com")
        with self.assertRaises(AuthLimited):
            reserve_auth_attempt(self.request(), "signup", "another@example.com")

    def test_public_login_signup_and_admin_login_return_429(self):
        with patch("apps.login.rate_limits.datetime", wraps=datetime) as clock:
            clock.now.return_value = datetime(2026, 10, 5, 9, 1, tzinfo=UTC)
            for path, field, limit in (
                (reverse("login:login"), "username", 10),
                (reverse("login:register"), "email", 5),
                (reverse("admin:login"), "username", 10),
            ):
                with self.subTest(path=path):
                    AuthRateBucket.objects.all().delete()
                    for _ in range(limit):
                        response = self.client.post(
                            path, {field: "no-account@example.com", "password": "wrong"}
                        )
                        self.assertNotEqual(response.status_code, 429)
                    response = Client().post(
                        path, {field: "NO-ACCOUNT@example.com", "password": "wrong"}
                    )
                    self.assertEqual(response.status_code, 429)
                    self.assertGreater(int(response["Retry-After"]), 0)

    @override_settings(AUTH_TRUSTED_PROXY_CIDRS=[])
    def test_untrusted_forwarded_header_cannot_spoof_identity_ip(self):
        self.assertEqual(client_ip(self.request(forwarded="203.0.113.5")), "192.0.2.1")

    @override_settings(AUTH_TRUSTED_PROXY_CIDRS=["10.0.0.0/8"])
    def test_trusted_proxy_chain_uses_first_untrusted_hop_from_right(self):
        self.assertEqual(
            client_ip(self.request("10.0.0.2", "198.51.100.99, 203.0.113.8, 10.0.0.3")),
            "203.0.113.8",
        )
        self.assertEqual(client_ip(self.request("10.0.0.2", "invalid")), "10.0.0.2")

    def test_csrf_failure_does_not_consume_auth_quota(self):
        Client(enforce_csrf_checks=True).post(reverse("login:login"), {"username": "guess"})
        self.assertFalse(AuthRateBucket.objects.exists())

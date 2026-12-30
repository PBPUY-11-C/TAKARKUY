from django.contrib.auth import get_user_model
from django.test import TestCase
from rest_framework.authtoken.models import Token


class TokenAuthenticationApiTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="token-penakar",
            email="token@example.com",
            password="Demo1234!",
        )

    def login(self, password="Demo1234!"):
        response = self.client.post(
            "/api/auth/login/",
            {"username": self.user.username, "password": password},
            content_type="application/json",
        )
        return response.json()["token"]

    def profile_status(self, token):
        response = self.client.get("/api/auth/profile/", HTTP_AUTHORIZATION=f"Token {token}")
        return response.status_code

    def test_logout_only_signs_out_that_device(self):
        first, second = self.login(), self.login()
        self.assertNotEqual(first, second)
        self.client.post("/api/auth/logout/", HTTP_AUTHORIZATION=f"Token {first}")
        self.assertEqual((self.profile_status(first), self.profile_status(second)), (403, 200))

    def test_password_change_signs_out_every_other_device(self):
        payload = {
            "old_password": "Demo1234!",
            "new_password1": "Baru!45678",
            "new_password2": "Baru!45678",
        }
        legacy = Token.objects.create(user=self.user).key
        first, second = self.login(), self.login()
        response = self.client.post(
            "/api/auth/password/",
            payload,
            content_type="application/json",
            HTTP_AUTHORIZATION=f"Token {first}",
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual([self.profile_status(t) for t in (first, second, legacy)], [200, 403, 403])

        legacy = Token.objects.create(user=self.user).key
        self.user.refresh_from_db()
        self.client.force_login(self.user)
        response = self.client.post(
            "/profil/ganti-kata-sandi/",
            {"old_password": "Baru!45678", "new_password1": "Demo1234!", "new_password2": "Demo1234!"},
        )
        self.assertEqual(response.status_code, 302)
        self.client.logout()
        self.assertEqual([self.profile_status(t) for t in (first, legacy)], [403, 403])

    def test_web_session_key_is_not_a_mobile_token(self):
        self.client.force_login(self.user)
        key = self.client.session.session_key
        self.client.cookies.clear()
        self.assertEqual(self.profile_status(key), 403)

    def test_login_returns_the_users_auth_token(self):
        response = self.client.post(
            "/api/auth/login/",
            {"username": self.user.username, "password": "Demo1234!"},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertIs(body["status"], True)
        self.assertEqual(body["username"], self.user.username)
        self.assertEqual(self.profile_status(body["token"]), 200)

    def test_profile_accepts_the_bearer_token(self):
        token = Token.objects.create(user=self.user)

        response = self.client.get(
            "/api/auth/profile/",
            HTTP_AUTHORIZATION=f"Token {token.key}",
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["username"], self.user.username)

    def test_logout_deletes_the_token_and_old_token_is_rejected(self):
        token = Token.objects.create(user=self.user)
        headers = {"HTTP_AUTHORIZATION": f"Token {token.key}"}

        response = self.client.post("/api/auth/logout/", **headers)

        self.assertEqual(response.status_code, 204)
        self.assertFalse(Token.objects.filter(user=self.user).exists())
        rejected = self.client.get("/api/auth/profile/", **headers)
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(rejected.json()["code"], "not_authenticated")

    def test_wrong_password_does_not_create_a_token(self):
        response = self.client.post(
            "/api/auth/login/",
            {"username": self.user.username, "password": "wrong"},
            content_type="application/json",
        )

        self.assertEqual(response.status_code, 401)
        self.assertFalse(Token.objects.filter(user=self.user).exists())

    def test_session_logout_preserves_the_mobile_token(self):
        token = Token.objects.create(user=self.user)
        self.client.force_login(self.user)

        response = self.client.post("/api/auth/logout/")

        self.assertEqual(response.status_code, 204)
        self.assertNotIn("_auth_user_id", self.client.session)
        self.assertTrue(Token.objects.filter(key=token.key).exists())

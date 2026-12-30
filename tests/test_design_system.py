from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.test import TestCase
from django.urls import reverse

GUEST_PAGES = ["login:show_landing", "login:login", "login:register"]
USER_PAGES = [
    "planner:show_planner",
    "pantry:show_pantry",
    "login:show_profile",
    "recipe:show_recipes",
    "home:show_dashboard",
    "login:food_preferences",
    "login:change_password",
]


class SharedBaseTemplateTests(TestCase):
    fixtures = ["catalog_seed"]

    def setUp(self):
        self.user = get_user_model().objects.create_user("desain", password="Desain-Rapi-2026")

    def pages(self):
        for name in GUEST_PAGES:
            yield name, self.client.get(reverse(name))
        self.client.force_login(self.user)
        for name in USER_PAGES:
            yield name, self.client.get(reverse(name))

    def test_every_page_extends_one_shared_base(self):
        for name, response in self.pages():
            with self.subTest(page=name):
                self.assertEqual(response.status_code, 200)
                self.assertTemplateUsed(response, "base.html")
                html = response.content.decode()
                self.assertEqual(html.count("<!DOCTYPE html>"), 1)
                self.assertEqual(html.count("takarkuy/base.css"), 1)
                self.assertEqual(html.count('name="viewport"'), 1)

    def test_skip_link_has_a_target_on_every_page(self):
        for name, response in self.pages():
            with self.subTest(page=name):
                html = response.content.decode()
                if 'href="#main"' in html:
                    self.assertEqual(html.count('id="main"'), 1)

    def test_every_page_offers_theme_switch_and_applies_theme_before_paint(self):
        for name, response in self.pages():
            with self.subTest(page=name):
                html = response.content.decode()
                self.assertIn("data-theme-toggle", html)
                self.assertIn('role="switch"', html)
                self.assertIn('aria-checked="false"', html)
                self.assertIn("takarkuy/theme.css", html)
                self.assertLess(html.index("takarkuy-theme"), html.index("takarkuy/base.css"))


class ThemeTokenTests(TestCase):
    def test_phone_header_never_traps_the_fixed_bottom_nav(self):
        # backdrop-filter membuat header jadi acuan posisi navigasi bawah, sehingga menutupi logo.
        css = open(finders.find("takarkuy/aurora.css"), encoding="utf-8").read()
        head, _, wide = css.partition("@media (min-width: 961px)")
        self.assertIn("backdrop-filter", wide)
        for rule in head.split("}"):
            if "header" in rule.partition("{")[0]:
                self.assertNotIn("backdrop-filter", rule)

    def test_dark_theme_redefines_shared_tokens(self):
        css = open(finders.find("takarkuy/theme.css"), encoding="utf-8").read()
        self.assertIn(':root[data-theme="dark"]', css)
        self.assertIn("color-scheme: dark", css)
        for token in ("--canvas", "--surface", "--ink", "--muted", "--line"):
            with self.subTest(token=token):
                self.assertIn(token, css)

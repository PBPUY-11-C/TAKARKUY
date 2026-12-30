"""Django settings for config project."""

import ipaddress
import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

if sys.argv[1:2] != ["test"]:
    load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
FIXTURE_DIRS = [BASE_DIR / "data" / "fixtures"]



PRODUCTION = os.getenv("PRODUCTION", "False").lower() == "true"
MAINTENANCE_MODE = os.getenv("MAINTENANCE_MODE", "false").strip().lower() == "true"
MAP_LOOKUP_ENABLED = os.getenv("MAP_LOOKUP_ENABLED", "false").strip().lower() == "true"
MAP_USER_AGENT = os.getenv("MAP_USER_AGENT", "")
MAP_GEOCODER_URL = os.getenv("MAP_GEOCODER_URL", "https://nominatim.openstreetmap.org/search")
MAP_OVERPASS_URL = os.getenv("MAP_OVERPASS_URL", "https://overpass-api.de/api/interpreter")
MAP_TILE_URL = os.getenv("MAP_TILE_URL", "https://tile.openstreetmap.org/{z}/{x}/{y}.png")
SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    if PRODUCTION:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY wajib diatur di environment PWS.")
    SECRET_KEY = "django-insecure-hanya-untuk-pengembangan-lokal"

DEBUG = not PRODUCTION
SESSION_COOKIE_SECURE = PRODUCTION
CSRF_COOKIE_SECURE = PRODUCTION
if PRODUCTION:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
LOGIN_URL = "login:login"
LOGIN_REDIRECT_URL = "home:show_dashboard"
AUTHENTICATION_BACKENDS = ["apps.login.backends.UsernameOrEmailBackend"]
AUTH_TRUSTED_PROXY_CIDRS = [
    value.strip() for value in os.getenv("AUTH_TRUSTED_PROXY_CIDRS", "").split(",") if value.strip()
]
try:
    for proxy_cidr in AUTH_TRUSTED_PROXY_CIDRS:
        network = ipaddress.ip_network(proxy_cidr)
        if network.prefixlen == 0:
            raise ValueError("Daftar proxy tidak boleh mempercayai seluruh internet.")
except ValueError as error:
    raise ImproperlyConfigured(
        "AUTH_TRUSTED_PROXY_CIDRS harus berisi CIDR proxy terpercaya."
    ) from error

ALLOWED_HOSTS = [
    "localhost",
    "127.0.0.1",
    "10.0.2.2",
    "alfredo-nathaniel-takarkuy.pws.cs.ui.ac.id",
]
CSRF_TRUSTED_ORIGINS = [
    "https://alfredo-nathaniel-takarkuy.pws.cs.ui.ac.id",
]


INSTALLED_APPS = [
    "apps.login",
    "apps.catalog",
    "apps.planner",
    "apps.pantry",
    "apps.recipe",
    "apps.home",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "rest_framework.authtoken",
    "drf_spectacular",
    "corsheaders",
]

# API untuk aplikasi mobile: wajib login, hanya menerima body JSON, error berbentuk seragam.
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "config.api_auth.MobileTokenAuthentication",
        "rest_framework.authentication.SessionAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_PARSER_CLASSES": ["config.api_parsers.LimitedJSONParser"],
    "EXCEPTION_HANDLER": "config.api_errors.api_exception_handler",
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}
SPECTACULAR_SETTINGS = {
    "TITLE": "TAKARKUY API",
    "DESCRIPTION": "API mobile TAKARKUY. Kirim token login pada header Authorization: Token <token>.",
    "VERSION": "1.0.0",
    "SERVE_INCLUDE_SCHEMA": False,
    "COMPONENT_SPLIT_REQUEST": True,
    # Nama tetap untuk pilihan yang nama field-nya sama di beberapa modul.
    "ENUM_NAME_OVERRIDES": {
        "PlanStatusEnum": [("draft", "Draft"), ("saved", "Tersimpan")],
        "MealStatusEnum": [
            ("planned", "Belum Masak"),
            ("cooked", "Sudah Masak"),
            ("skipped", "Dilewati"),
        ],
        "MealTypeEnum": "apps.planner.forms.PlannerForm.MEAL_CHOICES",
        "NewCategoryEnum": "apps.pantry.models.PantryItem.MANUAL_CATEGORY_CHOICES",
        "CategoryEnum": "apps.pantry.models.PantryItem.CATEGORY_CHOICES",
        "NewUnitEnum": "apps.pantry.models.PantryItem.MANUAL_UNIT_CHOICES",
        "UnitEnum": "apps.pantry.models.PantryItem.UNIT_CHOICES",
    },
}

# Flutter yang dijalankan di Chrome (localhost) boleh memanggil API saat pengembangan.
# Hanya path /api/ dan hanya origin localhost; situs lain tetap ditolak browser.
CORS_ALLOWED_ORIGIN_REGEXES = [r"^http://(localhost|127\.0\.0\.1)(:\d+)?$"]
CORS_ALLOW_CREDENTIALS = True
CORS_URLS_REGEX = r"^/api/.*$"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "config.api_errors.ApiErrorMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "apps.login.middleware.MaintenanceMiddleware",
    "apps.pantry.uploads.ReceiptUploadMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "apps.login.middleware.AuthRateLimitMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"


if PRODUCTION:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("DB_NAME"),
            "USER": os.getenv("DB_USER"),
            "PASSWORD": os.getenv("DB_PASSWORD"),
            "HOST": os.getenv("DB_HOST"),
            "PORT": os.getenv("DB_PORT"),
            "OPTIONS": {
                "options": f"-c search_path={os.getenv('SCHEMA', 'public')}",
            },
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
            "OPTIONS": {"transaction_mode": "IMMEDIATE", "timeout": 20},
        }
    }



AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
    {
        "NAME": "apps.login.validators.UppercaseNumberSymbolValidator",
    },
]



LANGUAGE_CODE = "id"

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "pantry_ai_console": {"class": "logging.StreamHandler"},
        "recipe_book_console": {"class": "logging.StreamHandler"},
    },
    "loggers": {
        "apps.pantry.ai_usage": {
            "handlers": ["pantry_ai_console"],
            "level": "INFO",
            "propagate": False,
        },
        "apps.recipe": {
            "handlers": ["recipe_book_console"],
            "level": "INFO",
            "propagate": False,
        },
    },
}

TIME_ZONE = "Asia/Jakarta"

USE_I18N = True

USE_TZ = True



STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "static"]
MEDIA_ROOT = BASE_DIR / "media"
WHITENOISE_USE_FINDERS = True


DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

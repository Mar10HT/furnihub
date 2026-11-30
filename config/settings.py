"""Django settings. Everything environment-specific comes from env vars."""
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def env(name, default=None):
    return os.environ.get(name, default)


# Secure by default: DEBUG is off unless DJANGO_DEBUG=1 (docker-compose / .env.example set it).
DEBUG = env("DJANGO_DEBUG", "0") == "1"
_DEV = DEBUG or "pytest" in sys.modules
SECRET_KEY = env("DJANGO_SECRET_KEY", "dev-only-insecure-key-change-me" if _DEV else None)
if not SECRET_KEY:
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("Set DJANGO_SECRET_KEY (or DJANGO_DEBUG=1 for local development)")
ALLOWED_HOSTS = env("DJANGO_ALLOWED_HOSTS", "*" if _DEV else "localhost,127.0.0.1").split(",")

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "django_filters",
    "catalog",
    "orders",
    "ai",
    "reports",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "config.middleware.MaxBodySizeMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": env("POSTGRES_DB", "muebles"),
        "USER": env("POSTGRES_USER", "postgres"),
        "PASSWORD": env("POSTGRES_PASSWORD", ""),
        "HOST": env("POSTGRES_HOST", "localhost"),
        "PORT": env("POSTGRES_PORT", "5432"),
    }
}

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "es"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

_THROTTLE_OFF = "pytest" in sys.modules  # the suite fires hundreds of requests from one "IP"
REST_FRAMEWORK = {
    "EXCEPTION_HANDLER": "config.api.exception_handler",
    # Session auth only: HTTP Basic would allow unthrottled password guessing against staff endpoints.
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.SessionAuthentication"],
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "rest_framework.throttling.ScopedRateThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "100000/min" if _THROTTLE_OFF else "120/min",
        "user": "100000/min" if _THROTTLE_OFF else "600/min",
        "checkout": "100000/min" if _THROTTLE_OFF else "10/min",
    },
    "DEFAULT_PAGINATION_CLASS": "catalog.pagination.StandardPagination",
    "PAGE_SIZE": 25,
    "DEFAULT_FILTER_BACKENDS": [
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.SearchFilter",
        "rest_framework.filters.OrderingFilter",
    ],
}

# --- Payments (swap the dotted path for a real gateway in production) ---
# The fake gateway approves everything: it is only the default in local development.
PAYMENT_GATEWAY = env("PAYMENT_GATEWAY", "orders.payments.FakePaymentGateway" if _DEV else None)
if not PAYMENT_GATEWAY:
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("Set PAYMENT_GATEWAY to a real gateway class (the fake one is dev-only)")

# --- AI (Claude) ---
ANTHROPIC_API_KEY = env("ANTHROPIC_API_KEY", "")
ANTHROPIC_MODEL = env("ANTHROPIC_MODEL", "claude-opus-5-5")

# --- Celery / Redis (background imports) ---
CELERY_BROKER_URL = env("CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_TASK_ALWAYS_EAGER = env("CELERY_TASK_ALWAYS_EAGER", "0") == "1"  # tests / no-Redis dev
CELERY_TASK_ACKS_LATE = True

# Async imports may only read files below this directory (see catalog/tasks.py).
IMPORT_DIR = Path(env("IMPORT_DIR", str(BASE_DIR / "data"))).resolve()

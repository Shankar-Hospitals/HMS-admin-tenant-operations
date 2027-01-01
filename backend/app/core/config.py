from ipaddress import ip_address
from typing import List
from urllib.parse import urlsplit

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Application
    APP_NAME: str = "Smart Hospital OPD"
    ENVIRONMENT: str = "development"
    DEBUG: bool = False
    # Swagger/ReDoc/OpenAPI are disabled when ENVIRONMENT=production unless this is true (A-40).
    EXPOSE_API_DOCS: bool = False

    # Security
    SECRET_KEY: str
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRE_DAYS: int = 7
    ALGORITHM: str = "HS256"

    # Database
    DATABASE_URL: str  # postgresql+asyncpg://user:pass@host:port/db

    # Redis
    REDIS_URL: str = "redis://localhost:6379"

    # OPD queue SLA policy, in minutes.
    QUEUE_SLA_NURSE_MINUTES: int = 15
    QUEUE_SLA_DOCTOR_MINUTES: int = 20
    SCHEDULE_MAX_CAPACITY: int = 100
    PHARMACY_RESERVATION_TTL_MINUTES: int = 30   # HMS-R015, BD-08

    # Background worker (A-04): outbox consumer and periodic jobs.
    WORKER_POLL_INTERVAL_SECONDS: float = 2.0
    OUTBOX_BATCH_SIZE: int = 20
    OUTBOX_MAX_ATTEMPTS: int = 8
    OUTBOX_LEASE_SECONDS: int = 300
    OUTBOX_BACKOFF_BASE_SECONDS: float = 10.0
    OUTBOX_BACKOFF_MAX_SECONDS: float = 3600.0

    # Patient notifications (A-05): WhatsApp first, SMS if WhatsApp fails or is
    # still undelivered after this delay.
    WHATSAPP_FALLBACK_DELAY_SECONDS: int = 900
    # HMS-R023: staff sign-in details by SMS or WhatsApp (app/core/sms.py). Empty: nothing is sent and the screen says so.
    TWILIO_ACCOUNT_SID: str = ""
    TWILIO_AUTH_TOKEN: str = ""
    TWILIO_SMS_FROM_NUMBER: str = ""
    TWILIO_WHATSAPP_FROM: str = ""             # e.g. whatsapp:+1415...
    # Signed patient document links: absolute base URL patients reach HMS on
    # (e.g. https://hms.example.com) and how long a link stays valid.
    PUBLIC_BASE_URL: str | None = None
    DOCUMENT_LINK_TTL_HOURS: int = 168
    PUBLIC_DOCUMENT_RATE_LIMIT_PER_MINUTE: int = 30

    # Public (patient) and field API (A-08). Patient/field tokens are signed with
    # keys derived from SECRET_KEY for that purpose only, never the staff key.
    APPOINTMENT_HOLD_MINUTES: int = 5                  # A-11: a held slot is reserved this long
    REMINDER_DAY_BEFORE_LOCAL_TIME: str = "18:00"      # A-11: tenant-local time of the day-before reminder
    REMINDER_HOURS_BEFORE: int = 2                     # A-11: second reminder this many hours before
    NOTIFICATION_VARIABLES_RETENTION_DAYS: int = 30    # A-11: clear message variables after sent/failed
    MSG91_WEBHOOK_RATE_LIMIT_PER_MINUTE: int = 600   # per IP (A-10a); MSG91 sends reports in bursts
    BOOKING_LIMIT_PER_PHONE: int = 15                 # HMS-R047: holds, changes and new patients per hour
    BOOKING_LIMIT_PER_IP: int = 60                    # the same, per address (many phones share one on mobile networks)
    BOOKING_MAX_OPEN_PER_PHONE: int = 5               # appointments to come
    BOOKING_MAX_PATIENTS_PER_PHONE: int = 8           # beyond that, new patients register at the desk
    PUBLIC_RATE_LIMIT_PER_MINUTE: int = 120           # per IP, all /api/public/v1/{slug}/... routes
    PATIENT_ACCESS_TOKEN_MINUTES: int = 15
    PATIENT_REFRESH_TOKEN_DAYS: int = 30
    OTP_LENGTH: int = 6
    OTP_TTL_SECONDS: int = 300
    OTP_MAX_VERIFY_ATTEMPTS: int = 5                  # per code; then a new code is needed
    OTP_SEND_LIMIT_PER_PHONE: int = 3                 # per OTP_RATE_WINDOW_SECONDS
    OTP_SEND_LIMIT_PER_IP: int = 10
    OTP_VERIFY_LIMIT_PER_PHONE: int = 10              # failed + successful attempts; then locked out
    OTP_VERIFY_LIMIT_PER_IP: int = 30
    OTP_RATE_WINDOW_SECONDS: int = 900
    FIELD_ACCESS_TOKEN_MINUTES: int = 60
    FIELD_REFRESH_TOKEN_DAYS: int = 7
    FIELD_LOGIN_LIMIT_PER_USERNAME: int = 10          # per OTP_RATE_WINDOW_SECONDS
    FIELD_LOGIN_LIMIT_PER_IP: int = 30
    # Staff login lockout per account (A-45, S-1)
    LOGIN_MAX_FAILED_ATTEMPTS: int = 5
    LOGIN_FAILURE_WINDOW_SECONDS: int = 900
    LOGIN_LOCKOUT_SECONDS: int = 900

    # Local model that suggests patient-screen pictures from the notes (A-60), e.g. http://127.0.0.1:8190.
    # Empty = the feature is off. Only an address inside the hospital is accepted, because it receives clinical notes.
    PICTURE_MODEL_URL: str | None = None
    PICTURE_MODEL_TIMEOUT_SECONDS: float = 45.0

    # CORS
    ALLOWED_ORIGINS: List[str] = ["http://localhost:5173", "http://localhost:3000"]

    # Tenant-scoped provider integrations are stored encrypted and resolved by
    # tenant context rather than a single global credential set.
    INTEGRATION_MASTER_KEY_FILE: str | None = None
    INTEGRATION_MASTER_KEY: str | None = None
    INTEGRATION_MASTER_KEY_TEST_ONLY: bool = False

    @field_validator("PICTURE_MODEL_URL")
    @classmethod
    def _model_stays_in_the_hospital(cls, value: str | None) -> str | None:
        if not value:
            return None
        url = urlsplit(value)
        try:
            inside = url.hostname == "localhost" or ip_address(url.hostname or "").is_private
        except ValueError:
            inside = False
        if url.scheme not in ("http", "https") or not inside:
            raise ValueError("PICTURE_MODEL_URL must be localhost or a private IP address: it receives clinical notes")
        return value

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
    )


settings = Settings()

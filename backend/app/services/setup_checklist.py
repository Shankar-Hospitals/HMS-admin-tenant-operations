"""HMS-R029: is this hospital fully set up? One line per thing it needs, read from the live tables."""
import uuid

from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.public.tenant_feature import TenantFeature
from app.models.public.tenant_integration import TenantCommunicationRoute, TenantProviderConnection
from app.models.public.user import Tenant
from app.models.tenant.doctor import Doctor
from app.models.tenant.doctor_schedule import DoctorSchedule
from app.models.tenant.hospital_formulary import HospitalFormulary
from app.models.tenant.icd10_code import ICD10Code
from app.models.tenant.inventory_batch import InventoryBatch
from app.models.tenant.lab_test_master import LabTestMaster
from app.models.tenant.medicine_product import MedicineProduct
from app.models.tenant.notification import NotificationTemplate
from app.models.tenant.tariff import RatePlan, Service, ServicePrice
from app.services import hospital_settings
from app.services.consent import current_notice
from app.services.hospital_day import hospital_today
from app.services.notifications import TEMPLATE_KEYS, TemplateKey

READY, MISSING, NOT_USED = "ready", "missing", "not_used"


def _n(count: int, one: str, many: str | None = None) -> str:
    return f"{count:,} {one if count == 1 else many or one + 's'}"


def _names(names: list[str]) -> str:
    shown = ", ".join(names[:5])
    return f"{shown} and {len(names) - 5} more" if len(names) > 5 else shown


async def _count(session: AsyncSession, model, *where) -> int:
    return await session.scalar(select(func.count()).select_from(model).where(*where)) or 0


def _has_price(today):
    """The service has a price above zero today, in the general plan, for at least one location."""
    return exists().where(
        ServicePrice.service_id == Service.id, ServicePrice.rate_plan_id == RatePlan.id, RatePlan.is_default.is_(True),
        ServicePrice.price > 0, ServicePrice.effective_from <= today,
        or_(ServicePrice.effective_to.is_(None), ServicePrice.effective_to >= today))


async def _doctors(session, today):
    doctors = (await session.execute(select(Doctor.full_name, Doctor.registration_number)
                                     .where(Doctor.is_active.is_(True)).order_by(Doctor.full_name))).all()
    if not doctors:
        return MISSING, "No doctor has been added."
    lacking = [name for name, number in doctors if not (number or "").strip()]
    if lacking:
        return MISSING, f"No registration number, which prescriptions print: {_names(lacking)}."
    return READY, f"{_n(len(doctors), 'doctor')}."


async def _schedules(session, today):
    has_schedule = exists().where(DoctorSchedule.doctor_id == Doctor.id, DoctorSchedule.is_active.is_(True),
                                  or_(DoctorSchedule.effective_to.is_(None), DoctorSchedule.effective_to >= today))
    doctors = (await session.execute(select(Doctor.full_name, has_schedule).where(Doctor.is_active.is_(True))
                                     .order_by(Doctor.full_name))).all()
    lacking = [name for name, scheduled in doctors if not scheduled]
    if not doctors:
        return MISSING, "Add the doctors first."
    if lacking:
        return MISSING, f"No clinic hours: {_names(lacking)}."
    return READY, "Every doctor has clinic hours."


async def _tariffs(session, today):
    """The same source as the bill: the doctor's linked service, or the fee on the doctor where nothing is linked."""
    linked = exists().where(Service.doctor_id == Doctor.id)
    priced = exists().where(Service.doctor_id == Doctor.id, _has_price(today))
    doctors = (await session.execute(
        select(Doctor.full_name, or_(priced, and_(~linked, Doctor.consultation_fee > 0)))
        .where(Doctor.is_active.is_(True)).order_by(Doctor.full_name))).all()
    if not doctors:
        return MISSING, "Add the doctors first."
    lacking = [name for name, has_fee in doctors if not has_fee]
    if lacking:
        return MISSING, f"No consultation fee: {_names(lacking)}."
    others = list(await session.scalars(select(Service.name).where(
        Service.is_active.is_(True), Service.doctor_id.is_(None), Service.lab_test_id.is_(None), ~_has_price(today))
        .order_by(Service.name)))
    if others:
        return MISSING, f"No price today: {_names(others)}."
    return READY, "Every doctor has a consultation fee and every service a price."


async def _icd10(session, today):
    count = await _count(session, ICD10Code, ICD10Code.is_active.is_(True))
    return (READY, f"{_n(count, 'code')}.") if count else (MISSING, "Doctors cannot code a diagnosis: the list is empty.")


def _formulary_products(today):
    return (select(HospitalFormulary.medicine_product_id)
            .join(MedicineProduct, MedicineProduct.id == HospitalFormulary.medicine_product_id)
            .where(MedicineProduct.is_active.is_(True), HospitalFormulary.is_active.is_(True),
                   HospitalFormulary.is_approved.is_(True), HospitalFormulary.is_prescribable.is_(True),
                   or_(HospitalFormulary.effective_date.is_(None), HospitalFormulary.effective_date <= today),
                   or_(HospitalFormulary.expiry_date.is_(None), HospitalFormulary.expiry_date >= today)).distinct())


async def _formulary(session, today):
    count = await session.scalar(select(func.count()).select_from(_formulary_products(today).subquery())) or 0
    return ((READY, f"{_n(count, 'medicine')} approved for prescribing.") if count
            else (MISSING, "No medicine is approved for prescribing."))


async def _stock(session, today):
    in_stock = select(InventoryBatch.medicine_id).where(
        InventoryBatch.status == "ACTIVE", InventoryBatch.available_quantity > 0,
        or_(InventoryBatch.expiry_date.is_(None), InventoryBatch.expiry_date >= today))
    stocked = await session.scalar(select(func.count()).select_from(in_stock.distinct().subquery())) or 0
    if not stocked:
        return MISSING, "The pharmacy has no usable stock."
    products = _formulary_products(today).subquery()
    without = await session.scalar(select(func.count()).select_from(products).where(
        products.c.medicine_product_id.not_in(in_stock))) or 0
    note = f" {_n(without, 'approved medicine has', 'approved medicines have')} none." if without else ""
    return READY, f"{_n(stocked, 'medicine')} in stock.{note}"


async def _lab_tests(session, today):
    linked = exists().where(Service.lab_test_id == LabTestMaster.id)
    priced = exists().where(Service.lab_test_id == LabTestMaster.id, _has_price(today))
    tests = (await session.execute(
        select(LabTestMaster.name, or_(priced, and_(~linked, LabTestMaster.price > 0)))
        .where(LabTestMaster.is_active.is_(True)).order_by(LabTestMaster.name))).all()
    if not tests:
        return MISSING, "No lab test has been added."
    lacking = [name for name, has_price in tests if not has_price]
    if lacking:
        return MISSING, f"No price: {_names(lacking)}."
    return READY, f"{_n(len(tests), 'test')}, all with a price."


async def _notice(session, today):
    notice = await current_notice(session)
    if notice is None:
        return MISSING, "Patients are not asked for consent until a privacy notice is published."
    return READY, f"Version {notice.version} is published."


async def _live_connections(session, tenant_id: uuid.UUID, capability: str) -> list[TenantProviderConnection]:
    return list(await session.scalars(select(TenantProviderConnection).where(
        TenantProviderConnection.tenant_id == tenant_id, TenantProviderConnection.capability == capability,
        TenantProviderConnection.environment == "LIVE", TenantProviderConnection.status == "LIVE")))


async def sms_ready(session: AsyncSession, tenant_id: uuid.UUID) -> bool:
    """HMS-R047: sign-in codes can be sent: a live account is chosen for SMS."""
    live = {c.provider for c in await _live_connections(session, tenant_id, "communication")}
    return any(r.provider in live for r in await session.scalars(select(TenantCommunicationRoute).where(
        TenantCommunicationRoute.tenant_id == tenant_id, TenantCommunicationRoute.environment == "LIVE",
        func.lower(TenantCommunicationRoute.channel) == "sms")))


async def _messages(session, tenant_id: uuid.UUID):
    live = {c.provider for c in await _live_connections(session, tenant_id, "communication")}
    routes = [(r.channel.lower(), r.provider) for r in await session.scalars(
        select(TenantCommunicationRoute).where(TenantCommunicationRoute.tenant_id == tenant_id,
                                               TenantCommunicationRoute.environment == "LIVE"))
              if r.provider in live]
    if not routes:
        return MISSING, "No live SMS or WhatsApp account is chosen for patient messages."
    have = {t.template_key for t in await session.scalars(
        select(NotificationTemplate).where(NotificationTemplate.is_active.is_(True)))
        if (t.channel, t.provider) in routes}
    # The sign-in code is for the patient app only, and some vendors send it without a template.
    # The lab report message is sent only when the lab presses Send, which says so when the text is missing (HMS-R050).
    unused = {TemplateKey.OTP, TemplateKey.LAB_REPORT_READY}
    if not await hospital_settings.get_setting(session, hospital_settings.FEEDBACK_REQUESTS):
        unused.add(TemplateKey.FEEDBACK_REQUEST)
    lacking = [description for key, (description, _, _) in TEMPLATE_KEYS.items()
               if key not in unused and key not in have]
    if lacking:
        return MISSING, f"{_n(len(lacking), 'message has', 'messages have')} no template registered with the vendor."
    return READY, "Every message has a template at " + " and ".join(sorted({p for _, p in routes})) + "."


async def _payments(session, tenant_id: uuid.UUID):
    if any((c.public_configuration or {}).get("key_id") for c in await _live_connections(session, tenant_id, "payment")):
        return READY, "Online payments are live."
    return MISSING, "No live online payment account. Cash and card at the counter work without one."


# (key, feature that must be on, or None, check)
_TENANT_CHECKS = (
    ("doctors", None, _doctors), ("schedules", None, _schedules), ("tariffs", None, _tariffs), ("icd10", None, _icd10),
    ("formulary", "pharmacy", _formulary), ("stock", "pharmacy", _stock), ("lab_tests", "lab", _lab_tests),
    ("privacy_notice", None, _notice),
)
_PLATFORM_CHECKS = (("messages", "whatsapp_sms", _messages), ("payments", "razorpay", _payments))


async def checklist(session: AsyncSession, schema: str) -> list[dict]:
    today = await hospital_today(session)
    tenant_id = await session.scalar(select(Tenant.id).where(Tenant.schema_name == schema))
    features = set(await session.scalars(select(TenantFeature.feature).where(
        TenantFeature.tenant_id == tenant_id, TenantFeature.enabled.is_(True))))
    items = []
    for checks, argument in ((_TENANT_CHECKS, today), (_PLATFORM_CHECKS, tenant_id)):
        for key, feature, check in checks:
            state, detail = ((NOT_USED, "Switched off for this hospital.") if feature and feature not in features
                             else await check(session, argument))
            items.append({"key": key, "state": state, "detail": detail})
    return items

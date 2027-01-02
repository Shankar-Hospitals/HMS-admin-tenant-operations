from fastapi import APIRouter, Depends

from app.api.v1.admin import router as admin_router
from app.api.v1.appointments import router as appointments_router
from app.api.v1.auth import router as auth_router
from app.api.v1.billing import router as billing_router, webhook_router as billing_webhook_router
from app.api.v1.cash_shifts import router as cash_shifts_router
from app.api.v1.audit_logs import router as audit_logs_router
from app.api.v1.mis_reports import router as mis_reports_router
from app.api.v1.clinical_reports import router as clinical_reports_router
from app.api.v1.online_payments import router as online_payments_router
from app.api.v1.online_booking_settings import router as online_booking_settings_router
from app.api.v1.uhid_settings import router as uhid_settings_router
from app.api.v1.patient_clinical import allergies_router, follow_ups_router, settings_router
from app.api.v1.referrals import router as referrals_router
from app.api.v1.setup_checklist import router as setup_checklist_router
from app.api.v1.specialist_opinions import router as specialist_opinions_router
from app.api.v1.feedback import router as feedback_router
from app.api.v1.consultations import router as consultations_router
from app.api.v1.clinical_alerts import router as clinical_alerts_router
from app.api.v1.departments import router as departments_router
from app.api.v1.integrations import router as integrations_router, webhook_router as integrations_webhook_router
from app.api.v1.doctors import router as doctors_router
from app.api.v1.facilities import router as facilities_router
from app.api.v1.tariff import router as tariff_router
from app.api.v1.doctor_share import router as doctor_share_router
from app.api.v1.tally import router as tally_router
from app.api.v1.patient_packages import router as packages_router
from app.api.v1.doctor_schedules import router as doctor_schedules_router
from app.api.v1.disruptions import router as disruptions_router
from app.api.v1.lab import router as lab_router
from app.api.v1.lab_critical import router as lab_critical_router
from app.api.v1.nurse_departments import router as nurse_departments_router
from app.api.v1.nurse_roster import router as nurse_roster_router
from app.api.v1.notification_templates import router as notification_templates_router
from app.api.v1.notifications import router as notifications_router
from app.api.v1.patients import router as patients_router
from app.api.v1.pharmacy import router as pharmacy_router
from app.api.v1.pharmacy_retail import router as pharmacy_retail_router
from app.api.v1.pharmacy_dashboard import router as pharmacy_dashboard_router
from app.api.v1.prescriptions import router as prescriptions_router
from app.api.v1.quarantine import router as quarantine_router
from app.api.v1.p32 import recall_router, transfer_router
from app.api.v1.p33 import router as inventory_count_router
from app.api.v1.queue import router as queue_router
from app.api.v1.requisitions import router as requisitions_router
from app.api.v1.returns import router as returns_router
from app.api.v1.super_admin import router as super_admin_router
from app.api.v1.tenants import router as tenants_router
from app.api.v1.users import router as users_router
from app.api.v1.visits import router as visits_router
from app.api.v1.routing import router as routing_router
from app.api.v1.vitals import router as vitals_router
from app.api.v1.master_data import router as master_data_router
from app.api.v1.clinical_templates import router as clinical_templates_router
from app.api.v1.patient_pictures import router as patient_pictures_router
from app.api.v1.privacy import consents_router, notices_router
from app.api.v1.translations import router as translations_router
from app.api.v1.procedure_orders import router as procedure_orders_router
from app.api.v1.patient_merges import router as patient_merges_router
from app.api.v1.follow_up_recalls import router as follow_up_recalls_router
from app.api.v1.certificates import certificates_router, consent_router, templates_router as certificate_templates_router
from app.core.dependencies import require_tenant_user

api_router = APIRouter()

# Public / cross-tenant routes — no tenant guard
api_router.include_router(auth_router, prefix="/auth", tags=["auth"])
api_router.include_router(super_admin_router, prefix="/super", tags=["super-admin"])

# Tenant-scoped routes — super_admin is explicitly blocked at the backend
_tenant_guard = {"dependencies": [Depends(require_tenant_user)]}

api_router.include_router(admin_router, prefix="/admin", tags=["admin"], **_tenant_guard)
api_router.include_router(tenants_router, prefix="/tenants", tags=["tenants"], **_tenant_guard)
api_router.include_router(users_router, prefix="/users", tags=["users"], **_tenant_guard)
api_router.include_router(patients_router, prefix="/patients", tags=["patients"], **_tenant_guard)
api_router.include_router(consents_router, prefix="/patients", tags=["patients"], **_tenant_guard)  # A-48
api_router.include_router(notices_router, prefix="/privacy-notices", tags=["privacy"], **_tenant_guard)  # A-48
api_router.include_router(departments_router, prefix="/departments", tags=["departments"], **_tenant_guard)
api_router.include_router(doctors_router, prefix="/doctors", tags=["doctors"], **_tenant_guard)
api_router.include_router(doctor_schedules_router, prefix="/doctor-schedules", tags=["doctor-schedules"], **_tenant_guard)
api_router.include_router(integrations_router, prefix="/integrations", tags=["integrations"], **_tenant_guard)
api_router.include_router(integrations_webhook_router, prefix="/integrations", tags=["integrations"])
api_router.include_router(appointments_router, prefix="/appointments", tags=["appointments"], **_tenant_guard)
api_router.include_router(disruptions_router, prefix="/schedule-disruptions", tags=["schedule-disruptions"], **_tenant_guard)
api_router.include_router(queue_router, prefix="/queue", tags=["queue"], **_tenant_guard)
api_router.include_router(visits_router, prefix="/visits", tags=["visits"], **_tenant_guard)
api_router.include_router(routing_router, tags=["patient-routing"], **_tenant_guard)
api_router.include_router(vitals_router, prefix="/vitals", tags=["vitals"], **_tenant_guard)
api_router.include_router(master_data_router, prefix="/master-data", tags=["master-data"], **_tenant_guard)
api_router.include_router(consultations_router, prefix="/consultations", tags=["consultations"], **_tenant_guard)
api_router.include_router(clinical_alerts_router, prefix="/clinical-alerts", tags=["clinical-alerts"], **_tenant_guard)
api_router.include_router(prescriptions_router, prefix="/prescriptions", tags=["prescriptions"], **_tenant_guard)
api_router.include_router(clinical_templates_router, prefix="/clinical-templates", tags=["clinical-templates"], **_tenant_guard)  # A-28
api_router.include_router(patient_pictures_router, prefix="/patient-pictures", tags=["patient-pictures"], **_tenant_guard)  # A-59
api_router.include_router(notifications_router, prefix="/notifications", tags=["notifications"], **_tenant_guard)
api_router.include_router(notification_templates_router, prefix="/notification-templates", tags=["notifications"], **_tenant_guard)
api_router.include_router(facilities_router, prefix="/facilities", tags=["facilities"], **_tenant_guard)
api_router.include_router(tariff_router, prefix="/tariff", tags=["tariff"], **_tenant_guard)
api_router.include_router(doctor_share_router, prefix="/doctor-share", tags=["billing"], **_tenant_guard)  # A-32
api_router.include_router(tally_router, prefix="/tally", tags=["billing"], **_tenant_guard)  # A-33
api_router.include_router(packages_router, prefix="/patient-packages", tags=["billing"], **_tenant_guard)  # A-31
api_router.include_router(online_payments_router, prefix="/billing", tags=["billing"], **_tenant_guard)  # HMS-R047; before /billing/{id}
api_router.include_router(billing_router, prefix="/billing", tags=["billing"], **_tenant_guard)
api_router.include_router(billing_webhook_router, prefix="/billing", tags=["billing"])  # no guard — Razorpay webhook
api_router.include_router(cash_shifts_router, prefix="/cash-shifts", tags=["cash-shifts"], **_tenant_guard)  # A-16
api_router.include_router(audit_logs_router, prefix="/audit-logs", tags=["audit"], **_tenant_guard)  # HMS-R046
api_router.include_router(mis_reports_router, prefix="/reports/mis", tags=["mis-reports"], **_tenant_guard)  # A-20
api_router.include_router(clinical_reports_router, prefix="/reports/clinical", tags=["clinical-reports"], **_tenant_guard)  # A-54
api_router.include_router(allergies_router, prefix="/patient-allergies", tags=["patient-allergies"], **_tenant_guard)  # A-17
api_router.include_router(follow_ups_router, prefix="/follow-ups", tags=["follow-ups"], **_tenant_guard)  # A-17
api_router.include_router(settings_router, prefix="/settings", tags=["settings"], **_tenant_guard)  # A-17
api_router.include_router(setup_checklist_router, prefix="/setup-checklist", tags=["settings"], **_tenant_guard)  # HMS-R029
api_router.include_router(online_booking_settings_router, prefix="/settings", tags=["settings"], **_tenant_guard)  # HMS-R047
api_router.include_router(uhid_settings_router, prefix="/settings", tags=["settings"], **_tenant_guard)  # A-21
api_router.include_router(referrals_router, prefix="/referrals", tags=["referrals"], **_tenant_guard)  # A-18
api_router.include_router(specialist_opinions_router, prefix="/opinions", tags=["opinions"], **_tenant_guard)  # A-64
api_router.include_router(certificate_templates_router, prefix="/certificate-templates", tags=["certificates"], **_tenant_guard)  # A-27
api_router.include_router(certificates_router, prefix="/certificates", tags=["certificates"], **_tenant_guard)  # A-27
api_router.include_router(consent_router, prefix="/consent-forms", tags=["certificates"], **_tenant_guard)  # A-27
api_router.include_router(translations_router, prefix="/translations", tags=["translations"], **_tenant_guard)  # A-51
api_router.include_router(procedure_orders_router, prefix="/procedure-orders", tags=["procedures"], **_tenant_guard)  # A-29
api_router.include_router(patient_merges_router, prefix="/patient-merges", tags=["patients"], **_tenant_guard)  # A-52
api_router.include_router(follow_up_recalls_router, prefix="/follow-up-recalls", tags=["appointments"], **_tenant_guard)  # A-53
api_router.include_router(feedback_router, prefix="/feedback", tags=["feedback"], **_tenant_guard)
api_router.include_router(nurse_departments_router, prefix="/nurse-departments", tags=["nurse-departments"], **_tenant_guard)
api_router.include_router(nurse_roster_router, prefix="/nurse-roster", tags=["nurse-roster"], **_tenant_guard)
api_router.include_router(pharmacy_router, prefix="/pharmacy", tags=["pharmacy"], **_tenant_guard)
api_router.include_router(pharmacy_retail_router, prefix="/pharmacy/retail", tags=["pharmacy-retail"], **_tenant_guard)
api_router.include_router(pharmacy_dashboard_router, prefix="/pharmacy-dashboard", tags=["pharmacy-dashboard"], **_tenant_guard)
api_router.include_router(returns_router, prefix="/returns", tags=["returns"], **_tenant_guard)
api_router.include_router(quarantine_router, prefix="/pharmacy/quarantines", tags=["pharmacy-quarantine"], **_tenant_guard)
api_router.include_router(recall_router, prefix="/pharmacy/recalls", tags=["pharmacy-recall"], **_tenant_guard)
api_router.include_router(transfer_router, prefix="/pharmacy/transfers", tags=["pharmacy-transfer"], **_tenant_guard)
api_router.include_router(inventory_count_router, prefix="/pharmacy/inventory-counts", tags=["pharmacy-inventory-count"], **_tenant_guard)
api_router.include_router(lab_router, prefix="/lab", tags=["lab"], **_tenant_guard)
api_router.include_router(lab_critical_router, prefix="/lab", tags=["lab"], **_tenant_guard)  # HMS-R017
api_router.include_router(requisitions_router, prefix="/indents", tags=["indents"], **_tenant_guard)

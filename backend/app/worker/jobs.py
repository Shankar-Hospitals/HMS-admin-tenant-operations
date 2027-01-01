"""Periodic jobs run by the worker (A-04, A-05)."""
from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from app.services.appointment_holds import HOLD_EXPIRY_INTERVAL_SECONDS, HoldExpiryJob
from app.services.appointment_lifecycle import NO_SHOW_INTERVAL_SECONDS, AppointmentNoShowJob
from app.services.appointment_reminders import REMINDER_INTERVAL_SECONDS, AppointmentReminderJob
from app.services.prepayments import CHECK_INTERVAL_SECONDS, Prepayments
from app.services.feedback import INTERVAL_SECONDS as FEEDBACK_INTERVAL_SECONDS, FeedbackRequestJob
from app.services.routing_expiry_worker import EXPIRY_INTERVAL_SECONDS, expire_all_tenant_routes
from app.services.stock_hold_expiry import STOCK_HOLD_EXPIRY_INTERVAL_SECONDS, StockHoldExpiryJob
from app.worker.scheduler import PeriodicJob

if TYPE_CHECKING:
    from app.services.notification_delivery import NotificationDelivery

NOTIFICATION_FALLBACK_INTERVAL_SECONDS = 60
DEAD_NOTIFICATION_INTERVAL_SECONDS = 300
VARIABLES_RETENTION_INTERVAL_SECONDS = 3600


def default_jobs(delivery: Optional["NotificationDelivery"] = None,
                 session_factory=None) -> list[PeriodicJob]:
    if delivery is None:
        from app.services.notification_delivery import NotificationDelivery
        delivery = NotificationDelivery(session_factory=session_factory)
    return [
        # PF-1 patient-route step expiry; previously a loop in the API lifespan.
        # expire_all_tenant_routes iterates the active tenants itself.
        PeriodicJob(name="routing_expiry", interval_seconds=EXPIRY_INTERVAL_SECONDS, func=expire_all_tenant_routes),
        # A-05: SMS fallback for WhatsApp messages still undelivered after the delay.
        PeriodicJob(name="notification_fallback", interval_seconds=NOTIFICATION_FALLBACK_INTERVAL_SECONDS,
                    func=delivery.schedule_fallbacks, per_tenant=True),
        # A-10a: queued notifications whose send job died → failed.
        PeriodicJob(name="notification_dead_events", interval_seconds=DEAD_NOTIFICATION_INTERVAL_SECONDS,
                    func=delivery.fail_dead_notifications, per_tenant=True),
        # A-10: past-day unattended appointments → no_show.
        PeriodicJob(name="appointment_no_show", interval_seconds=NO_SHOW_INTERVAL_SECONDS,
                    func=AppointmentNoShowJob(session_factory=session_factory).run, per_tenant=True),
        # A-11: release expired holds, send reminders, clear old message variables (30 days).
        PeriodicJob(name="appointment_hold_expiry", interval_seconds=HOLD_EXPIRY_INTERVAL_SECONDS,
                    func=HoldExpiryJob(session_factory=session_factory).run, per_tenant=True),
        PeriodicJob(name="appointment_reminders", interval_seconds=REMINDER_INTERVAL_SECONDS,
                    func=AppointmentReminderJob(session_factory=session_factory).run, per_tenant=True),
        PeriodicJob(name="notification_variables_retention", interval_seconds=VARIABLES_RETENTION_INTERVAL_SECONDS,
                    func=delivery.clear_old_variables, per_tenant=True),
        # HMS-R015: stock held for a pharmacy order nobody finished goes back on the shelf.
        PeriodicJob(name="pharmacy_stock_hold_expiry", interval_seconds=STOCK_HOLD_EXPIRY_INTERVAL_SECONDS,
                    func=StockHoldExpiryJob(session_factory=session_factory).run, per_tenant=True),
        # HMS-R049: asks patients how the visit was, for hospitals that want it.
        PeriodicJob(name="feedback_requests", interval_seconds=FEEDBACK_INTERVAL_SECONDS,
                    func=FeedbackRequestJob(session_factory=session_factory).run, per_tenant=True),
        # HMS-R047: paid while booking, but no webhook said so.
        PeriodicJob(name="online_prepayment_check", interval_seconds=CHECK_INTERVAL_SECONDS,
                    func=Prepayments(session_factory=session_factory).check_orders, per_tenant=True),
    ]

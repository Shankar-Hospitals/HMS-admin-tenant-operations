"""Worker main loop (A-04)."""
from __future__ import annotations

import asyncio
import logging
from typing import Optional

from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.config import settings
from app.core.health import write_worker_heartbeat
from app.worker.jobs import default_jobs
from app.services import booking_cache
from app.services.notification_delivery import NotificationDelivery
from app.services.disruptions import DisruptionReplyHandler
from app.services.payment_refunds import OnlineRefunds
from app.services.prepayments import Prepayments
from app.services.patient_otp_delivery import PatientOtpDelivery
from app.services.picture_suggestions import PictureSuggester
from app.worker.outbox_consumer import HandlerRegistry, OutboxConsumer
from app.worker.scheduler import Scheduler

logger = logging.getLogger(__name__)


class Worker:
    def __init__(self, session_factory: Optional[async_sessionmaker] = None,
                 poll_interval_seconds: float = settings.WORKER_POLL_INTERVAL_SECONDS) -> None:
        if session_factory is None:
            from app.db.engine import AsyncSessionLocal
            session_factory = AsyncSessionLocal
        delivery = NotificationDelivery(session_factory=session_factory)
        registry = HandlerRegistry()
        delivery.register(registry)          # notification.requested / notification.sms_fallback (A-05)
        PatientOtpDelivery(session_factory=session_factory).register(registry)   # patient.otp_requested (A-08)
        DisruptionReplyHandler(session_factory=session_factory).register(registry)  # notification.reply_received (A-12)
        OnlineRefunds(session_factory=session_factory).register(registry)   # refund.requested (HMS-R044)
        booking_cache.register(registry)     # appointment and disruption events: free slots changed (HMS-R047)
        Prepayments(session_factory=session_factory).register(registry)     # money paid while booking goes back (HMS-R047)
        self.suggester = PictureSuggester(session_factory=session_factory)
        self.suggester.register(registry)    # picture.suggestion_requested (A-60)
        self.consumer = OutboxConsumer(session_factory=session_factory, registry=registry)
        self.scheduler = Scheduler(default_jobs(delivery, session_factory), session_factory=session_factory)
        self.poll_interval_seconds = poll_interval_seconds

    async def run_cycle(self) -> int:
        """Run due periodic jobs and one outbox batch per tenant; return events claimed."""
        await self.scheduler.run_due()
        return await self.consumer.run_once()

    async def run(self, stop_event: asyncio.Event) -> None:
        logger.info("HMS worker started")
        while not stop_event.is_set():
            await write_worker_heartbeat()   # read by /health/ready (A-40)
            claimed = 0
            try:
                claimed = await self.run_cycle()
            except Exception:
                logger.exception("worker cycle failed")
            if claimed:
                continue  # more work may be waiting; poll again straight away
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.poll_interval_seconds)
            except asyncio.TimeoutError:
                pass
        logger.info("HMS worker stopped")

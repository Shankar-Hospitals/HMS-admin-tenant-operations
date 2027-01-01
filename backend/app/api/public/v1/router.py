"""Router for ``/api/public/v1``. Every endpoint here is unauthenticated or uses
patient/link tokens, never staff JWTs, and must be rate limited.

* ``/documents/{token}`` — signed document links (A-05); tenant from the token.
* ``/{tenant_slug}/...`` — website and patient-app routes (A-08); tenant from the slug,
  per-IP limit in :func:`app.api.public.v1.deps.public_tenant`.
"""
from fastapi import APIRouter

from app.api.public.v1.booking import router as booking_router
from app.api.public.v1.documents import router as documents_router
from app.api.public.v1.feedback import router as feedback_router
from app.api.public.v1.patient_auth import me_router, router as patient_auth_router
from app.api.public.v1.privacy import router as privacy_router

public_router = APIRouter()
public_router.include_router(documents_router, tags=["public"])
public_router.include_router(patient_auth_router)
public_router.include_router(me_router)
public_router.include_router(privacy_router)   # A-48
public_router.include_router(feedback_router)  # HMS-R049
public_router.include_router(booking_router)   # HMS-R047 (A-24)

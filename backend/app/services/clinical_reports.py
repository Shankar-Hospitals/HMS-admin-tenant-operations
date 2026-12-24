"""A-54: clinical reports — top diagnoses, chronic-disease registers and NABH OPD quality indicators.

All read-only and within the tenant schema. Diagnoses are the *final* ICD-10 codes on completed consultations
(``consultations.diagnosis_icd10``, a JSON list of ``{"code", "description", ...}``). Periods are tenant-local days
converted to UTC by the caller. Merged duplicate records (A-52) are left out of the registers.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# ICD-10 blocks: E10-E14 diabetes mellitus; I10-I15 hypertensive diseases.
CHRONIC_CONDITIONS: dict[str, tuple[str, ...]] = {
    "diabetes": ("E10", "E11", "E12", "E13", "E14"),
    "hypertension": ("I10", "I11", "I12", "I13", "I15"),
}
RETURN_WINDOW_HOURS = 72
TOP_LIMIT_MAX = 100


def _filters(doctor_id: Optional[uuid.UUID], department_id: Optional[uuid.UUID],
             facility_id: Optional[uuid.UUID]) -> tuple[str, dict[str, Any]]:
    sql, params = "", {}
    if doctor_id is not None:
        sql += " AND v.doctor_id = :doctor_id"
        params["doctor_id"] = doctor_id
    if department_id is not None:
        sql += " AND v.department_id = :department_id"
        params["department_id"] = department_id
    if facility_id is not None:
        sql += " AND v.facility_id = :facility_id"
        params["facility_id"] = facility_id
    return sql, params


async def top_diagnoses(session: AsyncSession, *, start: datetime, end: datetime, limit: int = 20,
                        group_by: Optional[str] = None, doctor_id: Optional[uuid.UUID] = None,
                        department_id: Optional[uuid.UUID] = None,
                        facility_id: Optional[uuid.UUID] = None) -> dict[str, Any]:
    """Most frequent final diagnoses among consultations completed in the period. ``group_by``: ``department`` or
    ``doctor`` gives the top ``limit`` codes within each group."""
    extra, params = _filters(doctor_id, department_id, facility_id)
    group_col = {"department": "v.department_id", "doctor": "v.doctor_id"}.get(group_by or "", "NULL::uuid")
    group_name = {"department": "dep.name", "doctor": "doc.full_name"}.get(group_by or "", "NULL")
    sql = f"""
        WITH dx AS (
            SELECT {group_col} AS group_id, {group_name} AS group_name, c.id AS consultation_id,
                   v.patient_id, upper(trim(d->>'code')) AS code, d->>'description' AS description
            FROM consultations c
            JOIN visits v ON v.id = c.visit_id
            LEFT JOIN departments dep ON dep.id = v.department_id
            LEFT JOIN doctors doc ON doc.id = v.doctor_id
            CROSS JOIN LATERAL jsonb_array_elements(
                CASE WHEN jsonb_typeof(c.diagnosis_icd10) = 'array' THEN c.diagnosis_icd10 ELSE '[]'::jsonb END) d
            WHERE c.status = 'completed' AND c.completed_at >= :start AND c.completed_at < :end
              AND v.status <> 'CANCELLED' AND coalesce(trim(d->>'code'), '') <> '' {extra}
        ), counted AS (
            SELECT group_id, max(group_name) AS group_name, code, max(description) AS description,
                   count(DISTINCT consultation_id) AS consultations, count(DISTINCT patient_id) AS patients
            FROM dx GROUP BY group_id, code
        ), ranked AS (
            SELECT *, row_number() OVER (PARTITION BY group_id ORDER BY consultations DESC, code) AS rank FROM counted
        )
        SELECT group_id, group_name, code, description, consultations, patients, rank
        FROM ranked WHERE rank <= :limit ORDER BY group_name NULLS FIRST, group_id, rank
    """
    params.update(start=start, end=end, limit=max(1, min(limit, TOP_LIMIT_MAX)))
    rows = (await session.execute(text(sql), params)).mappings().all()
    total = await session.scalar(text(f"""
        SELECT count(*) FROM consultations c JOIN visits v ON v.id = c.visit_id
        WHERE c.status = 'completed' AND c.completed_at >= :start AND c.completed_at < :end
          AND v.status <> 'CANCELLED' {extra}"""), {k: v for k, v in params.items() if k != "limit"})
    return {"group_by": group_by, "completed_consultations": total or 0,
            "rows": [{**dict(r), "rank": int(r["rank"])} for r in rows]}


async def chronic_register(session: AsyncSession, *, condition: str, doctor_id: Optional[uuid.UUID] = None,
                           department_id: Optional[uuid.UUID] = None,
                           facility_id: Optional[uuid.UUID] = None) -> dict[str, Any]:
    """Every patient ever given a final diagnosis in the condition's ICD-10 block, with first and latest dates."""
    prefixes = CHRONIC_CONDITIONS[condition]
    extra, params = _filters(doctor_id, department_id, facility_id)
    sql = f"""
        WITH dx AS (
            SELECT v.patient_id, c.completed_at, upper(trim(d->>'code')) AS code, v.doctor_id
            FROM consultations c
            JOIN visits v ON v.id = c.visit_id
            CROSS JOIN LATERAL jsonb_array_elements(
                CASE WHEN jsonb_typeof(c.diagnosis_icd10) = 'array' THEN c.diagnosis_icd10 ELSE '[]'::jsonb END) d
            WHERE c.status = 'completed' AND v.status <> 'CANCELLED'
              AND left(upper(trim(d->>'code')), 3) = ANY(:prefixes) {extra}
        ), per_patient AS (
            SELECT patient_id, min(completed_at) AS first_diagnosed_at, max(completed_at) AS last_diagnosed_at,
                   count(*) AS diagnosed_visits, array_agg(DISTINCT code ORDER BY code) AS codes
            FROM dx GROUP BY patient_id
        )
        SELECT p.id AS patient_id, p.uhid, concat_ws(' ', p.first_name, p.last_name) AS patient_name, p.phone,
               pp.first_diagnosed_at, pp.last_diagnosed_at, pp.diagnosed_visits, pp.codes,
               (SELECT max(v2.created_at) FROM visits v2 WHERE v2.patient_id = p.id AND v2.status <> 'CANCELLED')
                   AS last_visit_at
        FROM per_patient pp JOIN patients p ON p.id = pp.patient_id
        WHERE p.is_active AND p.merged_into_id IS NULL
        ORDER BY pp.last_diagnosed_at DESC, p.uhid
    """
    params["prefixes"] = list(prefixes)
    rows = (await session.execute(text(sql), params)).mappings().all()
    return {"condition": condition, "icd10_blocks": list(prefixes), "patients": len(rows),
            "rows": [{**dict(r), "codes": list(r["codes"] or [])} for r in rows]}


def _minutes(stats: Any) -> dict[str, Any]:
    def m(v):
        return None if v is None else round(float(v) / 60, 1)
    return {"count": int(stats["n"] or 0), "mean_minutes": m(stats["mean"]), "median_minutes": m(stats["median"]),
            "p90_minutes": m(stats["p90"])}


async def opd_quality(session: AsyncSession, *, start: datetime, end: datetime,
                      doctor_id: Optional[uuid.UUID] = None, department_id: Optional[uuid.UUID] = None,
                      facility_id: Optional[uuid.UUID] = None) -> dict[str, Any]:
    """NABH OPD indicators for visits registered in the period.

    * Waiting time: arrival (``arrived_at``, else ``registered_at``, else ``created_at``) to consultation start.
    * Consultation time: consultation start to consultation completed.
    * Return within 72 hours: a visit whose patient had an earlier (non-cancelled) visit with a completed
      consultation in the 72 hours before it. Rate = such returns / visits in the period.
    Visits missing a timestamp are left out of that measure (the count says how many were measured)."""
    extra, params = _filters(doctor_id, department_id, facility_id)
    params.update(start=start, end=end, hours=RETURN_WINDOW_HOURS)
    base = f"""FROM visits v WHERE v.created_at >= :start AND v.created_at < :end
               AND v.status <> 'CANCELLED' {extra}"""

    def stats_sql(expr: str) -> str:
        return f"""SELECT count(x) AS n, avg(x) AS mean,
                          percentile_cont(0.5) WITHIN GROUP (ORDER BY x) AS median,
                          percentile_cont(0.9) WITHIN GROUP (ORDER BY x) AS p90
                   FROM (SELECT {expr} AS x {base}) s WHERE x IS NOT NULL AND x >= 0"""

    arrival = "coalesce(v.arrived_at, v.registered_at, v.created_at)"
    wait = (await session.execute(text(stats_sql(
        f"extract(epoch FROM v.consultation_started_at - {arrival})")), params)).mappings().one()
    consult = (await session.execute(text(stats_sql(
        "extract(epoch FROM v.consultation_completed_at - v.consultation_started_at)")), params)).mappings().one()
    visits = await session.scalar(text(f"SELECT count(*) {base}"), params) or 0
    returns = await session.scalar(text(f"""
        SELECT count(*) {base} AND EXISTS (
            SELECT 1 FROM visits p WHERE p.patient_id = v.patient_id AND p.id <> v.id AND p.status <> 'CANCELLED'
              AND p.consultation_completed_at IS NOT NULL
              AND p.consultation_completed_at < v.created_at
              AND p.consultation_completed_at >= v.created_at - make_interval(hours => :hours))"""), params) or 0
    return {
        "visits": int(visits),
        "waiting_time": _minutes(wait),
        "consultation_time": _minutes(consult),
        "return_within_72h": {"returns": int(returns), "visits": int(visits),
                              "rate_percent": round(100 * returns / visits, 1) if visits else None},
    }


__all__ = ["CHRONIC_CONDITIONS", "RETURN_WINDOW_HOURS", "chronic_register", "opd_quality", "top_diagnoses"]

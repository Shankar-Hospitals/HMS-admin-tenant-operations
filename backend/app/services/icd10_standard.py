"""HMS-R029: the standard diagnosis list every new hospital starts with.

``app/data/icd10_standard.csv`` holds the three and four character codes of ICD-10-CM, April 2026 edition (US National
Center for Health Statistics). WHO's own edition is licensed by WHO, so it is not copied here; at this length the codes agree for
most diagnoses. A hospital may import its own list over it.
"""
import csv
import re
from functools import lru_cache
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

LIST_FILE = Path(__file__).resolve().parents[1] / "data" / "icd10_standard.csv"
_SAFE_SCHEMA = re.compile(r"^[a-z0-9_]{1,63}$")


@lru_cache(maxsize=1)
def standard_codes() -> tuple[tuple[str, str], ...]:
    with LIST_FILE.open(encoding="utf-8", newline="") as f:
        return tuple((row["code"], row["description"]) for row in csv.DictReader(f))


async def load_standard_icd10(session: AsyncSession, schema: str) -> int:
    """Add the codes ``schema`` lacks and return how many. Never changes or reactivates a code. The caller commits."""
    if not _SAFE_SCHEMA.match(schema):
        raise ValueError(f"Invalid tenant schema name: {schema!r}")
    codes = standard_codes()
    result = await session.execute(text(
        f'INSERT INTO "{schema}".icd10_codes (id, code, description, is_active, created_at, updated_at)'
        " SELECT gen_random_uuid(), c, d, true, now(), now()"
        " FROM unnest(CAST(:codes AS text[]), CAST(:descriptions AS text[])) AS t(c, d)"
        " ON CONFLICT (code) DO NOTHING"),
        {"codes": [c for c, _ in codes], "descriptions": [d for _, d in codes]})
    return result.rowcount

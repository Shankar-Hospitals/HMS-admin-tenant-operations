"""A-41: repository and documentation hygiene."""
import os
import re
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from app.api.v1.users import MANAGEABLE_ROLES

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
RBAC_MATRIX = REPO / "docs" / "RBAC_MATRIX.md"

# Every role a user account can hold. MANAGEABLE_ROLES are created through Staff Users; doctors through
# /doctors/onboard; super_admin is platform-level.
ALL_ROLES = set(MANAGEABLE_ROLES) | {"doctor", "super_admin"}


def test_repo_root_has_no_test_or_debug_scripts():
    stray = sorted(p.name for p in REPO.iterdir()
                   if p.is_file() and p.suffix == ".py" and re.match(r"(test_|debug_)", p.name))
    assert stray == [], f"move tests to backend/tests/ or delete one-off scripts: {stray}"


def test_every_role_in_the_code_appears_in_the_rbac_matrix():
    text = RBAC_MATRIX.read_text()
    missing = sorted(role for role in ALL_ROLES if f"`{role}`" not in text)
    assert missing == [], f"docs/RBAC_MATRIX.md does not describe these roles: {missing}"


def test_deployment_doc_names_no_fixed_migration_revision():
    revisions = {rev.revision for rev in
                 ScriptDirectory.from_config(Config(str(BACKEND / "alembic.ini"))).walk_revisions()}
    text = (REPO / "docs" / "DEPLOYMENT.md").read_text()
    named = sorted(rev for rev in revisions if re.search(rf"(?<![\w.]){re.escape(rev)}(?![\w.])", text))
    assert named == [], f"docs/DEPLOYMENT.md hard-codes Alembic revisions: {named}"


def test_suite_provides_its_own_integration_master_key():
    """The suite must run with only TEST_DATABASE_URL set (no exported master key, no .env)."""
    assert os.environ.get("INTEGRATION_MASTER_KEY") or os.environ.get("INTEGRATION_MASTER_KEY_FILE")


def test_release_a_docs_give_no_fixed_expected_head():
    """Instructions take the head from `alembic heads`; dated evidence rows may still name old revisions."""
    instruction = re.compile(r"(sole (Alembic )?head|head is|schema reports|upgrades to|after verified|"
                             r"database target is[^`\n]*)\s*`\d{4}`")
    offenders = []
    for path in sorted((REPO / "docs").glob("RELEASE_A_*.md")):
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if instruction.search(line) and "2026-09-01" not in line and not line.startswith("| "):
                offenders.append(f"{path.name}:{number}: {line.strip()[:100]}")
    assert offenders == [], "\n".join(offenders)

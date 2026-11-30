"""The backend's test setup: a local Postgres built from the migrations, real sign-in tokens, and no real email.

Every test runs inside one database transaction that's rolled back when it ends, so tests never see each other's
rows and nothing needs cleaning up. The routes still commit and roll back as they do for real: each of their commits
only releases a SAVEPOINT inside that transaction.
"""
import os
import re
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from jwt.algorithms import ECAlgorithm
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import OperationalError

REPO_ROOT = Path(__file__).resolve().parents[2]

# the local database the tests own. Each run drops and rebuilds its schemas, so it must never be a real one
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "postgresql://localhost/care_index_test")
SUPABASE_URL = "http://supabase.test"
FRONTEND_URL = "http://frontend.test"

test_database = make_url(TEST_DATABASE_URL)
if (
    test_database.host not in ("localhost", "127.0.0.1", "::1")
    or not re.fullmatch(r"\w*test\w*", test_database.database or "")
):
    pytest.exit(
        f"Refusing to run: TEST_DATABASE_URL must be a local database with 'test' in its name, "
        f"since every run wipes it. Got host={test_database.host!r} database={test_database.database!r}",
        returncode=4,
    )

# backend/app/config.py reads these when it's first imported, so they're set before anything imports the app.
# load_dotenv never overrides a variable that's already set, so these win over backend/.env, and setting every one
# means nothing real (the Supabase database, the Resend key) can come in from it
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["SUPABASE_URL"] = SUPABASE_URL
os.environ["RESEND_API_KEY"] = "re_test_not_a_real_key"
os.environ["FRONTEND_URL"] = FRONTEND_URL

import resend  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from alembic.script import ScriptDirectory  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from resend.exceptions import ResendError  # noqa: E402
from sqlalchemy import insert, select  # noqa: E402

from backend.app import auth  # noqa: E402
from backend.app.auth import CurrentUser  # noqa: E402
from backend.app.db import SessionLocal, engine, get_db  # noqa: E402
from backend.app.main import app  # noqa: E402
from backend.app.models.allowed_email import AllowedEmail  # noqa: E402
from backend.app.models.app_user import AppUser  # noqa: E402
from backend.app.models.audit_log import AuditLog  # noqa: E402
from backend.app.services import invitation as invitation_service  # noqa: E402

# any fixed number works, as long as nothing else on the test database takes an advisory lock with it
RUN_LOCK_KEY = 20261129
# a whole run takes seconds, so a run still holding the lock after this long is stuck
RUN_LOCK_TIMEOUT_SECONDS = 300

# the one piece of Supabase's auth schema the migrations need: app_users.id references auth.users(id)
SUPABASE_AUTH_STUB = """
DROP SCHEMA IF EXISTS public CASCADE;
CREATE SCHEMA public;
DROP SCHEMA IF EXISTS auth CASCADE;
CREATE SCHEMA auth;
CREATE TABLE auth.users (id uuid PRIMARY KEY);
"""


def alembic_config() -> Config:
    # built without alembic.ini on purpose: env.py only runs logging.config.fileConfig when there's a file, and that
    # would switch off the app's loggers, which already exist by now. env.py takes the database from DATABASE_URL
    config = Config()
    config.set_main_option("script_location", str(REPO_ROOT / "alembic"))
    return config


def create_test_database_if_missing() -> None:
    server = create_engine(test_database.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with server.connect() as connection:
            exists = connection.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"), {"name": test_database.database}
            )
            if not exists:
                # the name was checked above to be letters, digits and underscores only
                connection.exec_driver_sql(f'CREATE DATABASE "{test_database.database}"')
    finally:
        server.dispose()


# once per run: an empty database, then every migration, so the tests always run on the schema the migrations build
@pytest.fixture(scope="session", autouse=True)
def migrated_database():
    try:
        create_test_database_if_missing()
    except OperationalError as error:
        pytest.exit(
            f"Can't reach the test database at {test_database.host}:{test_database.port or 5432}. "
            f"Start Postgres with: brew services start postgresql@17\n{error}",
            returncode=3,
        )

    # every checkout and worktree shares this database, and each run wipes it, so runs take turns: a second run waits
    # here until the first one ends, or gives up after a while rather than hang behind a run paused in a debugger.
    # Postgres drops the lock by itself if a run dies without unlocking
    lock = engine.connect().execution_options(isolation_level="AUTOCOMMIT")
    waiting_since = time.monotonic()
    while not lock.scalar(text("SELECT pg_try_advisory_lock(:key)"), {"key": RUN_LOCK_KEY}):
        if time.monotonic() - waiting_since > RUN_LOCK_TIMEOUT_SECONDS:
            lock.close()
            pytest.exit(
                f"Another test run has held the test database for over {RUN_LOCK_TIMEOUT_SECONDS // 60} minutes. "
                "Stop it (it may be paused in a debugger) and run again",
                returncode=5,
            )
        time.sleep(1)

    try:
        with engine.begin() as connection:
            connection.exec_driver_sql(SUPABASE_AUTH_STUB)
        command.upgrade(alembic_config(), "head")

        yield
    finally:
        lock.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": RUN_LOCK_KEY})
        lock.close()
        engine.dispose()


# the migrations in alembic/versions
@pytest.fixture(scope="session")
def migration_scripts() -> ScriptDirectory:
    return ScriptDirectory.from_config(alembic_config())


# one connection per test, inside a transaction that's rolled back at the end
@pytest.fixture
def connection(migrated_database):
    connection = engine.connect()
    transaction = connection.begin()
    yield connection
    transaction.rollback()
    connection.close()


# a session on the test's connection with the app's own settings (autoflush off). create_savepoint turns each
# commit() into releasing a SAVEPOINT and each rollback() into returning to one, so the transaction above survives
def session_on(connection):
    return SessionLocal(bind=connection, join_transaction_mode="create_savepoint")


# for setting up rows and checking what the routes saved. Call db.expire_all() before reading a row a request changed
@pytest.fixture
def db(connection):
    session = session_on(connection)
    yield session
    session.close()


# the app, with each request getting its own session on the test's connection, as it gets its own in production
@pytest.fixture
def client(connection):
    def get_test_db():
        session = session_on(connection)
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = get_test_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


# --- sign-in --------------------------------------------------------------------------------------------------------

# stands in for Supabase's signing key. The app fetches the public half the way it fetches Supabase's (a JWKS), and
# verifies tokens with its real code, so expiry, audience, issuer and algorithm are all checked as in production
SIGNING_KEY = ec.generate_private_key(ec.SECP256R1())
KEY_ID = "test-signing-key"
ISSUER = f"{SUPABASE_URL}/auth/v1"


@pytest.fixture(autouse=True)
def supabase_signing_keys(monkeypatch):
    public_jwk = ECAlgorithm.to_jwk(SIGNING_KEY.public_key(), as_dict=True)
    jwks = {"keys": [{**public_jwk, "kid": KEY_ID, "alg": "ES256", "use": "sig"}]}
    monkeypatch.setattr(auth.jwks_client, "fetch_data", lambda: jwks)


def sign_token(
    sub: uuid.UUID,
    email: str | None,
    *,
    full_name: str | None = None,
    expires_in: int = 3600,
    audience: str = "authenticated",
    issuer: str = ISSUER,
    key=SIGNING_KEY,
    algorithm: str = "ES256",
) -> str:
    now = int(time.time())
    payload = {"sub": str(sub), "aud": audience, "iss": issuer, "iat": now, "exp": now + expires_in}
    if email is not None:
        payload["email"] = email
    if full_name is not None:
        payload["user_metadata"] = {"full_name": full_name}
    return jwt.encode(payload, key, algorithm=algorithm, headers={"kid": KEY_ID})


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# someone with a Supabase sign-in record. headers signs a fresh, valid token for them
@dataclass(frozen=True)
class Person:
    id: uuid.UUID
    email: str

    @property
    def headers(self) -> dict[str, str]:
        return bearer(sign_token(self.id, self.email))


# headers_for(person, expires_in=-60) and the like: a token for them with one thing changed
@pytest.fixture
def headers_for():
    def make(person: Person, **changes) -> dict[str, str]:
        email = changes.pop("email", person.email)
        return bearer(sign_token(person.id, email, **changes))

    return make


# make_person("carol@example.com", member=False, signed_in_before=False) and the like.
# member: their email is on the Allowlist. signed_in_before: they already have an app_users row (an Admin or a
# Suspended person always does, since both are set on that row)
@pytest.fixture
def make_person(db):
    def make(
        email: str,
        *,
        member: bool = True,
        signed_in_before: bool = True,
        admin: bool = False,
        suspended: bool = False,
    ) -> Person:
        person = Person(id=uuid.uuid4(), email=email)
        db.execute(text("INSERT INTO auth.users (id) VALUES (:id)"), {"id": person.id})
        if member:
            db.add(AllowedEmail(email=email))
        if signed_in_before or admin or suspended:
            # a plain INSERT, as ensure_app_user does: adding an AppUser through the ORM makes SQLAlchemy look for
            # auth.users among the models, and it's Supabase's table, not one of ours
            db.execute(insert(AppUser).values(id=person.id, email=email, is_admin=admin, is_suspended=suspended))
        db.commit()
        return person

    return make


@pytest.fixture
def alice(make_person) -> Person:
    return make_person("alice@example.com")


@pytest.fixture
def bob(make_person) -> Person:
    return make_person("bob@example.com")


# --- email ----------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class SentEmail:
    to: str
    owner: CurrentUser
    access_level: str
    link: str

    @property
    def token(self) -> str:
        return self.link.split("#token=", 1)[1]


# every Invitation email the app tried to send. Autouse, so no test can reach Resend: send_invitation_email is
# replaced by a recorder, and Resend's own send by a tripwire, for any email code added later that bypasses it
@pytest.fixture(autouse=True)
def sent_emails(monkeypatch) -> list[SentEmail]:
    sent: list[SentEmail] = []

    def send_invitation_email(to, owner, access_level, link):
        sent.append(SentEmail(to, owner, access_level, link))
        return f"test-email-{len(sent)}"

    def send_through_resend(*args, **kwargs):
        raise AssertionError("A test tried to send an email through Resend. Record it in sent_emails instead")

    monkeypatch.setattr(invitation_service, "send_invitation_email", send_invitation_email)
    monkeypatch.setattr(resend.Emails, "send", send_through_resend)
    return sent


# Resend refuses every email, as it does with a bad key or past its rate limit
@pytest.fixture
def email_fails(monkeypatch):
    def send_invitation_email(to, owner, access_level, link):
        raise ResendError(
            code=429, error_type="rate_limit_exceeded", message="Too many requests", suggested_action="Retry later"
        )

    monkeypatch.setattr(invitation_service, "send_invitation_email", send_invitation_email)


# --- Audit Log ------------------------------------------------------------------------------------------------------

# the Audit Log's entries, oldest first
@pytest.fixture
def audit_log(db):
    def entries() -> list[AuditLog]:
        return list(db.scalars(select(AuditLog).order_by(AuditLog.id)))

    return entries

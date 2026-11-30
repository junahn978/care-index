from sqlalchemy import Column, Table, Uuid
from backend.app.models.base import Base

# Supabase's auth.users, where each Supabase sign-in record lives. Supabase creates and owns the real table: it's
# described here only so app_users.id's foreign key to it can be resolved. alembic/env.py skips the auth schema, so
# no migration ever creates or changes it
auth_users = Table(
    "users",
    Base.metadata,
    Column("id", Uuid, primary_key=True),
    schema="auth",
)

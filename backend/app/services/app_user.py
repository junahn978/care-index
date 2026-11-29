from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert
from backend.app.models.app_user import AppUser
from uuid import UUID


# the person's app_users row, or None if they don't have one yet, like on a first sign-in. It only reads
def get_app_user(db: Session, user_id: UUID) -> AppUser | None:
    return db.get(AppUser, user_id)


# adds the person's app_users row to the caller's transaction if it isn't there yet, without committing, so it's saved
# or rolled back together with whatever the caller saves alongside it.
# Two first requests can arrive together (e.g. two tabs), and both find no row. ON CONFLICT on the primary key lets
# the second insert do nothing instead of failing
def ensure_app_user(db: Session, user_id: UUID, email: str) -> None:
    statement = (
        insert(AppUser)
        .values(id=user_id, email=email)
        .on_conflict_do_nothing(index_elements=[AppUser.id])
    )
    db.execute(statement)


# get the caller's app_users row, creating it on their first request after signing in
def get_or_create_app_user(db: Session, user_id: UUID, email: str) -> AppUser:
    app_user = get_app_user(db, user_id)
    if app_user is not None:
        return app_user

    ensure_app_user(db, user_id, email)

    # committed here, on its own: GET routes never commit, and the row should exist
    # even if the route that follows fails and rolls back
    db.commit()

    return get_app_user(db, user_id)

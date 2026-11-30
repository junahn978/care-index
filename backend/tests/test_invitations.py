"""Invitations (ADR 0007): an Owner invites an email, the email gets a one-time link, and accepting it creates a
Delegation. Emails never reach Resend here: the sent_emails fixture records them instead."""
import pytest
from sqlalchemy import select, text

from backend.app.config import FRONTEND_URL
from backend.app.models.app_user import AppUser
from backend.app.models.delegation import Delegation
from backend.app.models.invitation import Invitation
from backend.app.services.invitation import hash_token


def invite(client, owner, email="carol@example.com", access_level="view_only"):
    return client.post("/invitations", json={"email": email, "access_level": access_level}, headers=owner.headers)


def accept(client, invitee, token):
    return client.post("/invitations/accept", json={"token": token}, headers=invitee.headers)


def stored(db, invitation_id) -> Invitation:
    db.expire_all()
    return db.get(Invitation, invitation_id)


# carol has a Supabase sign-in but isn't a Member and has never used the app: what an invitee usually looks like
@pytest.fixture
def carol(make_person):
    return make_person("carol@example.com", member=False, signed_in_before=False)


# --- Send -----------------------------------------------------------------------------------------------------------

def test_send_emails_the_link_once_and_stores_only_the_tokens_hash(client, db, alice, sent_emails, audit_log):
    response = invite(client, alice, "Carol@Example.com", "full_access")

    assert response.status_code == 201, response.text
    invitation = response.json()
    assert (invitation["invited_email"], invitation["status"]) == ("carol@example.com", "pending")
    [email] = sent_emails
    assert email.to == "carol@example.com"
    assert email.link.startswith(f"{FRONTEND_URL}/accept-invitation#token=")
    # the raw token is only ever in the email: not in the answer, the database or the Audit Log
    assert email.token not in response.text
    assert stored(db, invitation["id"]).token_hash == hash_token(email.token)
    whole_row = db.scalar(text("SELECT row_to_json(i)::text FROM invitations i WHERE id = :id"), {"id": invitation["id"]})
    assert email.token not in whole_row
    [entry] = audit_log()
    assert entry.action == "send_invitation"
    assert email.token not in str(entry.details)


def test_inviting_the_same_email_again_while_pending_is_refused(client, alice, sent_emails):
    invite(client, alice)

    again = invite(client, alice)

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "invitation_pending"
    assert len(sent_emails) == 1


def test_nobody_can_invite_themselves(client, alice, sent_emails):
    response = invite(client, alice, alice.email)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "cannot_invite_yourself"
    assert sent_emails == []


def test_inviting_someone_who_is_already_your_delegate_is_refused(client, db, alice, bob, carol, sent_emails):
    invite(client, alice)
    assert accept(client, carol, sent_emails[0].token).status_code == 200

    # even at another Access Level
    again = invite(client, alice, access_level="full_access")

    assert again.status_code == 409
    assert again.json()["detail"]["code"] == "already_a_delegate"
    assert len(sent_emails) == 1
    assert len(db.scalars(select(Invitation)).all()) == 1
    # being alice's Delegate doesn't stop anyone else inviting them
    assert invite(client, bob).status_code == 201


def test_when_the_email_fails_nothing_is_saved(client, db, alice, email_fails, audit_log):
    response = invite(client, alice)

    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "email_not_sent"
    assert db.scalars(select(Invitation)).all() == []
    assert audit_log() == []


# --- Cancel and Resend ----------------------------------------------------------------------------------------------

def test_only_the_owner_can_cancel_and_only_once(client, db, alice, bob, sent_emails):
    invitation = invite(client, alice).json()
    url = f"/invitations/{invitation['id']}/cancel"

    by_someone_else = client.post(url, headers=bob.headers)
    assert by_someone_else.status_code == 404
    assert stored(db, invitation["id"]).status == "pending"

    by_owner = client.post(url, headers=alice.headers)
    assert by_owner.status_code == 200
    assert by_owner.json()["status"] == "cancelled"

    twice = client.post(url, headers=alice.headers)
    assert twice.status_code == 409
    assert twice.json()["detail"]["code"] == "invitation_cancelled"
    # cancelling sends nothing
    assert len(sent_emails) == 1


def test_resend_emails_a_new_link_and_the_old_one_stops_working(client, alice, carol, sent_emails):
    invitation = invite(client, alice).json()

    response = client.post(f"/invitations/{invitation['id']}/resend", headers=alice.headers)

    assert response.status_code == 200
    first, second = sent_emails
    assert first.token != second.token
    assert accept(client, carol, first.token).status_code == 404
    assert accept(client, carol, second.token).status_code == 200


def test_a_resend_whose_email_fails_leaves_the_old_link_working(client, alice, carol, sent_emails, audit_log, request):
    invitation = invite(client, alice).json()
    [first] = sent_emails
    # Resend refuses every email from here on
    request.getfixturevalue("email_fails")

    response = client.post(f"/invitations/{invitation['id']}/resend", headers=alice.headers)

    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "email_not_sent"
    # the new token and its log entry were rolled back, so the old link is still the one that works
    assert [entry.action for entry in audit_log()] == ["send_invitation"]
    assert accept(client, carol, first.token).status_code == 200


# --- Accept ---------------------------------------------------------------------------------------------------------

def test_accepting_creates_the_delegation_and_a_first_time_invitees_app_users_row(
    client, db, alice, carol, sent_emails, audit_log
):
    invitation = invite(client, alice, access_level="full_access").json()

    response = accept(client, carol, sent_emails[0].token)

    assert response.status_code == 200, response.text
    assert response.json() == {"owner_email": alice.email, "access_level": "full_access"}
    assert stored(db, invitation["id"]).status == "accepted"
    assert db.get(AppUser, carol.id).email == carol.email
    [delegation] = db.scalars(select(Delegation)).all()
    assert (delegation.owner_id, delegation.delegate_id) == (alice.id, carol.id)
    assert (delegation.access_level, delegation.status) == ("full_access", "active")
    entry = audit_log()[-1]
    assert (entry.action, entry.actor_id) == ("accept_invitation", carol.id)


def test_accepting_doesnt_let_a_non_member_past_the_allowlist(client, alice, carol, sent_emails):
    invite(client, alice)
    assert accept(client, carol, sent_emails[0].token).status_code == 200

    # Accept signs people in without the Allowlist. Every other route still checks it
    response = client.get("/me", headers=carol.headers)

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "not_on_allowlist"


def test_an_invitation_to_another_email_cant_be_accepted_and_nothing_is_saved(
    client, db, alice, make_person, sent_emails
):
    invitation = invite(client, alice).json()
    dave = make_person("dave@example.com", member=False, signed_in_before=False)

    response = accept(client, dave, sent_emails[0].token)

    assert response.status_code == 404
    assert response.json() == {"detail": "Invalid or expired invitation"}
    assert stored(db, invitation["id"]).status == "pending"
    assert db.get(AppUser, dave.id) is None


def test_an_expired_invitation_cant_be_accepted_and_is_listed_as_expired(client, db, alice, carol, sent_emails):
    invitation = invite(client, alice).json()
    # its 7 days are up: expires_at is the database's now() or earlier
    db.execute(text("UPDATE invitations SET expires_at = now() - interval '1 second' WHERE id = :id"),
               {"id": invitation["id"]})
    db.commit()

    response = accept(client, carol, sent_emails[0].token)

    assert response.status_code == 404
    [listed] = client.get("/invitations", headers=alice.headers).json()
    assert listed["status"] == "expired"


def test_a_cancelled_invitation_cant_be_accepted(client, alice, carol, sent_emails):
    invitation = invite(client, alice).json()
    client.post(f"/invitations/{invitation['id']}/cancel", headers=alice.headers)

    assert accept(client, carol, sent_emails[0].token).status_code == 404


def test_an_invitation_can_be_accepted_only_once(client, db, alice, carol, sent_emails):
    invite(client, alice)

    first = accept(client, carol, sent_emails[0].token)
    second = accept(client, carol, sent_emails[0].token)

    assert first.status_code == 200
    assert second.status_code == 404
    assert len(db.scalars(select(Delegation)).all()) == 1


def test_a_suspended_owners_invitation_cant_be_accepted(client, db, alice, carol, sent_emails):
    invitation = invite(client, alice).json()
    db.execute(text("UPDATE app_users SET is_suspended = true WHERE id = :id"), {"id": alice.id})
    db.commit()

    response = accept(client, carol, sent_emails[0].token)

    assert response.status_code == 404
    assert stored(db, invitation["id"]).status == "pending"


def test_a_suspended_invitee_is_refused_and_nothing_is_saved(client, db, alice, make_person, sent_emails):
    erin = make_person("erin@example.com", member=False, suspended=True)
    invitation = invite(client, alice, erin.email).json()

    response = accept(client, erin, sent_emails[0].token)

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "account_suspended"
    assert stored(db, invitation["id"]).status == "pending"
    assert db.scalars(select(Delegation)).all() == []

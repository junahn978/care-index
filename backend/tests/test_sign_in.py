"""The sign-in check every route except Accept goes through (get_current_user in backend/app/auth.py), seen through
GET /me, the simplest route behind it."""
from cryptography.hazmat.primitives.asymmetric import ec

from backend.app.models.app_user import AppUser


def test_a_request_without_a_token_is_refused(client):
    response = client.get("/me")

    assert response.status_code == 401


def test_a_token_signed_with_another_key_is_refused(client, alice, headers_for):
    forged = headers_for(alice, key=ec.generate_private_key(ec.SECP256R1()))

    response = client.get("/me", headers=forged)

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid token"


def test_an_unsigned_token_is_refused(client, alice, headers_for):
    # alg "none" has no signature at all. Only ES256 is accepted
    response = client.get("/me", headers=headers_for(alice, key=None, algorithm="none"))

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid token"


def test_an_expired_token_is_refused(client, alice, headers_for):
    response = client.get("/me", headers=headers_for(alice, expires_in=-60))

    assert response.status_code == 401
    assert response.json()["detail"] == "Token expired"


def test_a_token_for_another_audience_or_issuer_is_refused(client, alice, headers_for):
    wrong_audience = client.get("/me", headers=headers_for(alice, audience="anon"))
    wrong_issuer = client.get("/me", headers=headers_for(alice, issuer="https://elsewhere.test/auth/v1"))

    assert wrong_audience.status_code == 401
    assert wrong_issuer.status_code == 401


def test_someone_not_on_the_allowlist_is_refused_and_gets_no_app_users_row(client, db, make_person):
    outsider = make_person("outsider@example.com", member=False, signed_in_before=False)

    response = client.get("/me", headers=outsider.headers)

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "not_on_allowlist"
    assert db.get(AppUser, outsider.id) is None


def test_a_members_first_request_creates_their_app_users_row(client, db, make_person, headers_for):
    newcomer = make_person("newcomer@example.com", signed_in_before=False)

    # the token's email is trimmed and lowercased before the Allowlist lookup and before it's stored
    response = client.get("/me", headers=headers_for(newcomer, email="  NewComer@Example.com "))

    assert response.status_code == 200
    assert response.json() == {"is_admin": False}
    db.expire_all()
    app_user = db.get(AppUser, newcomer.id)
    assert app_user is not None
    assert app_user.email == "newcomer@example.com"


def test_a_suspended_person_is_refused(client, make_person):
    suspended = make_person("suspended@example.com", suspended=True)

    response = client.get("/me", headers=suspended.headers)

    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "account_suspended"


def test_me_says_whether_the_caller_is_an_admin(client, alice, make_person):
    admin = make_person("admin@example.com", admin=True)

    assert client.get("/me", headers=admin.headers).json() == {"is_admin": True}
    assert client.get("/me", headers=alice.headers).json() == {"is_admin": False}

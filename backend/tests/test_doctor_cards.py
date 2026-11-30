"""Only a Doctor Card's Owner can reach it, and an Admin is no exception (ADR 0007; Delegates' access isn't built
yet). Every change is logged."""
from backend.app.models.doctor_card import DoctorCard

CARD = {
    "doctor_name": "Dr. Rivera",
    "specialty": "Cardiology",
    "street_address_1": "1 Main St",
    "city": "Springfield",
    "state_province": "IL",
    "country": "US",
}


def add_card(client, owner, **changes) -> dict:
    response = client.post("/doctor-card/", json={**CARD, **changes}, headers=owner.headers)
    assert response.status_code == 201, response.text
    return response.json()


def test_an_owner_can_add_read_and_list_their_cards(client, alice, audit_log):
    card = add_card(client, alice)

    assert card["user_id"] == str(alice.id)
    assert client.get(f"/doctor-card/{card['card_id']}", headers=alice.headers).json() == card
    assert client.get("/doctor-card/", headers=alice.headers).json() == [card]
    [entry] = audit_log()
    assert (entry.action, entry.actor_id, entry.card_id) == ("add_card", alice.id, card["card_id"])


def test_someone_elses_card_looks_the_same_as_a_missing_one(client, alice, bob):
    card = add_card(client, bob)
    missing_id = card["card_id"] + 1000

    someone_elses = client.get(f"/doctor-card/{card['card_id']}", headers=alice.headers)
    missing = client.get(f"/doctor-card/{missing_id}", headers=alice.headers)

    assert someone_elses.status_code == missing.status_code == 404
    assert someone_elses.json() == {"detail": f"card ID: {card['card_id']} not found"}
    assert missing.json() == {"detail": f"card ID: {missing_id} not found"}


def test_someone_elses_card_cant_be_edited_or_deleted(client, db, alice, bob, audit_log):
    card = add_card(client, bob)

    edit = client.patch(f"/doctor-card/{card['card_id']}", json={"specialty": "Dermatology"}, headers=alice.headers)
    delete = client.delete(f"/doctor-card/{card['card_id']}", headers=alice.headers)

    assert edit.status_code == delete.status_code == 404
    db.expire_all()
    assert db.get(DoctorCard, card["card_id"]).specialty == "Cardiology"
    assert [entry.action for entry in audit_log()] == ["add_card"]


def test_the_list_shows_only_the_callers_own_cards(client, alice, bob):
    alices = add_card(client, alice)
    add_card(client, bob, doctor_name="Dr. Okafor")

    listed = client.get("/doctor-card/", headers=alice.headers).json()

    assert [card["card_id"] for card in listed] == [alices["card_id"]]


def test_an_admin_cant_reach_another_members_cards(client, bob, make_person):
    admin = make_person("admin@example.com", admin=True)
    card = add_card(client, bob)

    assert client.get(f"/doctor-card/{card['card_id']}", headers=admin.headers).status_code == 404
    assert client.get("/doctor-card/", headers=admin.headers).json() == []


def test_an_edit_logs_which_fields_changed_but_never_their_values(client, alice, audit_log):
    card = add_card(client, alice)

    changed = client.patch(f"/doctor-card/{card['card_id']}", json={"specialty": "Neurology"}, headers=alice.headers)
    # the edit form sends every field, so a save that changes nothing logs nothing
    unchanged = client.patch(f"/doctor-card/{card['card_id']}", json={"specialty": "Neurology"}, headers=alice.headers)

    assert changed.status_code == unchanged.status_code == 200
    assert changed.json()["specialty"] == "Neurology"
    entries = audit_log()
    assert [entry.action for entry in entries] == ["add_card", "edit_card"]
    assert entries[1].details == {"fields": ["specialty"]}


def test_an_owner_can_delete_their_card(client, alice, audit_log):
    card = add_card(client, alice)

    response = client.delete(f"/doctor-card/{card['card_id']}", headers=alice.headers)

    assert response.status_code == 204
    assert client.get(f"/doctor-card/{card['card_id']}", headers=alice.headers).status_code == 404
    assert [entry.action for entry in audit_log()] == ["add_card", "delete_card"]

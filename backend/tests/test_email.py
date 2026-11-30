"""The Invitation email itself (send_invitation_email in backend/app/services/email.py): who it names, what it says,
and that its HTML is escaped. The other tests replace it with the sent_emails recorder, so these call it directly and
check what it hands Resend."""
import uuid

import pytest
import resend

from backend.app.auth import CurrentUser
from backend.app.services.email import send_invitation_email

LINK = "http://frontend.test/accept-invitation#token=abc123"


def owner(full_name: str | None) -> CurrentUser:
    return CurrentUser(
        id=uuid.uuid4(),
        email="alex@example.com",
        full_name=full_name,
        is_admin=False,
        is_suspended=False,
        is_allowlisted=True,
    )


# what send_invitation_email hands Resend, one dict per email, instead of sending it. Each test calls this itself, so
# it runs after the autouse sent_emails fixture has put its tripwire on resend.Emails.send, and replaces it
def catch_resend(monkeypatch) -> list[dict]:
    handed = []

    def send(params):
        handed.append(params)
        return {"id": f"resend-email-{len(handed)}"}

    monkeypatch.setattr(resend.Emails, "send", send)
    return handed


def test_the_email_goes_from_care_index_to_the_invitee_and_names_the_owner_by_name_and_email(monkeypatch):
    handed = catch_resend(monkeypatch)

    send_invitation_email("carol@example.com", owner("Alex Kim"), "view_only", LINK)

    [params] = handed
    # the sender ADR 0007 set, on the domain verified in Resend, which refuses email from any other
    assert params["from"] == "Care-Index <delegations@mail.careindexapp.com>"
    assert params["to"] == ["carol@example.com"]
    assert params["subject"] == "Alex Kim (alex@example.com) invited you to their Doctor Cards on Care-Index"
    assert params["html"].startswith("<p>Alex Kim (alex@example.com) invited you")
    assert params["text"].startswith("Alex Kim (alex@example.com) invited you")


def test_an_owner_without_a_name_is_named_by_their_email_alone(monkeypatch):
    handed = catch_resend(monkeypatch)

    send_invitation_email("carol@example.com", owner(None), "view_only", LINK)

    [params] = handed
    assert params["subject"] == "alex@example.com invited you to their Doctor Cards on Care-Index"
    assert params["html"].startswith("<p>alex@example.com invited you")
    assert params["text"].startswith("alex@example.com invited you")


@pytest.mark.parametrize(
    ("access_level", "says"),
    [
        ("view_only", "with View Only access, so you'll be able to see them."),
        ("full_access", "with Full Access, so you'll be able to see, add, edit, delete and restore them."),
    ],
    ids=["view_only", "full_access"],
)
def test_the_email_says_what_the_access_level_lets_the_delegate_do(monkeypatch, access_level, says):
    handed = catch_resend(monkeypatch)

    send_invitation_email("carol@example.com", owner("Alex Kim"), access_level, LINK)

    [params] = handed
    assert says in params["html"]
    assert says in params["text"]


def test_the_plain_text_body_has_the_whole_message_with_the_link_spelled_out(monkeypatch):
    handed = catch_resend(monkeypatch)

    send_invitation_email("carol@example.com", owner("Alex Kim"), "full_access", LINK)

    [params] = handed
    assert f'<a href="{LINK}">Accept the invitation</a>' in params["html"]
    # for mail apps that don't show HTML
    assert params["text"] == (
        "Alex Kim (alex@example.com) invited you to their Doctor Cards on Care-Index with Full Access, so you'll be "
        "able to see, add, edit, delete and restore them.\n"
        "\n"
        f"Accept the invitation: {LINK}\n"
        "\n"
        "To accept, sign in with carol@example.com. The link works once and expires in 7 days.\n"
        "\n"
        "If you weren't expecting this, you can ignore this email.\n"
    )


def test_nothing_the_owner_or_the_invitee_chose_can_add_html_to_the_email(monkeypatch):
    handed = catch_resend(monkeypatch)
    # an Owner can set their full name to anything, and an email address can hold & and '
    to = "o'neil&co@example.com"
    link = 'http://frontend.test/accept-invitation?from="email"&x=1#token=abc123'

    send_invitation_email(to, owner('Alex <b>"Kim"</b> & Co'), "view_only", link)

    [params] = handed
    html_body = params["html"]
    assert html_body.startswith("<p>Alex &lt;b&gt;&quot;Kim&quot;&lt;/b&gt; &amp; Co (alex@example.com) invited you")
    assert '<a href="http://frontend.test/accept-invitation?from=&quot;email&quot;&amp;x=1#token=abc123">' in html_body
    assert "sign in with o&#x27;neil&amp;co@example.com." in html_body
    assert "<b>" not in html_body
    # escaped only inside the HTML: the address, the subject and the plain text keep every character as it was
    assert params["to"] == [to]
    assert params["subject"].startswith('Alex <b>"Kim"</b> & Co (alex@example.com) invited you')
    assert params["text"].startswith('Alex <b>"Kim"</b> & Co (alex@example.com) invited you')
    assert f"Accept the invitation: {link}\n" in params["text"]
    assert f"sign in with {to}." in params["text"]

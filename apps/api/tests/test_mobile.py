from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select

from app import main
from app.accounting import UsageDelta, import_files, ingest
from app.auth import current_identity
from app.database import get_session
from app.models import AccountingSession, IpPool, Package, Subscriber


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'mobile.db'}", connect_args={"check_same_thread": False}
    )
    SQLModel.metadata.create_all(engine)
    monkeypatch.setattr(main, "sync_freeradius", lambda: None)
    monkeypatch.setattr(main, "refresh_radius_policy", lambda: None)
    with Session(engine) as session:
        session.add(
            Package(
                id=1,
                name="Test",
                advertised_down_mbps=5,
                advertised_up_mbps=5,
                provisioned_down_mbps=6,
                provisioned_up_mbps=6,
            )
        )
        session.add(
            IpPool(
                id=1, name="Test", kind="private", start_address="10.0.0.1", end_address="10.0.0.9"
            )
        )
        session.add(
            Subscriber(
                id=1,
                username="customer",
                display_name="Customer",
                package_id=1,
                framed_ip_address="10.0.0.1",
                ip_kind="private",
                password_ciphertext="unused",
            )
        )
        session.commit()

    def database():
        with Session(engine) as session:
            yield session

    main.app.dependency_overrides[get_session] = database
    client = TestClient(main.app)
    yield client, engine
    main.app.dependency_overrides.clear()
    engine.dispose()


def as_user(role, username="customer"):
    main.app.dependency_overrides[current_identity] = lambda: {
        "sub": username,
        "role": role,
        "name": username,
    }


def test_manage_wisp_administrators(isolated):
    from app.auth import create_token, verify_password
    from app.models import AppUser, Role
    from fastapi import HTTPException

    client, engine = isolated
    as_user("super_admin", "owner")
    body = {"username": "operator", "display_name": "Operator", "password": "Fixture-password-123!"}
    response = client.post("/api/admin/users", json=body)
    assert response.status_code == 201
    user_id = response.json()["id"]
    path = f"/api/admin/users/{user_id}"
    with Session(engine) as session:
        user = session.get(AppUser, user_id)
        token = create_token(user.username, user.role.value, user.display_name, user.password_hash)
        assert current_identity(session, token)["sub"] == "operator"
        session.add(AppUser(username="owner", display_name="Owner", role=Role.SUPER_ADMIN, password_hash="unused"))
        session.commit()
        owner_id = session.exec(select(AppUser).where(AppUser.username == "owner")).first().id
    for role in ("wisp_admin", "client"):
        as_user(role)
        assert client.patch(path, json={"enabled": False}).status_code == 403
        assert client.request("DELETE", path, json={"confirmation": "Delete"}).status_code == 403
    as_user("super_admin", "owner")
    assert client.patch(f"/api/admin/users/{owner_id}", json={"enabled": False}).status_code == 403
    assert client.request("DELETE", f"/api/admin/users/{owner_id}", json={"confirmation": "Delete"}).status_code == 403
    assert client.patch(path, json={"username": "owner"}).status_code == 409
    assert client.patch(path, json={"username": "   "}).status_code == 422
    assert client.patch(path, json={"enabled": None}).status_code == 422
    assert client.patch(path, json={"password": "short"}).status_code == 422
    assert client.patch(path, json={"password": "New-fixture-password-123!", "display_name": "Updated"}).status_code == 200
    with Session(engine) as session:
        user = session.get(AppUser, user_id)
        assert verify_password("New-fixture-password-123!", user.password_hash)
        with pytest.raises(HTTPException):
            current_identity(session, token)
        token = create_token(user.username, user.role.value, user.display_name, user.password_hash)
    assert client.patch(path, json={"enabled": False}).json()["enabled"] is False
    with Session(engine) as session:
        with pytest.raises(HTTPException):
            current_identity(session, token)
    assert client.patch(path, json={"enabled": True, "username": "renamed"}).json()["username"] == "renamed"
    assert client.request("DELETE", path, json={"confirmation": "delete"}).status_code == 400
    assert client.request("DELETE", path, json={"confirmation": "Delete"}).status_code == 204
    assert client.patch(path, json={"enabled": True}).status_code == 404


def test_customer_cannot_mutate_or_access_admin_routes(isolated):
    client, _ = isolated
    as_user("client")
    assert (
        client.request("DELETE", "/api/subscribers/1", json={"confirmation": "Delete"}).status_code
        == 403
    )
    assert client.post("/api/mobile/subscribers/1/reconnect").status_code == 403
    assert client.get("/api/mobile/backups").status_code == 403
    assert client.get("/api/subscribers").status_code == 403


def test_delete_requires_exact_confirmation_and_preserves_history(isolated):
    client, engine = isolated
    as_user("wisp_admin")
    with Session(engine) as session:
        session.add(AccountingSession(acct_session_id="old", username="customer"))
        session.commit()
    for word in ("", "delete", "DELETE", "yes"):
        assert (
            client.request("DELETE", "/api/subscribers/1", json={"confirmation": word}).status_code
            == 400
        )
    assert (
        client.request("DELETE", "/api/subscribers/1", json={"confirmation": "Delete"}).status_code
        == 204
    )
    with Session(engine) as session:
        assert session.get(Subscriber, 1) is None
        assert len(session.exec(select(AccountingSession)).all()) == 1


def test_usage_is_scoped_to_logged_in_customer(isolated):
    client, engine = isolated
    with Session(engine) as session:
        session.add(
            AccountingSession(
                acct_session_id="mine", username="customer", output_bytes=400, input_bytes=50
            )
        )
        session.add(
            AccountingSession(
                acct_session_id="other", username="other", output_bytes=9000, input_bytes=5000
            )
        )
        session.add(
            UsageDelta(
                event="mine",
                username="customer",
                sampled_at=datetime(2026, 11, 3, tzinfo=UTC),
                download_bytes=400,
                upload_bytes=50,
            )
        )
        session.commit()
    as_user("client")
    data = client.get("/api/mobile/usage").json()
    assert data["download_bytes"] == 400
    assert data["daily"] == [{"period": "2026-11-03", "download_bytes": 400, "upload_bytes": 50}]
    as_user("wisp_admin")
    assert client.get("/api/mobile/usage").status_code == 403


def test_detail_import_is_resumable_idempotent_and_handles_partial_records(isolated, tmp_path):
    _, engine = isolated
    folder = tmp_path / "accounting" / "10.0.0.2"
    folder.mkdir(parents=True)
    file = folder / "detail-20261103"
    record = (
        b'\tUser-Name = "customer"\n\tAcct-Session-Id = "123"\n'
        b"\tNAS-IP-Address = 10.0.0.2\n\tAcct-Output-Octets = 400\n"
        b"\tAcct-Input-Octets = 50\n\tTimestamp = 1793664000\n\n"
    )
    file.write_bytes(record[:-1])
    import_files(folder.parent, engine)
    with Session(engine) as session:
        assert not session.exec(select(AccountingSession)).all()
    file.write_bytes(record)
    import_files(folder.parent, engine)
    import_files(folder.parent, engine)
    with Session(engine) as session:
        assert len(session.exec(select(AccountingSession)).all()) == 1
        assert len(session.exec(select(UsageDelta)).all()) == 1
    with file.open("ab") as stream:
        stream.write(record + record)
    import_files(folder.parent, engine)
    with Session(engine) as session:
        assert len(session.exec(select(UsageDelta)).all()) == 1
    # A second NAS may reuse the same session id; it must not overwrite the first.
    with Session(engine) as session:
        ingest(
            {
                "User-Name": "customer",
                "Acct-Session-Id": "123",
                "NAS-IP-Address": "10.0.0.3",
                "Timestamp": "1793664001",
                "Acct-Output-Octets": "100",
            },
            session,
        )
        session.commit()
        assert len(session.exec(select(AccountingSession)).all()) == 2


def test_counter_deltas_do_not_double_count_duplicate_or_late_packets(isolated):
    _, engine = isolated
    base = {"User-Name": "customer", "Acct-Session-Id": "deltas", "NAS-IP-Address": "10.0.0.2"}
    with Session(engine) as session:
        for stamp, total in ((100, 50), (200, 90), (200, 90), (150, 75)):
            ingest({**base, "Timestamp": str(stamp), "Acct-Output-Octets": str(total)}, session)
            session.commit()
        assert sum(row.download_bytes for row in session.exec(select(UsageDelta)).all()) == 90


def test_disabled_or_deleted_customer_loses_existing_session(isolated):
    from app.auth import create_token
    from app.models import Status
    from fastapi import HTTPException

    _, engine = isolated
    token = create_token("customer", "client", "Customer")
    with Session(engine) as session:
        assert current_identity(session, token)["sub"] == "customer"
        customer = session.get(Subscriber, 1)
        customer.status = Status.DISABLED
        session.add(customer)
        session.commit()
        with pytest.raises(HTTPException) as error:
            current_identity(session, token)
        assert error.value.status_code == 401
        session.delete(customer)
        session.commit()
        with pytest.raises(HTTPException):
            current_identity(session, token)



def test_billing_is_scoped_and_pdf_ownership_is_checked(isolated, monkeypatch):
    from app import billing
    client, engine = isolated
    customer = {"id": 135, "companyName": "Fixture Customer", "currencyCode": "ZAR", "accountOutstanding": 25, "bankAccounts": ["PRIVATE"]}
    own = {"id": 7001, "clientId": 135, "number": "TEST-001", "status": 1, "total": 100, "amountToPay": 25, "currencyCode": "ZAR", "adminNotes": "PRIVATE"}
    calls = []
    def crm(path, parameters=None, pdf=False):
        calls.append(path)
        if path == "/clients/135": return customer
        if path == "/invoices":
            assert parameters["clientId"] == 135
            return [own, {**own, "id": 7002, "status": 0}, {**own, "id": 7003, "status": 4}]
        if path == "/invoices/7001": return own
        if path == "/invoices/7001/pdf": return b"%PDF-1.4 fixture"
        if path == "/invoices/9999": return {**own, "id": 9999, "clientId": 136}
        if path == "/invoices/7008": return own
        raise AssertionError(path)
    monkeypatch.setattr(billing, "crm_get", crm)
    with Session(engine) as session:
        user = session.get(Subscriber, 1)
        user.uisp_client_id = "135"; user.uisp_link_confirmed = True; user.system_suspended = True
        session.add(user); session.commit()
    as_user("client")
    response = client.get("/api/client/invoices?clientId=136")
    assert response.status_code == 200
    data = response.json()
    assert response.headers["Cache-Control"] == "private, no-store"
    assert data["system_suspended"] is True
    assert data["customer"]["id"] == 135
    assert [row["id"] for row in data["invoices"]] == [7001]
    assert "PRIVATE" not in response.text
    assert client.get("/api/client/invoices/7001/pdf").content.startswith(b"%PDF-")
    assert client.get("/api/client/invoices/9999/pdf").status_code == 404
    assert "/invoices/9999/pdf" not in calls
    assert client.get("/api/client/invoices/7008/pdf").status_code == 404
    assert "/invoices/7008/pdf" not in calls
    assert client.get("/api/subscribers/1/invoices").status_code == 403
    assert client.get("/api/uisp/clients").status_code == 403
    assert client.put("/api/subscribers/1/uisp-link", json={"client_id": 136}).status_code == 403
    assert client.patch("/api/subscribers/1/system-suspension", json={"suspended": False}).status_code == 403


def test_system_suspension_and_linking_never_apply_pppoe_policy(isolated, monkeypatch):
    from app import billing
    client, engine = isolated
    def forbidden(*args, **kwargs):
        raise AssertionError("Metadata-only change must not touch PPPoE or RADIUS")
    monkeypatch.setattr(main, "apply_pppoe_change", forbidden)
    monkeypatch.setattr(main, "refresh_radius_policy", forbidden)
    monkeypatch.setattr(main, "sync_freeradius", forbidden)
    monkeypatch.setattr(billing, "crm_get", lambda path, **kw: {"id": int(path.rsplit("/",1)[1]), "companyName": "Fixture"})
    as_user("wisp_admin")
    response = client.put("/api/subscribers/1/uisp-link", json={"client_id": 135})
    assert response.status_code == 200
    assert response.json()["uisp_link_confirmed"] is True
    assert response.json()["status"] == "active"
    response = client.patch("/api/subscribers/1/system-suspension", json={"suspended": True})
    assert response.status_code == 200
    assert response.json()["system_suspended"] is True
    assert response.json()["status"] == "active"
    assert response.json()["framed_ip_address"] == "10.0.0.1"
    # Legacy app metadata edits must also stop reconnecting subscribers.
    monkeypatch.setattr(main, "verified_client", billing.verified_client)
    assert client.patch("/api/subscribers/1", json={"uisp_client_id": "136", "uisp_link_confirmed": True}).status_code == 200
    assert client.patch("/api/subscribers/1/system-suspension", json={"suspended": False}).json()["status"] == "active"
    assert client.put("/api/subscribers/1/uisp-link", json={"client_id": None}).json()["uisp_link_confirmed"] is False
    as_user("client")
    assert client.get("/api/client/invoices").json()["linked"] is False


def test_billing_rejects_cross_customer_upstream_results(isolated, monkeypatch):
    from app import billing
    client, engine = isolated
    with Session(engine) as session:
        user = session.get(Subscriber, 1); user.uisp_client_id = "135"; user.uisp_link_confirmed = True
        session.add(user); session.commit()
    monkeypatch.setattr(billing, "crm_get", lambda path, parameters=None, **kw: {"id": 135} if path.startswith("/clients/") else [{"id": 1, "clientId": 136}])
    as_user("client")
    assert client.get("/api/client/invoices").status_code == 502


def test_system_suspension_keeps_customer_authentication(isolated):
    from app.auth import create_token
    client, engine = isolated
    with Session(engine) as session:
        user = session.get(Subscriber, 1); user.system_suspended = True
        session.add(user); session.commit()
        token = create_token(user.username, "client", user.display_name)
        assert current_identity(session, token)["sub"] == "customer"



def test_system_suspension_migration_preserves_existing_accounts(isolated, monkeypatch):
    from app import database
    _, engine = isolated
    with engine.begin() as connection:
        connection.exec_driver_sql("ALTER TABLE subscriber DROP COLUMN system_suspended")
    monkeypatch.setattr(database, "engine", engine)
    database.create_db()
    database.create_db()
    with Session(engine) as session:
        user = session.get(Subscriber, 1)
        assert user.username == "customer"
        assert user.status.value == "active"
        assert user.framed_ip_address == "10.0.0.1"
        assert user.password_ciphertext == "unused"
        assert user.system_suspended is False



def test_dashboard_uses_saved_crm_configuration(isolated, monkeypatch):
    client, _ = isolated
    as_user("super_admin")
    monkeypatch.setattr(main, "uisp_base_url", lambda: "https://crm.example/crm/api/v1.0")
    monkeypatch.setattr(main, "uisp_api_token", lambda: "fixture-read-key")
    assert client.get("/api/dashboard").json()["services"]["uisp"] == "configured"

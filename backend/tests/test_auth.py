from __future__ import annotations

import io
from collections.abc import Generator
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from backend.auth.constants import RoleCode
from backend.auth.models import Role
from backend.auth.security import hash_password
from backend.core.base import Base
from backend.core.bootstrap import seed_roles_and_permissions
from backend.core.database import get_db
from backend.main import create_application


@contextmanager
def portal_client() -> Generator[tuple[TestClient, Session], None, None]:
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    db = session_factory()
    seed_roles_and_permissions(db)

    def override_db() -> Generator[Session, None, None]:
        yield db

    app = create_application()
    app.dependency_overrides[get_db] = override_db
    with TestClient(app) as client:
        try:
            yield client, db
        finally:
            db.close()
            Base.metadata.drop_all(engine)


def _seed_user(db: Session, email: str, password: str, role: RoleCode) -> str:
    from backend.auth.models import User

    target_role = db.scalar(
        Role.__table__.select().where(Role.code == role.value)  # type: ignore[attr-defined]
    )
    role_obj = db.query(Role).filter(Role.code == role.value).first()
    user = User(
        email=email,
        full_name=email,
        password_hash=hash_password(password),
        is_active=True,
        roles=[role_obj],
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user.id


def test_login_logout_round_trip():
    with portal_client() as (client, db):
        _seed_user(db, "admin@example.com", "Sup3rSafe!9", RoleCode.ADMIN)
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "admin@example.com", "password": "Sup3rSafe!9"},
        )
        assert login.status_code == 200, login.text
        body = login.json()
        assert body["user"]["email"] == "admin@example.com"
        assert "documents:manage" in body["user"]["permissions"]
        assert "hr_csrf" in client.cookies
        assert "hr_access" in client.cookies

        # CSRF is required for state-changing requests
        no_csrf = client.post("/api/v1/auth/logout")
        assert no_csrf.status_code == 403

        csrf = client.cookies.get("hr_csrf")
        logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
        assert logout.status_code == 200


def test_login_with_bad_password():
    with portal_client() as (client, db):
        _seed_user(db, "admin@example.com", "Sup3rSafe!9", RoleCode.ADMIN)
        for _ in range(5):
            r = client.post(
                "/api/v1/auth/login",
                json={"email": "admin@example.com", "password": "wrong-password"},
            )
            assert r.status_code == 401
        # 5 failures triggers lockout, login with the *right* password now fails too
        r = client.post(
            "/api/v1/auth/login",
            json={"email": "admin@example.com", "password": "Sup3rSafe!9"},
        )
        assert r.status_code == 423


def test_employee_cannot_access_admin_routes():
    with portal_client() as (client, db):
        _seed_user(db, "user@example.com", "Sup3rSafe!9", RoleCode.EMPLOYEE)
        client.post(
            "/api/v1/auth/login",
            json={"email": "user@example.com", "password": "Sup3rSafe!9"},
        )
        r = client.get("/api/v1/documents")
        assert r.status_code == 403
        r = client.get("/api/v1/admin/dashboard/stats")
        assert r.status_code == 403


def test_anonymous_chat_works_but_returns_no_context_message():
    with portal_client() as (client, _):
        r = client.post("/api/v1/chat/query", json={"message": "what is the leave policy?"})
        assert r.status_code == 200
        body = r.json()
        assert body["fallback"] is True
        assert body["sources"] == []
        assert "policy documents" in body["answer"].lower()


def test_admin_can_upload_and_delete_document(monkeypatch):
    # Fake encoder + vector store so we don't need to load sentence-transformers in unit tests.
    monkeypatch.setattr(
        "backend.rag.vector_store.encode_texts",
        lambda texts: [[0.0] * 384 for _ in texts],
    )

    class _FakeStore:
        def __init__(self):
            self._next = 1
            self.items = {}

        def add(self, chunks):
            ids = []
            for chunk in chunks:
                ids.append(self._next)
                self.items[self._next] = chunk
                self._next += 1
            return ids

        def search(self, query, top_k=5):
            return []

        def delete(self, refs):
            for ref in refs:
                self.items.pop(int(ref), None)

        def reset(self):
            self.items.clear()
            self._next = 1

        def size(self):
            return len(self.items)

    fake = _FakeStore()
    monkeypatch.setattr("backend.rag.vector_store.get_vector_store", lambda: fake)
    monkeypatch.setattr("backend.modules.documents.router.get_vector_store", lambda: fake)

    with portal_client() as (client, db):
        _seed_user(db, "admin@example.com", "Sup3rSafe!9", RoleCode.ADMIN)
        client.post(
            "/api/v1/auth/login",
            json={"email": "admin@example.com", "password": "Sup3rSafe!9"},
        )
        csrf = client.cookies.get("hr_csrf")

        payload = b"This is a sample policy document.\nClause 1: All employees must follow policy."
        files = {"files": ("policy.txt", io.BytesIO(payload), "text/plain")}
        upload = client.post(
            "/api/v1/documents",
            files=files,
            headers={"X-CSRF-Token": csrf},
        )
        assert upload.status_code == 201, upload.text
        doc = upload.json()[0]
        assert doc["status"] == "INDEXED"
        assert doc["chunk_count"] >= 1

        listing = client.get("/api/v1/documents")
        assert listing.status_code == 200
        assert listing.json()["total"] == 1

        download = client.get(f"/api/v1/documents/{doc['id']}/download")
        assert download.status_code == 200
        assert download.content == payload

        # Duplicate upload should 409
        files = {"files": ("policy.txt", io.BytesIO(payload), "text/plain")}
        dup = client.post(
            "/api/v1/documents",
            files=files,
            headers={"X-CSRF-Token": csrf},
        )
        assert dup.status_code == 409

        delete = client.delete(
            f"/api/v1/documents/{doc['id']}",
            headers={"X-CSRF-Token": csrf},
        )
        assert delete.status_code == 204
        assert client.get("/api/v1/documents").json()["total"] == 0


def test_password_reset_flow():
    with portal_client() as (client, db):
        _seed_user(db, "admin@example.com", "Sup3rSafe!9", RoleCode.ADMIN)
        r = client.post("/api/v1/auth/forgot-password", json={"email": "admin@example.com"})
        assert r.status_code == 200
        token = r.json()["debug_token"]
        assert token

        reset = client.post(
            "/api/v1/auth/reset-password",
            json={"token": token, "new_password": "Renewed!Passw0rd"},
        )
        assert reset.status_code == 200

        login_old = client.post(
            "/api/v1/auth/login",
            json={"email": "admin@example.com", "password": "Sup3rSafe!9"},
        )
        assert login_old.status_code == 401
        login_new = client.post(
            "/api/v1/auth/login",
            json={"email": "admin@example.com", "password": "Renewed!Passw0rd"},
        )
        assert login_new.status_code == 200

"""Writes need a login, and live jobs cannot be rewound. Never touches a real database."""
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import Depends, FastAPI, HTTPException, UploadFile
from fastapi.testclient import TestClient

from backend.database import get_db
from backend.models.document import ShipmentDocument
from backend.models.shipment_status import ShipmentStatus
from backend.routers import (
    auth, client, enquiry, finance, invoice, overhead, payee, pdf, pricing, quote,
    shipping_line, tracking, zoho,
)
from backend.routers.auth import (
    PUBLIC_WRITE_PATHS, WRITE_METHODS, create_access_token, require_login_for_writes,
)
from backend.services import document_service, quote_service, status_service
from backend.services.enquiry_service import (
    allowed_enquiry_form_changes, stage_change_block_reason,
)

ROUTERS = [
    (auth, "/api/auth"), (client, "/api/client"), (enquiry, "/api/enquiry"),
    (finance, "/api"), (invoice, "/api"), (overhead, "/api/overheads"),
    (payee, "/api/payees"), (pdf, "/api"), (pricing, "/api/pricing"), (quote, "/api"),
    (shipping_line, "/api/shipping-lines"), (tracking, "/api"), (zoho, "/api"),
]


def write_routes():
    return [
        (method, prefix + route.path)
        for module, prefix in ROUTERS
        for route in module.router.routes
        for method in sorted(route.methods & WRITE_METHODS)
        if prefix + route.path not in PUBLIC_WRITE_PATHS
    ]


@pytest.fixture
def db():
    session = MagicMock()
    session.query.return_value.filter.return_value.first.return_value = None
    return session


@pytest.fixture
def http(db):
    app = FastAPI(dependencies=[Depends(require_login_for_writes)])
    for module, prefix in ROUTERS:
        app.include_router(module.router, prefix=prefix)

    @app.post("/api/brand-new")
    def brand_new():
        return {"ok": True}

    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


class TestWritesNeedLogin:
    def test_routes_were_found(self):
        assert len(write_routes()) > 40

    @pytest.mark.parametrize("method,path", write_routes())
    def test_refused_without_token(self, http, db, method, path):
        url = path.replace("{enquiry_number:path}", "X")
        while "{" in url:
            url = url[: url.index("{")] + "1" + url[url.index("}") + 1 :]
        assert http.request(method, url).status_code == 401
        db.commit.assert_not_called()
        db.delete.assert_not_called()

    def test_new_endpoint_is_covered_without_opting_in(self, http):
        assert http.post("/api/brand-new").status_code == 401

    def test_bad_token_is_refused(self, http):
        res = http.post("/api/brand-new", headers={"Authorization": "Bearer nonsense"})
        assert res.status_code == 401

    def test_signed_in_user_passes(self, http, db):
        db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(username="Sales")
        token = create_access_token({"sub": "Sales"})
        res = http.post("/api/brand-new", headers={"Authorization": f"Bearer {token}"})
        assert res.status_code == 200

    def test_login_itself_needs_no_token(self, http):
        res = http.post("/api/auth/login-json", json={"username": "a", "password": "b"})
        assert res.json()["detail"] == "Incorrect username or password"

    def test_real_app_uses_the_guard(self):
        main = Path(__file__).resolve().parents[1] / "main.py"  # importing it would migrate the DB
        assert "dependencies=[Depends(require_login_for_writes)]" in main.read_text()


class TestLiveJobs:
    def test_sale_form_cannot_rewind_or_repoint_a_live_job(self):
        data = {"stage": 2, "client_name": "Other", "origin": "X", "remarks": "ok", "container_count": 2}
        assert allowed_enquiry_form_changes(3, data) == {"remarks": "ok", "container_count": 2}

    def test_sale_form_cannot_skip_quote_confirmation(self):
        assert allowed_enquiry_form_changes(2, {"stage": 3, "origin": "X"}) == {"origin": "X"}

    def test_early_job_saves_normally(self):
        data = {"stage": 2, "client_name": "Acme"}
        assert allowed_enquiry_form_changes(1, data) == data

    def test_stage_moves(self):
        assert stage_change_block_reason(3, 2)
        assert stage_change_block_reason(3, 3) is None
        assert stage_change_block_reason(2, 3) is None
        assert stage_change_block_reason(2, 1) is None


class TestMilestones:
    @pytest.mark.parametrize("sent,kept", [
        (None, True), ("", True), ({}, True), ({"checked": False}, False),
    ])
    def test_only_an_explicit_untick_clears(self, monkeypatch, sent, kept):
        monkeypatch.setattr(quote_service, "enquiry_has_accepted_quote", lambda *a: True)
        row = ShipmentStatus(enquiry_id=1, stuffing_done="set")
        db = MagicMock()
        first = db.query.return_value.filter.return_value.first
        first.side_effect = [row, None]
        status_service.update_shipment_status(db, 1, {"stuffing_done": sent})
        assert (row.stuffing_done is not None) is kept


class TestReplacingAnInvoiceFile:
    def _replace(self, monkeypatch, tmp_path, content):
        (tmp_path / "old.pdf").write_bytes(b"original")
        monkeypatch.setattr(document_service, "UPLOAD_DIR", str(tmp_path))
        doc = ShipmentDocument(id=1, document_type="additionalInvoice", file_path="old.pdf")
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = doc
        upload = UploadFile(file=io.BytesIO(content), filename="new.pdf")
        document_service.update_additional_invoice_document(db, 1, {}, file=upload)
        return doc

    def test_rejected_upload_keeps_the_original(self, monkeypatch, tmp_path):
        with pytest.raises(HTTPException):
            self._replace(monkeypatch, tmp_path, b"x" * (2 * 1024 * 1024 + 1))
        assert (tmp_path / "old.pdf").read_bytes() == b"original"

    def test_accepted_upload_replaces_it(self, monkeypatch, tmp_path):
        doc = self._replace(monkeypatch, tmp_path, b"new")
        assert (tmp_path / doc.file_path).read_bytes() == b"new"
        assert not (tmp_path / "old.pdf").exists()

    def test_empty_metadata_does_not_wipe_charges(self, monkeypatch, tmp_path):
        monkeypatch.setattr(document_service, "UPLOAD_DIR", str(tmp_path))
        charges = {"amount": 1500, "charges": [{"charge_details": "THC", "amount": 1500}]}
        doc = ShipmentDocument(id=1, document_type="additionalInvoice", metadata_info=charges)
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = doc
        document_service.update_additional_invoice_document(db, 1, {})
        assert doc.metadata_info == charges


class TestCors:
    def test_default_is_not_any_site(self):
        text = (Path(__file__).resolve().parents[1] / "config.py").read_text()
        assert 'or "*"' not in text
        assert "_DEFAULT_CORS_ORIGINS" in text


class TestConfigJs:
    def test_auth_fetch_file_exists(self):
        root = Path(__file__).resolve().parents[2]
        assert (root / "frontend" / "js" / "auth-fetch.js").is_file()
        main = (root / "backend" / "main.py").read_text()
        assert "auth-fetch.js" in main
        assert "OSError" in main

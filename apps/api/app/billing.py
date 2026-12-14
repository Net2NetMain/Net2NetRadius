"""Read-only UISP CRM billing and non-disruptive account metadata controls."""
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlmodel import select

from .database import SessionDep
from .models import Role, Subscriber, SubscriberRead
from .platform_config import uisp_api_token, uisp_base_url


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise HTTPException(502, "CRM redirected the request; check the configured API address")


def crm_get(path: str, parameters: dict | None = None, pdf: bool = False):
    base, key = uisp_base_url().rstrip("/"), uisp_api_token()
    if not base or not key:
        raise HTTPException(503, "UISP CRM is not configured. Ask your WISP administrator to connect it in Settings.")
    parsed = urlsplit(base)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password:
        raise HTTPException(503, "The configured CRM API address is invalid")
    url = base + path + (("?" + urlencode(parameters)) if parameters else "")
    request = Request(url, headers={"X-Auth-App-Key": key, "Accept": "application/pdf" if pdf else "application/json"})
    try:
        with build_opener(NoRedirect).open(request, timeout=12) as response:
            data = response.read(20_000_001)
        if len(data) > 20_000_000:
            raise HTTPException(502, "CRM response is too large")
        if pdf:
            if not data.startswith(b"%PDF-"):
                raise HTTPException(502, "CRM did not return a valid invoice PDF")
            return data
        return json.loads(data)
    except HTTPError as exc:
        if exc.code == 404:
            raise HTTPException(404, "The linked CRM customer or invoice was not found") from None
        if exc.code in (401, 403):
            raise HTTPException(503, "CRM refused the configured API key. Ask your WISP administrator to check it.") from None
        raise HTTPException(502, "CRM could not complete the request") from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise HTTPException(503, "CRM is temporarily unavailable. Please try again later.") from None


def client_name(client: dict) -> str:
    return str(client.get("companyName") or " ".join(str(client.get(k) or "") for k in ("firstName", "lastName")).strip() or client.get("userIdent") or "CRM customer")


def client_choice(client: dict) -> dict:
    return {"id": client["id"], "name": client_name(client), "reference": client.get("userIdent") or client.get("username") or ""}


def verified_client(client_id: str | int) -> dict:
    try:
        numeric = int(client_id)
        if numeric <= 0 or str(numeric) != str(client_id):
            raise ValueError
    except (ValueError, TypeError):
        raise HTTPException(409, "The saved CRM link is not a valid customer ID. Ask an administrator to relink it.") from None
    client = crm_get(f"/clients/{numeric}")
    if not isinstance(client, dict) or str(client.get("id")) != str(numeric):
        raise HTTPException(502, "CRM returned an unexpected customer")
    return client


def linked_customer(subscriber: Subscriber) -> dict:
    if not subscriber.uisp_link_confirmed or not subscriber.uisp_client_id:
        raise HTTPException(409, "Your PPPoE account is not linked to a CRM customer yet. Ask your WISP administrator to link it.")
    return verified_client(subscriber.uisp_client_id)


def invoice_summary(invoice: dict) -> dict:
    status = invoice.get("status")
    return {
        "id": invoice["id"], "number": invoice.get("number") or str(invoice["id"]),
        "status": {1: "Unpaid", 2: "Partially paid", 3: "Paid"}.get(status, "Issued"),
        "currency": invoice.get("currencyCode") or "", "total": invoice.get("total", 0),
        "amount_due": invoice.get("amountToPay", 0), "issued_at": invoice.get("createdDate"),
        "due_at": invoice.get("dueDate"),
    }


def invoices_for(subscriber: Subscriber) -> dict:
    if not subscriber.uisp_link_confirmed or not subscriber.uisp_client_id:
        return {"linked": False, "invoices": [], "system_suspended": subscriber.system_suspended,
                "message": "Your WISP must confirm your CRM customer link before invoices can be shown."}
    client = linked_customer(subscriber)
    rows = crm_get("/invoices", {"clientId": client["id"], "limit": 500, "order": "createdDate", "direction": "DESC"})
    if not isinstance(rows, list) or any(not isinstance(row, dict) or str(row.get("clientId")) != str(client["id"]) for row in rows):
        raise HTTPException(502, "CRM returned invoices outside the confirmed customer link")
    issued = [invoice_summary(row) for row in rows if row.get("status") in (1, 2, 3)]
    return {"linked": True, "customer": client_choice(client), "currency": client.get("currencyCode") or "",
            "outstanding": client.get("accountOutstanding", 0), "system_suspended": subscriber.system_suspended,
            "invoices": issued, "message": "Invoice information is supplied by your WISP billing system."}


def invoice_pdf(subscriber: Subscriber, invoice_id: int) -> Response:
    client = linked_customer(subscriber)
    invoice = crm_get(f"/invoices/{invoice_id}")
    if not isinstance(invoice, dict) or str(invoice.get("id")) != str(invoice_id) or str(invoice.get("clientId")) != str(client["id"]) or invoice.get("status") not in (1, 2, 3):
        raise HTTPException(404, "Invoice not found for this account")
    content = crm_get(f"/invoices/{invoice_id}/pdf", pdf=True)
    return Response(content, media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="invoice-{invoice_id}.pdf"', "Cache-Control": "private, no-store"})


class CustomerLink(BaseModel):
    client_id: int | None = Field(default=None, gt=0)


class SystemSuspension(BaseModel):
    suspended: bool


def routes(current_identity, admin_identity):
    from typing import Annotated
    router = APIRouter()
    Current = Annotated[dict, Depends(current_identity)]
    Admin = Annotated[dict, Depends(admin_identity)]

    def subscriber_for(session, subscriber_id):
        subscriber = session.get(Subscriber, subscriber_id)
        if not subscriber:
            raise HTTPException(404, "Subscriber not found")
        return subscriber

    def own_subscriber(session, identity):
        if identity["role"] != Role.CLIENT.value:
            raise HTTPException(403, "Customer login required")
        subscriber = session.exec(select(Subscriber).where(Subscriber.username == identity["sub"])).first()
        if not subscriber:
            raise HTTPException(404, "Subscriber not found")
        return subscriber

    @router.get("/api/uisp/clients")
    def clients(_: Admin, q: str = Query(default="", max_length=150)):
        rows = crm_get("/clients", {"limit": 500})
        if not isinstance(rows, list):
            raise HTTPException(502, "CRM returned an unexpected customer list")
        choices = [client_choice(row) for row in rows if not row.get("isArchived") and not row.get("isLead")]
        needle = q.strip().casefold()
        return [row for row in choices if not needle or needle in (str(row["id"]) + " " + row["name"] + " " + row["reference"]).casefold()][:100]

    @router.get("/api/client/invoices")
    def own_invoices(session: SessionDep, identity: Current, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return invoices_for(own_subscriber(session, identity))

    @router.get("/api/client/invoices/{invoice_id}/pdf")
    def own_pdf(invoice_id: int, session: SessionDep, identity: Current):
        return invoice_pdf(own_subscriber(session, identity), invoice_id)

    @router.get("/api/subscribers/{subscriber_id}/invoices")
    def admin_invoices(subscriber_id: int, session: SessionDep, _: Admin, response: Response):
        response.headers["Cache-Control"] = "private, no-store"
        return invoices_for(subscriber_for(session, subscriber_id))

    @router.get("/api/subscribers/{subscriber_id}/invoices/{invoice_id}/pdf")
    def admin_pdf(subscriber_id: int, invoice_id: int, session: SessionDep, _: Admin):
        return invoice_pdf(subscriber_for(session, subscriber_id), invoice_id)

    @router.put("/api/subscribers/{subscriber_id}/uisp-link", response_model=SubscriberRead)
    def link(subscriber_id: int, data: CustomerLink, session: SessionDep, _: Admin):
        subscriber = subscriber_for(session, subscriber_id)
        if data.client_id is not None:
            verified_client(data.client_id)
        subscriber.uisp_client_id = str(data.client_id) if data.client_id is not None else None
        subscriber.uisp_link_confirmed = data.client_id is not None
        session.add(subscriber); session.commit(); session.refresh(subscriber)
        return subscriber

    @router.patch("/api/subscribers/{subscriber_id}/system-suspension", response_model=SubscriberRead)
    def suspend_in_system(subscriber_id: int, data: SystemSuspension, session: SessionDep, _: Admin):
        subscriber = subscriber_for(session, subscriber_id)
        # Administrative marker only. Deliberately never calls RADIUS or RouterOS.
        subscriber.system_suspended = data.suspended
        session.add(subscriber); session.commit(); session.refresh(subscriber)
        return subscriber

    return router

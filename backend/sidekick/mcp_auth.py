"""Sign-in for the read-only MCP server (mcp_server.py): the OAuth side that ChatGPT, OpenAI's dots and Claude expect.

An assistant registers itself, sends the runner to /connect, and gets tokens once they approve by signing in with Google
or typing a one-time code (`python -m sidekick mcp-code`). These tokens open only the MCP endpoint: they live apart from
the apps' sessions, so an assistant can never use one on the /v1 API. Only hashes are stored.
"""

from __future__ import annotations

import secrets
import time
import uuid
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlparse

from fastapi import FastAPI, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse
from mcp.server.auth.provider import (AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError, RefreshToken,
                                      RegistrationError, TokenError, construct_redirect_uri)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

from . import accounts
from .accounts import _hash
from .config import GOOGLE_WEB_CLIENT_ID
from .db import one

SCOPE = "read"
ACCESS_S = 3600
REFRESH = timedelta(days=90)         # an assistant unused this long has to sign in again
REFRESH_GRACE = timedelta(minutes=10)  # a replaced refresh token still works this long, in case the answer got lost
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L

# Where an approved sign-in may return to. Anyone can register a client, so this list is what keeps a stranger's site
# from receiving the runner's data: (host, path prefix).
RETURN_TO = [("chatgpt.com", "/connector/oauth/"), ("chatgpt.com", "/connector_platform_oauth_redirect"),
             ("claude.ai", "/api/mcp/auth_callback"), ("claude.com", "/api/mcp/auth_callback")]


def now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)  # MongoDB's dates come back without a zone


def live(coll, filt: dict) -> dict | None:
    """The record unless it has expired (MongoDB's own clean-up can run a minute late)."""
    return one(coll, {**filt, "$or": [{"expire_at": None}, {"expire_at": {"$gt": now()}}]})


def create_login_code(conn, user_id: int) -> str:
    """A one-time code for the /connect page, good for 10 minutes. A new one replaces the user's earlier one."""
    raw = "".join(secrets.choice(CODE_ALPHABET) for _ in range(12))
    conn.mcp_login_codes.delete_many({"user_id": user_id})
    conn.mcp_login_codes.insert_one({"code_sha256": _hash(raw), "user_id": user_id, "expire_at": now() + timedelta(minutes=10)})
    return "-".join(raw[i:i + 4] for i in (0, 4, 8))


def create_token(conn, user_id: int, name: str) -> str:
    """A read-only token for an assistant that can't do the OAuth sign-in, good for a year. It opens only the MCP endpoint.
    A new one with the same name replaces the old; `sidekick mcp-disconnect` ends it with every other assistant's access."""
    token, client_id = "rskmcp_" + secrets.token_urlsafe(32), "token:" + name
    conn.mcp_tokens.delete_many({"user_id": user_id, "client_id": client_id})
    conn.mcp_tokens.insert_one({"client_id": client_id, "user_id": user_id, "grant": str(uuid.uuid4()), "token_sha256": _hash(token),
                                "kind": "access", "expire_at": now() + timedelta(days=365)})
    return token


def active_user(conn, user_id: int) -> bool:
    u = one(conn.users, {"id": user_id, "deleted_at": None})
    return bool(u and not u.get("disabled_at"))


class Provider:
    """The storage half of the OAuth server; the MCP library checks PKCE, redirect addresses and expiry around it."""

    def __init__(self, base: str):
        self.base, self.resource = base, base + "/mcp"

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        c = live(accounts.app_db().mcp_clients, {"client_id": client_id})
        return OAuthClientInformationFull.model_validate_json(c["info"]) if c else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in client_info.redirect_uris or []:
            u = urlparse(str(uri))
            if u.scheme != "https" or not any(u.netloc == h and u.path.startswith(p) for h, p in RETURN_TO):
                raise RegistrationError("invalid_redirect_uri", "This server only connects to ChatGPT and Claude")
        # Forgotten after a day unless a runner approves it
        accounts.app_db().mcp_clients.insert_one({"client_id": client_info.client_id, "info": client_info.model_dump_json(),
                                                  "expire_at": now() + timedelta(days=1)})

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        if params.resource and params.resource.rstrip("/") not in (self.resource, self.base):
            raise AuthorizeError("invalid_target", "Unknown resource")
        rid = secrets.token_urlsafe(32)
        accounts.app_db().mcp_requests.insert_one({"id": rid, "client_id": client.client_id, "params": params.model_dump_json(),
                                                   "expire_at": now() + timedelta(minutes=15)})
        return f"{self.base}/connect?r={rid}"

    def approve(self, conn, req: dict, user_id: int) -> str:
        """The runner said yes: the address that takes a single-use code back to the assistant."""
        p = AuthorizationParams.model_validate_json(req["params"])
        code = secrets.token_urlsafe(32)
        conn.mcp_codes.insert_one({"code_sha256": _hash(code), "client_id": req["client_id"], "user_id": user_id,
                                   "params": req["params"], "expire_at": now() + timedelta(minutes=5)})
        return construct_redirect_uri(str(p.redirect_uri), code=code, state=p.state)

    async def load_authorization_code(self, client: OAuthClientInformationFull, authorization_code: str) -> AuthorizationCode | None:
        c = live(accounts.app_db().mcp_codes, {"code_sha256": _hash(authorization_code), "client_id": client.client_id})
        if c is None:
            return None
        p = AuthorizationParams.model_validate_json(c["params"])
        return AuthorizationCode(code=authorization_code, scopes=[SCOPE], expires_at=time.time() + 60, client_id=c["client_id"],
                                 code_challenge=p.code_challenge, redirect_uri=p.redirect_uri,
                                 redirect_uri_provided_explicitly=p.redirect_uri_provided_explicitly, resource=self.resource,
                                 subject=str(c["user_id"]))

    def issue(self, conn, client_id: str, user_id: int, grant: str) -> OAuthToken:
        access, refresh = "rskmcp_" + secrets.token_urlsafe(32), "rskmcpr_" + secrets.token_urlsafe(32)
        base = {"client_id": client_id, "user_id": user_id, "grant": grant}
        conn.mcp_tokens.insert_many([
            {**base, "token_sha256": _hash(access), "kind": "access", "expire_at": now() + timedelta(seconds=ACCESS_S)},
            {**base, "token_sha256": _hash(refresh), "kind": "refresh", "expire_at": now() + REFRESH}])
        return OAuthToken(access_token=access, token_type="Bearer", expires_in=ACCESS_S, scope=SCOPE, refresh_token=refresh)

    async def exchange_authorization_code(self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode) -> OAuthToken:
        conn = accounts.app_db()
        c = conn.mcp_codes.find_one_and_delete({"code_sha256": _hash(authorization_code.code)})  # single use, even in a race
        if c is None or not active_user(conn, c["user_id"]):
            raise TokenError("invalid_grant", "authorization code does not exist")
        conn.mcp_clients.update_one({"client_id": client.client_id}, {"$unset": {"expire_at": ""}})
        return self.issue(conn, client.client_id, c["user_id"], str(uuid.uuid4()))

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        t = live(accounts.app_db().mcp_tokens, {"token_sha256": _hash(refresh_token), "kind": "refresh", "client_id": client.client_id})
        return RefreshToken(token=refresh_token, client_id=t["client_id"], scopes=[SCOPE], resource=self.resource,
                            subject=str(t["user_id"])) if t else None

    async def exchange_refresh_token(self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]) -> OAuthToken:
        conn = accounts.app_db()
        t = live(conn.mcp_tokens, {"token_sha256": _hash(refresh_token.token), "kind": "refresh"})
        if t is None or not active_user(conn, t["user_id"]):
            raise TokenError("invalid_grant", "refresh token does not exist")
        conn.mcp_tokens.update_one({"token_sha256": t["token_sha256"]}, {"$min": {"expire_at": now() + REFRESH_GRACE}})
        return self.issue(conn, client.client_id, t["user_id"], t["grant"])

    async def load_access_token(self, token: str) -> AccessToken | None:
        conn = accounts.app_db()
        t = live(conn.mcp_tokens, {"token_sha256": _hash(token), "kind": "access"})
        if t is None or not active_user(conn, t["user_id"]):
            return None
        return AccessToken(token=token, client_id=t["client_id"], scopes=[SCOPE], resource=self.resource, subject=str(t["user_id"]))

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        conn = accounts.app_db()
        t = one(conn.mcp_tokens, {"token_sha256": _hash(token.token)})
        if t:
            conn.mcp_tokens.delete_many({"grant": t["grant"]})


# ---------------------------------------------------------------- the page the runner sees

def add_connect_page(app: FastAPI, provider: Provider, google_verifier) -> None:
    def request_for(rid: str) -> dict | None:
        return live(accounts.app_db().mcp_requests, {"id": rid})

    def page(body: str, status: int = 200, back: str = "", nonce: str = "") -> HTMLResponse:
        csp = ("default-src 'none'; img-src data:; style-src 'unsafe-inline' https://accounts.google.com/gsi/style; "
               f"script-src 'nonce-{nonce or 'none'}' https://accounts.google.com/gsi/client; "
               "frame-src https://accounts.google.com/gsi/; connect-src https://accounts.google.com/gsi/; "
               f"form-action 'self' {back}; base-uri 'none'; frame-ancestors 'none'")
        return HTMLResponse(
            "<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            "<title>Connect to Runner Sidekick</title><style>:root{color-scheme:light dark}body{font:16px/1.5 system-ui;"
            "max-width:440px;margin:auto;padding:32px 20px}h1{font-size:24px;line-height:1.25}input,button{font:inherit;"
            "padding:10px 14px;border-radius:10px;border:1px solid #8888}input{width:100%;box-sizing:border-box;"
            "margin:6px 0 12px;text-transform:uppercase}button.go{background:#1b6e4b;color:#fff;border:0}"
            f".err{{color:#c5362b}}hr{{border:0;border-top:1px solid #8885;margin:24px 0}}</style>{body}</html>",
            status_code=status, headers={"Content-Security-Policy": csp, "Cache-Control": "no-store", "Referrer-Policy": "strict-origin"})

    def expired() -> HTMLResponse:
        return page("<h1>This sign-in has expired</h1><p>Go back to your assistant and connect Runner Sidekick again.</p>", 400)

    def form(req: dict, error: str = "", status: int = 200) -> HTMLResponse:
        rid, nonce = req["id"], secrets.token_urlsafe(16)
        host = AuthorizationParams.model_validate_json(req["params"]).redirect_uri.host or ""
        who = "ChatGPT" if host == "chatgpt.com" else "Claude"
        google = "" if not GOOGLE_WEB_CLIENT_ID else (
            f"<div id=g></div><form id=gf method=post action=/connect><input type=hidden name=r value='{rid}'>"
            "<input type=hidden name=credential id=cred></form><hr>"
            f"<script nonce='{nonce}'>function ready(){{google.accounts.id.initialize({{client_id:'{escape(GOOGLE_WEB_CLIENT_ID)}',"
            f"nonce:'{rid}',callback:function(x){{document.getElementById('cred').value=x.credential;"
            "document.getElementById('gf').submit()}});google.accounts.id.renderButton(document.getElementById('g'),"
            "{theme:'outline',size:'large',text:'continue_with'})}</script>"
            f"<script nonce='{nonce}' src='https://accounts.google.com/gsi/client' async id=gsi></script>"
            f"<script nonce='{nonce}'>document.getElementById('gsi').addEventListener('load',ready)</script>")
        return page(
            f"<h1>Let {who} read your running data?</h1>"
            f"<p>{who} (and its agents, such as dots) will be able to read your runs, recovery, sleep, heart rate, fitness and "
            "plans, including notes you wrote on runs. It can't change or delete anything, and never gets your GPS tracks.</p>"
            f"<p>What it reads is sent to {who}'s maker. Signing in below approves this.</p>"
            + (f"<p class=err role=alert>{escape(error)}</p>" if error else "") + google +
            f"<form method=post action=/connect><input type=hidden name=r value='{rid}'><label for=code>One-time code</label>"
            "<input id=code name=code autocomplete=one-time-code autocapitalize=characters placeholder='XXXX-XXXX-XXXX' maxlength=20>"
            "<button class=go>Allow</button> <button name=cancel value=1 formnovalidate>Cancel</button></form>",
            status, f"https://{host}", nonce)

    @app.get("/connect", response_class=HTMLResponse)
    def connect_page(r: str = ""):
        req = request_for(r)
        return form(req) if req else expired()

    @app.post("/connect")
    def connect_submit(r: str = Form(""), code: str = Form("", max_length=40), credential: str = Form("", max_length=4096),
                       cancel: str = Form("")):
        conn = accounts.app_db()
        req = request_for(r)
        if req is None:
            return expired()
        if cancel:
            conn.mcp_requests.delete_one({"id": r})
            p = AuthorizationParams.model_validate_json(req["params"])
            return RedirectResponse(construct_redirect_uri(str(p.redirect_uri), error="access_denied", state=p.state), 303)
        if credential:
            try:
                claims = google_verifier(credential)
                if claims.get("nonce") != r:  # a Google token made for anything but this page's request
                    return form(req, "Google sign-in could not be verified. Try again.", 403)
                uid = accounts.sign_in_with_google(conn, claims)["id"]
            except HTTPException as e:
                return form(req, str(e.detail), 403)
            except accounts.NotInvited as e:
                return form(req, str(e), 403)
        else:
            typed = "".join(ch for ch in code.upper() if ch.isalnum())
            c = conn.mcp_login_codes.find_one_and_delete({"code_sha256": _hash(typed), "expire_at": {"$gt": now()}})
            if c is None or not active_user(conn, c["user_id"]):
                return form(req, "That code is wrong or has expired. Codes work once, for 10 minutes.", 403)
            uid = c["user_id"]
        if conn.mcp_requests.delete_one({"id": r}).deleted_count == 0:
            return expired()  # already approved in another tab
        return RedirectResponse(provider.approve(conn, req, uid), 303, headers={"Cache-Control": "no-store"})

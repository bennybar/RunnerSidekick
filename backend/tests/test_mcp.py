"""The read-only MCP server: the sign-in an assistant goes through, what its tokens open, and what the tools answer."""
import base64
import hashlib
import json
import re
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from sidekick import accounts, mcp_auth
from sidekick.api import create_app
from sidekick.auth import create_token
from sidekick.connectors.fixture import FixtureConnector
from test_multiuser import ANCHOR, cfg, wait_sync

BASE = "https://run.example.com"
BACK = "https://chatgpt.com/connector/oauth/abc123"
VERIFIER = "v" * 60
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
MCP_H = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.setenv("RSK_PUBLIC_BASE_URL", BASE)
    google = {}
    app = create_app(cfg(tmp_path), connector=FixtureConnector(ANCHOR), google_verifier=lambda t: google[t])
    with TestClient(app, base_url=BASE, follow_redirects=False) as client:
        client.google, client.tmp = google, tmp_path
        accounts.ensure_owner(accounts.app_db())
        yield client


def register(c, uri=BACK):
    return c.post("/register", json={"redirect_uris": [uri], "client_name": "ChatGPT", "token_endpoint_auth_method": "none"})


def start(c, cid, **extra):
    r = c.get("/authorize", params={"response_type": "code", "client_id": cid, "redirect_uri": BACK, "state": "st", "scope": "read",
                                    "code_challenge": CHALLENGE, "code_challenge_method": "S256", "resource": BASE + "/mcp", **extra})
    assert r.status_code == 302
    return r.headers["location"]


def token(c, cid, code, verifier=VERIFIER):
    return c.post("/token", data={"grant_type": "authorization_code", "client_id": cid, "code": code, "redirect_uri": BACK,
                                  "code_verifier": verifier, "resource": BASE + "/mcp"})


def approve(c, cid, uid=1):
    rid = parse_qs(urlparse(start(c, cid)).query)["r"][0]
    r = c.post("/connect", data={"r": rid, "code": mcp_auth.create_login_code(accounts.app_db(), uid).lower()})
    assert r.status_code == 303
    q = parse_qs(urlparse(r.headers["location"]).query)
    assert r.headers["location"].startswith(BACK) and q["state"] == ["st"]
    return q["code"][0]


def connect(c, uid=1):
    cid = register(c).json()["client_id"]
    return cid, token(c, cid, approve(c, cid, uid)).json()


def rpc(c, access, method, params=None):
    h = {**MCP_H, **({"Authorization": "Bearer " + access} if access else {})}
    return c.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def call(c, access, name, **args):
    r = rpc(c, access, "tools/call", {"name": name, "arguments": args}).json()["result"]
    return r.get("isError", False), r["content"][0]["text"]


def test_discovery_leads_from_the_401_to_the_sign_in(c):
    r = rpc(c, None, "tools/list")
    assert r.status_code == 401
    meta = re.search(r'resource_metadata="([^"]+)"', r.headers["www-authenticate"])[1]
    res = c.get(urlparse(meta).path).json()
    assert res["resource"] == BASE + "/mcp" and res["authorization_servers"] == [BASE]
    a = c.get("/.well-known/oauth-authorization-server").json()
    assert a["issuer"] == BASE and a["code_challenge_methods_supported"] == ["S256"] and a["registration_endpoint"] == BASE + "/register"


def test_only_known_assistants_can_register(c):
    for bad in ("https://evil.example/connector/oauth/x", "http://chatgpt.com/connector/oauth/x", "https://chatgpt.com/other",
                "https://chatgpt.com.evil.example/connector/oauth/x", "https://chatgpt.com@evil.example/connector/oauth/x"):
        assert register(c, bad).status_code == 400, bad
    assert register(c, "https://claude.ai/api/mcp/auth_callback").status_code == 201


def test_codes_work_once_and_need_the_right_verifier(c):
    cid = register(c).json()["client_id"]
    code = approve(c, cid)
    assert token(c, cid, code, "w" * 60).status_code == 400
    assert token(c, cid, code).status_code == 200
    assert token(c, cid, code).status_code == 400
    # a login code: once, and not after it expires
    db = accounts.app_db()
    used = mcp_auth.create_login_code(db, 1)
    for want in (303, 403):
        rid = parse_qs(urlparse(start(c, cid)).query)["r"][0]
        assert c.post("/connect", data={"r": rid, "code": used}).status_code == want
    old = mcp_auth.create_login_code(db, 1)
    db.mcp_login_codes.update_many({}, {"$set": {"expire_at": mcp_auth.now() - timedelta(seconds=1)}})
    assert c.post("/connect", data={"r": rid, "code": old}).status_code == 403
    assert c.post("/connect", data={"r": rid, "code": ""}).status_code == 403


def test_google_sign_in_must_be_made_for_this_request(c):
    accounts.set_owner_email(accounts.app_db(), "me@example.com")
    cid = register(c).json()["client_id"]
    url = start(c, cid)
    rid = parse_qs(urlparse(url).query)["r"][0]
    p = c.get(url)
    assert p.status_code == 200 and "Let ChatGPT read your running data?" in p.text and "frame-ancestors 'none'" in p.headers["content-security-policy"]
    me = {"sub": "g-me", "email": "me@example.com", "email_verified": True}
    c.google.update(other={**me, "nonce": "another"}, stranger={"sub": "x", "email": "x@example.com", "email_verified": True, "nonce": rid},
                    good={**me, "nonce": rid})
    assert c.post("/connect", data={"r": rid, "credential": "other"}).status_code == 403
    assert c.post("/connect", data={"r": rid, "credential": "stranger"}).status_code == 403
    assert c.post("/connect", data={"r": rid, "credential": "good"}).status_code == 303
    assert c.post("/connect", data={"r": rid, "credential": "good"}).status_code == 400  # the request is spent


def test_cancel_and_unknown_resource_go_back_with_an_error(c):
    cid = register(c).json()["client_id"]
    rid = parse_qs(urlparse(start(c, cid)).query)["r"][0]
    assert "error=access_denied" in c.post("/connect", data={"r": rid, "cancel": "1"}).headers["location"]
    assert "error=invalid_target" in start(c, cid, resource="https://other.example/mcp")


def test_tokens_open_only_the_mcp_endpoint_and_refresh(c):
    cid, t = connect(c)
    assert rpc(c, t["access_token"], "tools/list").status_code == 200
    assert c.get("/v1/status", headers={"Authorization": "Bearer " + t["access_token"]}).status_code == 401
    assert c.get("/v1/status", headers={"Authorization": "Bearer " + t["refresh_token"]}).status_code == 401
    assert rpc(c, t["refresh_token"], "tools/list").status_code == 401
    assert rpc(c, create_token(c.tmp, "phone"), "tools/list").status_code == 401  # nor does an app token open this one
    n = c.post("/token", data={"grant_type": "refresh_token", "client_id": cid, "refresh_token": t["refresh_token"]}).json()
    assert rpc(c, n["access_token"], "tools/list").status_code == 200 and n["refresh_token"] != t["refresh_token"]
    db = accounts.app_db()
    left = db.mcp_tokens.find_one({"token_sha256": accounts._hash(t["refresh_token"])})["expire_at"] - mcp_auth.now()
    assert left <= mcp_auth.REFRESH_GRACE
    db.mcp_tokens.update_many({"kind": "access"}, {"$set": {"expire_at": mcp_auth.now() - timedelta(seconds=1)}})
    assert rpc(c, n["access_token"], "tools/list").status_code == 401
    assert accounts.disconnect_assistants(db, 1) == 1
    assert c.post("/token", data={"grant_type": "refresh_token", "client_id": cid, "refresh_token": n["refresh_token"]}).status_code == 400


def test_a_named_token_reads_until_replaced_or_disconnected(c):
    db = accounts.app_db()
    old = mcp_auth.create_token(db, 1, "dot")
    assert rpc(c, old, "tools/list").status_code == 200
    assert not call(c, old, "get_plan")[0]
    assert c.get("/v1/status", headers={"Authorization": "Bearer " + old}).status_code == 401  # never the apps' API
    _, chat = connect(c)
    new = mcp_auth.create_token(db, 1, "dot")
    assert rpc(c, old, "tools/list").status_code == 401 and rpc(c, new, "tools/list").status_code == 200
    assert rpc(c, chat["access_token"], "tools/list").status_code == 200  # other assistants are left alone
    accounts.disconnect_assistants(db, 1)
    assert rpc(c, new, "tools/list").status_code == 401


def test_a_disabled_account_loses_access(c):
    db = accounts.app_db()
    db.users.insert_one({"id": 2, "email": "f@example.com", "google_sub": None, "role": "member", "deleted_at": None})
    _, t = connect(c, 2)
    assert rpc(c, t["access_token"], "tools/list").status_code == 200
    accounts.set_disabled(db, 2, True)
    assert rpc(c, t["access_token"], "tools/list").status_code == 401


def test_tools_are_read_only_and_answer_per_user(c):
    wait_sync(c, {"Authorization": "Bearer " + create_token(c.tmp, "phone")})
    _, t = connect(c)
    a = t["access_token"]
    init = rpc(c, a, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
    assert init.status_code == 200 and "Runner Sidekick" in init.json()["result"]["instructions"]
    tools = rpc(c, a, "tools/list").json()["result"]["tools"]
    assert {x["name"] for x in tools} == {"get_today", "list_runs", "get_run", "get_fitness", "get_week", "get_plan"}
    assert all(x["annotations"]["readOnlyHint"] is True and x["annotations"]["destructiveHint"] is False for x in tools)
    err, runs = call(c, a, "list_runs", start="2026-09-01", end="2026-09-30", limit=3)
    runs = json.loads(runs)
    assert not err and len(runs["runs"]) == 3 < runs["total"]
    err, md = call(c, a, "get_run", run_id=runs["runs"][0]["run_id"])
    assert not err and "Session durability" in md
    assert call(c, a, "get_run", run_id="nope")[0]
    err, latest = call(c, a, "get_run")
    assert err or "Session durability" in latest  # the demo runs end in September, so "latest" may fall outside the window
    err, today = call(c, a, "get_today", day="2026-09-30")
    assert not err and "recommendation" in json.loads(today)
    assert call(c, a, "get_today", day="soon")[0]
    err, fit = call(c, a, "get_fitness")
    assert not err and set(json.loads(fit)) == {"endurance", "fitness", "trends_28_days"}
    assert not call(c, a, "get_week")[0]
    from sidekick.db import connect as open_db, user_db_name
    open_db(user_db_name(1, "fixture")).day_plan.insert_one({"local_date": "2026-09-29", "kind": "easy", "minutes": 40})
    err, plan = call(c, a, "get_plan", start="2026-09-28")
    assert not err and json.loads(plan)["plans"] == [{"local_date": "2026-09-29", "kind": "easy", "minutes": 40}]
    assert call(c, a, "get_plan", start="x")[0]
    for text in (md, today, fit):
        assert not re.search(r'"(lat|lon|latitude|longitude|polyline)"', text)
    # another user sees their own (empty) data
    accounts.app_db().users.insert_one({"id": 2, "email": "f@example.com", "google_sub": None, "role": "member", "deleted_at": None})
    _, other = connect(c, 2)
    assert json.loads(call(c, other["access_token"], "list_runs", start="2026-09-01", end="2026-09-30")[1])["total"] == 0


def test_no_public_address_no_mcp(tmp_path, monkeypatch):
    monkeypatch.delenv("RSK_PUBLIC_BASE_URL", raising=False)
    plain = TestClient(create_app(cfg(tmp_path), connector=FixtureConnector(ANCHOR)))
    assert plain.post("/mcp").status_code == 404 and plain.get("/connect").status_code == 404

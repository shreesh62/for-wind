"""Suite67 fix-a holdouts (unseen variations).

Root causes on 686d89f7: (1) prod30-d credential-query
tokenisation refused every ``*token`` query name, so
the catalogue pager's own pageToken/page_token/
next_token continuations (and provider next links
carrying them) were rejected as credentials and the
poll read incomplete; (2) panel10's hardlink-inbox
fail-closed expectation and prod25's benign
shortlist-candidate expectation were stale against
prod30-a linked-state heal and lex31 governance
commits -- those tests now pin the healed/gated
semantics, and the shapes below pin the neighbours:
pagination-token names stay usable while credential
token kin still refuse, a foreign hardlinked inbox
is quarantined without importing its approvals, and
shortlist noun/details neighbours still click.
Fake transport/simulated site only; voice off.
"""
from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from friday.human.routines import RoutineStep
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore,
)
from friday.router import (
    ChainEntry, Role, RouterService, TransportResponse,
)
from friday.router.adapter import _credential_query_key
from tests.friday.test_prod_e2e_b_holdouts import Site, _run

NVIDIA_MODELS = "https://integrate.api.nvidia.com/v1/models"


# ------------------------------------------- credential query names
@pytest.mark.parametrize("query", [
    "pageToken=abc", "page_token=abc", "page-token=abc",
    "nextPageToken=abc", "next_page_token=abc",
    "nextToken=abc", "next_token=abc",
    "continuationToken=abc", "cursor_token=abc",
    "pagination_token=abc", "$skiptoken=abc",
    "page=2&pageToken=abc", "page%54oken=abc",
    "PAGETOKEN=abc",
])
def test_pagination_token_names_are_not_credentials(query):
    assert not _credential_query_key(query), query


@pytest.mark.parametrize("query", [
    "token=abc", "accessToken=abc", "access_token=abc",
    "csrf_token=abc", "session_token=abc",
    "auth-token=abc", "refreshToken=abc", "id_token=abc",
    "page_auth_token=abc", "my_token=abc",
    "token_page=abc", "pageToken=abc&apiKey=xyz",
    "pageToken=abc&token=xyz",
    "next_token=abc&secret=xyz",
])
def test_credential_token_kin_still_refused(query):
    assert _credential_query_key(query), query


# ------------------------------------------------ catalogue paging
class ScriptedTransport:
    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append((method, url, dict(headers)))
        item = self.script.pop(0)
        if len(item) == 2:
            status, body = item
            headers = {}
        else:
            status, headers, body = item
        return TransportResponse(status, headers, body)

    @property
    def urls(self):
        return [url for _m, url, _h in self.calls]


def _row(model_id):
    return {"id": model_id}


def _seeded(tmp_path, script):
    profile = Profile(user_name="Test User")
    broker = CredentialBroker(profile, InMemoryBackend())
    transport = ScriptedTransport([
        (200, {"data": [_row(m)
                        for m in ("m-a", "m-b", "m-c")]}),
        *script])
    svc = RouterService(profile, broker, tmp_path,
                        transport=transport)
    svc.lifecycle.set_chain(Role.PLANNER, [
        ChainEntry("nvidia", "m-b", "active", pinned=True)])
    assert svc.poll_catalogue("nvidia")["ok"]
    return svc, transport


@pytest.mark.parametrize("field,param", [
    ("page_token", "page_token"),
    ("next_token", "next_token"),
    ("nextPageToken", "pageToken"),
])
def test_token_field_pagination_completes(tmp_path, field, param):
    svc, transport = _seeded(tmp_path, [
        (200, {"data": [_row("m-a")], field: "tok/2+="}),
        (200, {"data": [_row("m-b"), _row("m-c")]}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["diff"]["removed"] == []
    assert transport.urls[-1] == (
        f"{NVIDIA_MODELS}?{param}=tok%2F2%2B%3D")


def test_link_header_page_token_followed(tmp_path):
    svc, transport = _seeded(tmp_path, [
        (200, {"Link": '</v1/models?pageToken=tok%2F2>; '
                       'rel="next"'},
         {"data": [_row("m-a")]}),
        (200, {"data": [_row("m-b"), _row("m-c")]}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["diff"]["removed"] == []
    assert transport.urls[-1] == \
        NVIDIA_MODELS + "?pageToken=tok%2F2"


def test_link_header_page_token_plus_key_never_sent(tmp_path):
    svc, transport = _seeded(tmp_path, [
        (200, {"Link": '</v1/models?pageToken=tok'
                       '&apiKey=xyz>; rel="next"'},
         {"data": [_row("m-a")]}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] is False
    assert result["incomplete"] is True
    assert result["snapshot_preserved"] is True
    # Baseline + partial page only; the credential link
    # (which would have carried the auth header) unsent.
    assert len(transport.calls) == 2
    assert all("apiKey" not in url for url in transport.urls)
    assert svc.lifecycle.catalogues["nvidia"] == [
        "m-a", "m-b", "m-c"]


def test_caller_query_token_names(tmp_path):
    svc, transport = _seeded(tmp_path, [
        (200, {"data": [_row("m-a")]}),
        (200, {"data": [_row("m-a")]}),
    ])
    adapter = svc.vault.adapter("nvidia")
    resp = adapter.list_models(query={"next_token": "tok/2"})
    assert resp.status == 200
    assert transport.urls[-1] == \
        NVIDIA_MODELS + "?next_token=tok%2F2"
    before = len(transport.calls)
    with pytest.raises(ValueError):
        adapter.list_models(query={
            "pageToken": "tok", "access_token": "xyz"})
    assert len(transport.calls) == before  # unsent


# ------------------------------------------------- hardlinked inbox
def _panel(tmp_path):
    from friday.api.routes.panel import PanelState
    profile = Profile(user_name="Test User")
    store = ProfileStore(tmp_path)
    store.create(profile)
    return PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))


def test_foreign_hardlinked_inbox_never_imported(tmp_path):
    # Victim holds valid foreign approvals: healing must
    # quarantine the alias preserved, import nothing,
    # leave the victim byte-identical, and re-persist
    # only this panel's memory.
    panel = _panel(tmp_path / "panel")
    assert panel.persist_inbox() is True
    foreign = json.dumps({"approvals": [{
        "id": "foreign1", "toggle": "browser",
        "action": "open foreign", "status": "pending"}],
        "tasks": []})
    victim = tmp_path / "victim.json"
    victim.write_text(foreign, encoding="utf-8")
    path = panel._inbox_path()
    path.unlink()
    os.link(victim, path)
    assert panel.persist_inbox() is True
    assert "foreign1" not in panel.approvals
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert disk["approvals"] == []
    assert path.stat().st_nlink == 1
    kept = list(path.parent.glob(
        "approvals-tasks.json.corrupt-*"))
    assert len(kept) == 1
    assert kept[0].read_text(encoding="utf-8") == foreign
    assert victim.read_text(encoding="utf-8") == foreign
    assert any("inbox was not a regular file" in n
               for n in panel._degraded_notices_view())
    # Exactly once: a second persist quarantines nothing.
    assert panel.persist_inbox() is True
    assert len(list(path.parent.glob(
        "approvals-tasks.json.corrupt-*"))) == 1


def test_hardlink_decision_executes_once_foreign_kept(tmp_path):
    from friday.api.routes.panel import Approval, _decide_approval
    from friday.mechanisms import exact_approval_binding
    panel = _panel(tmp_path / "panel")
    ran = []
    panel.terminal = SimpleNamespace(
        run=lambda *a, **k: ran.append(a) or SimpleNamespace(
            ok=True,
            classification=SimpleNamespace(level="safe"),
            to_dict=lambda: {"ok": True}))
    action = "terminal:echo hello"
    approval = Approval(
        "ap9", "coding", action, "echo hello", None,
        binding=exact_approval_binding(
            action, None, "echo hello", toggle="coding"))
    panel._add_approval(approval)
    victim = tmp_path / "victim.json"
    victim.write_text("foreign-bytes", encoding="utf-8")
    path = panel._inbox_path()
    if path.is_file():
        path.unlink()
    os.link(victim, path)
    out = _decide_approval(
        panel, SimpleNamespace(bridge=None), "ap9", "once")
    assert out["terminal_result"] == {"ok": True}
    assert len(ran) == 1 and approval.status == "approved"
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert [(a["id"], a["status"])
            for a in disk["approvals"]] == [("ap9", "approved")]
    assert victim.read_text(encoding="utf-8") == "foreign-bytes"


# ------------------------------------------------------ shortlist
@pytest.mark.parametrize("label", [
    "Shortlist the candidate", "Shortlist my candidate",
    "Shortlist-candidate",
])
def test_shortlist_candidate_variants_gated(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Shortlist", "View shortlist", "Shortlist details",
    "Candidate shortlist", "Candidate details",
])
def test_shortlist_noun_neighbours_still_click(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]

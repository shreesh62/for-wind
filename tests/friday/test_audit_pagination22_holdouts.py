"""Audit-pagination22 holdouts: catalogue pagination.

A partial later poll must never read as model removals
(mass unavailable/watch). Pagination is followed within hard
bounds where the shape supports it; completeness unprovable
means typed incomplete + snapshot preserved. Fake transport
only, no network, no real keys, no quota spent."""

from __future__ import annotations

import pytest

from friday.profile import CredentialBroker, InMemoryBackend, Profile
from friday.router import (
    ChainEntry, Lifecycle, Role, RouterService, TransportResponse,
)
from friday.router.lifecycle import CatalogueDiff
from friday.router.vault import (
    _MAX_CATALOGUE_PAGES, fetch_catalogue_snapshot,
)

NVIDIA_MODELS = "https://integrate.api.nvidia.com/v1/models"


class ScriptedTransport:
    """Items: (status, body), (status, headers, body),
    Exception, or callable(url) -> item."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []       # (method, url, headers)

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append((method, url, dict(headers)))
        item = self.script.pop(0)
        if callable(item):
            item = item(url)
        if isinstance(item, Exception):
            raise item
        if len(item) == 2:
            status, body = item
            headers = {}
        else:
            status, headers, body = item
        return TransportResponse(status, headers, body)

    @property
    def urls(self):
        return [url for _m, url, _h in self.calls]


def make_service(tmp_path, script):
    profile = Profile(user_name="Test User")
    broker = CredentialBroker(profile, InMemoryBackend())
    transport = ScriptedTransport(script)
    svc = RouterService(profile, broker, tmp_path,
                        transport=transport)
    return svc, transport


def row(model_id, **extra):
    return {"id": model_id, **extra}


def seeded(tmp_path, script, models=("m-a", "m-b", "m-c")):
    """Service with a baseline catalogue and a pinned chain."""
    svc, transport = make_service(tmp_path, [
        (200, {"data": [row(m) for m in models]}), *script])
    svc.lifecycle.set_chain(Role.PLANNER, [
        ChainEntry("nvidia", "m-b", "active", pinned=True),
        ChainEntry("nvidia", "m-c", "watch")])
    assert svc.poll_catalogue("nvidia")["ok"]
    return svc, transport


def assert_preserved(svc, result, models=("m-a", "m-b", "m-c")):
    assert result["ok"] is False
    assert result["incomplete"] is True
    assert result["error"] == "incomplete_catalogue"
    assert result["snapshot_preserved"] is True
    assert svc.lifecycle.catalogues["nvidia"] == list(models)
    entry = svc.lifecycle.chains[Role.PLANNER][0]
    assert entry.state == "active" and entry.pinned
    assert not svc.lifecycle.notifications
    # Nothing held unavailable: promotion path untouched.
    assert svc.lifecycle._unavailable == {}


# --------------------------------------------- complete multi-page
def test_openai_has_more_last_id_complete_detects_removal(tmp_path):
    svc, transport = seeded(tmp_path, [
        (200, {"data": [row("m-a")], "has_more": True,
               "first_id": "m-a", "last_id": "m-a"}),
        (200, {"data": [row("m-b")], "has_more": False,
               "first_id": "m-b", "last_id": "m-b"}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["complete"] is True
    assert result["pages"] == 2 and result["models"] == 2
    assert result["diff"]["removed"] == ["m-c"]
    assert transport.urls[-1] == NVIDIA_MODELS + "?after=m-a"
    entry = svc.lifecycle.chains[Role.PLANNER][1]
    assert entry.state == "watch"
    assert svc.lifecycle.catalogues["nvidia"] == ["m-a", "m-b"]


def test_next_cursor_complete_and_free_loss_across_pages(tmp_path):
    svc, transport = make_service(tmp_path, [
        (200, {"data": [
            row("x/model:free",
                pricing={"prompt": "0", "completion": "0"}),
            row("y/other:free",
                pricing={"prompt": "0", "completion": "0"})]}),
        (200, {"data": [row(
            "x/model:free",
            pricing={"prompt": "0.5", "completion": "0"})],
            "next_cursor": "cur-2"}),
        (200, {"data": [row(
            "y/other:free",
            pricing={"prompt": "0", "completion": "0"})],
            "next_cursor": None}),
    ])
    svc.lifecycle.set_chain(Role.ANSWER, [
        ChainEntry("openrouter", "x/model:free", "active",
                   pinned=True)])
    assert svc.poll_catalogue("openrouter")["ok"]
    result = svc.poll_catalogue("openrouter")
    assert result["ok"] and result["pages"] == 2
    assert result["diff"]["removed"] == []
    assert result["diff"]["free_mark_lost"] == ["x/model:free"]
    assert transport.urls[-1].endswith("/models?cursor=cur-2")
    entry = svc.lifecycle.chains[Role.ANSWER][0]
    assert entry.state == "watch" and not entry.pinned


def test_dup_across_pages_dedupes_not_free_wins(tmp_path):
    svc, _t = seeded(tmp_path, [
        (200, {"data": [row("m-a"), row("m-b")],
               "next_cursor": "c2"}),
        # m-b repeats on page 2, now known not-free; m-c too.
        (200, {"data": [row("m-b", free=False), row("m-c")]}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["models"] == 3
    assert result["diff"]["removed"] == []
    assert result["diff"]["added"] == []
    assert svc.lifecycle.catalogues["nvidia"] == \
        ["m-a", "m-b", "m-c"]
    # Known not-free on the duplicate holds the chain model.
    entry = svc.lifecycle.chains[Role.PLANNER][0]
    assert entry.state == "watch" and not entry.pinned


def test_link_header_complete_relative_and_absolute(tmp_path):
    svc, transport = seeded(tmp_path, [
        (200, {"Link": '</v1/models?after=m-a>; rel="next", '
                       '</v1/models?after=m-c>; rel="last"'},
         {"data": [row("m-a")]}),
        (200, {"Link": f'<{NVIDIA_MODELS}?after=m-b>; '
                       'rel="next"'},
         {"data": [row("m-b")]}),
        (200, {"data": [row("m-c")]}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["pages"] == 3
    assert result["diff"]["removed"] == []
    assert transport.urls[1] == NVIDIA_MODELS
    assert transport.urls[2] == NVIDIA_MODELS + "?after=m-a"
    assert transport.urls[3] == NVIDIA_MODELS + "?after=m-b"


def test_page_total_pages_and_total_complete(tmp_path):
    svc, transport = seeded(tmp_path, [
        (200, {"data": [row("m-a"), row("m-b")], "page": 1,
               "per_page": 2, "total": 3, "total_pages": 2}),
        (200, {"data": [row("m-c")], "page": 2, "per_page": 2,
               "total": 3, "total_pages": 2}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["pages"] == 2
    assert result["diff"]["removed"] == []
    assert transport.urls[-1] == NVIDIA_MODELS + "?page=2"


def test_result_info_shape_complete(tmp_path):
    svc, transport = seeded(tmp_path, [
        (200, {"result": [row("m-a"), row("m-b")],
               "result_info": {"page": 1, "per_page": 2,
                               "total_count": 3,
                               "total_pages": 2}}),
        (200, {"result": [row("m-c")],
               "result_info": {"page": 2, "per_page": 2,
                               "total_count": 3,
                               "total_pages": 2}}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["models"] == 3
    assert transport.urls[-1] == NVIDIA_MODELS + "?page=2"


def test_next_page_token_uses_page_token_param(tmp_path):
    svc, transport = seeded(tmp_path, [
        (200, {"data": [row("m-a")],
               "next_page_token": "tok/2+="}),
        (200, {"data": [row("m-b"), row("m-c")]}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["diff"]["removed"] == []
    assert transport.urls[-1] == \
        NVIDIA_MODELS + "?pageToken=tok%2F2%2B%3D"


def test_total_explained_by_duplicates_is_complete(tmp_path):
    svc, _t = seeded(tmp_path, [
        (200, {"data": [row("m-a"), row("m-b")], "total": 3,
               "next_cursor": "c2"}),
        # Raw rows 4 > total 3, unique 3 == total: duplicates
        # explain the excess.
        (200, {"data": [row("m-b"), row("m-c")], "total": 3}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["models"] == 3


def test_empty_final_page_with_total_satisfied(tmp_path):
    svc, _t = seeded(tmp_path, [
        (200, {"data": [row("m-a"), row("m-b"), row("m-c")],
               "total": 3, "next_cursor": "c2"}),
        (200, {"data": [], "total": 3}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["models"] == 3
    assert result["diff"]["removed"] == []


# ---------------------------------------------------- incomplete
def test_has_more_without_continuation_is_incomplete(tmp_path):
    svc, transport = seeded(tmp_path, [
        (200, {"data": [row("m-a")], "has_more": True}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert result["reason"] == "truncated_no_continuation"
    assert len(transport.calls) == 2  # baseline + partial page


@pytest.mark.parametrize("second", [
    (500, {"error": "boom"}),
    (429, {"error": "slow down"}),
    RuntimeError("connection reset with secret-looking text"),
    (200, {"nope": True}),
    (200, {"data": [{"id": 123}]}),
])
def test_mid_page_failure_is_incomplete(tmp_path, second):
    svc, _t = seeded(tmp_path, [
        (200, {"data": [row("m-a")], "next_cursor": "c2"}),
        second,
    ])
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert "secret-looking" not in result["detail"]


def test_cursor_loop_is_incomplete_and_bounded(tmp_path):
    svc, transport = seeded(tmp_path, [
        (200, {"data": [row("m-a")], "next_cursor": "same"}),
        (200, {"data": [row("m-b")], "next_cursor": "same"}),
        (200, {"data": [row("m-c")]}),  # must never be fetched
    ])
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert result["reason"] == "cursor_loop"
    assert len(transport.calls) == 3  # baseline + 2 pages


def test_repeated_page_cursor_ignored_is_incomplete(tmp_path):
    svc, transport = seeded(tmp_path, [
        (200, {"data": [row("m-a")], "next_cursor": "c2"}),
        # Provider ignores the cursor and repeats page 1 while
        # claiming to be done: completeness unprovable.
        (200, {"data": [row("m-a")], "next_cursor": None}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert result["reason"] == "page_repeated"
    assert len(transport.calls) == 3


def test_page_sequence_repeat_is_incomplete(tmp_path):
    svc, _t = seeded(tmp_path, [
        (200, {"data": [row("m-a")], "page": 1,
               "total_pages": 3}),
        (200, {"data": [row("m-b")], "page": 1,
               "total_pages": 3}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert result["reason"] == "page_sequence_broken"


@pytest.mark.parametrize("body,reason", [
    # Stated total larger than rows seen, no continuation.
    ({"data": [row("m-a")], "total": 3}, "total_mismatch"),
    # More unique models than the stated total.
    ({"data": [row("m-a"), row("m-b")], "total": 1},
     "total_mismatch"),
    # Explicit has_more=false contradicted by a next cursor.
    ({"data": [row("m-a")], "has_more": False,
      "next_cursor": "c2"}, "conflicting_pagination_fields"),
    # First response claims to be page 2: page 1 never seen.
    ({"data": [row("m-a")], "page": 2, "total_pages": 2},
     "first_page_not_first"),
    # total_pages claims more but nothing to follow.
    ({"data": [row("m-a")], "total_pages": 4},
     "truncated_no_continuation"),
])
def test_partial_signals_are_incomplete(tmp_path, body, reason):
    svc, _t = seeded(tmp_path, [(200, body)])
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert result["reason"] == reason


def test_total_changing_between_pages_is_incomplete(tmp_path):
    svc, _t = seeded(tmp_path, [
        (200, {"data": [row("m-a")], "total": 3,
               "next_cursor": "c2"}),
        (200, {"data": [row("m-b"), row("m-c")], "total": 4}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert result["reason"] == "total_changed"


@pytest.mark.parametrize("extra", [
    {"has_more": "yes"},
    {"has_more": 2},
    {"total": -1},
    {"total": "many"},
    {"total": 1.5},
    {"total": True},
    {"page": -1},
    {"total_pages": 0},
    {"next_cursor": {"nested": 1}},
    {"next_cursor": "x" * 3000},
    {"next_cursor": "bad\x00cursor"},
    {"next_url": 42},
])
def test_invalid_pagination_fields_are_incomplete(tmp_path, extra):
    svc, _t = seeded(tmp_path, [
        (200, {"data": [row("m-a")], **extra}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert result["reason"] == "invalid_pagination_field"


def test_cross_origin_link_never_followed_key_not_sent(tmp_path):
    svc, transport = seeded(tmp_path, [
        (200, {"Link": '<https://evil.example/v1/models'
                       '?after=m-a>; rel="next"'},
         {"data": [row("m-a")]}),
    ])
    svc.store_key("nvidia", "nvapi-test-only-not-real")
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert result["reason"] == "invalid_next_link"
    # Baseline + the partial page only: the evil URL (which
    # would have carried the auth header) was never requested.
    assert len(transport.calls) == 2
    assert all("evil.example" not in url
               for url in transport.urls)


def test_same_origin_wrong_path_link_not_followed(tmp_path):
    svc, transport = seeded(tmp_path, [
        (200, {"Link": '<https://integrate.api.nvidia.com'
                       '/v1/admin/delete>; rel="next"'},
         {"data": [row("m-a")]}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert len(transport.calls) == 2


def test_huge_page_count_cap(tmp_path):
    counter = {"n": 0}

    def endless(url):
        counter["n"] += 1
        n = counter["n"]
        return (200, {"data": [row(f"m-{n}")],
                      "next_cursor": f"c-{n + 1}"})

    svc, transport = seeded(
        tmp_path, [endless] * (_MAX_CATALOGUE_PAGES + 10))
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert result["reason"] == "page_cap_exceeded"
    assert result["pages"] == _MAX_CATALOGUE_PAGES
    # Baseline + exactly the capped number of pages.
    assert len(transport.calls) == 1 + _MAX_CATALOGUE_PAGES


def test_cumulative_row_cap_is_incomplete(tmp_path):
    page1 = [row(f"a-{i}") for i in range(6000)]
    page2 = [row(f"b-{i}") for i in range(6000)]
    svc, _t = seeded(tmp_path, [
        (200, {"data": page1, "next_cursor": "c2"}),
        (200, {"data": page2}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert result["reason"] == "catalogue_too_large"


def test_deadline_exceeded_is_incomplete(tmp_path, monkeypatch):
    import friday.router.vault as vault
    svc, transport = seeded(tmp_path, [
        (200, {"data": [row("m-a")], "next_cursor": "c2"}),
        (200, {"data": [row("m-b"), row("m-c")]}),
    ])
    # Deadline already spent before page 2 is requested. The
    # service uses the module default via fetch defaults, so
    # shrink it through the fetch helper's own default lookup.
    monkeypatch.setattr(vault, "_CATALOGUE_POLL_DEADLINE_S",
                        0.000001)
    _ticks = iter(range(1000, 100000, 10))
    monkeypatch.setattr(vault.time, "monotonic",
                        lambda: float(next(_ticks)))
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert result["reason"] == "deadline_exceeded"
    assert len(transport.calls) == 2


def test_cursor_value_never_echoed(tmp_path):
    svc, _t = seeded(tmp_path, [
        (200, {"data": [row("m-a")],
               "next_cursor": "secret-looking-cursor"}),
        (500, {"error": "boom"}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert_preserved(svc, result)
    assert "secret-looking-cursor" not in str(result)


# ------------------------------------------------------- baseline
def test_incomplete_first_poll_establishes_no_baseline(tmp_path):
    svc, _t = make_service(tmp_path, [
        (200, {"data": [row("m-a")], "has_more": True}),
        (200, {"data": [row("m-a"), row("m-b")]}),
        (200, {"data": [row("m-a")]}),
    ])
    first = svc.poll_catalogue("nvidia")
    assert first["ok"] is False and first["incomplete"] is True
    assert "nvidia" not in svc.lifecycle.catalogues
    second = svc.poll_catalogue("nvidia")
    assert second["ok"] and second["baseline"] is True
    assert second["diff"]["removed"] == []
    third = svc.poll_catalogue("nvidia")
    assert third["ok"] and third["baseline"] is False
    assert third["diff"]["removed"] == ["m-b"]


def test_complete_first_poll_multipage_is_baseline(tmp_path):
    svc, _t = make_service(tmp_path, [
        (200, {"data": [row("m-a")], "next_cursor": "c2"}),
        (200, {"data": [row("m-b")]}),
    ])
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["baseline"] is True
    assert result["pages"] == 2 and result["models"] == 2
    assert result["diff"] == {"provider": "nvidia", "added": [],
                              "removed": [], "free_mark_lost": []}
    assert svc.lifecycle.catalogues["nvidia"] == ["m-a", "m-b"]


def test_large_complete_snapshot_stored_whole(tmp_path):
    # 6000 ids exceeds the old lifecycle snapshot cap (5000):
    # truncation would make the next diff invent removals.
    models = [f"m-{i}" for i in range(6000)]
    body = {"data": [row(m) for m in models]}
    svc, _t = make_service(tmp_path, [(200, body), (200, body)])
    assert svc.poll_catalogue("nvidia")["ok"]
    assert len(svc.lifecycle.catalogues["nvidia"]) == 6000
    result = svc.poll_catalogue("nvidia")
    assert result["ok"] and result["diff"]["removed"] == []
    assert result["diff"]["added"] == []


# ------------------------------------------- lifecycle / adapter
@pytest.mark.parametrize("complete", [False, None, "yes", 1])
def test_lifecycle_incomplete_diff_is_inert(complete):
    life = Lifecycle()
    life.set_chain(Role.PLANNER, [
        ChainEntry("nvidia", "m-a", "active", pinned=True)])
    life.on_catalogue(
        CatalogueDiff("nvidia", removed=[]),
        current=["m-a", "m-b"], free_current=["m-a"],
        not_free_current=[], complete=True)
    actions = life.on_catalogue(
        CatalogueDiff("nvidia", removed=["m-a"],
                      free_mark_lost=["m-b"]),
        current=["m-b"], free_current=[],
        not_free_current=["m-b"], complete=complete)
    assert actions == []
    entry = life.chains[Role.PLANNER][0]
    assert entry.state == "active" and entry.pinned
    assert life.catalogues["nvidia"] == ["m-a", "m-b"]
    assert life._unavailable == {}
    assert not life.notifications


def test_adapter_next_url_validation(tmp_path):
    svc, transport = make_service(tmp_path, [
        (200, {"data": [row("m-a")]}),
    ])
    adapter = svc.vault.adapter("nvidia")
    for bad in ("https://evil.example/v1/models?after=x",
                "http://integrate.api.nvidia.com/v1/models",
                "https://integrate.api.nvidia.com:8443"
                "/v1/models",
                "https://user:pass@integrate.api.nvidia.com"
                "/v1/models",
                "/v1/chat/completions",
                "javascript:alert(1)"):
        with pytest.raises(ValueError):
            adapter.list_models(url=bad)
    assert transport.calls == []  # nothing was ever sent
    resp = adapter.list_models(
        url="/v1/models?after=m%20a")
    assert resp.status == 200
    assert transport.urls == [NVIDIA_MODELS + "?after=m%20a"]


def test_fetch_helper_bounds_are_clamped(tmp_path):
    svc, transport = make_service(tmp_path, [
        (200, {"data": [row("m-a")], "next_cursor": "c2"}),
        (200, {"data": [row("m-b")]}),
    ])
    adapter = svc.vault.adapter("nvidia")
    # Absurd caller bounds cannot widen the hard caps; a
    # one-page cap makes the two-page catalogue incomplete.
    result = fetch_catalogue_snapshot(
        adapter, max_pages=10 ** 9, deadline_s=float("inf"))
    assert result["ok"] and result["pages"] == 2
    svc2, _t2 = make_service(tmp_path, [
        (200, {"data": [row("m-a")], "next_cursor": "c2"}),
        (200, {"data": [row("m-b")]}),
    ])
    capped = fetch_catalogue_snapshot(
        svc2.vault.adapter("nvidia"), max_pages=1)
    assert capped["ok"] is False
    assert capped["kind"] == "incomplete"
    assert capped["reason"] == "page_cap_exceeded"
    assert len(transport.calls) == 2

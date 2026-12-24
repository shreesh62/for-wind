"""Tough-b/c defect fixes: deterministic arithmetic verification,
subtask isolation, DuckDB chat data routing, form double-submit
guard, vision-503 OCR fallback, honest ability readiness, and
escalation degraded/429 fallback deadlines.

All expected numbers are the hand-verified ground truth from
research/tough-b.md and research/tough-c.md, never model output:
finance 61,999/23,001/17,000/6,001 (EMI-corrected 59,999/25,001/
8,001); business revenue 1,20,000, profit -1,000, break-even 42,
price-3,500 profit 19,000; shopping totals A 26,497 B 29,497
C 24,497, battery+storage B>A>C; data total 16,150.50, completed 9,
unique 12, median 800, excl-test 6,151.50; quote 4,950+891=5,841.
"""
from __future__ import annotations

import csv
import time
from decimal import Decimal
from pathlib import Path

import pytest

from friday.abilities import AbilityRegistry, AbilityUnavailable
from friday.abilities.adapters import (
    DataAdapter, DocumentsAdapter, ImageUnderstandingAdapter,
    OcrAdapter, chat_data_answer)
from friday.human import HumanOperator, RoutineStep, SubmitGuard
from friday.human.perception import Element, Observation
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileGate)
from friday.router import (
    Role, RouteRequest, RouterService, Sensitivity, TransportResponse,
    isolated_prompt, solve, split_subtasks, verify_answer)
from friday.router.routing import _model_family

FAKE_KEY = "fake-test-key-1234567890"

FINANCE = ("My monthly income is 85000. Expenses: rent 22000, "
           "food 15000, travel 6000, subscriptions 1499, EMI 12500, "
           "misc 5000. I want to save 20 percent of income. How "
           "much is left and what is the buffer?")
FINANCE_EMI_FIXED = FINANCE.replace("EMI 12500", "EMI 10500")
BUSINESS = ("Business check: price 3000 per customer, 40 customers, "
            "variable cost 2200 per customer, fixed costs 33000. "
            "What is the profit and break-even? At price 3500 what "
            "is the profit?")
SHOPPING = ("Compare phones: A: 24999, battery 5000 mAh, storage "
            "128 GB. B: 27999, battery 6000 mAh, storage 256 GB. "
            "C: 22999, battery 4500 mAh, storage 64 GB. Add case 999 "
            "and charger 499 to each. What are the totals?")


# ------------------------------------------------------------- arithmetic
def test_finance_model_buffer_mislabel_corrected():
    # Model gave expenses/left right but called the 17,000 savings
    # amount the buffer; true buffer 6,001 was never given.
    out = verify_answer(
        FINANCE,
        "Total expenses 61,999, left 23,001, savings 17,000, "
        "buffer 17,000.")
    assert out.corrected and not out.verified
    assert out.facts["total_expenses"] == Decimal(61999)
    assert out.facts["left"] == Decimal(23001)
    assert out.facts["savings"] == Decimal(17000)
    assert out.facts["buffer"] == Decimal(6001)
    assert "Buffer after savings: 6,001" in out.text


def test_finance_correct_answer_verified_and_emi_correction():
    out = verify_answer(
        FINANCE,
        "Total expenses 61,999. Left 23,001. Savings 17,000. "
        "Buffer 6,001.")
    assert out.verified and not out.corrected
    fixed = solve(FINANCE_EMI_FIXED)
    assert fixed.facts["total_expenses"] == Decimal(59999)
    assert fixed.facts["left"] == Decimal(25001)
    assert fixed.facts["buffer"] == Decimal(8001)


def test_business_model_disaster_corrected():
    # Model read price 3000 as 300, claimed profit 76,000 (true
    # -1,000), break-even 18 (true 42), alt profit 1,44,000.
    out = verify_answer(
        BUSINESS,
        "Revenue is strong. Profit 76,000 per month, break-even "
        "18 customers, at the higher price profit 1,44,000.")
    assert out.corrected
    assert out.facts["revenue"] == Decimal(120000)
    assert out.facts["profit"] == Decimal(-1000)
    assert out.facts["contribution_per_customer"] == Decimal(800)
    assert out.facts["break_even_customers"] == Decimal(42)
    assert out.facts["alt_price_profit"] == Decimal(19000)
    assert "76,000" not in out.text and "42 customers" in out.text


def test_business_correct_loss_phrasing_verified():
    out = verify_answer(
        BUSINESS,
        "Revenue 1,20,000. It is a loss of 1,000 per month. "
        "Break-even is 42 customers. At price 3,500 profit "
        "19,000.")
    assert out.verified, out.mismatches


def test_shopping_totals_and_ranking():
    solution = solve(SHOPPING)
    assert solution.facts["total_A"] == Decimal(26497)
    assert solution.facts["total_B"] == Decimal(29497)
    assert solution.facts["total_C"] == Decimal(24497)
    assert "Battery+storage ranking: B > A > C" in solution.rendered
    assert "Cheapest total: C" in solution.rendered
    # Model ranked C first for battery+storage and invented totals.
    out = verify_answer(SHOPPING, "C total 23,000 is best overall, "
                                  "then A, then B.")
    assert out.corrected and "29,497" in out.text


def test_quote_total_error_caught():
    question = ("Check this quote: subtotal 4950, tax 891, total "
                "5854.50. Is the total correct?")
    out = verify_answer(question, "Yes, the total 5,854.50 is "
                                  "correct.")
    assert out.corrected
    assert out.facts["correct_total"] == Decimal(5841)
    assert "wrong by 13.50" in out.text


def test_plain_arithmetic_lane():
    assert solve("what is 85000 minus 22000 minus 15000") \
        .facts["result"] == Decimal(48000)
    assert solve("calculate 20 percent of 85000") \
        .facts["result"] == Decimal(17000)
    out = verify_answer("calculate 20 percent of 85000",
                        "That is 15,000.")
    assert out.corrected and "17,000" in out.text


def test_budget_leak_removed_when_no_budget_stated():
    out = verify_answer(
        "Compare phones A and B for battery",
        "Within your Rs 25,000 budget, C is best. "
        "It has good battery life.")
    assert out.corrected and out.kind == "budget_leak"
    assert "25,000" not in out.text
    assert "good battery" in out.text


# -------------------------------------------------------- subtask isolation
def test_subtasks_split_and_isolated():
    text = ("Plan a 3-day Goa trip under Rs 25000 with itinerary "
            "and budget table. Also compare phones A: 24999 and "
            "B: 27999 and tell me the totals with case and charger.")
    subtasks = split_subtasks(text)
    assert len(subtasks) == 2
    assert "25000" in subtasks[0].text
    assert "25000" not in subtasks[1].text
    prompt = isolated_prompt(subtasks[1])
    assert "25000" not in prompt
    assert "do not invent one" in prompt


class FakeTransport:
    def __init__(self, handler=None):
        self.calls = []
        self.handler = handler or self._default

    def _default(self, method, url, headers, payload, timeout):
        content = "ok"
        prompt = str(payload)
        if "Goa" in prompt:
            content = "Goa plan within Rs 25,000."
        elif "phones" in prompt:
            content = "Phone totals compared."
        return TransportResponse(200, {}, {"choices": [{"message": {
            "content": content}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 1}})

    def __call__(self, method, url, headers, payload, timeout):
        self.calls.append({"url": url, "payload": payload,
                           "timeout": timeout})
        return self.handler(method, url, headers, payload, timeout)


def keyed_service(tmp_path, transport=None, providers=(
        "nvidia", "gemini", "cloudflare", "openrouter",
        "sambanova")):
    profile = Profile(user_name="Test User")
    svc = RouterService(
        profile, CredentialBroker(profile, InMemoryBackend()),
        tmp_path, transport=transport or FakeTransport())
    for pid in providers:
        svc.store_key(pid, FAKE_KEY)
    return svc


def test_router_isolates_subtasks_no_budget_leak(tmp_path):
    transport = FakeTransport()
    svc = keyed_service(tmp_path, transport)
    result = svc.router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content":
          "Plan a 3-day Goa trip under Rs 25000 with itinerary and "
          "budget table. Also compare phones A: 24999 and B: 27999 "
          "and tell me the totals with case 999 and charger "
          "499."}])
    assert result.ok, result.detail
    # Travel goes to the model alone; shopping totals are computed
    # deterministically from the isolated subtask. Either way the
    # Rs 25,000 travel budget cannot leak into the phone answer.
    assert len(transport.calls) == 1
    assert "phones" not in str(transport.calls[0]["payload"])
    assert "1)" in result.text and "2)" in result.text
    assert "26,497" in result.text and "29,497" in result.text


def test_router_finance_deterministic_no_model_arithmetic(tmp_path):
    # Even with a keyed model available, supplied-number finance is
    # computed directly; the model is never asked to do arithmetic.
    transport = FakeTransport()
    svc = keyed_service(tmp_path, transport)
    result = svc.router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": FINANCE}])
    assert result.ok and result.verified and result.bypass
    assert transport.calls == []
    assert "Buffer after savings: 6,001" in result.text


def test_chat_data_and_finance_end_to_end_no_key(tmp_path,
                                                 monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import ProfileStore
    write_sales(tmp_path / "work" / "data" / "sales.csv")
    profile = Profile(user_name="T", autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    out = panel.conversation.handle(
        "analyse work/data/sales.csv and tell total revenue")
    assert out["status"] == "done", out
    assert "16,150.50" in out["answer"]
    out = panel.conversation.handle(FINANCE)
    assert out["status"] == "done", out
    assert "6,001" in out["answer"]


# ------------------------------------------------------------------- data
SALES_ROWS = [
    ("O1", "2026-10-03", "North", "ESP32 kit", "a@x.com",
     "1200.00", "completed"),
    ("O2", "2026-10-05", "South", "Sensor", "b@x.com",
     "450.50", "completed"),
    ("O3", "2026-10-05", "North", "ESP32 kit", "c@x.com",
     "1200.00", "completed"),
    ("O4", "2026-10-11", "", "Sensor", "d@x.com",
     "450.50", "completed"),
    ("O5", "2026-11-02", "South", "Motor", "e@x.com",
     "-800.00", "refund"),
    ("O6", "2026-11-04", "South", "Motor", "e@x.com",
     "800.00", "completed"),
    ("O7", "2026-11-09", "North", "Sensor", "test@example.com",
     "9999.00", "completed"),
    ("O8", "2026-11-15", "East", "ESP32 kit", "f@x.com",
     "1200.00", "cancelled"),
    ("O9", "2026-12-01", "East", "Motor", "g@x.com",
     "800.00", "completed"),
    ("O10", "2026-12-02", "East", "Sensor", "h@x.com",
     "450.50", "completed"),
    ("O3", "2026-10-05", "North", "ESP32 kit", "c@x.com",
     "1200.00", "completed"),  # duplicate id counts once
    ("O11", "2026-12-10", "North", "Motor", "i@x.com",
     "800.00", "completed"),
    ("O12", "2026-12-12", "South", "ESP32 kit", "j@x.com",
     "1200.00", "refund"),
]


def write_sales(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["order_id", "date", "region", "product",
                         "customer", "amount", "status"])
        writer.writerows(SALES_ROWS)
    return path


def assert_sales_facts(facts):
    assert facts["unique_rows"] == 12
    assert facts["completed_rows"] == 9
    assert facts["total"] == 16150.5
    assert facts["total_excl_test"] == 6151.5
    assert facts["median"] == 800
    assert facts["refund_rows"] == 2
    assert facts["by_region"] == {
        "North": 13199, "South": 1250.5, "East": 1250.5,
        "UNKNOWN": 450.5}
    assert facts["by_month"] == {
        "2026-10": 3301, "2026-11": 10799, "2026-12": 2050.5}
    assert facts["product_counts"] == {
        "Sensor": 4, "Motor": 3, "ESP32 kit": 2}


def test_data_adapter_exact_duckdb_or_builtin(tmp_path):
    path = write_sales(tmp_path / "sales.csv")
    out = DataAdapter().analyse_csv(path, "total revenue?")
    assert out["engine"] in ("duckdb", "builtin-csv-exact")
    assert_sales_facts(out["facts"])
    assert "16,150.50" in out["text"]


def test_chat_data_question_routes_to_sql_no_model(tmp_path):
    write_sales(tmp_path / "work" / "data" / "sales.csv")
    transport = FakeTransport()
    svc = keyed_service(tmp_path, transport)
    result = svc.router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content":
          "analyse work/data/sales.csv and tell total revenue"}])
    assert result.ok and result.verified
    assert transport.calls == []          # model never totals a CSV
    assert "16,150.50" in result.text
    assert "6,151.50" in result.text
    assert result.model in ("duckdb", "builtin-csv-exact")


def test_chat_data_missing_file_honest_no_fabrication(tmp_path):
    out = chat_data_answer(
        "analyse work/data/missing.csv total revenue", [tmp_path])
    assert out is not None and not out["ok"]
    assert "will not guess" in out["text"]
    assert chat_data_answer("delete sales.csv", [tmp_path]) is None
    assert chat_data_answer("hello there", [tmp_path]) is None


def test_inline_csv_exact(tmp_path):
    path = write_sales(tmp_path / "sales.csv")
    text = ("Analyse this sales data, total revenue:\n"
            + path.read_text(encoding="utf-8"))
    out = chat_data_answer(text, [])
    assert out is not None and out["ok"]
    assert_sales_facts(out["facts"])


# ------------------------------------------------------- abilities honesty
def test_abilities_readiness_honest_install_hints():
    registry = AbilityRegistry(spec_probe=lambda module: False,
                               which=lambda binary: None)
    ocr = registry.status("rapidocr")
    assert ocr["state"] == "not_installed"
    assert ocr["ready"] is False and ocr["usable_now"] is False
    assert ocr["install_hint"].startswith(
        "pip install rapidocr==3.10.0")
    assert "install on first use" not in ocr["detail"]
    assert "will not download" in ocr["detail"]
    with pytest.raises(AbilityUnavailable):
        registry.load("rapidocr")
    duck = registry.status("duckdb")
    assert duck["ready"] is False and duck["usable_now"] is True
    assert "builtin fallback" in duck["detail"]
    assert registry.load("duckdb") is not None
    omni = registry.status("omniparser")
    assert omni["state"] == "interface"
    assert omni["ready"] is False and omni["usable_now"] is False
    assert registry.status("hinglish")["usable_now"] is True
    # office-write needs docx AND openpyxl; one missing = not ready
    partial = AbilityRegistry(
        spec_probe=lambda module: module == "docx",
        which=lambda binary: None)
    assert partial.status("office-write")["state"] == "not_installed"


# ------------------------------------------------------------ vision 503
def test_vision_503_honest_ocr_fallback(tmp_path, monkeypatch):
    image = tmp_path / "invoice.png"
    image.write_bytes(b"fake-png")

    def no_ocr(self, path):
        raise AbilityUnavailable(
            "RapidOCR not installed; pip install rapidocr==3.10.0")
    monkeypatch.setattr(OcrAdapter, "read", no_ocr)
    out = ImageUnderstandingAdapter().understand(
        image,
        vision=lambda path: {
            "ok": False, "status": 503,
            "detail": "content safety screening is temporarily "
                      "unavailable"})
    assert out["ok"] is False and out["text"] == ""
    assert "503" in out["detail"]
    assert "pip install rapidocr==3.10.0" in out["detail"]
    assert "No image text was guessed" in out["detail"]
    assert "2891" not in out["detail"]     # nothing invented

    monkeypatch.setattr(
        OcrAdapter, "read",
        lambda self, path: {"ok": True, "text": "INV-2049 total "
                             "2891.59", "lines": [], "warning": "",
                             "confidence": 0.9})
    out = ImageUnderstandingAdapter().understand(
        image, vision=lambda path: {"ok": False, "status": 503,
                                    "detail": "screening down"})
    assert out["ok"] and out["engine"] == "rapidocr"
    assert "2891.59" in out["text"]
    assert "503" in out["fallback_from"]


def test_documents_image_routes_to_ocr_honestly(tmp_path,
                                                monkeypatch):
    image = tmp_path / "invoice.png"
    image.write_bytes(b"fake-png")
    monkeypatch.setattr(
        OcrAdapter, "read",
        lambda self, path: (_ for _ in ()).throw(
            AbilityUnavailable("RapidOCR not installed; pip "
                               "install rapidocr==3.10.0")))
    out = DocumentsAdapter().convert(image)
    assert out["ok"] is False and out["markdown"] == ""
    assert "rapidocr" in out["detail"]


# ------------------------------------------------------------ form guard
class FormSite:
    name = "browser"

    def __init__(self):
        self.url = "about:blank"
        self.clicks = []
        self.submit_outcome = "success"   # success|error|silent

    def observe(self):
        if self.url == "form":
            elements = (Element("e1", "textbox", "Email"),
                        Element("e2", "button", "Submit"))
            return Observation("browser", "Register", "form",
                               elements, "Register Email Submit",
                               source="fake")
        if self.url == "done":
            return Observation("browser", "Done", "done", (),
                               "Registration complete", source="fake")
        if self.url == "error":
            return Observation(
                "browser", "Register", "error",
                (Element("e2", "button", "Submit"),),
                "Validation error: invalid email, please correct",
                source="fake")
        return Observation("browser", "Blank", self.url, (), "",
                           source="fake")

    def open(self, target):
        self.url = target

    def click(self, element):
        self.clicks.append(element.label)
        if element.label == "Submit":
            self.url = {"success": "done", "error": "error",
                        "silent": "form"}[self.submit_outcome]

    def type_text(self, element, text):
        pass

    def press_key(self, key):
        pass

    def scroll(self, direction="down", amount=3):
        pass

    def screenshot(self):
        return "fake"


def form_operator(site):
    profile = Profile(user_name="Test",
                      autonomy_preset="limitless")
    return HumanOperator(site, ProfileGate(profile),
                         pace_seconds=0, sleeper=lambda s: None)


def submit_steps():
    return [RoutineStep("open", "form", expect="Register"),
            RoutineStep("click", "Submit",
                        expect="Registration complete")]


def test_form_double_submit_blocked():
    site = FormSite()
    op = form_operator(site)
    assert op.run("register for event", "browser",
                  submit_steps(),
                  preapproved=True).ok
    site.url = "about:blank"
    second = op.run("register for event", "browser",
                    submit_steps(), preapproved=True)
    assert not second.ok
    assert "double-submit guard" in second.steps[-1].evidence
    assert site.clicks.count("Submit") == 1   # no duplicate created


def test_form_explicit_failure_releases_guard_for_retry():
    site = FormSite()
    site.submit_outcome = "error"             # validation 422 page
    op = form_operator(site)
    assert not op.run("register for event", "browser",
                      submit_steps(),
                  preapproved=True).ok
    site.submit_outcome = "success"           # corrected retry
    site.url = "about:blank"
    assert op.run("register for event", "browser",
                  submit_steps(),
                  preapproved=True).ok
    assert site.clicks.count("Submit") == 2


def test_form_unverified_submit_blocks_identical_retry():
    site = FormSite()
    site.submit_outcome = "silent"            # may have landed
    op = form_operator(site)
    assert not op.run("register for event", "browser",
                      submit_steps(),
                  preapproved=True).ok
    site.url = "about:blank"
    second = op.run("register for event", "browser",
                    submit_steps(), preapproved=True)
    assert not second.ok
    assert "submitted_unverified" in second.steps[-1].evidence
    assert site.clicks.count("Submit") == 1


def test_submit_guard_key_changes_with_field_text():
    guard = SubmitGuard(ttl_s=60, clock=lambda: 1000.0)
    step = RoutineStep("click", "Submit", text="a@x.com")
    key = guard.key_for("register", step, "https://x.example/form")
    guard.record(key, "succeeded")
    assert guard.check(key) == (False, "succeeded")
    changed = RoutineStep("click", "Submit", text="b@x.com")
    assert guard.check(guard.key_for(
        "register", changed, "https://x.example/form"))[0] is True
    guard.reset(key)
    assert guard.check(key)[0] is True


# ---------------------------------------------- escalation fallback/deadline
def test_primary_deadline_reserve_keeps_fallback_alive(tmp_path):
    timeouts = []

    def handler(method, url, headers, payload, timeout):
        timeouts.append(timeout)
        if len(timeouts) == 1:
            time.sleep(min(timeout, 1.3))     # slow/degraded primary
            return TransportResponse(0, {}, None,
                                     text="transport error: timeout")
        return TransportResponse(200, {}, {"choices": [{"message": {
            "content": "recovered"}}]})

    svc = keyed_service(tmp_path, FakeTransport(handler))
    started = time.monotonic()
    result = svc.router.execute(
        RouteRequest(role=Role.EXECUTOR,
                     sensitivity=Sensitivity.PUBLIC, deadline_s=2.0),
        [{"role": "user", "content": "do it"}])
    elapsed = time.monotonic() - started
    assert result.ok and result.used_fallback
    assert timeouts[0] <= 1.21               # 60% cap, 40% reserved
    assert timeouts[1] >= 0.6                # fallback got its share
    assert elapsed < 2.3                     # shared deadline honoured


@pytest.mark.parametrize("status,body", [
    (429, {"error": {"message": "rate limited"}}),
    (400, {"error": {"message": "model DEGRADED upstream"}}),
    (503, {"error": {"message": "content safety screening is "
                             "temporarily unavailable"}}),
])
def test_degraded_429_503_fall_back_immediately(tmp_path, status,
                                                body):
    state = {"calls": 0}

    def handler(method, url, headers, payload, timeout):
        state["calls"] += 1
        if state["calls"] == 1:
            headers_out = {"Retry-After": "30"} if status == 429 \
                else {}
            return TransportResponse(status, headers_out, body)
        return TransportResponse(200, {}, {"choices": [{"message": {
            "content": "fallback ok"}}]})

    svc = keyed_service(tmp_path, FakeTransport(handler))
    started = time.monotonic()
    result = svc.router.execute(
        RouteRequest(role=Role.CODER,
                     sensitivity=Sensitivity.PUBLIC),
        [{"role": "user", "content": "fix the bug"}])
    assert result.ok and result.used_fallback
    assert state["calls"] == 2
    assert time.monotonic() - started < 5    # never sleeps Retry-After


def test_vision_fallback_avoids_same_family_and_hints_ocr(tmp_path):
    assert _model_family(
        "nvidia/nemotron-3.5-super-vl-120b-a12b") == _model_family(
        "nvidia/nemotron-3.5-super-vl:free")

    def handler(method, url, headers, payload, timeout):
        return TransportResponse(503, {}, {"error": {
            "message": "content safety screening is temporarily "
                       "unavailable"}})

    svc = keyed_service(tmp_path, FakeTransport(handler),
                        providers=("nvidia", "openrouter"))
    decision = svc.router.route(RouteRequest(
        role=Role.VISION, sensitivity=Sensitivity.PUBLIC,
        modalities=("text", "image")))
    assert decision.primary is not None
    assert "super-vl" not in decision.primary.model
    if decision.fallback is not None:
        assert _model_family(decision.fallback.model) != \
            _model_family(decision.primary.model)
    result = svc.router.execute(
        RouteRequest(role=Role.VISION,
                     sensitivity=Sensitivity.PUBLIC,
                     modalities=("text", "image")),
        [{"role": "user", "content": "read this invoice image"}])
    assert not result.ok
    assert "OCR/document path" in result.detail
    assert "rapidocr==3.10.0" in result.detail
    assert "no image text was guessed" in result.detail

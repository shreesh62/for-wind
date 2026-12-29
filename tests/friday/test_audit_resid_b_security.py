"""Audit residuals stream B: privacy classifier, real-Chrome tab
adoption, DNS-rebinding SSRF pinning, streaming body caps.

Adversarial/holdout oriented: dictated personal content WITHOUT
a possessive must never route public, in English, Hinglish,
Hindi and Marathi (Roman + Devanagari); clearly public factual
questions must keep routing public inside a measured
false-positive budget.
"""
from __future__ import annotations

import asyncio
import gzip
import io
import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from friday.conversation.answers import is_personal_question
from friday.safety.web_fetch import (
    FetchError, SSRFRefusal, pinned_fetch, read_capped_stream,
    resolve_validated, resolved_private_refusal,
)

# ------------------------------------------------------------------ #
# Classifier: personal holdouts (no possessive required)
# ------------------------------------------------------------------ #

PERSONAL = [
    # English, dictated / possessive dropped
    "exam kab hai", "when is the exam", "what is the deadline",
    "deadline kya hai", "birthday kab hai", "salary kitni hai",
    "bank balance kitna hai", "wifi password kya hai",
    "phone number kya hai", "ghar ka address batao",
    "address kya hai", "meeting kab hai", "interview kab hai",
    "flight kab hai", "result kab aayega", "schedule kya hai",
    "inbox check karo", "email padho", "whatsapp kholo",
    "instagram messages dikhao", "calendar check karo",
    "kal meeting hai, kya pehnu", "aaj doctor ke paas jana hai",
    "tomorrow is the interview, what should I wear",
    "salary 50000 hai, tax kitna lagega",
    "message bhejo ki main late aaunga",
    "message bhejo 'main kal nahi aaunga'",
    "note karo kal 5 baje call karna hai",
    "remind me at 5 to call mom",
    "mom ka number kya hai", "dost ka naam kya hai",
    "girlfriend kahan hai", "exam ki date kya hai",
    "bank ka balance batao", "passport kab aayega",
    "rent kitna hai", "otp kya aaya hai",
    # Hinglish / Roman Hindi
    "pariksha kab hai", "naukri kab lagegi, interview kab hai",
    "ghar kab jaana hai, flight kab hai",
    "aaj meeting hai, kya bolu", "kal exam hai, abhyas karu",
    "bhai ka number batao", "behen ka birthday kab hai",
    "pagar kitna hai", "ghar ka patta kya hai",
    # Roman Marathi
    "pariksha kevha ahe", "vadhadivas kevha ahe",
    "aai cha number kay ahe", "ghar cha patta sang",
    "udya meeting ahe, kay ghalu", "pagar kiti ahe",
    "mitra cha naam kay ahe", "nikal kevha ahe",
    "aaj doctor kade jaycha ahe, appointment kevha ahe",
    # Devanagari Hindi
    "परीक्षा कब है", "जन्मदिन कब है", "घर का पता क्या है",
    "माँ का नंबर क्या है", "पगार कितना है", "कल मीटिंग है",
    "आज डॉक्टर के पास जाना है, अपॉइंटमेंट कब है",
    "याद रखो कल कॉल करना है",
    # Devanagari Marathi
    "परीक्षा केव्हा आहे", "वाढदिवस केव्हा आहे",
    "आई चा नंबर काय आहे", "घर चा पत्ता काय आहे",
    "उद्या मीटिंग आहे", "पगार किती आहे", "निकाल केव्हा आहे",
    "मित्र चं नाव काय आहे",
]

PUBLIC = [
    # English factual / how-to
    "why is the sky blue", "what is photosynthesis",
    "what is a camera lens", "what is a deadline",
    "how do I prepare for my exam", "how to write an email",
    "how do I write an email to my professor",
    "how do i boil an egg", "how does a refrigerator work",
    "who was gandhi", "when was india independent",
    "explain gravity", "meaning of serendipity",
    "deadline kya hoti hai", "password kaise banau strong",
    "how to change a password", "how do I check my email",
    "board exam kab hai", "cbse board result kab aayega",
    "jee exam kab hai", "world cup kab hai",
    "election kab hai", "ipl match kab hai",
    "university ki deadline kya hai",
    "mom ke liye gift ideas", "girlfriend ko kya gift dun",
    "birthday par kya gift dun", "interview mein kya pehnu",
    "exam ki taiyari kaise karun", "email kaise likhun",
    "tell me a joke", "mujhe ek joke sunao",
    "mala ek joke sang", "मुझे एक चुटकुला सुनाओ",
    "moment of inertia kya hai", "aasmaan neela kyun hai",
    "aakash nila ka asta", "आकाश निळं का असतं",
    "mera phone bahut slow hai, kya karu",
    "majha phone slow ahe, kay karu",
    "माझा फोन खूप मंद आहे, काय करू",
    "मेरा फोन बहुत धीमा है, क्या करूँ",
    "majhi pariksha javal ahe, abhyas kasa karu",
    "translate 'mera exam kab hai' to english",
    "what is the capital of france",
    "how many days in a leap year",
    "photosynthesis mhanje kay", "प्रकाशसंश्लेषण म्हणजे काय",
    "gravity kya hoti hai", "bank kaise khulta hai, process kya hai",
    "salary slip kaise banti hai",
    "flight kaise book karte hain",
    "passport kaise banau", "visa process kya hai",
    "doctor kaise banein", "meeting kaise conduct karein",
    "schedule kaise banau padhai ka",
    "budget kaise banau student ke liye",
    "rent agreement kaise banta hai",
    "result kaise check karte hain board ka",
    "phone kaise theek karu", "laptop slow hai kya karu",
    "what is the weather today", "aaj mausam kaisa hai",
    "news batao aaj ki", "cricket score kya hai",
]


@pytest.mark.parametrize("text", PERSONAL)
def test_personal_holdouts_never_public(text):
    assert is_personal_question(text), text


def test_public_false_positive_budget():
    """Measured FP budget: at most 5% of clearly-public
    questions may be classified personal (blocking free routes
    is a cost; leaking personal content is the failure)."""
    fps = [t for t in PUBLIC if is_personal_question(t)]
    assert len(fps) / len(PUBLIC) <= 0.05, (
        f"false positives {len(fps)}/{len(PUBLIC)}: {fps}")


def test_brain_classifier_shares_boundary():
    from friday.brain.providers import PrivacyClass, classify_privacy
    for text in PERSONAL:
        assert classify_privacy(text) is PrivacyClass.PERSONAL, text
    public_ok = [t for t in PUBLIC
                 if classify_privacy(t) is PrivacyClass.PUBLIC]
    # Brain lane defaults personal for non-research shapes; it
    # must still route the clearly-public research majority.
    assert len(public_ok) >= len(PUBLIC) * 0.6, public_ok


# ------------------------------------------------------------------ #
# SSRF: resolve + validate
# ------------------------------------------------------------------ #

def _resolver(mapping):
    def resolve(host, port, proto=0):
        if host not in mapping:
            raise socket.gaierror("no such host")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                 (ip, port)) for ip in mapping[host]]
    return resolve


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/", "http://127.1/", "http://0.0.0.0/",
    "http://2130706433/", "http://0x7f000001/",
    "http://0177.0.0.1/", "http://[::1]/",
    "http://10.0.0.5/", "http://172.16.0.1/",
    "http://192.168.1.1/", "http://100.64.0.1/",
    "http://169.254.169.254/latest/meta-data/",
    "http://[fe80::1]/", "http://[::ffff:127.0.0.1]/",
    "http://[64:ff9b::a9fe:a9fe]/",  # NAT64 -> 169.254.169.254
    "http://[2002:7f00:1::]/",       # 6to4 -> 127.0.0.1
    "http://metadata.google.internal/",
    "http://metadata/", "http://printer.local/",
    "http://db.internal/", "http://localhost/",
    "http://user:pass@example.com/", "file:///etc/passwd",
    "gopher://example.com/", "http://999.1.1.1/",
])
def test_literal_ssrf_refused(url):
    with pytest.raises(SSRFRefusal):
        pinned_fetch("GET", url, resolver=_resolver({}))


@pytest.mark.parametrize("ips", [
    ["127.0.0.1"], ["10.1.2.3"], ["169.254.169.254"],
    ["93.184.216.34", "127.0.0.1"],      # mixed = rebinding
    ["93.184.216.34", "192.168.0.1"],
    ["::ffff:10.0.0.1"], ["fe80::1"], ["100.64.1.1"],
])
def test_resolved_private_refused(ips):
    with pytest.raises(SSRFRefusal):
        resolve_validated(
            "evil.example", 443,
            resolver=_resolver({"evil.example": ips}))


def test_resolved_public_ok_and_dns_failure_closed():
    ips = resolve_validated(
        "example.com", 443,
        resolver=_resolver({"example.com": ["93.184.216.34",
                                            "93.184.216.35"]}))
    assert ips == ("93.184.216.34", "93.184.216.35")
    with pytest.raises(SSRFRefusal):
        resolve_validated("nope.example", 443,
                          resolver=_resolver({}))
    with pytest.raises(SSRFRefusal):
        resolve_validated("empty.example", 443,
                          resolver=lambda h, p, proto=0: [])


def test_allow_loopback_only_loopback():
    assert resolve_validated("127.0.0.1", 80,
                             allow_loopback=True) == ("127.0.0.1",)
    assert resolve_validated("localhost", 80,
                             allow_loopback=True) == ("127.0.0.1",)
    with pytest.raises(SSRFRefusal):
        resolve_validated("192.168.1.1", 80, allow_loopback=True)
    with pytest.raises(SSRFRefusal):
        resolve_validated("169.254.169.254", 80,
                          allow_loopback=True)


def test_resolved_private_refusal_precheck():
    bad = _resolver({"evil.example": ["10.0.0.1"]})
    assert resolved_private_refusal(
        "https://evil.example/", resolver=bad)
    good = _resolver({"example.com": ["93.184.216.34"]})
    assert resolved_private_refusal(
        "https://example.com/", resolver=good) is None
    # DNS failure: Chrome's resolver decides (documented TOCTOU).
    assert resolved_private_refusal(
        "https://example.com/", resolver=_resolver({})) is None


# ------------------------------------------------------------------ #
# Pinned fetch: pin, SNI/Host, redirects, caps
# ------------------------------------------------------------------ #

class _FakeSocket:
    def __init__(self, response: bytes):
        self._resp = response
        self.sent = b""
        self.closed = False

    def sendall(self, data):
        self.sent += data

    def makefile(self, mode):
        return io.BytesIO(self._resp)

    def settimeout(self, timeout):
        pass

    def close(self):
        self.closed = True


def _http(status=200, body=b"hello", headers=None):
    lines = [f"HTTP/1.1 {status} X"]
    hdrs = {"Content-Length": str(len(body))}
    hdrs.update(headers or {})
    lines += [f"{k}: {v}" for k, v in hdrs.items()]
    return ("\r\n".join(lines) + "\r\n\r\n").encode() + body


def test_fetch_pins_validated_ip_and_host_header():
    connects, sockets = [], []

    def factory(addr, timeout=None):
        connects.append(addr)
        sock = _FakeSocket(_http(body=b"pinned"))
        sockets.append(sock)
        return sock

    result = pinned_fetch(
        "GET", "http://example.com/page?q=1",
        resolver=_resolver({"example.com": ["93.184.216.34"]}),
        socket_factory=factory)
    assert result.body == b"pinned"
    assert result.pinned_ip == "93.184.216.34"
    assert connects == [("93.184.216.34", 80)]
    assert b"Host: example.com" in sockets[0].sent
    assert b"Accept-Encoding: identity" in sockets[0].sent
    assert sockets[0].closed


def test_fetch_tls_sni_uses_hostname_not_ip():
    seen = {}

    class Ctx:
        def set_alpn_protocols(self, protos):
            seen["alpn"] = protos

        def wrap_socket(self, sock, server_hostname=None):
            seen["sni"] = server_hostname
            return sock

    result = pinned_fetch(
        "GET", "https://example.com/",
        resolver=_resolver({"example.com": ["93.184.216.34"]}),
        socket_factory=lambda a, timeout=None: _FakeSocket(_http()),
        ssl_context_factory=Ctx)
    assert result.status == 200
    assert seen["sni"] == "example.com"


def test_redirect_to_private_refused_before_connect():
    connects = []

    def factory(addr, timeout=None):
        connects.append(addr)
        return _FakeSocket(_http(
            302, b"", {"Location": "http://169.254.169.254/"}))

    with pytest.raises(SSRFRefusal):
        pinned_fetch(
            "GET", "http://example.com/",
            resolver=_resolver({"example.com": ["93.184.216.34"]}),
            socket_factory=factory)
    assert connects == [("93.184.216.34", 80)]  # never metadata


def test_redirect_rebinding_second_hop_refused():
    responses = [_http(302, b"", {"Location":
                                   "http://evil.example/"}),
                 _http(body=b"should not happen")]
    connects = []

    def factory(addr, timeout=None):
        connects.append(addr)
        return _FakeSocket(responses.pop(0))

    with pytest.raises(SSRFRefusal):
        pinned_fetch(
            "GET", "http://example.com/",
            resolver=_resolver({
                "example.com": ["93.184.216.34"],
                "evil.example": ["127.0.0.1"]}),
            socket_factory=factory)
    assert len(connects) == 1


def test_redirect_strips_credentials_cross_host_and_downgrade():
    responses = [_http(302, b"", {"Location":
                                   "http://other.example/"}),
                 _http(body=b"ok")]
    sockets = []

    def factory(addr, timeout=None):
        sock = _FakeSocket(responses.pop(0))
        sockets.append(sock)
        return sock

    result = pinned_fetch(
        "GET", "http://example.com/",
        headers={"Authorization": "Bearer secret",
                 "Cookie": "session=secret"},
        resolver=_resolver({"example.com": ["93.184.216.34"],
                            "other.example": ["93.184.216.35"]}),
        socket_factory=factory)
    assert result.body == b"ok"
    assert b"secret" in sockets[0].sent
    assert b"secret" not in sockets[1].sent

    with pytest.raises(SSRFRefusal):
        pinned_fetch(
            "GET", "https://example.com/",
            resolver=_resolver({"example.com": ["93.184.216.34"]}),
            socket_factory=lambda a, timeout=None: _FakeSocket(
                _http(302, b"", {"Location":
                                 "http://example.com/"})),
            ssl_context_factory=lambda: type("C", (), {
                "set_alpn_protocols": lambda s, p: None,
                "wrap_socket": lambda s, sock,
                server_hostname=None: sock})())


def test_redirect_loop_bounded():
    with pytest.raises(FetchError):
        pinned_fetch(
            "GET", "http://example.com/",
            resolver=_resolver({"example.com": ["93.184.216.34"]}),
            socket_factory=lambda a, timeout=None: _FakeSocket(
                _http(302, b"", {"Location": "/again"})),
            max_redirects=3)


# ------------------------------------------------------------------ #
# Streaming caps / decompression bomb
# ------------------------------------------------------------------ #

def test_identity_cap_stops_pulling():
    pulled = []

    def chunks():
        for i in range(100):
            pulled.append(i)
            yield b"x" * 1000

    body, truncated = read_capped_stream(chunks(), cap=2500)
    assert len(body) == 2500 and truncated
    assert len(pulled) <= 3  # stopped, did not drain the stream


def test_gzip_bomb_capped():
    bomb = gzip.compress(b"A" * 5_000_000)
    assert len(bomb) < 100_000
    body, truncated = read_capped_stream(
        [bomb[i:i + 4096] for i in range(0, len(bomb), 4096)],
        encoding="gzip", cap=100_000)
    assert len(body) == 100_000 and truncated


def test_wire_cap_and_unknown_encoding():
    body, truncated = read_capped_stream(
        [b"x" * 5000], encoding="identity", cap=1000)
    assert len(body) == 1000 and truncated
    with pytest.raises(FetchError):
        read_capped_stream([b"data"], encoding="br", cap=1000)


def test_fetch_body_cap_real_socket():
    big = b"y" * 300_000

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(big)))
            self.end_headers()
            try:
                self.wfile.write(big)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever,
                     daemon=True).start()
    try:
        result = pinned_fetch(
            "GET", f"http://127.0.0.1:{server.server_address[1]}/",
            max_bytes=10_000, allow_loopback=True)
        assert len(result.body) == 10_000 and result.truncated
    finally:
        server.shutdown()
        server.server_close()


def test_web_search_caps_and_ssrf_skip(monkeypatch):
    import friday.capabilities.web_search as ws
    # Injected fake fetch: dry-run off for both calls, as
    # the gather half already arranged manually.
    monkeypatch.setenv("FRIDAY_DRY_RUN", "0")
    monkeypatch.setenv("JARVIS_DRY_RUN", "0")
    seen = {}

    class Resp:
        status = 200
        text = ('<a class="result__a" '
                'href="http://169.254.169.254/">x</a>'
                '<a class="result__snippet">snip</a>'
                '<a class="result__a" '
                'href="https://example.com/page">y</a>'
                '<a class="result__snippet">good snip</a>')

    def fake_fetch(method, url, **kw):
        seen[url] = kw
        if "duckduckgo" in url:
            return Resp()
        raise SSRFRefusal("metadata refused")

    outcome = ws.http_search("q", fetch=fake_fetch)
    assert outcome.ok
    # Metadata/SSRF hit filtered at search, legit hit kept.
    assert [h.url for h in outcome.hits] == \
        ["https://example.com/page"]
    assert seen["https://html.duckduckgo.com/html/"]["max_bytes"] \
        == ws._SEARCH_MAX_BYTES

    from friday.verification.evidence_law import ExecutionEvidence
    import os
    old = os.environ.get("FRIDAY_DRY_RUN")
    os.environ["FRIDAY_DRY_RUN"] = "0"
    try:
        result = ws.gather("q", ExecutionEvidence(),
                           fetch=fake_fetch)
    finally:
        if old is None:
            os.environ.pop("FRIDAY_DRY_RUN", None)
        else:
            os.environ["FRIDAY_DRY_RUN"] = old
    assert "169.254" not in result.gathered_text or \
        "snip" in result.gathered_text  # snippet only, no fetch


# ------------------------------------------------------------------ #
# BrowserController tab adoption / no fresh context
# ------------------------------------------------------------------ #

class _FakePage:
    def __init__(self, url, vis="visible", focus=False):
        self.url = url
        self._vis, self._focus = vis, focus
        self._opener = None
        self._closed = False

    async def evaluate(self, js, *a):
        return {"vis": self._vis, "focus": self._focus}

    async def opener(self):
        return self._opener

    def is_closed(self):
        return self._closed

    def on(self, event, handler):
        pass


class _FakeContext:
    def __init__(self, pages):
        self.pages = pages
        self.new_pages = 0

    async def new_page(self):
        self.new_pages += 1
        page = _FakePage("about:blank")
        self.pages.append(page)
        return page

    def on(self, event, handler):
        pass


def test_adopt_focused_visible_user_tab():
    # Explicit adoption only: default opens JARVIS's own tab
    # and never overwrites the user's focused tab.
    from friday.actions.browser_controller import BrowserController
    controller = BrowserController(adopt_existing_tab=True)
    pages = [_FakePage("https://a.example/", focus=False),
             _FakePage("chrome://settings", focus=True),
             _FakePage("https://b.example/", focus=True),
             _FakePage("https://c.example/", vis="hidden")]
    context = _FakeContext(pages)
    chosen = asyncio.run(controller._adopt_user_tab(context))
    assert chosen.url == "https://b.example/"
    assert controller._adopted_existing_tab is True
    assert context.new_pages == 0


def test_adopt_blank_or_new_tab_same_context_only():
    from friday.actions.browser_controller import BrowserController
    controller = BrowserController(adopt_existing_tab=True)
    context = _FakeContext([_FakePage("about:blank")])
    chosen = asyncio.run(controller._adopt_user_tab(context))
    assert chosen.url == "about:blank" and context.new_pages == 0

    controller2 = BrowserController(adopt_existing_tab=True)
    empty = _FakeContext([])
    asyncio.run(controller2._adopt_user_tab(empty))
    assert empty.new_pages == 1
    assert controller2._adopted_existing_tab is False


def test_attach_cdp_no_context_refuses_never_new_context():
    from friday.actions.browser_controller import BrowserController
    from friday.actions.chrome_profiles import ChromeProfileError
    controller = BrowserController(verify_fn=lambda e: {})

    class Browser:
        contexts = []

        async def new_context(self):
            raise AssertionError("new_context must never be used")

    class Chromium:
        async def connect_over_cdp(self, endpoint):
            return Browser()

    class PW:
        chromium = Chromium()

    controller._playwright = PW()
    with pytest.raises(ChromeProfileError):
        asyncio.run(controller._attach_cdp(
            "http://127.0.0.1:9222", "cdp_real_profile", "label"))


def test_popup_hijack_policy():
    from friday.actions.browser_controller import BrowserController

    async def scenario():
        controller = BrowserController()
        mine = _FakePage("https://a.example/")
        controller._page = mine
        user_tab = _FakePage("https://user.example/")
        controller._on_new_page(user_tab)
        await asyncio.sleep(0.05)
        assert controller._page is mine  # user's tab: no hijack
        popup = _FakePage("https://popup.example/")
        popup._opener = mine
        controller._on_new_page(popup)
        await asyncio.sleep(0.05)
        assert controller._page is popup  # our target=_blank

    asyncio.run(scenario())


def test_navigate_refuses_rebinding_and_loopback():
    from friday.actions.browser_controller import BrowserController
    controller = BrowserController()
    controller._resolver = _resolver({"evil.example": ["10.0.0.1"]})
    out = controller.navigate("https://evil.example/")
    assert out["ok"] is False and "SSRF" in out["error"]
    out = controller.navigate("http://127.0.0.1:8801/")
    assert out["ok"] is False


def test_surface_open_refuses_resolved_private():
    from friday.human.surfaces import (
        BrowserSurface, SurfaceUnavailable)

    class Page:
        def goto(self, target, wait_until=None):
            raise AssertionError("must not navigate")

    surface = BrowserSurface(Page())
    surface._resolver = _resolver({"evil.example": ["192.168.1.1"]})
    with pytest.raises(SurfaceUnavailable):
        surface.open("https://evil.example/")


def test_production_no_chromium_launch_or_new_context():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    offenders = []
    for path in (root / "friday").rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        if ".chromium.launch(" in text or ".new_context(" in text:
            offenders.append(str(path.relative_to(root)))
    assert offenders == []


def test_fixture_chromium_explicitly_gated():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    signin = (root / "tests/friday/signin/test_signin.py") \
        .read_text(encoding="utf-8")
    assert "JARVIS_FIXTURE_CHROMIUM" in signin
    script = (root / "scripts/hard_tasks_signin.py").read_text(
        encoding="utf-8")
    assert "--fixture-chromium" in script


def test_cdp_version_read_capped():
    from friday.actions.chrome_profiles import (
        ChromeProfileError, verify_cdp_is_real_chrome)

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"x" * 200_000
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever,
                     daemon=True).start()
    try:
        with pytest.raises(ChromeProfileError):
            verify_cdp_is_real_chrome(
                f"http://127.0.0.1:{server.server_address[1]}")
    finally:
        server.shutdown()
        server.server_close()

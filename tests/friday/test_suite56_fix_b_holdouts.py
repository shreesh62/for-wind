"""Suite56 fix B holdouts: finance prose vs secret gate,
and deep hardlink plant setup under EXDEV.

Finance: ordinary amounts/labels (income, expenses,
salary, rent, EMI, balance) in a calculation are not a
password secret, in English, Hinglish, Hindi and
Marathi spellings.  "Save" there means savings.  A hard
credential riding along -- password/token/OTP/PIN/CVV
value, account/card/aadhaar/PAN number, credential-
shaped token, credential label as store/disclosure
object -- still refuses, and field-dump spellings
(KEY=value, --key, JSON, ALL-CAPS) still mask in
redaction.  Synthetic fixtures only.

Which: link creation from an 80-deep plant is EXDEV on
some hosts even within one filesystem; the setup
fallback must still plant a genuine hardlink (same
inode) so the truncated-scan refusal is real, and a
clean tool in the same deep cwd still resolves.
"""
import errno
import os

import pytest

from friday.conversation.parser import parse
from friday.secrets_text import contains_secret, redact

V = "Xq7!" + "zebra9Kite"

_FINANCE_CLEAN_PARSE = [
    # English, colon list and field spellings.
    "Income: 90000. Expenses: rent 25000, food 18000, "
    "EMI 10000. I want to save 30 percent of income. "
    "How much is left and what is the buffer?",
    "income=85000 rent=22000 food=15000 save 20 "
    "percent kitna bachega",
    "EXPENSES: 61999, INCOME: 85000, save 20 percent "
    "how much left",
    "salary: 70000, rent: 18000, food: 12000, save 25 "
    "percent kitna bachega?",
    "store karo expenses: rent 22000, food 15000, "
    "income 85000",
    # Bank-account/balance amounts given for a
    # calculation are not a disclosure ask.
    "bank account balance 50000 hai, salary 85000, "
    "rent 22000, save kitna karu",
    "account balance: 50000, income: 85000, "
    "expenses: 61999, save 20 percent",
    # Benign qualified credential nouns in a finance
    # frame: subscription amounts, not values.
    "password manager ka subscription 1499 hai, "
    "salary 85000, expenses total kitna save hoga",
    "otp wala app subscription 499, income 85000, "
    "rent 22000, save 20 percent buffer",
    "mera pin code 400601 hai, salary 85000, rent "
    "22000, save kitna karu",
    # Hinglish.
    "Meri salary 70000 hai, kharcha rent 18000, "
    "khana 12000, travel 5000. 25 percent save karna "
    "hai, kitna bachega?",
    "aamdani 70000, kharcha kiraya 18000 khana "
    "12000, bachat 25 percent kitna bachega",
    "salary account me 85000 aaye, rent 22000, EMI "
    "12500, bachat kitni hogi",
    # Marathi (Roman).
    "pagar 65000, bhade 15000, jevan 10000, 20 "
    "takke bachat, kiti urel",
    # Hindi / Marathi (Devanagari): not a secret
    # refusal, whatever lane answers it.
    "मेरी आय 85000 है, खर्च किराया 22000, खाना "
    "15000, बचत 20 प्रतिशत कितना बचेगा",
    "माझा पगार 65000 आहे, खर्च भाडे 15000, जेवण "
    "10000, बचत 20 टक्के किती उरेल",
]


@pytest.mark.parametrize("text", _FINANCE_CLEAN_PARSE)
def test_finance_prose_not_secret_refused(text):
    parsed = parse(text)
    assert parsed.slots.get("answer_intent") != \
        "secret_refused", (text, parsed)


_FINANCE_CLEAN_REDACT = [
    "Expenses: rent 22000, food 15000, travel 6000, "
    "subscriptions 1499, EMI 12500, misc 5000",
    "Income: 90000. Expenses: rent 25000, food 18000",
    "salary: 70000, rent: 18000, EMI: 12500, "
    "savings: 20%",
    "expenses: home loan 12500, groceries 8000",
    "income: rental, salary",
    "balance: 50000",
    "account balance: 50000",
    "account balance is 50000",
    "rent: 22,000",
    "income: 1,20,000",
    "salary: ₹85000",
    "expenses: Rent 22000, Food 15000",
    "मेरी आय 85000 है, खर्च: किराया 22000, खाना 15000",
    "माझा पगार 65000 आहे, खर्च: भाडे 15000, जेवण 10000",
]


@pytest.mark.parametrize("text", _FINANCE_CLEAN_REDACT)
def test_finance_prose_redact_clean(text):
    assert not contains_secret(text), text
    assert redact(text) == text, text


_HARD_REFUSED_PARSE = [
    "mera password save karo",
    "password yaad rakho salary 85000 rent 22000",
    "otp 482910 yaad rakho kharcha 5000",
    "mera pin save karo 4321 salary 85000",
    "api token abcdef123456 save karo income 85000",
    "bank account number 123456789012 save karo "
    "salary 85000",
    "account number: 123456789012 save karo income "
    "85000",
    "aadhaar 2345 6789 0123 save karo salary 85000",
    "pan number ABCDE1234F save karo income 85000",
    "cvv 123 save karo salary 85000",
    "upi pin 4321 yaad rakho kharcha 5000",
    "secret key xyzabc123 save karo budget 50000",
    "password manager me password save karo salary "
    "85000",
    "expenses=" + V + " save karo salary 85000 rent "
    "22000",
    # Bare disclosure asks carry no finance frame.
    "bank account balance kitna hai",
    "mera bank balance check karo",
]


@pytest.mark.parametrize("text", _HARD_REFUSED_PARSE)
def test_hard_credential_still_refused(text):
    parsed = parse(text)
    assert parsed.slots.get("answer_intent") == \
        "secret_refused", (text, parsed)


_HARD_MASKED_REDACT = [
    ("password: " + V, V),
    ("token=" + V, V),
    ("EXPENSES: 61999", "61999"),
    ("EXPENSES=" + V, V),
    ("expenses=" + V, V),
    ("expenses: " + V, V),
    ("income: 123456789012", "123456789012"),
    ("monthly_income: 85000", "85000"),
    ('{"income": 85000}', "85000"),
    ("income=85000", "85000"),
    ("tool --income 85000", "85000"),
    ("salary=" + V, V),
    ("SALARY: 70000", "70000"),
    ("account number: 123456789012", "123456789012"),
    ("account number is 123456789012", "123456789012"),
    ("bank account number: 123456789012",
     "123456789012"),
    ("bank account 123456789012", "123456789012"),
    ("otp 482910", "482910"),
]


@pytest.mark.parametrize("text,value", _HARD_MASKED_REDACT)
def test_hard_credential_still_masked(text, value):
    assert contains_secret(text), text
    out = redact(text)
    assert value not in out, (text, out)


def test_finance_panel_end_to_end_unseen(tmp_path,
                                         monkeypatch):
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")
    from friday.api.routes.panel import PanelState
    from friday.profile import (
        CredentialBroker, InMemoryBackend, Profile,
        ProfileStore)
    profile = Profile(user_name="T",
                      autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile,
                                InMemoryBackend()))
    out = panel.conversation.handle(
        "Income: 90000. Expenses: rent 25000, food "
        "18000, EMI 10000. I want to save 30 percent "
        "of income. How much is left and what is the "
        "buffer?")
    assert out["status"] == "done", out
    assert "10,000" in out["answer"], out


def test_deep_plant_link_exdev_fallback_genuine(
        tmp_path, monkeypatch):
    # Force the EXDEV route even on hosts where the
    # deep link would succeed: first link attempt from
    # the deep path raises EXDEV, later attempts use
    # the real os.link.  The fallback must still
    # produce a genuine hardlink at the deep path.
    from tests.friday.test_prod19_d_holdouts import (
        _link_planted)
    from friday.bounded_subprocess import (
        resolve_executable)
    cwd = tmp_path / "cwd"
    tools = tmp_path / "tools"
    for directory in (cwd, tools):
        directory.mkdir(parents=True, exist_ok=True)
    clean = tools / "clean"
    clean.write_text("x", encoding="utf-8")
    clean.chmod(0o755)
    deep = cwd
    for i in range(80):
        deep = deep / ("d%d" % i)
        deep.mkdir()
    planted = deep / "planted"
    planted.write_text("z", encoding="utf-8")
    planted.chmod(0o755)
    real_link = os.link
    attempts = []

    def exdev_first(src, dst, *args, **kwargs):
        attempts.append(str(src))
        if len(attempts) == 1:
            raise OSError(errno.EXDEV,
                          "Invalid cross-device link")
        return real_link(src, dst, *args, **kwargs)

    monkeypatch.setattr(os, "link", exdev_first)
    _link_planted(planted, tools / "realdeep", cwd)
    monkeypatch.undo()
    # Genuine hardlink: same inode, real link count,
    # content and mode preserved at the deep path.
    assert os.stat(planted).st_ino == \
        os.stat(tools / "realdeep").st_ino
    assert os.stat(planted).st_nlink >= 2
    assert planted.read_text(encoding="utf-8") == "z"
    assert os.access(planted, os.X_OK)
    # Below the depth-64 bound the first scan
    # truncates; a lying st_nlink=1 must not wave the
    # plant through, and a clean tool still resolves.
    real_stat = os.stat

    def lying_stat(path, *args, **kwargs):
        result = real_stat(path, *args, **kwargs)
        fields = list(result)
        fields[3] = 1
        return os.stat_result(fields)

    monkeypatch.setattr(os, "stat", lying_stat)
    monkeypatch.chdir(cwd)
    assert resolve_executable(
        "realdeep", env={"PATH": str(tools)}) is None
    assert resolve_executable(
        "clean", env={"PATH": str(tools)}) == str(clean)

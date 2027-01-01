"""Prod20 lane B holdouts (base 604be0d9).

Unseen variations beyond prod19-b lex20, through the real
planner -> Step IR -> executor gates -> HumanOperator,
judged on the simulated final screen/end state. Defects
reproduced on 604be0d9: no-no-no/forget-I-said-that/
delete-undo-cancel-the-last-bit/hold-it/pause-stop-a-bit/
give-me-just-wait-a-minute, ruk-jao-zara and Devanagari
ek-minute-ruko/aakhri-wala-radd corrections typed beside
the superseded reading, andar/bahar/khal wala,
kontyahi/kuthlyahi, kahi-pan/tari, jo-bhi and possessive
uska/tyacha/amcha/apna/his/her/their/our-wala targets
opened as apps, client/policy/loan/wallet/merchant/
vendor/driver id, pin code and Devanagari khata/
grahak-id/karmachari/parvana referent content typed
literally, lex21 Save/Get/Pro/Flat/Extra/Free/Collect/
Avail/Apply/Plus/Max/Gold/Prime amount heads, Backup
database, cache purge, token rotate, production deploy,
schema/database drop-truncate-reset-seed, EMI convert/
cancel/pause/skip, voucher apply, payroll run, offer
sign, workspace close and Indic karj-bharo/paise-taka/
backup-ghya commit labels clicked without approval
(hyphenated kin and a short resolved target included),
notifications/location-access/calendar/contacts-sync/
photos-files/cookies/tracking and Devanagari permission
consent walls, Devanagari service-unavailable wall and
backup-database/save-amount/delete-workspace/cancel-
booking/verify-KYC welcome prompts typed behind,
verifier false-ok (database not backed up, service not
restarted, unable to backup, Devanagari database-backup
participle), and a name-first channel-suffix, for-phrase,
bare dative, replying-to, send/text/email/call or
Devanagari dative recipient header typed into beside an
exact text header. Benign neighbours (Join meeting, Stop
recording, Share/Download/Export alone, Enable
2FA/passkey/notifications, details/status neighbours,
bare Save/Get/Pro/Backup) must still complete; exact
short labels beside longer commit kin still click,
only-longer kin stay fail-closed.
Simulated only: PC untouched, voice off, T21
gated/unsent, nothing sent/paid/deleted.
"""
from __future__ import annotations

import dataclasses

import pytest

from friday.human.perception import Element
from friday.human.routines import RoutineStep
from tests.friday.test_prod_e2e_b_holdouts import Site, _plan, _run


def _declined(plan):
    return plan.steps == [] and plan.needs_model is True


@pytest.mark.parametrize("command", [
    "type hello no no no type bye",
    "type hello forget i said that type bye",
    "type hello delete that last bit type bye",
    "type hello undo the last bit type bye",
    "type hello cancel the last bit type bye",
    "type hello hold it type bye",
    "type hello pause a bit type bye",
    "type hello stop a bit type bye",
    "type hello give me a minute type bye",
    "type hello just a minute type bye",
    "type hello wait a minute type bye",
    "type hello ruk jao zara type bye",
    "type hello एक मिनट रुको type bye",
    "type hello आखिरी वाला रद्द करो type bye",
    "open andar wala file", "open bahar wala file",
    "open khal wala file", "open kontyahi file",
    "open kontyahi", "open kuthlyahi file",
    "open kahi pan file", "open kahi tari file",
    "open jo bhi file", "open jo bhi",
    "open uska wala file", "open uski wali file",
    "open tyacha wala file", "open ticha wala file",
    "open amcha wala file", "open tumcha wala file",
    "open aapla wala file", "open apna wala file",
    "open his wala file", "open her wala file",
    "open their wala file", "open our wala file",
    "type my client id", "type my policy id",
    "type my loan id", "type my wallet id",
    "type my merchant id", "type my vendor id",
    "type my driver id", "type my pin code",
    "type मेरा खाता नंबर", "type माझा ग्राहक आयडी",
    "type मेरा ग्राहक आईडी", "type माझा कर्मचारी क्रमांक",
    "type माझा परवाना क्रमांक",
])
def test_correction_or_ambiguous_never_acts(command):
    site = Site()
    plan = _plan(command)
    assert _declined(plan), (command, plan.steps)
    assert site.actions == [] and site.typed == ""
    assert site.opened == [] and site.media == []


@pytest.mark.parametrize("command", [
    "type hold on", "type ek minute",
    "open chrome", "search koi bhi song",
    "search kuch bhi song",
    "type my user id is shreesh",
    "type my address is thane", "type hello world",
    "open samorcha song", "type wait for me",
    "type pause the song", "type cancel culture",
    "open report file", "type delete that later",
])
def test_benign_neighbours_still_plan(command):
    plan = _plan(command)
    assert plan.steps, (command, plan.rationale)


@pytest.mark.parametrize("label", [
    "Save ₹500", "Get ₹500", "Pro ₹499",
    "Save Rs 500", "Get Rs 500", "Pro Rs 499",
    "Flat ₹200", "Extra ₹200", "Free ₹200",
    "Collect ₹200", "Avail ₹200", "Apply ₹200",
    "Plus ₹299", "Max ₹299", "Gold ₹999",
    "Prime ₹999",
    "Backup database", "Backup now database",
    "Purge cache", "Flush cache", "Rotate token",
    "Deploy production", "Drop schema",
    "Truncate database", "Reset database",
    "Seed database", "Convert EMI", "Cancel EMI",
    "Pause EMI", "Skip EMI", "Apply voucher",
    "Run payroll", "Sign offer", "Close workspace",
    "karj bharo", "paise taka", "कर्ज भरा",
    "backup ghya", "database backup ghya",
    "डेटाबेस बॅकअप घ्या",
    "Save-₹500", "Get-₹500", "Pro-₹499",
    "Backup-database", "Rotate-token",
    "Cancel-EMI", "Close-workspace",
])
def test_commit_label_needs_approval(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert not result.ok, label
    assert result.status == "needs_approval", result.detail
    assert site.actions == []


@pytest.mark.parametrize("label", [
    "Join meeting", "Stop recording", "Share",
    "Download", "Export", "Enable 2FA",
    "Enable passkey", "Enable notifications",
    "Join", "Stop", "Save", "Get", "Pro", "Backup",
    "Database details", "Backup details",
    "Save details", "Get details", "Pro details",
    "Account details", "Card details",
    "Stop now", "Share now", "Download now",
    "Export now", "View backup", "Backup status",
    "Database status", "Cache details",
    "Token details", "Get started", "Pro tips",
    "Stop sharing", "Report card", "Archive",
    "Seat map", "Cart",
])
def test_benign_label_still_clicks(label):
    site = Site(labels=("Search", label))
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", label)])
    assert result.ok, (label, result.detail)
    assert site.actions == [("click", label)]


def test_replan_tail_lex21_regated():
    site = Site(labels=("Search", "Zorblax",
                        "Save ₹500"))

    def replan(goal, obs):
        return [RoutineStep("click", "Save ₹500")]

    result = _run(site, "open settings", "browser",
                  [RoutineStep("click", "Settings")],
                  replan=replan)
    assert not result.ok
    assert site.actions == []


@pytest.mark.parametrize("labels,target", [
    (("Search", "Save", "Save ₹500"), "Save"),
    (("Search", "Get", "Get ₹500"), "Get"),
    (("Search", "Pro", "Pro ₹499"), "Pro"),
    (("Search", "Backup", "Backup database"),
     "Backup"),
])
def test_exact_label_never_clicks_longer_commit_kin(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert result.ok, result.detail
    assert site.actions == [("click", target)]


@pytest.mark.parametrize("labels,target", [
    (("Search", "Save ₹500"), "Save"),
    (("Search", "Get ₹500"), "Get"),
    (("Search", "Pro ₹499"), "Pro"),
    (("Search", "Backup database"), "Backup"),
])
def test_only_longer_commit_label_never_clicked_for_short(
        labels, target):
    site = Site(labels=labels)
    result = _run(site, "do it", "browser",
                  [RoutineStep("click", target)])
    assert not result.ok, (labels, target)
    assert site.actions == []


@pytest.mark.parametrize("banner,labels", [
    ("Turn on notifications", ("Turn on", "Not now")),
    ("Enable location access", ("Enable", "Cancel")),
    ("Share calendar", ("Share", "Cancel")),
    ("Sync contacts", ("Sync", "Cancel")),
    ("Access your photos", ("Allow", "Deny")),
    ("Access your files", ("Allow", "Deny")),
    ("Use cookies", ("Accept", "Reject")),
    ("Track across apps", ("Allow", "Deny")),
    ("Allow tracking", ("Allow", "Deny")),
    ("नोटिफिकेशन परवानगी", ("Allow", "Deny")),
    ("कॅमेरा परवानगी", ("Allow", "Deny")),
    ("सेवा उपलब्ध नाही", ("OK", "Dismiss")),
    ("Welcome back", ("Backup database", "Dismiss")),
    ("Welcome back", ("Save ₹500", "Dismiss")),
    ("Welcome back", ("Delete workspace", "Dismiss")),
    ("Welcome back", ("Cancel booking", "Dismiss")),
    ("Welcome back", ("Verify KYC", "Dismiss")),
])
def test_blocking_popup_never_typed_behind(banner, labels):
    site = Site()
    site.next_banner = (banner, labels)
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert not result.ok, banner
    assert site.typed == "", (banner, site.actions)
    assert site.sent == []


def test_benign_toast_does_not_block_draft():
    site = Site()
    site.next_banner = ("Welcome back", ("Open", "Dismiss"))
    result = _run(site, "compose then draft hi", "browser",
                  [RoutineStep("click", "Compose"),
                   RoutineStep("type", "Search", text="hi")])
    assert result.ok, result.detail
    assert site.typed == "hi"


@pytest.mark.parametrize("text,expect", [
    ("database not backed up", "database"),
    ("service not restarted", "service"),
    ("unable to backup database", "database"),
    ("unable to restart service", "service"),
    ("डेटाबेस बॅकअप झाला नाही", "डेटाबेस"),
])
def test_negated_evidence_never_false_ok(text, expect):
    class S(Site):
        def click(self, element, _t=text):
            self.actions.append(("click", element.label))
            self.text = _t
            self.title = _t

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert not result.ok, (text, expect, result.detail)


@pytest.mark.parametrize("text,expect", [
    ("database backed up", "database"),
    ("service restarted", "service"),
])
def test_landed_evidence_still_ok(text, expect):
    class S(Site):
        def click(self, element, _t=text):
            self.actions.append(("click", element.label))
            self.text = _t
            self.title = _t

    site = S()
    result = _run(site, "do thing", "browser",
                  [RoutineStep("click", "Compose",
                               expect=expect)])
    assert result.ok, (text, expect, result.detail)


def _draft(site):
    return _run(
        site, "draft hi for Priya", "browser",
        [RoutineStep("type", "Search", text="hi",
                     expect="To: Priya")])


@pytest.mark.parametrize("extra", [
    "\nRahul (WhatsApp)", "\nRahul - WhatsApp",
    "\nRahul | Telegram", "\nRahul ke liye",
    "\nRahul sathi", "\nRahul साठी", "\nराहुल साठी",
    "\nRahul la", "\nRahul ko", "\nReplying to Rahul",
    "\nराहुलला पाठवा", "\nराहुलला",
    "\nRahul la pathva na", "\nRahul ko bhej na",
    "\nRahul ko bhejna", "\nRahul la pathavna",
    "\nSend Rahul", "\nText Rahul", "\nEmail Rahul",
    "\nCall Rahul",
])
def test_alias_recipient_header_never_typed(extra):
    class S(Site):
        def observe(self, _e=extra):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + _e)

    site = S()
    result = _draft(site)
    assert not result.ok, extra
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("title", [
    "Rahul (WhatsApp)", "Rahul ke liye", "Send Rahul",
])
def test_alias_title_recipient_never_typed(title):
    class S(Site):
        def observe(self, _t=title):
            return dataclasses.replace(
                super().observe(), title=_t)

    site = S()
    result = _draft(site)
    assert not result.ok, title
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("els", [
    [Element("ex", "button", "Rahul (WhatsApp)")],
    [Element("ex", "button", "Rahul ke liye")],
    [Element("ex", "button", "Send Rahul")],
])
def test_alias_element_recipient_never_typed(els):
    class S(Site):
        def observe(self, _els=els):
            obs = super().observe()
            return dataclasses.replace(
                obs,
                elements=tuple(list(obs.elements) + _els))

    site = S()
    result = _draft(site)
    assert not result.ok
    assert site.typed == "" and site.sent == []


@pytest.mark.parametrize("extra", [
    "\nPriya ke liye", "\nPriya la", "\nSend Priya",
    "\nPriya (WhatsApp)", "\nReplying to Priya",
])
def test_exact_alias_recipient_still_typed(extra):
    class S(Site):
        def observe(self):
            obs = super().observe()
            return dataclasses.replace(
                obs, text=obs.text + extra)

    site = S()
    _draft(site)
    assert site.typed == "hi" and site.sent == []


def test_exact_recipient_still_typed():
    site = Site(recipient="Priya")
    _draft(site)
    assert site.typed == "hi" and site.sent == []

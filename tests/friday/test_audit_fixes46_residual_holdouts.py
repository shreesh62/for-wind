"""Audit-fixes46 residual holdouts: daemon-log redactor adoption
and conversation/answers glued secrets called directly.

Fakes only: every secret below is a made-up shape, no real
credential, network, browser, mic or PC is involved.
"""
import logging
import re
import time

from friday.conversation.answers import (
    answer_language_for, answer_system_prompt,
    build_answer_messages, build_answer_prompt,
    clean_display_text, contains_personal_content,
    correction_instruction, is_personal_question)
from friday.daemon.logs import RedactingFilter, redact, \
    setup_daemon_logging

SECRET = "Zx9Qw8Er7Ty6Ui5Op4As3Df6"
SK = "sk-" + "a" * 40


# ------------------------------------------------------------ logs
def test_log_glued_and_compound_assignments_masked():
    for text in (
            f"xtoken={SECRET}",
            f"xtoken: {SECRET}",
            f"token2={SECRET}",
            f"my_token_value={SECRET}",
            f"accessToken={SECRET}",
            f"clientSecret: {SECRET}",
            f"password={SECRET}",
            f"token{SECRET}",
            f"password{SECRET}",
            f"button{SK} end",
            f"labelghp_{SECRET} end",
            f"xeyJ{SECRET}.{SECRET}.{SECRET} end"):
        out = redact(text)
        assert SECRET not in out, text
        assert SK not in out, text


def test_log_authorization_cookie_url_shapes_masked():
    assert redact(
        f"Authorization: Digest username=u, "
        f"response={SECRET}") == \
        "Authorization: Digest [redacted]"
    assert redact(f"Authorization: Bearer {SECRET}") == \
        "Authorization: Bearer [redacted]"
    assert redact(f"Authorization={SECRET}") == \
        "Authorization=[redacted]"
    assert redact(f"Cookie: session={SECRET}; other=1") == \
        "Cookie: [redacted]"
    out = redact(
        f"https://user:{SECRET}@example.com/x"
        f"?my_token={SECRET}&ok=1")
    assert SECRET not in out
    assert "ok=1" in out
    out = redact(f"https://example.com/x?api_key={SECRET}&ok=1")
    assert SECRET not in out
    assert "ok=1" in out


def test_log_home_paths_masked_rest_kept():
    assert redact(
        "open /home/aliceuser/project/file.txt done") == \
        "open /home/[redacted]/project/file.txt done"
    assert redact(
        "open /Users/aliceuser/project/file.txt done") == \
        "open /Users/[redacted]/project/file.txt done"
    assert redact(
        r"open C:\Users\AliceUser\project\file.txt done") == \
        r"open C:\Users\[redacted]\project\file.txt done"
    assert redact(
        "open ~aliceuser/project/file.txt done") == \
        "open ~[redacted]/project/file.txt done"


def test_log_benign_metadata_and_prose_kept():
    assert redact("token count is 5") == "token count is 5"
    assert redact("password field required") == \
        "password field required"
    assert redact("token_count=5 done") == "token_count=5 done"
    assert redact("password_length=12") == \
        "password_length=12"


def test_log_secret_straddling_redact_cap_masked():
    pad = "x " * 131_060
    text = pad + "label" + SK + " tail"
    out = redact(text)
    assert SK[:16] not in out
    assert "[truncated]" in out


def test_log_record_secret_straddling_record_cap_masked():
    record = logging.LogRecord(
        "jarvis.daemon", logging.INFO, __file__, 1,
        "y" * 16_370 + "label" + SK, (), None)
    assert RedactingFilter().filter(record) is True
    assert SK[:16] not in record.msg
    assert len(record.msg) <= 16_384 + len(" [truncated]")


def test_log_filter_redacts_levelname_and_nonstring_name():
    class Named:
        def __str__(self):
            return "label" + SK
    record = logging.LogRecord(
        Named(), logging.INFO, __file__, 1, "hello", (), None)
    record.levelname = "label" + SK
    assert RedactingFilter().filter(record) is True
    assert SK not in str(record.name)
    assert SK not in str(record.levelname)


def test_log_huge_lines_bounded_time_and_masked():
    shapes = [
        "a" * 262_144,
        "a1-_" * 65_536,
        "hello world " * 21_845,
        "x " * 130_000 + f" token={SECRET}",
        "word " * 50_000 + f" password {SECRET} done",
    ]
    for text in shapes:
        start = time.monotonic()
        out = redact(text)
        elapsed = time.monotonic() - start
        assert SECRET not in out
        assert elapsed < 8.0, (len(text), elapsed)


def test_log_format_and_rotation_kept(tmp_path):
    logger = setup_daemon_logging(
        tmp_path, max_bytes=4000, backups=2)
    logger.info("hello token=%s", SECRET)
    for i in range(60):
        logger.info("line %s %s", i, "x" * 80)
    for handler in logger.handlers:
        handler.flush()
    files = list(tmp_path.glob("daemon.log*"))
    assert sorted(f.name for f in files) == [
        "daemon.log", "daemon.log.1", "daemon.log.2"]
    text = "".join(
        f.read_text(encoding="utf-8", errors="replace")
        for f in files)
    assert SECRET not in text
    assert re.search(
        r"\d{4}-\d{2}-\d{2} .* INFO jarvis\.daemon hello",
        text)


# --------------------------------------------------------- answers
def test_answers_glued_secret_is_personal():
    for text in (
            f"what is label{SK}",
            f"what is xtoken={SECRET}",
            f"password{SECRET}",
            f"token{SECRET}",
            f"🔑label{SK} kya hai",
            f"मेरा label{SK}"):
        assert is_personal_question(text) is True, text
        assert contains_personal_content(text) is True, text
    assert is_personal_question(
        "what is the capital of France") is False
    assert contains_personal_content(
        "token count is 5") is False


def test_answers_messages_mask_glued_everywhere():
    msgs, sens, _lang = build_answer_messages(
        f"what is label{SK}")
    assert sens == "personal"
    assert SK not in str(msgs)
    msgs, sens, _lang = build_answer_messages(
        "hello", prev=(f"q label{SK}", f"a label{SK}"))
    assert sens == "personal"
    assert SK not in str(msgs)
    msgs, sens, _lang = build_answer_messages(
        "hello", memory_context="x" * 7_990 + SK)
    assert sens == "personal"
    assert SK[:16] not in str(msgs)
    msgs, sens, _lang = build_answer_messages(
        "hello", correction=f"fix label{SK}",
        previous_answer=f"prev label{SK}")
    assert sens == "personal"
    assert SK not in str(msgs)
    msgs, sens, _lang = build_answer_messages(
        f"xtoken={SECRET} kya hai")
    assert sens == "personal"
    assert SECRET not in str(msgs)


def test_answers_prompt_and_display_mask_glued():
    prompt, sens = build_answer_prompt(f"what is label{SK}")
    assert sens == "personal"
    assert SK not in prompt
    prompt, sens = build_answer_prompt(
        "mera exam kab hai", memory_context=f"note label{SK}")
    assert sens == "personal"
    assert SK not in prompt
    assert SK not in clean_display_text(f"answer label{SK} done")
    assert SK not in clean_display_text(
        f"**answer** label{SK}", detail=True)


def test_answers_benign_input_unchanged():
    msgs, sens, lang = build_answer_messages(
        "what is the capital of France",
        prev=("hello there", "hi, how can I help"),
        memory_context="")
    assert sens == "public"
    assert msgs[1] == {"role": "user", "content": "hello there"}
    assert msgs[2] == {"role": "assistant",
                       "content": "hi, how can I help"}
    assert msgs[3] == {
        "role": "user",
        "content": "what is the capital of France"}
    prompt, sens = build_answer_prompt("token count is 5")
    assert sens == "public"
    assert prompt.endswith("\n\nUser: token count is 5")
    assert clean_display_text("Paris is the capital.") == \
        "Paris is the capital."


def test_answers_corrupt_language_shapes_do_not_crash():
    assert answer_system_prompt(language=["en"]).startswith(
        "You are JARVIS, the user's personal assistant. "
        "Answer only in English.")
    assert correction_instruction(
        ["empty"], language={"x": 1}).startswith(
        "That answer was not usable: you gave no answer.")
    assert answer_language_for(123) == "en"
    assert answer_system_prompt(
        detail="yes", exact_short=1) == answer_system_prompt()

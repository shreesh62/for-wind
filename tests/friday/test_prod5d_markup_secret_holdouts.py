"""prod5-d: markup/YAML/leet secret shapes (Lane D).

XML/HTML config states a credential as element text, CDATA,
a key/value attribute pair in either order, a form field, or
a value/content attribute on a secret-named tag.  Every one
leaked whole (or masked the `` value="`` join and left the
value visible), and a shipped config.xml passed the installer
content scan, which judges through contains_secret.  YAML
folded block scalars (``password: >``) and the p@ssw0rd /
dbpass label spellings leaked the same way, as did dotted
card groups in the canonical lane.
"""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from friday.secrets_text import contains_secret, redact  # noqa: E402

V = "Xq7!zebra9Kite"

SECRET_SHAPES = [
    f"<password>{V}</password>",
    f"<apiKey>{V}</apiKey>",
    f"<clientSecret>{V}</clientSecret>",
    f"<ns:password>{V}</ns:password>",
    f"<db-password>{V}</db-password>",
    f"<smtpPassword>{V}</smtpPassword>",
    f"<password><![CDATA[{V}]]></password>",
    f"<secret name=\"tls\"><data>{V}</data></secret>",
    f"<add key=\"password\" value=\"{V}\" />",
    f"<add value=\"{V}\" key=\"password\"/>",
    f"<setting name=\"api_key\" value=\"{V}\"/>",
    f"<input type=\"password\" value=\"{V}\">",
    f"<input name=\"otp\" value=\"482913\">",
    f"<meta name=\"api_key\" content=\"{V}\">",
    f"<property name=\"jdbc.password\" value=\"{V}\"/>",
    f"<password value=\"{V}\"/>",
    "<password>correct horse</password>",
    "<otp>482913</otp>",
    f"password: >\n  {V}",
    f"password: >-\n  {V}",
    f"password: >2\n  {V}",
    f"password: |+\n  {V}",
    f"api_key: >\n  {V}\nother: x",
    f"p@ssw0rd: {V}",
    f"p4ssw0rd: {V}",
    f"dbpass: {V}",
    f"mysqlpass={V}",
    "4111.1111.1111.1111",
]

BENIGN_NEIGHBOURS = [
    "<password>field is required</password>",
    "<password>required</password>",
    "<token>count</token> is 5",
    "<theme>dark</theme>",
    "<setting name=\"theme\" value=\"dark\"/>",
    "<input type=\"password\" placeholder=\"Enter your password\">",
    "<passwordField>text</passwordField>",
    "<tokenCount>42</tokenCount>",
    "<password>[redacted]</password>",
    "note: >\n  hello world again",
    "compass: north",
    "the password field is required",
    "token count: 42",
    "version 1.2.3.4 build 2026.12.30",
]


def test_markup_secret_shapes_detected_and_masked():
    for shape in SECRET_SHAPES:
        assert contains_secret(shape), shape
        out = redact(shape)
        assert V not in out and "482913" not in out, (shape, out)
        assert not contains_secret(out), (shape, out)


def test_benign_neighbours_unchanged():
    for shape in BENIGN_NEIGHBOURS:
        assert not contains_secret(shape), shape
        assert redact(shape) == shape, shape


def test_attribute_pair_redaction_is_clean_and_idempotent():
    shape = f'<add key="password" value="{V}" />'
    once = redact(shape)
    assert once == '<add key="password" value="[redacted]" />'
    assert redact(once) == once


def test_installer_content_scan_catches_markup_and_yaml(tmp_path):
    spec = importlib.util.spec_from_file_location(
        "build_installer", ROOT / "scripts" / "build_installer.py")
    installer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(installer)
    cases = {
        "config.xml":
            f"<configuration><password>{V}</password></configuration>",
        "web.config": f'<add key="api_key" value="{V}"/>',
        "app.yaml": f"password: >\n  {V}\n",
    }
    for name, content in cases.items():
        path = tmp_path / name
        path.write_text(content, encoding="utf-8")
        assert installer._content_has_secret(path), name
    clean = tmp_path / "clean.xml"
    clean.write_text("<configuration><theme>dark</theme></configuration>", encoding="utf-8")
    assert not installer._content_has_secret(clean)

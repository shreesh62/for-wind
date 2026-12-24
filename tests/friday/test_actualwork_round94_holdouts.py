"""Actual-work rounds 94-96 holdouts (sleeping VM, unseen):
din x roz ghante kul guard, smaller->bigger unit kul, roz saal /
hafte roz period nouns, relative umar zyada/kam + reverse hissa,
ghan/ghanmul, lakh hazaar, yog average, ek kilo noun frac price,
mahine hafte count, do nal saath, kimat percent, roz x din,
stated aaj weekday din baad, noun scale ki hai, feeling
mann/dil-udaas/neend, health sir-ghum/chakkar, pause
hold/pause-karo/ek-second/rukiye/zara-thahro/bas-ek-minute,
identity tera/aapka naam, sequences."""
import pytest
from fastapi.testclient import TestClient

from friday.api.app import create_jarvis_api
from friday.api.routes.panel import PanelState
from friday.profile import (
    CredentialBroker, InMemoryBackend, Profile, ProfileStore)


@pytest.fixture(autouse=True)
def _local(monkeypatch):
    monkeypatch.setenv("JARVIS_ALLOW_UNAUTHENTICATED_LOCAL", "1")
    monkeypatch.setenv("JARVIS_DRY_RUN", "1")


@pytest.fixture()
def client(tmp_path):
    profile = Profile(user_name="AW", autonomy_preset="limitless")
    store = ProfileStore(tmp_path)
    store.create(profile)
    panel = PanelState(
        profile=profile, store=store,
        broker=CredentialBroker(profile, InMemoryBackend()))
    with TestClient(create_jarvis_api(api_key="", panel=panel)) as c:
        yield c


def cmd(c, text):
    r = c.post("/api/panel/command", json={"text": text})
    assert r.status_code == 200, text
    return r.json()["answer"]


@pytest.mark.parametrize("text,expected", [
    ("hafte me 5 din kaam hai roz 8 ghante hafte ke kul "
     "ghante kitne", "= 40"),
    ("hafte me 6 din kaam hai roz 7 ghante hafte ke kul "
     "ghante kitne", "= 42"),
    ("150 minute kul kitne ghante hue", "= 2.5"),
    ("180 minute kul kitne ghante hue", "= 3"),
    ("90 second kul kitne minute hue", "= 1.5"),
    ("120 second kul kitne minute hue", "= 2"),
    ("5000 ml kul kitne litre hue", "= 5"),
    ("3000 metre kul kitne km hue", "= 3"),
    ("14 din kul kitne hafte hue", "= 2"),
    ("24 mahine kul kitne saal hue", "= 2"),
    ("roz ki bachat 200 hai saal ki kitni hogi", "= 73,000"),
    ("roz ki kamayi 500 hai saal ki kitni hogi", "= 182,500"),
    ("hafte ki kamayi 7000 hai roz ki kitni hogi", "= 1,000"),
    ("hafte ka kharcha 14000 hai roz ka kitna hoga", "= 2,000"),
    ("bhai ki umar meri umar se 5 saal zyada hai meri umar "
     "20 hai bhai kitne ka hai", "= 25"),
    ("behen ki umar meri umar se 3 saal kam hai meri umar "
     "18 hai behen kitni ki hai", "= 15"),
    ("didi ki umar meri umar se 4 saal zyada hai meri umar "
     "16 hai didi kitni ki hai", "= 20"),
    ("papa ki umar 50 hai meri umar unki umar ki aadhi hai "
     "meri umar kitni", "= 25"),
    ("mummy ki umar 45 hai meri umar unki umar ki teesri "
     "hissa hai meri umar kitni", "= 15"),
    ("5 ka ghan kitna hota hai", "= 125"),
    ("4 ka ghan kitna hota hai", "= 64"),
    ("27 ka ghanmul kitna hai", "= 3"),
    ("5 lakh me kitne hazaar hote hai", "= 500"),
    ("3 lakh me kitne hazaar hote hai", "= 300"),
    ("1 crore me kitne hazaar hote hai", "= 10,000"),
    ("teen numbers ka yog 90 hai average kitna hoga", "= 30"),
    ("chaar numbers ka yog 100 hai average kitna hoga", "= 25"),
    ("ek kilo cheeni 45 rupaye ki hai dhai kilo kitne ki "
     "hogi", "= 112.5"),
    ("ek kilo aalu 30 rupaye ke hai sava kilo kitne ke "
     "honge", "= 37.5"),
    ("mahine me 4 hafte hai hafte ka kharcha 2500 mahine "
     "ka kitna", "= 10,000"),
    ("mahine me 4 hafte hai hafte ki bachat 1000 mahine "
     "ki kitni", "= 4,000"),
    ("do nal tanki ko 10 aur 15 minute me bharte hai saath "
     "me kitne minute lagege", "= 6"),
    ("do nal tanki ko 12 aur 12 minute me bharte hai saath "
     "me kitne minute lagege", "= 6"),
    ("kimat 1500 hai 300 rupaye kam ho gayi kitna percent "
     "kam hua", "= 20"),
    ("kimat 2000 hai 500 rupaye zyada ho gayi kitna percent "
     "zyada hua", "= 25"),
    ("roz 3 page padhta hu 30 din me kitne page honge",
     "= 90"),
    ("roz 5 page padhta hu 20 din me kitne page honge",
     "= 100"),
    ("aaj budhvaar hai teen din baad kya din hoga",
     "Shanivaar"),
    ("aaj somvaar hai do din baad kya din hoga", "Budhvaar"),
    ("aaj shukravaar hai ek din pehle kya din tha",
     "Guruvaar"),
    ("5 notebook 250 rupaye ki hai 8 notebook kitne ki "
     "hongi", "= 400"),
    ("6 notebook 300 rupaye ki hai 10 notebook kitne ki "
     "hongi", "= 500"),
])
def test_round94_arithmetic(client, text, expected):
    assert expected in cmd(client, text), text


@pytest.mark.parametrize("text,fragment", [
    ("aaj mann nahi lag raha jarvis", "Samajh sakta hu"),
    ("aaj man nahi lag raha jarvis", "Samajh sakta hu"),
    ("dil bahut udaas hai aaj jarvis", "Samajh sakta hu"),
    ("dil udaas hai jarvis aaj", "Samajh sakta hu"),
    ("bahut neend aa rahi hai jarvis", "Samajh sakta hu"),
    ("neend aa rahi hai bahut jarvis", "Samajh sakta hu"),
    ("sir ghum raha hai jarvis", "doctor nahi hun"),
    ("sar ghum raha hai jarvis", "doctor nahi hun"),
    ("chakkar aa raha hai jarvis", "doctor nahi hun"),
    ("hold karo jarvis", "Paused"),
    ("hold karo please jarvis", "Paused"),
    ("pause karo jarvis", "Paused"),
    ("pause karo please jarvis", "Paused"),
    ("ek second ruko jarvis", "Paused"),
    ("rukiye jarvis", "Paused"),
    ("rukiye zara jarvis", "Paused"),
    ("zara thahro jarvis", "Paused"),
    ("bas ek minute jarvis", "Paused"),
    ("tera naam kya hai jarvis", "Mera naam Jarvis hai"),
    ("aapka naam kya hai jarvis", "Mera naam Jarvis hai"),
    ("tera naam batao jarvis", "Mera naam Jarvis hai"),
    ("aapka naam batao jarvis", "Mera naam Jarvis hai"),
])
def test_round94_lanes(client, text, fragment):
    assert fragment in cmd(client, text), text


def test_round96_sequences(client):
    assert "doodh" in cmd(client, "shopping list me doodh jodo")
    assert "ande" in cmd(client, "shopping list me ande jodo")
    listed = cmd(client, "shopping list dikhao")
    assert "doodh" in listed and "ande" in listed
    cmd(client, "mera favourite rang neela hai yaad rakho")
    cmd(client, "mera favourite rang hara hai yaad rakho")
    recalled = cmd(client, "mera favourite rang kya hai")
    assert "hara" in recalled and "neela" not in recalled
    assert "gym" in cmd(client, "kal subah 7 baje gym remind "
                                 "karna")
    assert "gym" in cmd(client, "reminders dikhao")
    assert "= 100" in cmd(client, "50 ka dugna kitna hoga")
    assert "= 50" in cmd(client, "uska aadha kitna hoga")
    assert "= 60" in cmd(client, "usme 10 aur jodo")

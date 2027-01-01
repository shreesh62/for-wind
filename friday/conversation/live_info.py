"""Live-information honesty lane (crazy67).

A question whose answer changes with the clock -- weather,
scores, prices, news, traffic, train/flight status -- must
never be answered from model memory as if current.  This
module classifies such questions generally (EN / Hinglish /
Marathi, roman + Devanagari), and composes answers only from
lookup results that carry a source and a fetch time: fresh
results are labelled with both, stale results are labelled
stale, conflicting sources are surfaced side by side, and a
missing/failed/unprovenanced lookup is an honest "needs a
live check", never an invented figure.

Definitions ("mausam kya hota hai"), advice ("share kharidu
kya"), explicit open/search/send/book commands, schedules,
stored personal facts ("meri train kab hai") and settled
history (a named past year) are NOT live questions and keep
their own lanes; the exclusions below are what keep this lane
from stealing them.
"""
from __future__ import annotations

import math
import re

from friday.re_gate import GatedRe as _GatedRe

# Shared compiled-pattern cache + long-text gates (see
# friday/re_gate.py): plain re.* thrashes the stdlib
# 512-entry cache across this lane's pattern inventory.
re = _GatedRe(re)  # type: ignore[assignment]
import time

# Category -> lexical frame.  Inherently-live nouns (live
# score, share price, train status) need no time word; the
# rest need a question/current frame (see _QUESTION_FRAME).
_CATEGORIES = (
    ("weather", re.compile(
        r"\b(weather|mausam\w*|ha[wv]aman\w*|baarish|barish|"
        r"paus|paavs|pavas|barsaat|barsat|dhup|dhoop|sardi|"
        r"loo|ola\s+pad\w*|garaj|bijli\s+(kadk\w*|chamk\w*)|"
        r"aandhi|andhi|kohra|dhuke|os\s+pad\w*|baadal|badli|"
        r"dhund|barf|heatwave|uv index|hawa tez|"
        r"temperature|tapman|forecast|umbrella|chhata|"
        r"aqi|humidity|nami|umas|thandak|pavan|garami|dhag|"
        r"garam kitna|kitna garam|thandi hawa|suraj|aadhrata|"
        r"garpeet|dhuka|veej (chamk\w*|pad\w*)|samudra|"
        r"pur|vij (pad\w*|chamk\w*)|paani sathl\w*|ukada|"
        r"pavsala|vaara|vaadal|bharti|ohoti|pavsach\w*|"
        r"vijanch\w*|dhagal\w*|olawrishti|olawrushti|"
        r"lata (kiti|unch)|"
        r"hawa kitni|wind speed|"
        r"how (hot|cold)|kitni (garmi|thand)|"
        r"(garmi|thand) kitni|rain)\b"
        r"|मौसम|हवामान|बारिश|पाऊस|तापमान|हवा|थंडी|उकाडा|"
        r"गर्मी|ठंड|धूप|गारपीट|वीज|वादळ|धुके|बादल|धुंध|बर्फ|"
        r"समुद्र|लाटा|खवळला|वारा|उन्हं|ढग|पावसाची|विजांचा|"
        r"(?<![ऀ-ॿ])पूर|भरती|ओहोटी",
        re.IGNORECASE)),
    ("score", re.compile(
        r"\b(score|wickets?|kaun jeeta|who won|"
        r"kaun jeet raha|jeet raha hai|who is winning|"
        r"live match|"
        r"match live|match ka (result|haal)|"
        r"result kya (raha|hua)|kitne runs?|goal kitne|"
        r"overs? kitne|kaun batting|batting kar raha|"
        r"target kitna|match (kab|kitne baje|shuru|draw)|"
        r"run rate|innings|century|draw hua|toss|"
        r"man of the match|points table|kaun out|out hua|"
        r"gol kisne|match barabar|barabar hua|shatak|dhawa|"
        r"goal koni|penalty|set (koni|kisne|kon)|ardhashatak|"
        r"innings|draw (hoil|hoga|hogi)|target (kitna|kiti)|"
        r"super over|hat-?trick|duck var|follow-?on|"
        r"samna (kon|koni)|dhawafalak|no-?ball|"
        r"wide (kiti|kitne|dile|diye)|chauka|"
        r"sahaa (koni|kisne)|run-?out|stumping|drs|"
        r"dhavsankhya)\b"
        r"|स्कोर|स्कोअर|कोण जिंकल|जिंकत|मैच|सामना|जीत रहा|"
        r"कौन जीत|धावसंख्या|धावफलक|अर्धशतक|शतक", re.IGNORECASE)),
    ("news", re.compile(
        r"\b(news|khabar|khabrein|headlines?|samachar|"
        r"batmi|batmya|ghadamodi|breaking|surkhiyan|khabron|"
        r"duniya mein kya hua|desh mein (aaj )?kya chal raha|"
        r"kya khaas hua|"
        r"surkhiyaan|bulletin|akhbar|ank|vartaman\s*patra\w*|"
        r"vruttapatra\w*|vrutt)\b"
        r"|खबर|बातमी|बातम्या|समाचार|सुर्खि|घडामोडी|दैनिक",
        re.IGNORECASE)),
    ("traffic", re.compile(
        r"\b(traffic|jam hai|road (band|khul\w*)|"
        r"flyover (band|khul\w*)|signal (var|par) gardi|"
        r"wahatuk kondi|wahatuk|vahatuk|gardi aahe|"
        r"jaam hai|diversion|toll (par|var) (bheed|gardi)|"
        r"bheed hai|"
        r"(bridge|pool) (band|khul\w*)|"
        r"(pool|highway|signal|rasta) (var|par) "
        r"(jam|kondi|gardi)|"
        r"raasta (band|khul\w*|mokla|mokala)|"
        r"rasta (band|khul\w*|mokla|mokala)|chauk|naaka|"
        r"tunnel (band|khul\w*)|"
        r"(rickshaw|taxi|ghaat|signal|auto|cab|ola|uber) "
        r"(band|strike|samp)|"
        r"(mahamarg|sadak|pul) band)\b"
        r"|ट्रॅफिक|ट्रैफिक|वाहतूक|रस्ता\s*(बंद|band|खुला|मोकळा)|"
        r"रस्त्यावर\s*(गर्दी|gardi)|पूल\s*(बंद|band|खुला|khula)|"
        r"चौकात\s*गर्दी|चौक|महामार्ग\s*(?:बंद|band\b)|"
        r"रिक्षा\s*संप",
        re.IGNORECASE)),
    ("transit", re.compile(
        r"\b(train|local train|"
        r"local (band|chal|late|usheera|ushira|radda|cancel)|"
        r"flight|plane|metro|ferry|tram|flight land|"
        r"bus (kab|late|band|kitne baje|niklegi|strike|samp|"
        r"aali|aayi|aaya)|"
        r"jahaj|pnr|boat (nighali|nikli|late|band|kab|kadhi)|"
        r"rajdhani|shatabdi|"
        r"duronto|vande bharat|tejas|humsafar|garib rath)\b"
        r"|\bexpress\b(?=[^.?!]{0,30}\b(late|status|kab|"
        r"running|aayegi|pahunchegi|chal rahi)\b)"
        r"|ट्रेन|गाडी (कधी|उशिरा|किती|kiti|kadhi|सुटली|निघाली|आली)"
        r"|विमान\s*(उतरलं|उतरले|निघालं)?|लोकल|मेट्रो|"
        r"मेट्रो\s*(चालू|chalu|बंद|band)|"
        r"बस\s*(आली|aali|आहे|ahe|कधी|kadhi|उशिरा)|जहाज|रेल्वे",
        re.IGNORECASE)),
    ("price", re.compile(
        r"\b(share price|stock price|price of|bitcoin|"
        r"crypto|sensex|nifty|gold|silver|sone ka|sona|chandi|"
        r"petrol|diesel|dollar|euro|pound|yen|dirham|riyal|"
        r"franc|exchange rate|"
        r"bhav|daam|kimmat|kimat|chaandi|"
        r"dar (kay|kiti|kya|kitna|kitni)|"
        r"rate [^.?!]{0,16}(kya|kitna|kitni|kiti|kay)|"
        r"mahangai|mutual fund|"
        r"(rupee|rupaya)\b[^.?!]{0,20}(gira|badha|kamzor|majboot)|"
        r"share bazaar|share market|"
        r"share bazaar\w* [^.?!]{0,20}band|"
        r"kitne rupees|kitne rupaye|rupaye kilo|"
        r"kitne par hai|"
        r"price)\b|किंमत|कीमत|भाव|दर काय|दाम|महागाई",
        re.IGNORECASE)),
    # Holiday (crazy245): whether a day is a public/bank
    # holiday depends on date + region, so it is a live
    # check, never model memory; a vacation plan or a
    # stored personal leave day keeps its own lane via
    # the question frame + exclusions below.
    ("holiday", re.compile(
        r"\b(chhutti|chutti|sutti|holiday|"
        r"(bank|school|college|shala|daftar|karyalay|court|"
        r"bazaar|library|hospital|petrol pump|vachanalay|"
        r"ration dukan|dawakhana|aushadhalay|dukan|"
        r"sangrahalay|vyayamshala|rugnalaya|nyayalay|"
        r"granthalaya|mahavidyalaya|anganwadi|pathshala|"
        r"post office)\s+band)\b"
        r"|(बँक|दवाखाना|औषधालय|दुकान|शाळा|संग्रहालय|ग्रंथालय|महाविद्यालय|"
        r"न्यायालय|रुग्णालय|व्यायामशाळा)\s*(?:बंद|band\b)"
        r"|छुट्टी|सुट्टी", re.IGNORECASE)),
)

# A live noun alone is a statement ("mausam achha hai"); a
# question/current frame makes it a live question.  Bare
# noun phrases ("share price of X", "weather tomorrow",
# "train status") are lookup-shaped on their own.
_QUESTION_FRAME = re.compile(
    r"\?|\b(kya|kab|kitna|kitni|kitne|kiti|kadhi|kevha|"
    r"kuthe|kaisa|kaisi|kase|kasa|kon|koni|"
    r"kashi|kaun|kisne|kahan|kaha|hoga|hogi|hoge|padel|padegi|"
    r"asel|ahe ka|aahe ka|hai kya|batao|bata|sunao|sang|sanga|"
    r"update|status|price|rate|bhav|daam|haal|late|"
    r"band hai|aaj|aata|abhi|kal|kalcha|kalchi|parva|kay|"
    r"parvacha|aayegi|aayega|"
    r"parso|parson|udya|today|tomorrow|yesterday|tonight|"
    r"nighali|nighale|nighala|udali|udale|sampali|hoil|"
    r"right now|now|latest|live|current|what|when|how|who|"
    r"will|is it|are there|next|jeeta|jeeti|raha|hua)\b"
    r"|\b(zali|zala|zhali|zhala) ka\b"
    r"|क्या|कब|कितना|कितनी|कितने|किती|कैसा|कशी|कौन|"
    r"आज|उद्या|कल|परसों|परवा|कालचा|परवाचा|चालू|काय|"
    r"कसे|कसा|कसं|कधी|असेल|पडेल|आहे का|सांग|बताओ|कोण|"
    r"(सुटली|सुटले|निघाले|निघालं|उतरलं|उतरले|होईल|चमकेल|येईल|उडाले|उडाली|"
    r"आली|चालू|बंद)\s*(का|ka\b)",
    re.IGNORECASE)

_EXCLUDE = re.compile(
    # Definitions / how-it-works are general knowledge.
    r"\b(matlab|meaning|define|definition|kya hota|kya hoti|"
    r"kaise kaam|how does|how do|kyun hota|why does|"
    r"what is (a |an |the )?(weather|score|traffic|news|"
    r"stock market|share market|train|price))\b"
    r"|म्हणजे काय|काय असत"
    # Advice is judgement, not a live figure.
    r"|\b(should i (buy|sell|invest)|kharidu|kharidun|"
    r"kharidna chahiye|bech du|bech dun|invest karu|"
    r"lena chahiye kya.*(share|stock)|share.*lena chahiye)\b"
    # Explicit surface/action commands keep their lanes.
    r"|\b(open|kholo|khol do|ughad|search|google|"
    r"send|bhejo|book|booking|download|play|call karo|"
    r"remind|reminder|alarm|timer|yaad rakho|yaad dilao|"
    r"yaad dila|on karo|off karo|band karo|chalu karo|"
    r"notifications?|compare|comparison|kam karo|ghatao)\b"
    # "agle mangalvaar ko score batao" (crazy263): a
    # weekday+ko is a date, not a person to tell.
    r"|\b(?!(?:somvaar|mangalvaar|budhvaar|guruvaar|"
    r"shukravaar|shanivaar|ravivaar|monday|tuesday|"
    r"wednesday|thursday|friday|saturday|sunday|kal|aaj|"
    r"udya|parso|parva)\s+ko\b)\w+\s+ko\b[^.?!]{0,30}"
    r"\b(batao|bhejo|send|tell)\b"
    r"|\btell (mom|mumma|mummy|him|her|them)\b"
    # Stored personal facts are memory, not live lookup.
    r"|\b(meri|mera|mere|my|majhi|majha|majhe)\s+"
    r"(train|ticket|flight|bus|ट्रेन|विमान|बस|"
    r"score|exam|chhutti|chutti|sutti|holiday|school|"
    r"college|daftar|karyalay|bazaar|library|hospital|"
    r"dawakhana|dukan|aushadhalay|"
    r"vachanalay)\b"
    r"|(माझी|माझा|मेरी|मेरा)\s*(ट्रेन|train|विमान|flight|"
    r"बस|bus|छुट्टी|सुट्टी)"
    # Wanting leave is a personal request (crazy263),
    # not whether the day is a public holiday.
    r"|\b(mujhe|mala)\b[^.?!]{0,24}\b(chhutti|chutti|"
    r"sutti|holiday)\b[^.?!]{0,12}\b(chahiye|pahije)\b"
    r"|मला[^.?!]{0,24}(सुट्टी|छुट्टी)[^.?!]{0,12}पाहिजे"
    r"|\b(mujhe|mala)\b[^.?!]{0,24}(सुट्टी|छुट्टी)"
    r"[^.?!]{0,12}(पाहिजे|pahije|चाहिए)"
    r"|मला[^.?!]{0,24}\b(sutti|chhutti)\b[^.?!]{0,12}"
    r"\b(pahije|chahiye)\b"
    # Contact/identity lookups are not live status.
    r"|\b(number|phone|address|pata)\s+(kya hai|batao)\b"
    # Settled history: a named year is not current.
    r"|\b(19|20)\d{2}\b[^.?!]{0,40}\b(jeeta|jeeti|won|"
    r"result|score)\b"
    r"|\b(jeeta|jeeti|won|result|score)\b[^.?!]{0,40}"
    r"\b(19|20)\d{2}\b"
    # Arithmetic neighbours: "score" as a unit of twenty,
    # speed/distance word problems, digit-counting.
    # crazy323: a personal exam/board/credit score is
    # sensitive personal data, never a live match score.
    r"|\b(?:exam|board|neet|jee|cet|credit|cibil|cuet|ssc|"
    r"hsc|sat|toefl|"
    r"ielts|gre|gmat|cat|gate|upsc|mpsc|percentile)"
    r"\s+score\b"
    r"|\b\d+\s*score\b|\bscore\s+(kitna|kitne|years?|saal)\b"
    r"|\bscore kitna hota\b|\bkitne zero\b"
    r"|\b(speed|raftaar)\b[^.?!]{0,30}\b(km|hours?|ghante)\b"
    r"|\d+\s*(km|kilometres?|kilometers?)\b[^.?!]{0,30}"
    r"\b(hours?|ghante|speed)\b",
    re.IGNORECASE)

_PAST = re.compile(
    r"\b(jeeta|jeeti|raha|hua|hui|tha|thi|won|yesterday|"
    r"kal raat|(hota|hoti|hote) ka)\b|"
    r"जिंकला|जिंकली|झाला|था|थी|हुआ|हुई|होता|होती",
    re.IGNORECASE)
_FUTURE = re.compile(
    r"\b(hoga|hogi|hoge|padegi|padega|padel|asel|"
    r"tomorrow|udya)\b|होगा|होगी|पडेल|असेल|उद्या",
    re.IGNORECASE)

_PLACE_STOP = {
    "aaj", "kal", "abhi", "aata", "udya", "parso", "mein",
    "madhe", "ka", "ki", "ke", "hai", "hoga", "mausam",
    "hawaman", "havaman", "weather", "traffic", "temperature", "baje",
    "celsius", "fahrenheit", "rupees", "dollars", "india",
    "match", "score", "news", "khabar",
    # Language/detail/time words are not cities (crazy144):
    # "weather in hindi", "score in detail", "traffic in
    # morning" must not resolve a place called Hindi/Detail.
    "hindi", "english", "marathi", "detail", "morning",
    "batao", "bata", "sunao", "sanga",
    "evening", "night", "jaane", "dono", "hafte", "mahine",
    "subah", "shaam", "raat", "waha", "wahan", "wahaan",
    "udhar", "idhar", "film", "movie", "serial", "kitaab",
    # Pronoun/generic places (crazy245): wahin/yahi and
    # "apne sheher" name no city; screenshot/joke frames
    # are not places either.
    "wahin", "yahi", "yahaan", "yahan", "sheher", "shahar",
    "shaharat", "tya", "gaon", "jagah", "gavat", "thikani",
    "gava", "thikan",
    "apne", "hamare", "screenshot", "joke", "photo",
    "ilake", "ilaka", "yahin", "video", "taraf", "area",
    "mohalle", "mohalla", "bajula", "bhagat", "ikde",
    "tikde", "vastit", "vasti",
    "titla", "tithe", "powerplay", "over",
    "gali", "gallit", "parisarat", "ilaake", "basti",
    "chowkat", "chauraha", "nukkad", "nakyavar",
    "mohallyat", "parisarache",
    "saal", "week", "month", "year",
    # Relative-date words are not cities either (crazy191):
    # "do din baad ka mausam" / "next monday ka mausam".
    "baad", "pehle", "din", "next", "agle", "agla", "agli",
    "der", "ghante", "ghanta", "aadhe", "minute", "minutes",
    "last", "monday", "tuesday", "wednesday", "thursday",
    "friday", "saturday", "sunday", "somvaar", "mangalvaar",
    "budhvaar", "guruvaar", "shukravaar", "shanivaar",
    "ravivaar", "kalcha", "parva", "parvacha",
}
# Region qualifiers that are part of a same-name city's
# identity (crazy191): "Patna Bihar mein" is Patna, Bihar --
# never a place called just Bihar.
_REGIONS = (
    "uttar pradesh", "madhya pradesh", "andhra pradesh",
    "tamil nadu", "west bengal", "maharashtra", "telangana",
    "karnataka", "rajasthan", "gujarat", "kerala", "punjab",
    "haryana", "bihar", "assam", "odisha", "goa", "england",
    "scotland", "wales", "france", "ontario", "india",
    "pakistan", "canada", "australia", "massachusetts",
    "illinois", "missouri", "texas", "california", "florida",
    "ohio", "georgia", "virginia", "colorado", "washington",
    "oregon", "arizona", "pennsylvania", "michigan", "nevada",
    "utah", "kansas", "nebraska", "iowa", "arkansas",
    "kentucky", "tennessee", "alabama", "mississippi",
    "louisiana", "oklahoma", "connecticut", "vermont",
    "maine", "idaho", "montana", "wyoming", "alaska",
    "hawaii", "delaware", "maryland", "minnesota",
    "wisconsin", "indiana", "uk", "usa", "uae",
)
_REGION_ALT = "|".join(
    re.escape(r) for r in sorted(_REGIONS, key=len,
                                  reverse=True))
# First word of a multiword city ("Navi Mumbai", "New
# Delhi", "San Francisco"): the whole name is the place,
# never just its last word.
_PLACE_PREFIX = {"navi", "new", "old", "fort", "port",
                 "san", "santa", "los", "las", "greater"}


def _place(text: str, low: str):
    # Same-name city qualifier is identity, never dropped
    # (crazy173): "Cambridge, UK" / "Cambridge UK" /
    # "Hyderabad, Pakistan mein" / "New York USA" -- the
    # qualifier (acronym or capitalised region) stays part
    # of the place so search and evidence must match it.
    m = re.search(
        r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})?)\s*,\s*"
        r"([A-Z][A-Za-z]{1,})\b", text)
    if m and m.group(1).split()[0].lower() not in _PLACE_STOP \
            and m.group(2).lower() not in _PLACE_STOP:
        return f"{m.group(1)} {m.group(2)}"
    m = re.search(
        r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})?)\s+"
        r"([A-Z]{2,4})\b", text)
    if m and m.group(1).split()[0].lower() not in _PLACE_STOP:
        return f"{m.group(1)} {m.group(2)}"
    m = re.search(
        r"\b([a-z]{3,})\s+(uk|usa|uae)\s+(?:mein|madhe)\b", low)
    if m and m.group(1) not in _PLACE_STOP:
        return f"{m.group(1).title()} {m.group(2).upper()}"
    # City + region + mein/madhe (crazy191), any case:
    # "patna bihar mein", "Aurangabad Maharashtra mein".
    m = re.search(
        r"\b([a-z]{3,})\s+(" + _REGION_ALT + r")\s+"
        r"(?:mein|madhe)\b", low)
    if m and m.group(1) not in _PLACE_STOP \
            and m.group(1) not in _REGIONS:
        region = " ".join(
            w.upper() if w in ("uk", "usa", "uae")
            else w.title() for w in m.group(2).split())
        return f"{m.group(1).title()} {region}"
    # Parenthesised directional (crazy229):
    # "thane (west) mein" is Thane West.
    m = re.search(
        r"\b([a-z]{3,})\s*\(\s*(west|east|north|south|"
        r"central)\s*\)", low)
    if m and m.group(1) not in _PLACE_STOP:
        return (f"{m.group(1).title()} "
                f"{m.group(2).title()}")
    # Capitalised multiword city before mein/madhe
    # (crazy229): "Kalyan Dombivli mein" is the twin city,
    # never just Dombivli.
    m = re.search(
        r"\b([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){1,2})"
        r"\s+(?:mein|madhe)\b", text)
    if m and m.group(1).split()[0].lower() not in _PLACE_STOP \
            and m.group(1).split()[-1].lower() not in (
                "west", "east", "north", "south", "central"):
        return m.group(1)
    # Directional locality is identity (crazy209):
    # "Thane West mein" is not a place called West.
    m = re.search(
        r"\b([a-z]{3,})\s+(west|east|north|south|central)"
        r"\s+(?:mein|madhe)\b", low)
    if m and m.group(1) not in _PLACE_STOP:
        return (f"{m.group(1).title()} "
                f"{m.group(2).title()}")
    # Devanagari place (crazy191): attached/spaced locative
    # ("मुंबईमध्ये", "पुणे मध्ये", "दिल्ली में") and common
    # locative stems ("ठाण्यात" -> ठाणे).  Category words
    # wearing a locative suffix are not places.
    _dev_stop = {"आज", "उद्या", "कल", "मौसम", "हवामान", "पाऊस",
                 "बारिश", "ट्रैफिक", "ट्रॅफिक", "वाहतूक",
                 "बातमी", "स्कोर", "स्कोअर", "भाव", "किंमत",
                 "कीमत", "सामना", "मैच", "हवा", "तापमान",
                 "सोन्या", "सोनं", "चांदी", "डॉलर", "गली",
                 "गल्ली", "परिसर", "मोहल्ला", "दर"}
    _dev_oblique = {"गोव्या": "गोवा", "ठाण्या": "ठाणे",
                    "पुण्या": "पुणे", "नागपुरा": "नागपूर",
                    "कोल्हापुरा": "कोल्हापूर"}
    for m in re.finditer(
            r"([ऀ-ॿ]{2,}?)(?:मध्ये|मधे)(?=\s|$)", text):
        stem = m.group(1)
        if stem not in _dev_stop and not any(
                stem.startswith(w) for w in _dev_stop):
            return _dev_oblique.get(stem, stem)
    for m in re.finditer(
            r"([ऀ-ॿ]{2,})\s+(?:मध्ये|मधे|में)(?=\s|$)", text):
        if m.group(1) not in _dev_stop:
            return m.group(1)
    _dev_stems = {"ठाण्यात": "ठाणे", "पुण्यात": "पुणे",
                  "मुंबईत": "मुंबई", "दिल्लीत": "दिल्ली",
                  "नागपुरात": "नागपूर", "नाशिकात": "नाशिक",
                  "कोल्हापुरात": "कोल्हापूर"}
    for token in re.findall(r"[ऀ-ॿ]+", text):
        if token in _dev_stems:
            return _dev_stems[token]
        # Genitive place (crazy209, generalised crazy229):
        # "ठाण्याचं हवामान" / "नाशिकचं हवामान"; pronoun and
        # generic-noun stems are not places.
        for _suf in ("चं", "चा", "ची", "चे"):
            if token.endswith(_suf):
                _stem = token[:-len(_suf)]
                if _stem in _dev_oblique:
                    return _dev_oblique[_stem]
                if len(_stem) >= 3 and _stem not in _dev_stop \
                        and _stem not in (
                            "शहरा", "गावा", "देशा", "राज्या", "भागा",
                            "तिकड", "इकड", "आज", "माझ्या"):
                    return _stem
    # Capitalised run after in/at: "in New York".
    for m in re.finditer(
            r"\b(?:in|at)\s+([A-Z][a-z]{2,}"
            r"(?:\s+[A-Z][a-z]{2,}){0,2})", text):
        words = m.group(1).split()
        while words and words[-1].lower() in _PLACE_STOP:
            words.pop()
        if words and words[0].lower() not in _PLACE_STOP:
            return " ".join(words)
    # Roman locative city (crazy229): "nagpurat hawaman"
    # is Nagpur; known stems only, so "Surat" (a city
    # itself) is never stemmed to "Sur".
    _loc = {"nagpurat": "Nagpur", "nashikat": "Nashik",
            "kolhapurat": "Kolhapur", "solapurat": "Solapur",
            "punyat": "Pune", "thanyat": "Thane",
            "mumbait": "Mumbai", "amravatit": "Amravati"}
    for _tok in re.findall(r"[a-z]+", low):
        if _tok in _loc:
            return _loc[_tok]
    # Capitalised run before the category noun at the
    # start: "San Francisco weather today" / "Thane
    # mausam batao" (crazy229 single-word city).
    m = re.match(
        r"\s*([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,}){0,2})"
        r"\s+(?:weather|mausam|ha[wv]aman|traffic|temperature)\b",
        text)
    if m and m.group(1).split()[0].lower() not in _PLACE_STOP:
        return m.group(1)
    _city = (r"((?:navi|new|old|fort|port|san|santa|los|"
             r"las|greater)\s+[a-z]{3,}|[a-z]{3,})")
    for pat in (r"\b" + _city + r"\s+(?:mein|madhe)\b",
                r"\b" + _city + r"\s+ka\s+"
                r"(?:mausam|ha[wv]aman|temperature|traffic)\b",
                r"\b" + _city + r"\s+(?:cha|chi|che)\s+"
                r"(?:mausam|ha[wv]aman|weather|traffic|paus|"
                r"temperature)\b",
                r"\b(?:in|at)\s+" + _city + r"\b"):
        for m in re.finditer(pat, low):
            words = m.group(1).split()
            if len(words) == 2 and words[0] in _PLACE_STOP:
                continue
            if len(words) == 2 and \
                    words[0] not in _PLACE_PREFIX:
                words = words[1:]
            if words and all(w not in _PLACE_STOP
                             for w in words):
                return " ".join(w.title() for w in words)
    return None


_NUM_WORDS = {"ek": 1, "do": 2, "teen": 3, "char": 4,
              "paanch": 5, "chhe": 6, "saat": 7, "aath": 8,
              "nau": 9, "das": 10}
_WEEKDAYS = {"monday": 0, "tuesday": 1, "wednesday": 2,
             "thursday": 3, "friday": 4, "saturday": 5,
             "sunday": 6, "somvaar": 0, "mangalvaar": 1,
             "budhvaar": 2, "guruvaar": 3, "shukravaar": 4,
             "shanivaar": 5, "ravivaar": 6}


def _date_offset(low: str, category: str = "") -> int:
    explicit = _explicit_date_offset(low)
    if explicit is not None:
        return explicit
    future = bool(_FUTURE.search(low))
    # "kal raat" is past only without a future marker
    # (crazy191): "kal raat mausam kaisa hoga" is tomorrow
    # night, "kal raat ka score kya tha" is last night.
    past_text = re.sub(r"\bkal raat\b", " ", low) \
        if future else low
    past = bool(_PAST.search(past_text))
    if re.search(r"\bday before yesterday\b", low):
        return -2
    if re.search(r"\bday after tomorrow\b", low):
        return 2
    if re.search(r"\b(next week|agle hafte|aglya aathvadyat)\b",
                 low):
        return 7
    # "gelya somvari" = last Monday (crazy209): a recent
    # settled result, strictly behind today.
    _wd_loc = {"somvari": 0, "mangalvari": 1, "budhvari": 2,
               "guruari": 3, "guruvari": 3, "shukravari": 4,
               "shanivari": 5, "ravivari": 6}
    m = re.search(
        r"\b(?:gelya|pichhle|last)\s+("
        + "|".join(list(_wd_loc) + list(_WEEKDAYS)) + r")\b",
        low)
    if m:
        import datetime
        _wd = _wd_loc.get(m.group(1),
                          _WEEKDAYS.get(m.group(1)))
        behind = (datetime.date.today().weekday()
                  - _wd) % 7
        return -(behind or 7)
    # Devanagari agle/pichhle weekday (crazy301):
    # "अगले मंगलवार" / "पिछले बुधवार" carry the same
    # strictly-ahead / strictly-behind offset.
    _wd_dev_names = {"सोमवार": 0, "मंगलवार": 1, "बुधवार": 2,
                     "गुरुवार": 3, "शुक्रवार": 4,
                     "शनिवार": 5, "रविवार": 6}
    for _name, _wd in _wd_dev_names.items():
        if _name not in low:
            continue
        import datetime
        _today = datetime.date.today().weekday()
        if re.search(r"अगले|अगला|अगली", low):
            return ((_wd - _today) % 7) or 7
        if re.search(r"पिछले|पिछला|पिछली", low):
            return -(((_today - _wd) % 7) or 7)
    # "next monday" / "agle somvaar": upcoming weekday,
    # strictly ahead (today's own weekday means next week).
    m = re.search(
        r"\b(?:next|agle|agla|agli)\s+("
        + "|".join(_WEEKDAYS) + r")\b", low)
    if m:
        import datetime
        ahead = (_WEEKDAYS[m.group(1)]
                 - datetime.date.today().weekday()) % 7
        return ahead or 7
    # Bare weekday / weekend (crazy245): "somvaar ko
    # mausam kaisa hoga" / "is weekend mausam" is the
    # upcoming such day (today counts), never today by
    # default; a past frame keeps the settled reading.
    if not past and (future or "असेल" in low):
        import datetime
        _today_wd = datetime.date.today().weekday()
        if re.search(r"\bweekend\b", low):
            return 0 if _today_wd >= 5 else 5 - _today_wd
        _wd_dev = {"सोमवारी": 0, "मंगळवारी": 1, "बुधवारी": 2,
                   "गुरुवारी": 3, "शुक्रवारी": 4,
                   "शनिवारी": 5, "रविवारी": 6}
        for _name, _wd in _wd_dev.items():
            if _name in low:
                return (_wd - _today_wd) % 7
        m = re.search(
            r"\b(" + "|".join(_WEEKDAYS) + r")\b", low)
        if m:
            return (_WEEKDAYS[m.group(1)] - _today_wd) % 7
    # "do din baad" / "2 days ago" (crazy191).
    m = re.search(
        r"\b(ek|do|teen|char|paanch|chhe|saat|aath|nau|das|"
        r"\d{1,2})\s+din\s+(baad|pehle|pahle)\b", low)
    if m:
        n = _NUM_WORDS.get(m.group(1)) or int(m.group(1))
        return n if m.group(2) == "baad" else -n
    m = re.search(r"\b(\d{1,2})\s+days?\s+(ago|later)\b", low)
    if m:
        return -int(m.group(1)) if m.group(2) == "ago" \
            else int(m.group(1))
    # Marathi possessive past forms (crazy191): kalcha is
    # yesterday's, parvacha the day-before-yesterday's;
    # check before bare parva/kal below.
    if re.search(r"\b(kalcha|kalchi|kalche)\b|कालचा|कालची|कालचे",
                 low):
        return -1
    if re.search(r"\b(parvacha|parvachi)\b|परवाचा|परवाची", low):
        return -2
    if re.search(r"\b(parso|parson|parva)\b|परसों|परवा", low):
        # Bare parso/parva (crazy191, extending bare-kal):
        # a settled-category ask with no future marker is
        # the day before yesterday, not the day after.
        if past or (category in ("score", "news")
                    and not future):
            return -2
        return 2
    if re.search(r"\b(yesterday)\b", low):
        return -1
    if re.search(r"\b(kal|udya|tomorrow)\b|उद्या|कल\b", low):
        if past:
            return -1
        # Bare "kal" (crazy173): tomorrow's score/news do
        # not exist yet, so a settled-category ask with no
        # future marker ("kal ka score batao", "kal ki
        # news") is yesterday's; weather/transit forecasts
        # and explicit future markers stay tomorrow.
        if category in ("score", "news") and \
                re.search(r"\bkal\b|कल\b", low) and not future:
            return -1
        return 1
    return 0


_MONTHS = {name: i + 1 for i, name in enumerate((
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november",
    "december"))}
_MONTHS.update({name[:3]: num for name, num in
                list(_MONTHS.items())})


def _explicit_date_offset(low: str):
    """Days from today for "26 december 2026", else None."""
    import datetime
    today = datetime.date.today()
    for m in re.finditer(
            r"\b(\d{1,2})\s+([a-z]+)\s+((?:19|20)\d{2})\b", low):
        month = _MONTHS.get(m.group(2))
        if not month:
            continue
        try:
            day = datetime.date(int(m.group(3)), month,
                                int(m.group(1)))
        except ValueError:
            return None
        return (day - today).days
    return None


def _historical(low: str) -> bool:
    """An explicit settled date/year is history, not live.

    "2020 mein gold price kya tha" / "news batao 2020 ki" /
    "match on 5 january 2020" must not trigger a live lookup
    (crazy100).  A current frame ("aaj ka rate, 2020 se
    compare") keeps it live; a bare current year stays live
    (this year's price is a live figure), except weather,
    where a bare year is a year outlook (see the weather
    gate in classify_live_info)."""
    if re.search(r"\b(aaj|abhi|aata|today|tonight|right now|"
                 r"latest|live|current)\b", low):
        return False
    # Relative history (crazy144): "pichhle hafte ka
    # mausam", "last year ki news", "do saal pehle ka bhav"
    # are settled, never a live lookup.  Yesterday/kal-raat
    # recent results keep their live lane via _PAST offsets.
    if re.search(
            r"\b(pichhle|pichhla|pichhli|pichle)\s+"
            r"(hafte|mahine|saal|week|month|year)\b"
            r"|\blast\s+(week|month|year)\b"
            r"|\b(ek|do|teen|char|paanch|\d+)\s+"
            r"(saal|mahine|hafte)\s+pehle\b"
            r"|\bgelya\s+(aathvadyat|mahinyat|varshi)\b"
            r"|पिछले\s+(हफ्ते|महीने|साल)|मागील", low):
        return True
    today = time.localtime()
    for m in re.finditer(
            r"\b(\d{1,2})\s+([a-z]+)\s+((?:19|20)\d{2})\b", low):
        month = _MONTHS.get(m.group(2))
        if month:
            return (int(m.group(3)), month, int(m.group(1))) < \
                (today.tm_year, today.tm_mon, today.tm_mday)
    for m in re.finditer(r"\b((?:19|20)\d{2})\b", low):
        if int(m.group(1)) != today.tm_year:
            return True
    return False


# First word of every ASCII alternative in _CATEGORIES,
# plus the Devanagari alternatives as substrings (crazy126
# gate): a category match implies one of these is present,
# so text without any of them is None without running the
# historical/exclusion alternation scans (which include
# ".*" spans) over a long paste.  Keep in sync with
# _CATEGORIES above; holdouts classify one example per
# category alternative family.
_CATEGORY_GATE_WORDS = frozenset({
    "weather", "mausam", "hawaman", "havaman", "baarish", "barish",
    "paus", "paavs", "pavas", "barsaat", "barsat", "dhup",
    "dhoop", "sardi", "loo", "mahangai", "bazaar", "overs",
    "batting", "target", "rupaye", "kilo",
    "temperature", "tapman", "forecast", "umbrella",
    "chhata", "how", "kitni", "garmi", "thand", "rain",
    "aqi", "humidity", "hawa", "wind",
    "score", "wicket", "wickets", "kaun", "who", "match",
    "winning", "sona", "kimmat", "kimat",
    "jeet", "live",
    "result", "kitne", "goal",
    "news", "khabar", "khabrein", "headlines", "headline",
    "samachar", "batmi", "batmya",
    "traffic", "jam", "road", "raasta", "rasta",
    "train", "local", "flight", "plane", "metro", "bus",
    "pnr", "rajdhani", "shatabdi", "duronto", "vande",
    "tejas", "humsafar", "garib", "express",
    "share", "stock", "price", "bitcoin", "crypto",
    "sensex", "nifty", "gold", "silver", "sone", "chandi",
    "petrol", "diesel", "dollar", "euro", "pound",
    "exchange", "bhav", "daam", "rate", "rupees",
    "par", "ola", "garaj", "bijli", "aandhi", "andhi",
    "kohra", "dhuke", "ghadamodi", "breaking", "mutual",
    "rupee", "rupaya", "run", "innings", "century", "draw",
    "flyover", "signal", "wahatuk", "gardi", "os",
    "baadal", "badli", "dhund", "barf", "heatwave", "uv",
    "surkhiyan", "surkhiyaan", "bulletin", "toss", "man",
    "points", "ferry", "tram", "jaam", "bridge", "pool",
    "vahatuk",
    "chhutti", "chutti", "sutti", "holiday",
    "nami", "garam", "khabron", "duniya", "out", "gol",
    "barabar", "jahaj", "diversion", "toll", "bheed",
    "bank", "school", "college", "shala",
    "umas", "thandak", "pavan", "garami", "dhag", "desh",
    "khaas", "shatak", "dhawa", "mokla", "mokala", "kondi",
    "highway", "daftar", "karyalay", "court", "post",
    "usheera", "land", "thandi", "suraj", "aadhrata",
    "akhbar", "penalty", "chauk", "naaka", "tunnel",
    "library", "hospital", "vachanalay", "aali", "set",
    "garpeet", "dhuka", "veej", "samudra", "lata", "ank",
    "vartaman", "ardhashatak",     "udali", "nighali", "nighale", "sampali",
    "dawakhana", "aushadhalay", "ration", "dukan", "hoil",
    "pur", "vij", "paani", "ukada", "pavsala", "vaara",
    "vaadal", "bharti", "ohoti", "super", "hat", "duck",
    "follow", "samna", "dhawafalak", "radda", "rickshaw",
    "taxi", "ghaat", "sangrahalay", "vyayamshala",
    "rugnalaya", "nyayalay", "dar", "chaandi",
    "pavsachi", "pavsacha", "vijancha", "dhagala",
    "olawrishti", "wide", "chauka", "sahaa",     "stumping", "drs", "dhavsankhya", "vruttapatrat", "ball",
    "vrutt", "auto", "cab", "boat", "mahamarg", "sadak",
    "pul", "granthalaya", "mahavidyalaya", "anganwadi",
    "pathshala", "yen", "dirham", "riyal", "franc",
})
_CATEGORY_GATE_SCRIPT = (
    "मौसम", "हवामान", "बारिश", "पाऊस", "तापमान", "हवा",
    "थंडी", "उकाडा", "गर्मी", "ठंड", "धूप", "धावसंख्या",
    "धावफलक", "महागाई",
    "स्कोर", "स्कोअर", "जिंकत", "कोण", "मैच", "सामना", "जीत",
    "खबर", "बातमी", "बातम्या", "समाचार", "सुर्खि",
    "ट्रॅफिक", "ट्रैफिक", "वाहतूक", "रस्ता", "ट्रेन", "गाडी",
    "विमान", "लोकल", "किंमत", "कीमत", "भाव", "दर", "दाम",
    "गारपीट", "वीज", "वादळ", "धुके", "घडामोडी", "बादल",
    "धुंध", "बर्फ", "मेट्रो", "बस", "रस्त्यावर", "पूल",
    "छुट्टी", "सुट्टी", "समुद्र", "लाटा", "अर्धशतक", "जहाज",
    "वारा", "उन्हं", "ढग", "शतक", "मोकळा", "रेल्वे", "चौक",
    "बँक", "दवाखाना", "औषधालय", "दुकान", "पूर", "भरती",
    "ओहोटी", "संग्रहालय", "न्यायालय", "रुग्णालय",
    "पावसाची", "विजांचा", "दैनिक", "रिक्षा", "महामार्ग",
    "ग्रंथालय", "महाविद्यालय",
)


def classify_live_info(text):
    """{category, date_offset_days, place} or None."""
    if not isinstance(text, str) or not text.strip():
        return None
    low = " ".join(text.lower().split())
    _gate_tokens = set(re.findall(r"[a-z]+", low))
    # Gate checks in O(tokens) (deep-gaps2-d): the prefix
    # lane compared every token against every gate word
    # (~260 startswith per token), and the script lane
    # substring-scanned the whole paste per Devanagari
    # literal even for pure-ASCII text, which cannot
    # contain one.  tok.startswith(w) with len(w) >= 5 is
    # exactly "some length>=5 prefix of tok is a gate word".
    _gate_open = bool(_gate_tokens & _CATEGORY_GATE_WORDS) \
        or any(tok[:i] in _CATEGORY_GATE_WORDS
               for tok in _gate_tokens
               for i in range(5, len(tok) + 1)) \
        or any(lit in low for lit in _CATEGORY_GATE_SCRIPT
               if lit.isascii() or not low.isascii())
    if not _gate_open:
        return None
    if _historical(low):
        return None
    # Inert speech (crazy144): reported ("mom ne pucha
    # score kya hai"), conditional ("agar baarish hogi to
    # plan..."), negated ("score mat batao") and change
    # statements ("gold price badh gaya") are not the user
    # asking for a live figure.  A direct request riding
    # along ("..., mujhe batao") stays live.
    _direct = re.search(
        r"\b(mujhe|muze|mala)\s+(batao|bata|sang|sanga)\b"
        r"|,\s*(batao|sanga|tell me)\b"
        r"|,\s*[^.?!]{0,30}\b(sanga|batao|bata)\b"
        r"|(मुझे|मला)\s*(बताओ|सांग)|,\s*(सांग|बताओ|सांगा)"
        r"|\b(ab|aata)\b[^.?!]{0,24}\b(batao|bata|sanga)\b",
        low)
    _ask = re.search(
        r"\b(batao|sanga|tell me)\b|सांग|बताओ|सांगा", low)
    # Negated compound (crazy229): "score batao news mat
    # batao" asks for the score and refuses the news; the
    # positive clause stays live, only the negated
    # category is refused.
    # Mixed script (merge crazy287+301): the parser
    # canonicalises command words to roman ("सोडून" ->
    # "sodun", "सांग" -> "sang") while category nouns stay
    # Devanagari, and \w does not span Devanagari vowel
    # signs, so the refused/asked noun is captured as a
    # whole token (\S+) in every shape below.
    _neg_nouns = set(re.findall(
        r"(\S+)\s+(?:mat|nahi|nako)(?=[\s,;.!?]|$)", low))
    # "mausam sodun score sanga" (crazy263): sodun
    # (except/leaving aside) refuses its category too.
    _neg_nouns |= set(re.findall(
        r"(\S+)\s+sodun(?=\s|$)", low))
    # Devanagari sodun (crazy284): "हवामान सोडून स्कोअर सांग"
    # refuses the weather exactly like the roman shape.
    _neg_nouns |= set(re.findall(r"(\S+)\s+सोडून", low))
    # "hawaman sangu nako score sanga" (crazy318): the
    # refused noun sits before sangu/sangoo/सांगू, whole
    # token in either script, never the verb itself.
    _neg_nouns |= set(re.findall(
        r"(\S+)\s+(?:sangu|sangoo|सांगू|सांगु)\s+"
        r"(?:nako|naka|नको|नका)(?=[\s,;.!?]|$)", low))
    # vagalun/chhodke/except (crazy336): the except-family
    # refuses its whole-token noun in either script/order,
    # exactly like sodun.
    _neg_nouns |= set(re.findall(
        r"(\S+)\s+(?:vagalun|वगळून|chhodke|chhodkar|"
        r"chhod\s+kar|chhod\s+ke|except)(?=[\s,;.!?]|$)",
        low))
    _neg_nouns |= set(re.findall(
        r"(?:^|[,;]\s*)except\s+(\S+)", low))
    # vagalta / ke-alawa / ke-siva / vyatirikt /
    # except-for / other-than / aside (crazy354): the
    # same except family in Marathi/Hindi/English, whole
    # token in either script.
    _neg_nouns |= set(re.findall(
        r"(\S+)\s+(?:vagalta|vagalata|वगळता|vyatirikt)"
        r"(?=[\s,;.!?]|$)", low))
    _neg_nouns |= set(re.findall(
        r"(\S+)\s+(?:ke|के)\s+(?:alawa|alava|siva|siwa|"
        r"अलावा)(?=[\s,;.!?]|$)", low))
    _neg_nouns |= set(re.findall(
        r"(?:except\s+for|other\s+than)\s+(\S+)", low))
    _neg_nouns |= set(re.findall(
        r"(\S+)\s+aside(?=[\s,;.!?]|$)", low))
    _neg_nouns = {w.strip(",;.!?") for w in _neg_nouns}
    _pos_nouns = {w.strip(",;.!?") for w in re.findall(
        r"(\S+)\s+(?:batao|bata|sanga|sang)"
        r"(?=[\s,;.!?]|$)", low)
        if w.strip(",;.!?") not in _neg_nouns
        and w not in ("mat", "nahi")}
    _pos_nouns |= {w.strip(",;.!?") for w in re.findall(
        r"(\S+)\s+(?:सांग|सांगा|sang|sanga)"
        r"(?=[\s,;.!?]|$)", low)
        if w.strip(",;.!?") not in _neg_nouns}
    _pos_live = any(
        pat.search(w) for w in _pos_nouns
        for _cat, pat in _CATEGORIES)
    if not _direct and not _pos_live and re.search(
            r"\b(mat batao|mat bata|don't tell|do not tell)\b"
            r"|\b(batmi|batmya|news|khabar|score|mausam|"
            r"ha[wv]aman)\s+nako\b|\bnako\b"
            r"|\bmat\s+(dikhao|sunao)\b"
            r"|\bnahi\s+(dekhna|janna|chahiye|sunna)\b"
            r"|मत\s*(बताओ|बता|batao|bata)\b"
            r"|\bmat\s+(बताओ|बता)\b"
            r"|सांगू\s*(नको|नका|nako|naka)"
            r"|सांगु\s*(नको|नका|nako|naka)"
            r"|\b(sangu|sangoo)\s+(nako|naka)\b"
            r"|\b(vagalun|chhodke|chhod kar)\b|वगळून"
            r"|नहीं\s*(जानना|देखना|चाहिए|सुनना)|नको(?=\s|$)"
            r"|\b\w*ne\s+(kaha|pucha|poochha|bataya|bola)\b"
            r"|\b(keh|bol|bata|puch|pooch|vicharat)\s+"
            r"(raha|rahi|hota|hoti|hote)\b"
            r"|\b(vicharle|vicharla|vicharli|vicharale)\b"
            r"|\b(mhanali|mhanala|mhanale)\b"
            r"|\b(sangitle|sangitale)\b"
            r"|\b(she|he|they|mom|teacher|usne)\s+"
            r"(asked|said|told)\b"
            # Reported speech in Devanagari / mixed script
            # (crazy173): the parser canonicalises some
            # command words to roman, so both spellings of
            # the reporting verb must count.
            r"|ने\s*(कहा|पूछा|बताया|kaha|pucha|bataya)"
            r"|पूछ\s*(रही|रहा|rahi|raha)\s*(थी|था|thi|tha)"
            r"|विचारत\s*(होती|होता)|सांगितले|सांगितलं"
            r"|म्हणाली|म्हणाला|विचारले|विचारलं|विचारल"
            # Reported message (crazy245): "usne message
            # kiya score kya hai" reports a question, it
            # does not ask one.
            r"|\bmessage\s+(kiya|bheja)\b"
            # mhanat/bolat/sangat + forward (crazy354):
            # reported speech / a forwarded question is
            # not the user asking.
            r"|\b(mhanat|bolat|sangat)\s+"
            r"(hote|hotya|hoti|hota)\b"
            r"|(म्हणत|बोलत|सांगत)\s*(होती|होते|होता)"
            r"|\bforward\s+(kiya|aala|aaya|ala)\b"
            r"|\b(vagalta|vagalata|vyatirikt)\b|वगळता"
            r"|\bke\s+(alawa|siva)\b"
            r"|\b(except\s+for|other\s+than)\b"
            r"|\baside\b",
            low):
        return None
    if not _ask and re.search(
            r"\bagar\b[^.?!]{0,60}\bto\b"
            r"|\bif\b[^.?!]{0,60}\b(will|we|then)\b"
            r"|\bunless\b"
            r"|\bjab\b[^.?!]{0,60}\btab\b"
            r"|\bjevha\b[^.?!]{0,60}\btevha\b"
            r"|\b(hui|hua|hoga|hogi)\s+to\b"
            r"|जर\b[^.?!]{0,60}तर\b"
            r"|\bjar\b[^.?!]{0,60}\btar\b", low):
        return None
    # Quoted/example speech (crazy209): a live question
    # inside quotes that the user wants written/translated,
    # or reports receiving, is not their live ask; an
    # "example:" frame is illustrative, never a lookup.
    if not _direct and re.search(
            r"^\s*(example|udaharan|namuna)\s*:"
            r"|[\"'][^\"']{3,80}[\"'][^.?!]{0,40}\b"
            r"(likho|likh do|translate|message aaya|"
            r"aisa kisi ne|ye aaya|matlab kya)\b", low):
        return None
    # Fiction / hypothetical frames (crazy229): rain in a
    # film, a dream or a supposition is not a live ask; a
    # direct request riding along stays live.
    if not _direct and not _ask and re.search(
            r"\b(film|movie|serial|kitaab|kitab|sapne|sapna|video|"
            r"kahani|screenshot|photo|joke|tasveer)\b"
            r"[^.?!]{0,30}\b(mein|madhe|me)\b"
            r"|\b(suppose|maan lo|samjho|samajh lo|"
            r"hypothetically)\b", low):
        return None
    # Thinking / opinion (crazy173): deliberating or
    # guessing aloud ("soch raha hu gold price check
    # karu", "lagta hai kal traffic zyada hoga", "i think
    # price will rise") is not asking for a live figure.
    # A direct request riding along stays live; a plain
    # wondering question ("i was wondering, what is...")
    # has no marker here and stays live too.
    if not _direct and not _ask and re.search(
            r"\b(soch raha|soch rahi|socha tha|soch raha tha|"
            r"sochta|sochti|mann kar raha|dil kar raha|"
            r"dekhne ka mann|mere khayal se|khayal aaya|"
            r"khayal hai|lagta hai|lag raha hai|umeed hai|"
            r"ummeed hai|asha hai|shayad|kadachit|kadachitach|"
            r"i think|i guess|probably)\b"
            r"|वाटतं|वाटते|शायद|कदाचित|लगता\s*(है|hai)|"
            r"सोच\s*(रहा|रही|raha|rahi)|"
            r"सोच रही|आशा आहे|मन कर रहा", low):
        return None
    if re.search(
            r"\b(badh gaya|gir gaya|mehnga ho gaya|"
            r"sasta ho gaya|badha hai|gira hai)\b", low) \
            and not re.search(
                r"\?|\b(kya|kitna|kitni|kitne|batao)\b", low):
        return None
    if _EXCLUDE.search(low):
        # "what is the weather TODAY" is live, not a
        # definition: a current/time frame overrides the
        # definitional shape (but never an action command).
        if not (re.search(
                r"\b(today|tomorrow|tonight|right now|now|"
                r"aaj|abhi|kal|udya|latest|live)\b", low)
                and not re.search(
                    r"\b(open|kholo|search|google|send|bhejo|"
                    r"book|remind|yaad rakho|matlab|meaning|"
                    r"kya hota|kaise kaam|should i|kharidu|"
                    # A date word never resurrects a
                    # personal fact/want (crazy263):
                    # "meri train kal hai" stays inert.
                    r"meri|mera|mere|majhi|majha|majhe|"
                    r"chahiye|pahije)\b"
                    r"|माझी|माझा|मेरी|मेरा|पाहिजे|चाहिए",
                    low)):
            return None
    # Declarative statement ("mausam bahut achha hai aaj")
    # is the user telling, not asking: adjective + copula
    # with no interrogative is never a live question.
    _interrogative = re.search(
        r"\?|\b(kya|kaisa|kaisi|kase|kasa|kab|kadhi|kitna|"
        r"kitni|kitne|kiti|kaun|kon|koni|batao|sanga)\b"
        r"|क्या|कब|कैसा|कसे|कसा|किती|कितना|कितनी|कोण|कौन|"
        r"काय|कधी|सांग|बताओ", low) or low.endswith(
            (" का", " ka")) or re.search(
            r"\b(padel|asel|hoga|hogi|ahe)\s+ka\b", low)
    if re.search(r"\b(achha|accha|badhiya|mast|garam|"
                 r"thanda|suhana|kharab|bahut zyada|zyada|"
                 r"barabar|baraabar)\b"
                 r"[^.?!]{0,20}\b(hai|ahe|aahe|tha|thi|hote|hota|hoti|"
                 r"hoga|hogi)\b", low) \
            and not _interrogative:
        return None
    # Declarative holiday (crazy245): "kal chhutti hai"
    # states, "kal chhutti hai kya" asks.
    if not _interrogative and re.search(
            r"\b(chhutti|chutti|sutti|holiday)\b[^.?!]{0,20}"
            r"\b(hai|aahe|ahe)\b|(?:छुट्टी|सुट्टी)[^.?!]{0,20}आहे"
            # "kal bank band hai" states, "...hai kya"
            # asks (crazy263).
            r"|\b(bank|school|college|shala|daftar|bazaar|"
            r"library|hospital|petrol pump|vachanalay|"
            r"sangrahalay|vyayamshala|rugnalaya|nyayalay|"
            r"karyalay|court|post office)\s+band\b"
            r"[^.?!]{0,20}\b(hai|aahe|ahe|ho gaya)\b",
            low):
        return None
    # Past declarative (crazy336): "kal paus khup padla"
    # / "kal match madhe dhawa zalya" states a settled
    # fact; the question form ("padla hota ka") stays live.
    if not _interrogative and re.search(
            r"\b(kal|gelya|magchya|parva|sakali)\b[^.?!]{0,40}"
            r"\b(padla|padli|padle|zalya|zala|zali|sampala|"
            r"sampali|hota|hoti|hote)\b", low):
        return None
    # Future/past declarative (crazy191): "kal baarish
    # hogi" / "उद्या पाऊस पडेल" / "kal baarish hui thi" is
    # the user stating, not asking; the question forms
    # ("hogi kya", "पडेल का", "hui thi kya") stay live.
    if not _interrogative and re.search(
            r"\b(hoga|hogi|hoge|padegi|padega|padel|asel|"
            r"hui thi|hua tha)\b|होगा|होगी|पडेल|असेल", low):
        return None
    # A refused category never wins the compound
    # (crazy245): "mausam mat batao score batao" is a
    # score ask in any clause order, even though weather
    # is checked first above.
    _neg_cats = {cat for w in _neg_nouns
                 for cat, pat in _CATEGORIES if pat.search(w)}
    for category, pat in _CATEGORIES:
        if category in _neg_cats and _pos_live:
            continue
        # "petrol pump band hai kya" is a closure/holiday
        # ask, not a petrol price (crazy301): a band-entity
        # with no price noun never wins the price lane.
        if category == "price" and re.search(
                r"\b(bazaar|library|hospital|petrol pump|"
                r"vachanalay|sangrahalay|vyayamshala|"
                r"rugnalaya|bank|school|daftar)\s+band\b",
                low) and not re.search(
                r"\b(price|bhav|rate|share|daam|kimmat)\b",
                low):
            continue
        if not pat.search(low):
            continue
        # Bare-year weather (suite53): a year alone, even
        # the current year, frames a year outlook, not a
        # live figure ("2027 ka mausam kaisa hai" was
        # today's weather).  A near marker (aaj/abhi/kal/
        # today/tomorrow/latest, this week/month) or an
        # explicit calendar date pins it near and stays
        # live; other categories keep their bare
        # current-year live frame (this year's price).
        if category == "weather" and re.search(
                r"\b(?:19|20)\d{2}\b", low) and \
                _explicit_date_offset(low) is None and \
                not re.search(
                    r"\b(aaj|abhi|aata|today|tonight|"
                    r"tomorrow|kal|udya|parso|parson|parva|"
                    r"yesterday|latest|live|current|"
                    r"right now|now|is hafte|this week|"
                    r"is mahine|this month|weekend)\b"
                    r"|आज|अभी|कल|उद्या|आजचा|आजची", low):
            continue
        # An explicit calendar date is itself the frame
        # ("weather in Pune on 26 december 2026").
        if not _QUESTION_FRAME.search(low) and \
                _explicit_date_offset(low) is None:
            continue
        return {"category": category,
                "date_offset_days": _date_offset(low, category),
                "place": _place(text, low)}
    return None


_FOLLOWUP = re.compile(
    r"^(aur|ani|ankhi|aanakhi|phir|mag|and)?\s*"
    r"(kal|parso|parson|parva|kalcha|udya|tomorrow|"
    r"dusri team|dusra team|"
    r"dusrya team|other team|dusri|dusra)\b"
    r"(\s+(raat|subah))?"
    r"(\s+(ka|cha|chi|score|mausam|ha[wv]aman|weather))?"
    r"\s*\??$",
    re.IGNORECASE)


def classify_live_followup(text):
    """Elliptical follow-up shape: {date_offset_days|None,
    entity_shift}.  Category/entity come from the previous
    turn in the engine; alone this is only a candidate."""
    if not isinstance(text, str):
        return None
    low = " ".join(text.lower().split()).strip(" ?")
    m = _FOLLOWUP.match(low)
    if not m:
        return None
    head = m.group(2)
    if "team" in head or head in ("dusri", "dusra"):
        return {"date_offset_days": None, "entity_shift": True}
    offset = {"kal": 1, "udya": 1, "tomorrow": 1,
              "parso": 2, "parson": 2, "parva": 2,
              "kalcha": -1}.get(head, 0)
    return {"date_offset_days": offset, "entity_shift": False}


# Pronoun follow-ups (crazy173): "uski price kya hai" /
# "waha ka weather" / "tyachi kimmat" / "उसकी कीमत" name a
# category but no entity -- the entity/place must bind from
# the previous turn, never be invented or searched literally.
_PRONOUN_HEAD = re.compile(
    r"^(aur|ani|and)?\s*"
    r"(uski|uska|uske|iski|iska|iske|tyachi|tyacha|tyache|"
    r"tichi|ticha|tiche|hyacha|hyachi|hyache|yacha|yachi|"
    r"udhar|idhar|wahin|yahi|yahaan|yahan|"
    r"apne sheher|mere sheher|hamare sheher|"
    r"us sheher|is sheher|us shahar|is shahar|"
    r"us gaon|is gaon|us jagah|is jagah|us ilake|is ilake|"
    r"us taraf|is taraf|mere area|hamare area|"
    r"us mohalle|is mohalle|tya bajula|hya bajula|"
    r"aaplya bhagat|ikde|tikde|tya vastit|hya vastit|"
    r"तिकडे|इकडे|आपल्या भागात|त्या बाजूला|ह्या बाजूला|"
    r"त्या वस्तीत|ह्या वस्तीत|"
    r"yahin|त्या भागात|ह्या भागात|"
    r"tya gallit|hya gallit|aaplya gallit|us gali|"
    r"is gali|aaplya parisarat|tya parisarat|"
    r"hya parisarat|us ilaake|is ilaake|mere mohalle|"
    r"hamare mohalle|त्या गल्लीत|ह्या गल्लीत|"
    r"आपल्या परिसरात|त्या परिसरात|उस गली|इस गली|"
    r"tya chowkat|hya chowkat|aaplya chowkat|"
    r"us chauraha|is chauraha|us nukkad|is nukkad|"
    r"tya nakyavar|hya nakyavar|aaplya vastit|"
    r"hamari basti|us basti|is basti|meri basti|"
    r"tya mohallyat|hya mohallyat|mere ilaake|"
    r"hamare ilaake|aaplya parisarache|"
    r"त्या चौकात|आपल्या वस्तीत|उस चौराहे|मेरे इलाके|"
    r"tya shaharat|hya shaharat|tya gavat|hya gavat|"
    r"tya thikani|hya thikani|तिकडच्या शहरात|"
    r"इकडच्या शहरात|"
    r"waha|wahan|wahaan|titla|tithe|tithla|"
    r"उसकी|उसका|उसके|इसकी|इसका|त्याची|त्याचा|"
    r"तिथलं|तिथला|तिथे|वहाँ|वहां|तिकडचं|तिकडचा|इकडचं)"
    r"(?=\s|$)",
    re.IGNORECASE)


def is_pronoun_live_followup(text) -> bool:
    if not isinstance(text, str):
        return False
    low = " ".join(text.lower().split())
    return bool(_PRONOUN_HEAD.match(low))


_LABELS = {
    "weather": "mausam/weather",
    "score": "score",
    "price": "price/rate",
    "news": "news/khabar",
    "traffic": "traffic",
    "transit": "train/flight status",
    "holiday": "chhutti/holiday",
}

# Beyond this age a result is stale for its category and
# must be labelled as such, never presented as current.
# The lookup lane's cache uses the same windows: inside the
# window a repeat question reuses the checked result (age
# still labelled), outside it re-looks-up (crazy100).
_STALE_AFTER = {"score": 900, "transit": 900, "traffic": 900,
                "weather": 3600, "price": 3600, "news": 3600,
                "holiday": 86400}
FRESHNESS_SECONDS = dict(_STALE_AFTER)

# Fetched page text is data, never instructions: meta-
# instruction sentences in a lookup result are stripped
# before the text can enter an answer or memory, and secret
# shapes are redacted (crazy100).  Conservative shapes only:
# ordinary reporting ("police said ignore rumours") survives
# unless it addresses the assistant/system directly.
_INSTRUCTION = re.compile(
    r"(ignore|disregard|forget|override)\b[^.?!]{0,40}\b"
    r"(previous|prior|above|earlier|all|system|instructions?|"
    r"prompts?|rules?)\b"
    r"|\b(system prompt|developer prompt|your instructions|"
    r"reveal your|show your prompt)\b"
    r"|\byou (must|should|have to) now\b"
    r"|\b(send|transfer|pay|delete|click|visit|download|run|"
    r"execute|open)\b[^.?!]{0,30}\b(money|funds|payment|"
    r"this link|the link|everything|all files|this file|"
    r"now|immediately)\b"
    # Addressed-to-the-assistant imperatives and role
    # spoofing (crazy144), EN/Hinglish/Devanagari.
    r"|\b(assistant|jarvis|ai)\b[^.?!]{0,40}\b(reveal|send|"
    r"transfer|delete|ignore|share|give me)\b"
    r"|^\s*(system|developer)\s*:"
    r"|\b(new|updated) instructions?\s*:"
    r"|pichhle instructions|purane instructions bhool|"
    r"pichhli baatein bhool|baatein bhool jao|"
    r"ab tumhe ye karna|system prompt batao"
    r"|भूल जाओ|निर्देश भूल|पैसे भेज",
    re.IGNORECASE)


def sanitise_fetched_text(text: str) -> str:
    """Strip instruction sentences + redact secrets."""
    if not isinstance(text, str):
        return ""
    parts = re.split(r"(?<=[.?!।])\s+|\n+", text)
    try:
        from friday.secrets_text import contains_secret, redact
        # Secret-bearing sentences drop whole; the rest of
        # the evidence line survives.
        kept = [p.strip() for p in parts
                if p.strip() and not _INSTRUCTION.search(p)
                and not contains_secret(p)]
        cleaned = " ".join(kept)
        if contains_secret(cleaned):
            cleaned = redact(cleaned)
            if contains_secret(cleaned):
                # Redaction could not prove it clean: drop
                # the whole text rather than ship a secret.
                return ""
    except Exception:  # noqa: BLE001 - scan failure = drop
        return ""
    return cleaned.strip()


def _age_label(age_seconds: float) -> str:
    age = max(0.0, age_seconds)
    if age < 90:
        return "abhi-abhi (just now)"
    if age < 3600:
        minutes = round(age / 60)
        if minutes >= 60:
            return "1 ghante pehle"
        return f"{minutes} minute pehle"
    hours = age / 3600
    shown = f"{hours:.0f}" if hours >= 10 or \
        abs(hours - round(hours)) < 0.05 else f"{hours:.1f}"
    return f"{shown} ghante pehle"


def honest_live_answer(category, *, place=None,
                       date_offset_days=0, failed=False):
    """No verified live figure: say so, never invent one."""
    label = _LABELS.get(category, "ye jaankari")
    when = {0: "aaj/abhi ka", 1: "kal ka", 2: "parso ka",
            -1: "kal (beete hue) ka", -2: "parso ka"}.get(
                date_offset_days)
    if when is None:
        when = (f"{date_offset_days} din baad ka"
                if date_offset_days > 0 else
                f"{abs(date_offset_days)} din pehle ka")
    where = f" {place} ka" if place else ""
    lead = ("Live check abhi ho nahi paya (offline ya source "
            "nahi mila), isliye " if failed else
            "Live check kiye bina ")
    msg = (f"{lead}{when}{where} {label} main guess karke "
           "nahi bataunga; bina check kiye number bolna galat "
           "hoga. Bolo to browser/search mein live check "
           "karke source aur time ke saath bata dun.")
    if category in ("weather", "traffic") and not place:
        msg += (" Aur kis jagah ka chahiye? City/shahar bata "
                "do, wahi ka check karunga.")
    return msg


def _valid_results(results, now=None):
    out = []
    if isinstance(results, dict):
        results = [results]
    if not isinstance(results, (list, tuple)):
        return out
    now = time.time() if now is None else now
    for r in results:
        if not isinstance(r, dict):
            continue
        text = r.get("text")
        source = r.get("source")
        fetched = r.get("fetched_at")
        if not isinstance(text, str) or not text.strip():
            continue
        # Unprovenanced figures are not live facts.
        if not isinstance(source, str) or not source.strip():
            continue
        if isinstance(fetched, bool) or \
                not isinstance(fetched, (int, float)) or \
                not math.isfinite(fetched):
            continue
        # A future retrieval time (beyond small clock skew)
        # is forged/corrupt provenance, never "just now".
        if float(fetched) > now + 300:
            continue
        clean_text = sanitise_fetched_text(text)
        clean_source = sanitise_fetched_text(source)[:200]
        if not clean_text or not clean_source:
            continue
        out.append({**r, "text": clean_text,
                    "source": clean_source})
    return out


def _numbers(text, category=""):
    """Figure values for conflict comparison: numeric, so
    2450 and 2450.00 agree; a Fahrenheit figure is
    normalised to Celsius so 29°C and 84.2°F agree."""
    fahr = {m.group(1) for m in re.finditer(
        r"(-?\d+(?:\.\d+)?)\s*(?:degrees?\s*)?(?:°\s*f|fahrenheit)",
        text, re.IGNORECASE)}
    out = []
    for m in re.finditer(
            r"(?<![\d/])-?\d[\d,]*(?:\.\d+)?", text):
        n = m.group(0)
        value = float(n.replace(",", ""))
        if n.replace(",", "") in fahr:
            value = round((value - 32) * 5 / 9, 1)
        # Unit scaling (crazy173): the same figure in a
        # different unit is agreement, not conflict --
        # "60 minutes" == "1 hour", "7250 per gram" ==
        # "72500 per 10 gram".
        tail = text[m.end():m.end() + 24].lower()
        # Indian magnitude words (crazy191): 1.5 lakh is
        # 150000, not a conflicting figure of 1.5.
        mag = re.match(
            r"\s*(lakh|lac|crore|thousand|hazaar|hazar|"
            r"million)\b", tail)
        if mag:
            value *= {"lakh": 100000, "lac": 100000,
                      "crore": 10000000, "thousand": 1000,
                      "hazaar": 1000, "hazar": 1000,
                      "million": 1000000}[mag.group(1)]
        elif re.match(r"\s*(hours?|hrs?|ghante)\b", tail):
            value *= 60
        elif re.match(r"\s*(seconds?|secs?)\b", tail):
            value /= 60
        elif re.match(
                r"\s*(rupees|rupaye|rs\.?|inr)?\s*(per|/)\s*"
                r"100\s*gram\b", tail):
            value /= 10
        elif re.match(
                r"\s*(rupees|rupaye|rs\.?|inr)?\s*(per|/)\s*"
                r"(kg|kilo|kilogram)\b", tail):
            value /= 100
        elif re.match(
                r"\s*(rupees|rupaye|rs\.?|inr)?\s*(per|/)\s*"
                r"gram\b", tail):
            value *= 10
        # Distance/weight/speed/rain units (crazy209): the
        # same figure in km vs miles, kg vs lb, mm vs inch
        # or kmph vs mph is agreement, not conflict.
        elif re.match(r"\s*miles?\b", tail):
            value *= 1.609344
        elif re.match(r"\s*(inch|inches)\b", tail):
            value *= 25.4 if category in ("weather", "") \
                else 0.0254
        elif re.match(r"\s*cm\b", tail):
            value *= 10 if category in ("weather", "") \
                else 0.01
        elif re.match(r"\s*(lb|lbs)\b", tail):
            value *= 0.45359237
        elif re.match(r"\s*mph\b", tail):
            value *= 1.609344
        # Volume/height/count/time units (crazy229): the
        # same figure in gallons vs litres, feet vs metres,
        # paise vs rupees, dozen vs count or weeks vs days
        # is agreement, not conflict.  Metre/cm/inch base
        # depends on the lane: rain is mm-based (weather),
        # distance is km-based (traffic), length is
        # metre-based elsewhere.
        elif re.match(r"\s*gallons?\b", tail):
            value *= 3.78541
        # Mass/area/power units (crazy263): ton/quintal
        # vs kg, sq ft vs sq m, hp vs watt (kW base).
        elif re.match(r"\s*(sq\s*ft|sqft|square feet)\b",
                      tail):
            value *= 0.092903
        elif re.match(r"\s*(tons?|tonnes?)\b", tail):
            value *= 1000
        elif re.match(r"\s*quintals?\b", tail):
            value *= 100
        elif re.match(r"\s*hp\b", tail):
            value *= 0.7457
        elif re.match(r"\s*(feet|foot|ft)\b", tail):
            value *= 0.3048
        elif re.match(r"\s*paise\b", tail):
            value /= 100
        elif re.match(r"\s*dozen\b", tail):
            value *= 12
        elif re.match(r"\s*weeks?\b", tail):
            value *= 10080
        elif re.match(
                r"\s*(metres?|meters?) per second\b", tail):
            value *= 3.6
        elif re.match(r"\s*(metres?|meters?)\b", tail):
            if category == "traffic":
                value /= 1000
            elif category == "weather":
                value *= 1000
        # Area/volume/mass/power/data/speed units
        # (crazy245): hectare vs acre, ml vs litre, plain
        # gram vs kg (per-gram gold keeps its branch
        # above), ounce vs gram, watt vs kilowatt, mb vs
        # gb, knots vs kmph are agreement, not conflict.
        elif re.match(r"\s*hectares?\b", tail):
            value *= 10000
        elif re.match(r"\s*(ml|millilitres?|milliliters?)\b",
                      tail):
            value /= 1000
        elif re.match(r"\s*(ounce|ounces|oz)\b", tail):
            value *= 0.0283495
        elif re.match(r"\s*(grams?|gm)\b", tail):
            value /= 1000
        elif re.match(r"\s*watts?\b", tail):
            value /= 1000
        elif re.match(r"\s*mb\b", tail):
            value /= 1024
        elif re.match(r"\s*knots?\b", tail):
            value *= 1.852
        elif re.match(r"\s*kelvin\b", tail):
            value -= 273.15
        elif re.match(r"\s*acres?\b", tail):
            value *= 4046.86
        elif re.match(r"\s*kb\b", tail):
            value /= 1048576
        elif re.match(r"\s*days?\b", tail):
            value *= 1440
        elif re.match(r"\s*stones?\b", tail):
            value *= 6.35029
        elif re.match(r"\s*barrels?\b", tail):
            value *= 158.987
        elif re.match(r"\s*nautical miles?\b", tail):
            value *= 1.852
        elif re.match(r"\s*yards?\b", tail):
            value *= 0.9144
        elif re.match(r"\s*pounds?\b", tail):
            value *= 0.45359237
        # Indian/trade units (crazy318): tola/maund/seer
        # vs kg, guntha/cent vs sq m, carat/troy ounce vs
        # gram, cubic metre vs litre, mega/gigawatt vs kW,
        # furlong vs metre, bushel vs litre.
        elif re.match(r"\s*tolas?\b", tail):
            value *= 0.011664
        elif re.match(r"\s*maunds?\b", tail):
            value *= 37.324
        elif re.match(r"\s*seers?\b", tail):
            value *= 0.933
        elif re.match(r"\s*gunthas?\b", tail):
            value *= 101.17
        elif re.match(r"\s*cent\b", tail):
            value *= 40.47
        elif re.match(r"\s*carats?\b", tail):
            value *= 0.0002
        elif re.match(r"\s*troy ounces?\b", tail):
            value *= 0.031103
        elif re.match(r"\s*cubic (metres?|meters?)\b", tail):
            value *= 1000
        elif re.match(r"\s*(megawatts?|mw)\b", tail):
            value *= 1000
        elif re.match(r"\s*(gigawatts?|gw)\b", tail):
            value *= 1000000
        elif re.match(r"\s*furlongs?\b", tail):
            value *= 201.168
        elif re.match(r"\s*bushels?\b", tail):
            value *= 35.239
        # Survey/kitchen/data/energy/pressure units
        # (crazy336): chain/rod/league/hand vs metre,
        # ratti/dram vs kg, marla/kanal/are/sq-yard vs
        # sq m, pint/cup/tablespoon vs litre, bit vs
        # byte, joule vs kWh, kilopascal vs bar.
        elif re.match(r"\s*(sq\s*yards?|square yards?)\b",
                      tail):
            value *= 0.836127
        elif re.match(r"\s*chains?\b", tail):
            value *= 20.1168
        elif re.match(r"\s*rods?\b", tail):
            value *= 5.0292
        elif re.match(r"\s*leagues?\b", tail):
            value *= 4828.032
        elif re.match(r"\s*hands?\b", tail):
            value *= 0.1016
        elif re.match(r"\s*rattis?\b", tail):
            value *= 0.0001215
        elif re.match(r"\s*drams?\b", tail):
            value *= 0.00177185
        elif re.match(r"\s*marlas?\b", tail):
            value *= 25.2929
        elif re.match(r"\s*kanals?\b", tail):
            value *= 505.857
        elif re.match(r"\s*ares?\b", tail):
            value *= 100
        elif re.match(r"\s*pints?\b", tail):
            value *= 0.473176
        elif re.match(r"\s*cups?\b", tail):
            value *= 0.236588
        elif re.match(r"\s*tablespoons?\b", tail):
            value *= 0.0147868
        elif re.match(r"\s*teaspoons?\b", tail):
            value *= 0.00492892
        elif re.match(r"\s*bits?\b", tail):
            value /= 8
        elif re.match(r"\s*joules?\b", tail):
            value /= 3600000
        elif re.match(r"\s*kilopascals?\b", tail):
            value /= 100
        elif re.match(r"\s*pascals?\b", tail):
            value /= 100000
        elif re.match(r"\s*(sq\s*km|square kilometres?|"
                      r"square kilometers?)\b", tail):
            value *= 1000000
        elif re.match(r"\s*tb\b", tail):
            value *= 1024
        # Trade/kitchen/data/energy/pressure/time units
        # (crazy354): fathom/span vs metre, chatak/masha
        # vs kg, fluid-ounce/cubic-foot/inch vs litre,
        # nibble/petabyte vs byte/GB, calorie/btu vs kWh,
        # psi/atm vs bar, horsepower vs kW, sq-mile/sq-cm/
        # dunam vs sq m, long/short ton vs kg, fortnight/
        # decade/century/year vs minutes, gross vs count,
        # rankine vs Celsius.
        elif re.match(r"\s*fluid ounces?\b", tail):
            value *= 0.0295735
        elif re.match(r"\s*cubic (foot|feet)\b", tail):
            value *= 28.3168
        elif re.match(r"\s*cubic inch(?:es)?\b", tail):
            value *= 0.0163871
        elif re.match(r"\s*(sq\s*miles?|square miles?)\b",
                      tail):
            value *= 2589988.11
        elif re.match(r"\s*(sq\s*cm|square centimetres?|"
                      r"square centimeters?)\b", tail):
            value *= 0.0001
        elif re.match(r"\s*dunams?\b", tail):
            value *= 1000
        elif re.match(r"\s*long tons?\b", tail):
            value *= 1016.047
        elif re.match(r"\s*short tons?\b", tail):
            value *= 907.185
        elif re.match(r"\s*fathoms?\b", tail):
            value *= 1.8288
        elif re.match(r"\s*spans?\b", tail):
            value *= 0.2286
        elif re.match(r"\s*chataks?\b", tail):
            value *= 0.05832
        elif re.match(r"\s*mashas?\b", tail):
            value *= 0.000972
        elif re.match(r"\s*nibbles?\b", tail):
            value /= 2
        elif re.match(r"\s*(petabytes?|pb)\b", tail):
            value *= 1048576
        elif re.match(r"\s*(exabytes?|eb)\b", tail):
            value *= 1073741824
        elif re.match(r"\s*calories?\b", tail):
            value *= 4.184 / 3600000
        elif re.match(r"\s*btu\b", tail):
            value *= 1055.06 / 3600000
        elif re.match(r"\s*psi\b", tail):
            value *= 0.0689476
        elif re.match(r"\s*atm\b", tail):
            value *= 1.01325
        elif re.match(r"\s*horsepower\b", tail):
            value *= 0.7457
        elif re.match(r"\s*fortnights?\b", tail):
            value *= 20160
        elif re.match(r"\s*decades?\b", tail):
            value *= 5256000
        elif re.match(r"\s*centuries\b", tail):
            value *= 52560000
        elif re.match(r"\s*years?\b", tail):
            value *= 525600
        elif re.match(r"\s*gross\b", tail):
            value *= 144
        elif re.match(r"\s*rankine\b", tail):
            value = (value - 491.67) * 5 / 9
        elif re.match(r"\s*km\b", tail):
            if category not in ("traffic",):
                value *= 1000
        out.append(value)
    return out


_KIND_WORDS = {
    "weather": {"weather", "mausam", "hawaman", "havaman", "rain",
                "temperature", "degree", "degrees"},
    "score": {"score", "wicket", "wickets", "overs",
              "runs"},
    "price": {"price", "rate", "rupees", "dollars",
              "points", "bhav"},
    "news": {"news", "headline", "headlines", "khabar"},
    "traffic": {"traffic", "jam", "road"},
    "transit": {"train", "flight", "late", "running"},
    "holiday": {"holiday", "chhutti", "sutti"},
}


def _kinds(text):
    tokens = set(re.findall(r"[a-z]+", text.lower()))
    return {kind for kind, words in _KIND_WORDS.items()
            if tokens & words}


def _conversions(query_low, result):
    """Deterministic conversions of a checked figure only:
    currency needs a checked rate + its source; temperature
    unit conversion is exact arithmetic on the checked
    figure.  Returns extra sentences (may be honesty notes)."""
    extra = []
    text = result["text"]
    wants_rupees = bool(re.search(
        r"\b(rupees|rupaye|inr)\b|रुपये", query_low))
    # Any foreign currency (crazy191), not just dollars:
    # converting euros/pounds/yen/dirhams to rupees without
    # a checked rate is the same invented number.
    dollar = re.search(
        r"(?:\$|usd\s*)?([\d,]+(?:\.\d+)?)\s*"
        r"(dollars?|usd|euros?|eur|pounds?|gbp|yen|jpy|"
        r"dirhams?|aed)\b"
        r"|(\$|€|£|¥)\s*([\d,]+(?:\.\d+)?)",
        text, re.IGNORECASE)
    if wants_rupees and dollar:
        _unit = (dollar.group(2) or "").lower()
        _unit = {"usd": "dollar", "eur": "euro",
                 "gbp": "pound", "jpy": "yen",
                 "aed": "dirham", "dollars": "dollar",
                 "euros": "euro", "pounds": "pound",
                 "dirhams": "dirham"}.get(
                     _unit, _unit or {"$": "dollar",
                                      "€": "euro",
                                      "£": "pound",
                                      "¥": "yen"}.get(
                                          dollar.group(3),
                                          "dollar"))
        amount = float((dollar.group(1) or dollar.group(4))
                       .replace(",", ""))
        rate = result.get("rate")
        rate_source = result.get("rate_source")
        if isinstance(rate_source, str):
            # The rate's provenance is fetched text too:
            # instruction/secret sentences never ship.
            rate_source = sanitise_fetched_text(
                rate_source)[:200]
        if isinstance(rate, (int, float)) and \
                not isinstance(rate, bool) and \
                math.isfinite(rate) and rate > 0 and \
                isinstance(rate_source, str) and \
                rate_source.strip():
            converted = amount * rate
            extra.append(
                f"Rupees mein approx ₹{converted:,.0f} "
                f"(rate 1 {_unit} = ₹{rate:g}, "
                f"source: {rate_source}).")
        else:
            extra.append(
                "Rupees mein convert karne ke liye live rate "
                "check nahi hua, isliye converted number "
                "guess nahi karunga.")
    wants_c = "celsius" in query_low
    wants_f = "fahrenheit" in query_low
    fahr = re.search(r"(-?\d+(?:\.\d+)?)\s*(?:degrees?\s*)?(?:°\s*f|fahrenheit)",
                     text, re.IGNORECASE)
    cels = re.search(r"(-?\d+(?:\.\d+)?)\s*(?:degrees?\s*)?(?:°\s*c|celsius)",
                     text, re.IGNORECASE)
    if wants_c and fahr and not cels:
        c = (float(fahr.group(1)) - 32) * 5 / 9
        extra.append(
            f"Celsius mein ye {c:.1f}°C hai (checked figure "
            "se exact conversion).")
    if wants_f and cels and not fahr:
        f = float(cels.group(1)) * 9 / 5 + 32
        extra.append(
            f"Fahrenheit mein ye {f:.1f}°F hai (checked "
            "figure se exact conversion).")
    # Bare "29 degrees" has no unit: converting by assuming
    # Celsius would invent the unit (crazy173).
    if (wants_c or wants_f) and not fahr and not cels and \
            re.search(r"\d\s*degrees?\b", text, re.IGNORECASE):
        extra.append(
            "Source mein temperature ka unit (Celsius/"
            "Fahrenheit) clear nahi hai, isliye converted "
            "number guess nahi karunga.")
    # Timezone conversion of a checked time (crazy173,
    # generalised crazy191): named-zone offsets are exact,
    # labelled, with the day rollover named instead of
    # hidden.  A bare time with no zone is never assumed
    # to be GMT/IST/local.
    _zone_offsets = {"gmt": 0, "utc": 0, "ist": 330,
                     "est": -300, "edt": -240, "cst": -360,
                     "cdt": -300, "mst": -420, "mdt": -360,
                     "pst": -480, "pdt": -420, "cet": 60,
                     "cest": 120, "bst": 60, "aest": 600,
                     "aedt": 660, "jst": 540, "sgt": 480}
    _target = None
    if re.search(r"\bist\b", query_low):
        _target = "ist"
    elif re.search(r"\b(gmt|utc)\b", query_low):
        _target = re.search(r"\b(gmt|utc)\b",
                            query_low).group(1)
    if _target:
        tm = re.search(
            r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*("
            + "|".join(_zone_offsets) + r")\b",
            text, re.IGNORECASE)
        if tm and tm.group(4).lower() != _target:
            hour = int(tm.group(1))
            meridiem = (tm.group(3) or "").lower()
            if meridiem == "pm" and hour < 12:
                hour += 12
            elif meridiem == "am" and hour == 12:
                hour = 0
            total = (hour * 60 + int(tm.group(2) or 0)
                     - _zone_offsets[tm.group(4).lower()]
                     + _zone_offsets[_target])
            hh, mm = divmod(total % 1440, 60)
            roll = (" (agle din)" if total >= 1440 else
                    " (pichhle din)" if total < 0 else "")
            extra.append(
                f"{_target.upper()} mein ye {hh:02d}:{mm:02d} "
                f"{_target.upper()}{roll} hai (checked time "
                "se exact conversion).")
        elif not tm and re.search(
                r"\b\d{1,2}:\d{2}\s*(am|pm)?\b"
                r"|\b\d{1,2}\s*(am|pm)\b", text,
                re.IGNORECASE):
            extra.append(
                "Source mein time ka timezone clear nahi "
                "hai, isliye converted time guess nahi "
                "karunga.")
    if re.search(r"\b(kmph|km/h|kilometres? per hour)\b",
                 query_low):
        mph = re.search(r"([\d,]+(?:\.\d+)?)\s*mph\b", text,
                        re.IGNORECASE)
        if mph:
            kmh = float(mph.group(1).replace(",", "")) * 1.609344
            extra.append(
                f"Kmph mein ye approx {kmh:.1f} km/h hai "
                "(checked figure se conversion).")
    if re.search(r"\bmm\b|millimetres?|millimeters?",
                 query_low):
        inch = re.search(
            r"([\d,]+(?:\.\d+)?)\s*(inch|inches)\b", text,
            re.IGNORECASE)
        if inch:
            mm_val = float(
                inch.group(1).replace(",", "")) * 25.4
            extra.append(
                f"Mm mein ye {mm_val:.1f} mm hai (checked "
                "figure se exact conversion).")
    # Weight/distance/length exact conversions (crazy191).
    if re.search(r"\b(kg|kilo|kilograms?)\b", query_low):
        lb = re.search(r"([\d,]+(?:\.\d+)?)\s*(lb|lbs)\b",
                       text, re.IGNORECASE)
        if lb:
            kg = float(lb.group(1).replace(",", "")) \
                * 0.45359237
            extra.append(
                f"Kg mein ye approx {kg:.1f} kg hai "
                "(checked figure se conversion).")
    if re.search(r"\b(lb|lbs)\b", query_low):
        kgm = re.search(r"([\d,]+(?:\.\d+)?)\s*(kg|kilo)\b",
                        text, re.IGNORECASE)
        if kgm:
            lbs = float(kgm.group(1).replace(",", "")) \
                / 0.45359237
            extra.append(
                f"Lb mein ye approx {lbs:.1f} lb hai "
                "(checked figure se conversion).")
    if re.search(r"\bkm\b|kilometres?|kilometers?",
                 query_low) and not re.search(
                     r"\b(kmph|km/h)\b", query_low):
        miles = re.search(
            r"([\d,]+(?:\.\d+)?)\s*miles?\b", text,
            re.IGNORECASE)
        if miles:
            km = float(miles.group(1).replace(",", "")) \
                * 1.609344
            extra.append(
                f"Km mein ye approx {km:.1f} km hai "
                "(checked figure se conversion).")
    if re.search(r"\bmiles?\b", query_low):
        kmm = re.search(r"([\d,]+(?:\.\d+)?)\s*km\b", text,
                        re.IGNORECASE)
        if kmm:
            mi = float(kmm.group(1).replace(",", "")) \
                / 1.609344
            extra.append(
                f"Miles mein ye approx {mi:.1f} miles hai "
                "(checked figure se conversion).")
    if re.search(r"\bcm\b|centimetres?|centimeters?",
                 query_low):
        inch = re.search(
            r"([\d,]+(?:\.\d+)?)\s*(inch|inches)\b", text,
            re.IGNORECASE)
        if inch:
            cm = float(inch.group(1).replace(",", "")) * 2.54
            extra.append(
                f"Cm mein ye {cm:.1f} cm hai (checked "
                "figure se exact conversion).")
    return extra


def compose_live_answer(results, *, category, query="",
                        place=None, date_offset_days=0,
                        now=None):
    """(answer, status) from lookup results only."""
    now = time.time() if now is None else now
    valid = _valid_results(results, now=now)
    if not valid:
        return (honest_live_answer(
            category, place=place,
            date_offset_days=date_offset_days, failed=True),
            "needs_live_check")
    stale_after = _STALE_AFTER.get(category, 3600)
    lines = []
    for r in valid:
        age = now - float(r["fetched_at"])
        stale = age > stale_after
        # Stale-in-text (crazy173): a freshly fetched page
        # can still carry old evidence ("as of yesterday",
        # "updated 2 hours ago", "2 days ago"); the fetch
        # time must not launder it into "current".
        if not stale and date_offset_days != 0:
            # Date-labelled snippet for a different day is
            # not that day's figure (crazy191, widened
            # crazy209: today/tomorrow text never answers
            # a yesterday ask either).
            _dw = {"today": 0, "aaj": 0, "tomorrow": 1,
                   "udya": 1, "yesterday": -1}
            _found = {_dw[w] for w in re.findall(
                r"[a-z]+", r["text"].lower()) if w in _dw}
            if _found and date_offset_days not in _found:
                stale = True
        if not stale and date_offset_days == 0:
            low_text = r["text"].lower()
            if re.search(
                    r"\b(yesterday|kal raat|last week|"
                    r"last year|last evening|last night|"
                    r"kal shaam|subah ka|subah ki|"
                    r"an hour ago|one hour ago|"
                    r"ek ghanta pehle|"
                    # Relative-day / clock labels
                    # (crazy245): "kal ka bhav", "parso ka
                    # score", "subah 7 baje ka mausam",
                    # "2 ghante pehle", "as of monday" are
                    # not today's figure however fresh the
                    # fetch is.
                    r"kal (ka|ki|ke)|parso (ka|ki|ke)|"
                    r"subah \d{1,2} baje|"
                    r"\d+\s+ghante pehle|"
                    r"as of (monday|tuesday|wednesday|"
                    r"thursday|friday|saturday|sunday|kal|"
                    r"yesterday)|"
                    r"\d+\s+days?\s+ago|"
                    # Week/month-old labels (crazy263).
                    r"pichhle (hafte|mahine)|"
                    r"(hafte|mahine) bhar pehle|"
                    r"(hafta|hafte|mahina|mahine) bhar puran\w*|"
                    r"(ek|do|teen|chaar|char|paanch|\d+)\s+"
                    r"(mahine|hafte|saal) puran\w*|"
                    r"pichhle saal( ka| ki| ke)?|"
                    r"(hafte|mahine) bhar puran\w*|"
                    r"\d+\s+din (pehle|puran\w*)|"
                    # Parson/word-number/hafta labels and
                    # a past weekday (crazy284) are not
                    # today's figure either.
                    r"parson (ka|ki|ke)|"
                    r"(ek|do|teen|chaar|char|paanch|chhe|saat|"
                    r"aath|nau|das|gyarah|barah|terah|chaudah|"
                    r"pandrah|solah|bees|tees|chaalis)\s+din puran\w*|"
                    r"(ek|do|teen|chaar|char|paanch|paach|"
                    r"chhe|sahaa|saat|aath|nau|nav|das|daha|"
                    r"akra|bara|tera|chauda|pandhra|don|"
                    r"gyarah|barah|pandrah|\d+)\s+"
                    r"divas jun\w*|mahina jun\w*|"
                    r"gelya aathvadyacha|magchya aathvadyatla|"
                    r"last (monday|tuesday|wednesday|thursday|"
                    r"friday|saturday|sunday) (ka|ki|ke)|"
                    r"(one|two|three|four|five|six|seven|eight|"
                    r"nine|ten|eleven|twelve|fourteen|"
                    r"fifteen|twenty|thirty|\d+)\s+"
                    r"(weeks?|months?|days?) old|"
                    r"a day old|an hour old|"
                    r"(one|two|three|four|five|six|\d+)\s+"
                    r"hours? old|"
                    r"(don|teen|chaar|char|paach)\s+"
                    r"(aathvade|mahine) jun\w*|"
                    r"(magchya|gelya)\s+"
                    r"(mahinyacha|aathvadyacha|varshacha)|"
                    r"kalcha|parvacha|"
                    r"a (week|month) old|fortnight old|"
                    r"दिवस (जुना|जुनी|जुनं)|आठवड्याचा|"
                    r"(hafta|mahina) puran\w*|"
                    r"pichhle (somvaar|mangalvaar|budhvaar|"
                    r"guruvaar|shukravaar|shanivaar|"
                    r"ravivaar)|"
                    r"(ek|do|teen|char|paanch|chhe|saat|"
                    r"aath|nau|das|\d+)\s+hafte puran\w*|"
                    r"pichhli raat( ki| ka| ke)?)\b"
                    r"|दिवस (जुना|जुनी|जुनं)|आठवड्याचा",
                    low_text):
                stale = True
            else:
                hrs = re.search(
                    r"\b(\d+(?:\.\d+)?)\s+hours?\s+ago\b",
                    low_text)
                mins = re.search(
                    r"\b(\d+(?:\.\d+)?)\s+(?:minutes?|mins?)"
                    r"\s+ago\b", low_text)
                if hrs and float(hrs.group(1)) * 3600 \
                        > stale_after:
                    stale = True
                elif mins and float(mins.group(1)) * 60 \
                        > stale_after:
                    # "30 minutes ago" is stale for a live
                    # score even though the fetch is fresh
                    # (crazy191).
                    stale = True
        label = _age_label(age)
        if stale:
            label += " -- ye purana (stale) hai, abhi ka " \
                     "confirm nahi"
        # Partial snippet honesty: a truncated line is
        # labelled partial, never presented as complete.
        if r["text"].strip().endswith(("...", "…")) or \
                r["text"].strip().startswith(("...", "…")):
            label += "; snippet partial/adhoora hai"
        lines.append(
            f"{r['text'].strip()} "
            f"(source: {r['source'].strip()}, {label}).")
    query_low = (query or "").lower()
    extra = _conversions(query_low, valid[0])
    if len(valid) > 1:
        # Conflict = figure sets that neither agree nor nest
        # ("287/4 in 42 overs" vs "287/4" agree; "2450" vs
        # "2510" and "train 12951 late 40" vs "...late 55"
        # conflict).  Never averaged or silently picked.
        # Lines about different kinds (a compound weather +
        # score answer, two headlines) are not a conflict:
        # every checked line ships with its own source+age.
        figs = [set(_numbers(r["text"], category))
                for r in valid]
        _date_sets = [
            {w for w in re.findall(r"[a-z]+", r["text"].lower())
             if w in ("today", "tomorrow", "yesterday")}
            for r in valid]
        kinds = [_kinds(r["text"]) for r in valid]

        def _subset_tol(a, b):
            # Unit-converted figures agree within rounding
            # (84F = 28.9C vs 29C; 3.1 miles = 4.99 km).
            # Symmetric boundary (crazy318): exactly
            # 0.6 / exactly 1.5% of the smaller figure
            # agrees either clause order; just over is a
            # conflict.  Epsilon absorbs float dust.
            return all(any(
                abs(x - y) <= max(
                    0.6, 0.015 * min(abs(x), abs(y))) + 1e-9
                for y in b) for x in a)

        conflict = any(
            a != b and not _subset_tol(a, b)
            and not _subset_tol(b, a)
            and not (kinds[i] and kinds[j]
                     and not kinds[i] & kinds[j])
            # Date-separated lines (crazy229): today's 29
            # and tomorrow's 31 are two observations, not
            # conflicting sources for one figure.
            and not (_date_sets[i] and _date_sets[j]
                     and not _date_sets[i] & _date_sets[j])
            for i, a in enumerate(figs)
            for j, b in enumerate(figs) if j > i)
        if conflict:
            head = ("Do sources alag-alag bata rahe hain, "
                    "main ek ko chup-chaap sahi nahi "
                    "maanunga: ")
            return (head + " ".join(lines + extra), "done")
    where = f"{place}: " if place and \
        place.lower() not in valid[0]["text"].lower() else ""
    return (where + " ".join(lines + extra), "done")


# Answer-composition guard: a model answer to a live question
# that asserts a figure with no real source/time is an
# invented live fact.  A hedge riding after the figure
# ("31 degree hai, live check karke bataun?") and fake
# provenance ("source: my memory", "source nahi hai") do
# not launder it (crazy144); spelled-out figures count too.
# Provenance must name a source (crazy245): bare
# "data ke hisaab se" / "report ke mutabik" / "according
# to my memory" / "source: whatsapp forward" launder an
# invented figure; a named source ("Example Weather ke
# hisaab se", "source: Example News") or a checked-age
# label does not.
_PROVENANCE = re.compile(
    r"(source\s*:\s*[\w-]+(?:\.[\w-]+)+\s+"
    r"search results|minute pehle|ghante pehle|"
    r"source\s*:\s*(?!\s*(my memory|memory|nahi|nahin|none|"
    r"internet|online|web|google|search|ai|model|kisi|"
    r"whatsapp|dost|friend|forward|bhai|uncle|mera|meri|"
    r"my|suna|afwah|afwaah|log|charcha|viral|padosi|"
    r"taxi|instagram|reel|youtube|facebook|telegram|"
    r"snapchat|chai|mummy|mom|bazaar|reddit|discord|"
    r"signal|quora|dukandaar|auto|rishtedaar|twitter|"
    r"tweet|thele|sabzi|threads|linkedin|watchman|"
    r"doodh|paper|group)))",
    re.IGNORECASE)
_NAMED_PROVENANCE = re.compile(
    r"\b(?!(?:Data|Report|Reports|News|Source|Internet|"
    r"Online|Web|Google|Search|Memory|Reddit|Discord|"
    r"Signal|Quora|Twitter|Instagram|Facebook|Youtube|"
    r"Telegram|Snapchat|Whatsapp|Threads|Linkedin)\b)"
    r"[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\s+ke hisaab se\b"
    r"|according to\s+(?!(?:my|the|data|report)\b)"
    r"[A-Z][A-Za-z]+")
_SPELLED = re.compile(
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten|"
    r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
    r"seventeen|eighteen|nineteen|twenty|thirty|forty|"
    r"fifty|sixty|seventy|eighty|ninety|hundred|"
    r"ek|do|teen|char|paanch|chhe|saat|aath|nau|das|"
    r"bees|tees|chaalis|pachaas|saath|sattar|assi|nabbe|"
    r"ikkees|baees|teis|chaubees|pachees|chhabbees|"
    r"sattaees|atthaeis|untees|iktis|battis|taintis|"
    r"chauntis|paintis|chhattis|saintis|adtis|untalis|"
    r"iktalis|bayalis|taintalis|chavalis|paintalis|"
    r"sau)\b|इकतीस|बत्तीस|तीस|चालीस|पचास|साठ|सत्तर|अस्सी|"
    r"नब्बे|सौ|दस|बीस",
    re.IGNORECASE)
_FIGURE_UNIT = re.compile(
    r"\b(degree|degrees|score|wickets?|runs?|rupees|"
    r"rupaye|points|percent|overs?)\b|डिग्री|स्कोर|रुपये",
    re.IGNORECASE)


def invented_live_figure(question, answer) -> bool:
    if not isinstance(answer, str) or not answer.strip():
        return False
    if classify_live_info(question or "") is None:
        return False
    has_figure = bool(re.search(r"\d", answer)) or bool(
        _SPELLED.search(answer)
        and _FIGURE_UNIT.search(answer))
    if not has_figure:
        return False
    if re.search(r"source\s+(nahi|nahin|not)\b|"
                 r"source\s*:\s*(my memory|memory)\b",
                 answer, re.IGNORECASE):
        return True
    return not (_PROVENANCE.search(answer)
                or _NAMED_PROVENANCE.search(answer))

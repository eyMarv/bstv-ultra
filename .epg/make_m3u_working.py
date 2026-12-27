#!/usr/bin/env python3
"""Erzeuge tv.m3u mit nur funktionierenden Vavoo-Streams.

Prüft jeden Sender über /live/resolve und nimmt nur auflösbare Streams auf.

Sortierung:
  1. ÖFFENTLICH-RECHTLICH (ARD, ZDF, Dritte, Phoenix, etc.)
  2. PRIVAT DEUTSCHLAND (RTL, Sat.1, ProSieben, VOX, Kabel 1, etc.)
  3. DOKUMENTATION (Discovery, History, Nat Geo, etc.)
  4. FILME & SERIEN (Sky Cinema, WarnerTV, TNT, etc.)
  5. KINDER (Disney, Nick, KiKA, etc.)
  6. MUSIK (MTV, Deluxe Music, etc.)
  7. NACHRICHTEN (Welt, ntv, N24, etc.)
  8. FILM 24/7 (alle Film 24/7 Genres)
  9. SERIE 24/7 (alle Serie 24/7 Genres)
  10. SPORT (nur Sky Sport 1, alle anderen entfernt)
  11. ÖSTERREICH / SCHWEIZ
  12. SHOPPING
  13. SPECIAL (Sky Box, Sky Select, etc.)
  14. SPAM (ganz unten, leer)

Entfernt: DAZN, DB Liga, Blue Sport, BluTV, Deluxe Rap, Geo Television,
alle Sky-Sport-Duplikate (außer Sky Sport 1), alle nicht auflösbaren Streams.
"""

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import quote

import requests

REPO = Path(__file__).resolve().parent.parent
PLAYLIST = REPO / "tv.m3u"
LOGOS_DIR = REPO / "logos"
TVS_LOGOS_DIR = REPO / "tvs-logos"
GITHUB_LOGO_BASE = "https://eymarv.github.io/logos/"

VAV_PING_URL = "https://www.vypn.net/api/app/ping"
VAV_CHANNELS_URL = "https://geil.to/live/catalog/live/channels.json"
VAV_RESOLVE_URL = "https://geil.to/live/resolve"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

# Sky-Sender: tvg-id -> Sky-Kanalnummer
SKY_CHANNELS = {
    "471": 127, "56": 1150, "537": 1100, "71": 826, "104": 377, "58": 604,
    "115": 3228, "761": 3223, "468": 2027, "778": 2028, "51": 631, "531": 404,
    "148": 28, "532": 8652, "4004": 402, "511": 5503, "12188": 132, "12189": 122,
    "507": 5402, "389": 2502, "154": 22, "452": 113, "49": 650, "218": 401,
    "485": 8667, "44": 1302, "12043": 1306, "57": 1160, "48": 651, "627": 168,
    "70": 829, "66": 1204, "12045": 48, "453": 130, "626": 2026, "47": 635,
    "551": 8680, "146": 605, "54": 4911, "55": 4912, "757": 3308, "759": 3309,
    "194": 609, "40": 1301, "783": 1304, "402": 5303,     "PULS24": 5304, "52": 654,
    "771": 3019, "552": 518, "38": 1200, "41": 1205, "763": 1951, "12033": 1206,
    "39": 1300, "338": 2500, "770": 4913, "694": 1303, "767": 110, "613": 116,
    "614": 107, "610": 131, "603": 13, "12148": 112, "615": 23, "12147": 118,
    "12046": 147, "12184": 142, "64": 5505, "564": 4300, "43": 1931, "50": 637,
    "100": 734, "277": 5401, "4003": 100, "601": 2030, "782": 101, "42": 1201,
    "12125": 1207, "12035": 136, "633": 140, "590": 123, "46": 8332, "175": 1108,
    "37": 1110, "276": 1170, "659": 1130,
}

# tvg-ids, die in den EPG-Quellen (make_guide.py) abgedeckt werden:
SKY_CHANNELS_KEYS = set(SKY_CHANNELS.keys())
MAGENTA_CHANNELS_KEYS = {"18", "4005"}
EPG_KNOWN_IDS = SKY_CHANNELS_KEYS | MAGENTA_CHANNELS_KEYS

# Kanonische Sender -> alle Vavoo-Namen
CANONICAL_MAP = {
    "DAS ERSTE": ["DAS ERSTE", "ARD DAS ERSTE", "ARD"],
    "ZDF": ["ZDF"],
    "3SAT": ["3SAT", "3 SAT"],
    "ARD ALPHA": ["ARD ALPHA"],
    "ARTE": ["ARTE"],
    "PHOENIX": ["PHOENIX"],
    "KIKA": ["KIKA", "KiKA"],
    "BR": ["BR", "BR TV", "BR FERNSEHEN", "BR FERNSEHEN NORD", "BR FERNSEHEN SÜD"],
    "WDR": ["WDR"],
    "NDR": ["NDR", "NDR FERNSEHEN"],
    "SWR": ["SWR", "SWR FERNSEHEN", "SWR BW"],
    "HR": ["HR", "HR FERNSEHEN", "HR-FERNSEHEN"],
    "MDR": ["MDR", "MDR FERNSEHEN", "MDR FERNSEHEN SACHSEN-ANHALT"],
    "RBB": ["RBB"],
    "DW": ["DW", "DW DEUTSCH", "DW TV"],
    "ONE": ["ONE", "ONEBY", "ONE 1 MUSIC TV", "ONE MUSIC", "ONE TERRA"],
    "TAGESSCHAU 24": ["TAGESSCHAU 24", "TAGESSCHAU24"],
    "EURONEWS": ["EURONEWS", "EURONEWS DEUTSCH", "EURONEWS GERMANY"],
    "RTL": ["RTL"],
    "RTL 2": ["RTL 2", "RTL ZWEI", "RTLII"],
    "SAT 1": ["SAT 1", "SAT.1"],
    "PRO 7": ["PRO 7", "PROSIEBEN"],
    "VOX": ["VOX", "VOX UP", "VOXUP"],
    "KABEL 1": ["KABEL 1", "KABEL EINS"],
    "DMAX": ["DMAX"],
    "NITRO": ["NITRO", "RTL NITRO"],
    "SIXX": ["SIXX"],
    "SUPER RTL": ["SUPER RTL"],
    "TELE 5": ["TELE 5", "TELE5"],
    "RTL CRIME": ["RTL CRIME"],
    "RTL PASSION": ["RTL PASSION"],
    "RTL LIVING": ["RTL LIVING"],
    "RTL UP": ["RTL UP", "RTLup"],
    "SAT 1 GOLD": ["SAT 1 GOLD", "SAT.1 GOLD"],
    "PRO 7 MAXX": ["PRO 7 MAXX", "PROSIEBEN MAXX", "PRO7 MAXX"],
    "PRO 7 FUN": ["PRO 7 FUN", "PROSIEBEN FUN", "PRO7 FUN"],
    "VOX UP": ["VOX UP", "VOXUP"],
    "KABEL 1 CLASSICS": ["KABEL 1 CLASSICS", "KABEL EINS CLASSICS"],
    "KABEL 1 DOKU": ["KABEL 1 DOKU", "KABEL EINS DOKU"],
    "DISCOVERY CHANNEL": ["DISCOVERY CHANNEL", "DISCOVERY"],
    "HISTORY": ["HISTORY", "HISTORY CHANNEL", "THE HISTORY CHANNEL"],
    "NAT GEO": ["NAT GEO", "NATIONAL GEOGRAPHIC", "NATGEO"],
    "NAT GEO WILD": ["NAT GEO WILD", "NATIONAL GEOGRAPHIC WILD"],
    "SPIEGEL GESCHICHTE": ["SPIEGEL GESCHICHTE"],
    "ANIMAL PLANET": ["ANIMAL PLANET"],
    "MOTORVISION": ["MOTORVISION", "MOTORVISION TV"],
    "WELT DER WUNDER": ["WELT DER WUNDER", "WELT DER WUNDER TV"],
    "SKY CINEMA ACTION": ["SKY CINEMA ACTION", "SKY ACTION"],
    "SKY CINEMA CLASSICS": ["SKY CINEMA CLASSICS", "SKY CLASSICS", "SKY NOSTALGIE"],
    "SKY CINEMA FAMILY": ["SKY CINEMA FAMILY"],
    "SKY CINEMA PREMIEREN": ["SKY CINEMA PREMIEREN", "SKY PREMIEREN"],
    "SKY CINEMA SPECIAL": ["SKY CINEMA SPECIAL", "SKY SPECIAL"],
    "SKY ATLANTIC": ["SKY ATLANTIC"],
    "SKY 1": ["SKY 1", "SKY ONE"],
    "SKY DOCUMENTARIES": ["SKY DOCUMENTARIES", "SKY CINEMA DOCUMENTARIES"],
    "SKY KRIMI": ["SKY KRIMI", "SKY CINEMA CRIME"],
    "SKY NATURE": ["SKY NATURE"],
    "SKY REPLAY": ["SKY REPLAY", "SKY SERIEN & SHOWS", "SKY SERIEN&SHOWS"],
    "SKY SHOWCASE": ["SKY SHOWCASE", "SKY CASE"],
    "SKY FAMILY": ["SKY FAMILY"],
    "SKY FUN": ["SKY FUN"],
    "SKY BEST OF": ["SKY BEST OF", "SKY CINEMA HITS", "SKY HITS"],
    "WARNER TV COMEDY": ["WARNER TV COMEDY", "WARNER COMEDY", "TNT COMEDY"],
    "WARNER TV FILM": ["WARNER TV FILM", "WARNER FILM", "TNT FILM"],
    "WARNER TV SERIE": ["WARNER TV SERIE", "WARNER SERIE", "TNT SERIE"],
    "13TH STREET": ["13TH STREET"],
    "AXN": ["AXN"],
    "SYFY": ["SYFY"],
    "UNIVERSAL TV": ["UNIVERSAL TV"],
    "DISNEY CHANNEL": ["DISNEY CHANNEL", "DISNEY CH."],
    "DISNEY JUNIOR": ["DISNEY JUNIOR"],
    "NICK": ["NICK", "NICK JR", "NICKTOONS", "NICKELODEON"],
    "TOGGO": ["TOGGO", "TOGGO PLUS"],
    "MTV": ["MTV", "MTV HITS"],
    "DELUXE MUSIC": ["DELUXE MUSIC"],
    "WELT": ["WELT", "WELT/ N24", "WELT/N24"],
    "NTV": ["N-TV", "NTV"],
    "N24 DOKU": ["N24 DOKU"],
    "EUROSPORT 1": ["EUROSPORT 1", "EUROSPORT 1 DEUTSCHLAND"],
    "EUROSPORT 2": ["EUROSPORT 2"],
    "SPORT1": ["SPORT 1", "SPORT1", "SPORT1+"],
    "SPORTDIGITAL": ["SPORT DIGITAL", "SPORTDIGITAL", "SPORTDIGITAL FUSBALL", "SPORTDIGITAL FUSSBALL"],
    "SKY SPORT NEWS": ["SKY SPORT NEWS"],
    "ORF 1": ["ORF 1", "ORF1"],
    "ORF 2": ["ORF 2", "ORF2"],
    "ORF 3": ["ORF 3", "ORF3", "ORF III"],
    "ORF SPORT+": ["ORF SPORT", "ORF SPORT+", "ORFSPORTPLUS"],
    "SERVUS TV": ["SERVUS TV"],
    "PULS 4": ["PULS 4", "PULS 4 AUSTRIA"],
    "PULS 24": ["PULS 24", "PULS24"],
    "SRF": ["SR", "SR FERNSEHEN", "SRF"],
    "QVC": ["QVC", "QVC GERMANY", "QVC LIVE", "QVC ZWEI", "QVC STYLE"],
    "HSE": ["HSE", "HSE 24 EXTRA", "HSE 24 TREND", "HSE 24 TV", "HSE EXTRA", "HSE24 EXTRA"],
    "PEARL TV": ["PEARL TV SHOP"],
    "JUWELO": ["JUWELO TV"],
    "AUTO MOTOR SPORT": ["AUTO MOTOR SPORT", "AUTO MOTO SPORT"],
    "TERRA MATER WILD": ["TERRA MATER WILD"],
    "GEO TELEVISION": ["GEO TELEVISION", "GEO TV", "GEO HD", "GEO TELEVISION HD", "GEO TV HD"],
    "DF1 TV": ["DF1 TV", "DF1TV"],
    "BBC TOP GEAR GERMANY": ["BBC TOP GEAR GERMANY"],
}


def slug_name(name: str) -> str:
    n = name.upper()
    n = re.sub(r"[^A-Z0-9]", "", n)
    return n


def find_canonical(name: str) -> str | None:
    """Finde den kanonischen Namen für einen Vavoo-Sendernamen."""
    upper = name.upper().strip()
    clean = upper
    changed = True
    while changed:
        changed = False
        for suf in (" HD", " HD+", " RAW", " BACKUP", " BACKUP 2", " BACKUP 3",
                    " FHD", " SD", " HEVC", " (LOCAL)", " (MATCH TIME)",
                    " [LIVE DURING EVENTS ONLY]", " [ONLY DURING EVENTS]",
                    " [SPIELTAG]", " (BACKUP)", " (BACKUP 2)", " (BACKUP 3)",
                    " (1)", " (2)", " (3)", " (4)", " (5)", " (6)", " (7)",
                    " (8)", " (9)", " (10)", " (ONLY DURING EVENTS)",
                    "(MATCH TIME)", "(SPIELTAG)", " []", " (DE)", " (AT)", " (CH)"):
            if clean.endswith(suf):
                clean = clean[: -len(suf)].strip()
                changed = True
                break
    clean = re.sub(r"\s+(DE|AT|CH)$", "", clean).strip()
    for canonical, variants in CANONICAL_MAP.items():
        for v in variants:
            if clean == v.upper():
                return canonical
    clean_slug = slug_name(clean)
    for canonical, variants in CANONICAL_MAP.items():
        for v in variants:
            if clean_slug == slug_name(v):
                return canonical
    return None


def normalize_name(name: str) -> str:
    n = name
    changed = True
    while changed:
        changed = False
        m = re.sub(r"\s*\(\d+\)\s*$", "", n)
        if m != n:
            n = m
            changed = True
            continue
        for suf in (" HD", " HD+", " RAW", " BACKUP", " BACKUP 2", " BACKUP 3",
                    " FHD", " SD", " HEVC", " (LOCAL)", " (MATCH TIME)",
                    " [LIVE DURING EVENTS ONLY]", " [ONLY DURING EVENTS]",
                    " [SPIELTAG]", " (BACKUP)", " (BACKUP 2)", " (BACKUP 3)",
                    " (1)", " (2)", " (3)", " (4)", " (5)", " (6)", " (7)",
                    " (8)", " (9)", " (10)", " (ONLY DURING EVENTS)",
                    "(MATCH TIME)", "(SPIELTAG)", " []"):
            if n.endswith(suf):
                n = n[: -len(suf)].strip()
                changed = True
                break
    n = re.sub(r"\s+(DE|AT|CH)$", "", n).strip()
    return n


def display_name(name: str) -> str:
    n = normalize_name(name)
    return re.sub(r"\s+", " ", n).strip()


# ---------------------------------------------------------------------------
# Logo-Auflösung
# ---------------------------------------------------------------------------
def logo_filename_for(channel_name: str, tvg_id: str | None = None) -> str | None:
    candidates = []
    if tvg_id:
        base = tvg_id.split(".")[0].lower()
        candidates.append(base)
    slug = re.sub(r"[^a-z0-9]+", "", channel_name.lower())
    candidates.append(slug)
    slug2 = channel_name.lower().replace(" ", "").replace(".", "").replace("+", "")
    candidates.append(slug2)
    seen = set()
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        for ext in (".png", ".PNG"):
            for d in (LOGOS_DIR, TVS_LOGOS_DIR):
                p = d / (cand + ext)
                if p.exists():
                    return cand + ext
    return None


def logo_url_for(channel_name: str, tvg_id: str | None = None) -> str:
    fname = logo_filename_for(channel_name, tvg_id)
    if fname:
        return f"{GITHUB_LOGO_BASE}{fname}"
    return ""


# ---------------------------------------------------------------------------
# Kategorisierung
# ---------------------------------------------------------------------------
ENTFERNT_PATTERNS = [
    r"^DAZN ",
    r"^TELEKOM (BUNDESLIGA|3 BUNDESLIGA|BBL SPORT|DEL SPORT)",
    r"^DB LIGA",
    r"^BLUE SPORT",
    r"^BLUETV ",
    r"^DELUXE RAP",
    # r"^GEO TELEVISION",  # Geo Television soll bei Mainstream bleiben
    r"^SKY SPORT \d+",
    r"^SKY SPORT (F1|GOLF|TENNIS|MIX|UHD|AUSTRIA|PREMIER LEAGUE|TOP EVENT)",
    r"^SKY (BOX|SELECT|PREMIEREN|PREMIEREN 24)",
    r"^MAGENTA SPORT ",
    r"^RTL\+ SPORT EVENT",
    r"^SPORTDEUTSCHLAND EVENT",
]


def is_entfernt(name: str) -> bool:
    upper = name.upper()
    for pat in ENTFERNT_PATTERNS:
        if re.match(pat, upper):
            return True
    return False


def is_sky_sport_1(name: str) -> bool:
    """Nur 'SKY SPORT 1' (ohne Zahl davor/danach außer der 1 selbst) behalten."""
    upper = name.upper()
    return upper == "SKY SPORT 1" or upper.startswith("SKY SPORT 1 ")


# Favoriten-Sender: wichtige Sender oben, vor Mainstream
FAVORITEN_PRIORITY = {
    "ZDF": 1, "3SAT": 2, "PHOENIX": 3, "WDR": 4, "NTv": 5, "WELT": 6,
    "DISCOVERY": 7, "EUROSPORT 1": 8, "DF1 TV": 9,
    "BBC TOP GEAR GERMANY": 10,
}

FAVORITEN_NAMES = {
    "ZDF", "3SAT", "PHOENIX", "WDR", "NTV", "WELT",
    "DISCOVERY", "EUROSPORT 1", "DF1 TV", "BBC TOP GEAR GERMANY",
}

# Sender, die aus Öffentlich-rechtlich nach unten sollen (unwichtig)
UNWICHTIG_OEFFENTLICH = ("ARD ALPHA", "BR", "HR", "TAGESSCHAU 24", "DW", "EURONEWS")


# Mainstream-Sender: wichtige Sender, die als eigene Gruppe über den Spezialsendern stehen
MAINSTREAM_PRIORITY = {
    "RTL": 1, "RTL 2": 2, "SAT 1": 3, "VOX": 4, "KABEL 1": 5, "DMAX": 6,
    "PRO 7": 7, "SERVUS TV": 8, "ANIMAL PLANET": 9, "HISTORY": 10,
    "AUTO MOTOR SPORT": 11, "TERRA MATER WILD": 12,
    "GEO TELEVISION": 13,
}

MAINSTREAM_NAMES = {
    "RTL", "RTL 2", "SAT 1", "VOX", "KABEL 1", "DMAX", "PRO 7",
    "SERVUS TV", "DISCOVERY", "ANIMAL PLANET", "HISTORY",
    "AUTO MOTOR SPORT", "TERRA MATER WILD", "GEO TELEVISION", "GEO TV",
}


def is_mainstream(name: str, canonical: str | None) -> bool:
    if canonical in MAINSTREAM_NAMES:
        return True
    upper = name.upper()
    for suf in (" HD", " HD+", " RAW", " BACKUP", " BACKUP 2", " BACKUP 3",
                " FHD", " SD", " HEVC", " (LOCAL)", " (MATCH TIME)",
                " [LIVE DURING EVENTS ONLY]", " [ONLY DURING EVENTS]",
                " [SPIELTAG]", " (BACKUP)", " (BACKUP 2)", " (BACKUP 3)",
                " (1)", " (2)", " (3)", " (4)", " (5)", " (6)", " (7)",
                " (8)", " (9)", " (10)", " (ONLY DURING EVENTS)",
                "(MATCH TIME)", "(SPIELTAG)", " []", " (DE)", " (AT)", " (CH)"):
        if upper.endswith(suf):
            upper = upper[: -len(suf)].strip()
    for suf in (" HD", " HD+", " RAW", " BACKUP", " BACKUP 2", " BACKUP 3",
                " FHD", " SD", " HEVC", " (LOCAL)", " (MATCH TIME)",
                " [LIVE DURING EVENTS ONLY]", " [ONLY DURING EVENTS]",
                " [SPIELTAG]", " (BACKUP)", " (BACKUP 2)", " (BACKUP 3)",
                " (1)", " (2)", " (3)", " (4)", " (5)", " (6)", " (7)",
                " (8)", " (9)", " (10)", " (ONLY DURING EVENTS)",
                "(MATCH TIME)", "(SPIELTAG)", " []", " (DE)", " (AT)", " (CH)"):
        if upper.endswith(suf):
            upper = upper[: -len(suf)].strip()
    return slug_name(upper) in {slug_name(s) for s in MAINSTREAM_NAMES}


def is_favoriten(name: str, canonical: str | None) -> bool:
    if canonical in FAVORITEN_NAMES:
        return True
    upper = name.upper()
    for suf in (" HD", " HD+", " RAW", " BACKUP", " BACKUP 2", " BACKUP 3",
                " FHD", " SD", " HEVC", " (LOCAL)", " (MATCH TIME)",
                " [LIVE DURING EVENTS ONLY]", " [ONLY DURING EVENTS]",
                " [SPIELTAG]", " (BACKUP)", " (BACKUP 2)", " (BACKUP 3)",
                " (1)", " (2)", " (3)", " (4)", " (5)", " (6)", " (7)",
                " (8)", " (9)", " (10)", " (ONLY DURING EVENTS)",
                "(MATCH TIME)", "(SPIELTAG)", " []", " (DE)", " (AT)", " (CH)"):
        if upper.endswith(suf):
            upper = upper[: -len(suf)].strip()
    for suf in (" HD", " HD+", " RAW", " BACKUP", " BACKUP 2", " BACKUP 3",
                " FHD", " SD", " HEVC", " (LOCAL)", " (MATCH TIME)",
                " [LIVE DURING EVENTS ONLY]", " [ONLY DURING EVENTS]",
                " [SPIELTAG]", " (BACKUP)", " (BACKUP 2)", " (BACKUP 3)",
                " (1)", " (2)", " (3)", " (4)", " (5)", " (6)", " (7)",
                " (8)", " (9)", " (10)", " (ONLY DURING EVENTS)",
                "(MATCH TIME)", "(SPIELTAG)", " []", " (DE)", " (AT)", " (CH)"):
        if upper.endswith(suf):
            upper = upper[: -len(suf)].strip()
    return slug_name(upper) in {slug_name(s) for s in FAVORITEN_NAMES}


def is_special(name: str) -> bool:
    upper = name.upper()
    return upper.startswith("SERIE 24/7") or upper.startswith("FILM 24/7")


def group_for(name: str, canonical: str | None, tvg_id: str | None) -> str:
    upper = name.upper()

    if is_favoriten(name, canonical):
        return "Favoriten"

    if is_mainstream(name, canonical):
        return "Mainstream"

    if is_special(name):
        if upper.startswith("FILM 24/7"):
            return "Film 24/7"
        return "Serie 24/7"

    oeffentlich = ("DAS ERSTE", "ZDF", "3SAT", "ARD ALPHA", "ARTE", "PHOENIX",
                   "KIKA", "BR", "WDR", "NDR", "SWR", "HR", "MDR", "RBB", "DW",
                   "ONE", "TAGESSCHAU 24", "EURONEWS")
    if canonical in oeffentlich:
        # Unwichtige Sender nach "Sonstige" schieben
        if canonical in UNWICHTIG_OEFFENTLICH:
            return "Sonstige"
        return "Öffentlich-rechtlich"

    privat = ("RTL", "RTL 2", "SAT 1", "PRO 7", "VOX", "KABEL 1", "DMAX",
              "NITRO", "SIXX", "SUPER RTL", "TELE 5", "RTL CRIME", "RTL PASSION",
              "RTL LIVING", "RTL UP", "SAT 1 GOLD", "PRO 7 MAXX", "PRO 7 FUN",
              "VOX UP", "KABEL 1 CLASSICS", "KABEL 1 DOKU")
    if canonical in privat:
        return "Privat Deutschland"

    dokumentation = ("DISCOVERY CHANNEL", "HISTORY", "NAT GEO", "NAT GEO WILD",
                     "SPIEGEL GESCHICHTE", "ANIMAL PLANET", "MOTORVISION",
                     "WELT DER WUNDER")
    if canonical in dokumentation:
        return "Dokumentation"

    filme = ("SKY CINEMA ACTION", "SKY CINEMA CLASSICS", "SKY CINEMA FAMILY",
             "SKY CINEMA PREMIEREN", "SKY CINEMA SPECIAL", "SKY ATLANTIC",
             "SKY 1", "SKY DOCUMENTARIES", "SKY KRIMI", "SKY NATURE",
             "SKY REPLAY", "SKY SHOWCASE", "SKY FAMILY", "SKY FUN",
             "SKY BEST OF", "WARNER TV COMEDY", "WARNER TV FILM",
             "WARNER TV SERIE", "13TH STREET", "AXN", "SYFY", "UNIVERSAL TV")
    if canonical in filme:
        return "Filme & Serien"

    kinder = ("DISNEY CHANNEL", "DISNEY JUNIOR", "NICK", "TOGGO", "KIKA")
    if canonical in kinder:
        return "Kinder"

    musik = ("MTV", "DELUXE MUSIC")
    if canonical in musik:
        return "Musik"

    nachrichten = ("WELT", "NTV", "N24 DOKU")
    if canonical in nachrichten:
        return "Nachrichten"

    # Sport: nur Sky Sport 1
    if upper == "SKY SPORT 1" or upper.startswith("SKY SPORT 1 "):
        return "Sport"

    oesterreich = ("ORF 1", "ORF 2", "ORF 3", "ORF SPORT+", "SERVUS TV", "PULS 4", "PULS 24")
    schweiz = ("SRF",)
    if canonical in oesterreich or canonical in schweiz:
        return "Österreich / Schweiz"

    shopping = ("QVC", "HSE", "PEARL TV", "JUWELO")
    if canonical in shopping:
        return "Shopping"

    return "Deutschland"


# ---------------------------------------------------------------------------
# API-Abruf
# ---------------------------------------------------------------------------
def _get_auth_signature() -> str | None:
    payload = {
        "reason": "app-focus", "locale": "en", "theme": "dark",
        "metadata": {
            "device": {"type": "desktop", "uniqueId": "tv-m3u-generator"},
            "os": {"name": "win32", "version": "Windows 10",
                   "abis": ["x64"], "host": "generator"},
            "app": {"platform": "electron"},
            "version": {"package": "net.vypn.app", "binary": "3.1.0", "js": "3.1.0"},
        },
        "appFocusTime": 0, "playerActive": False, "playDuration": 0,
        "devMode": False, "hasAddon": True, "castConnected": False,
        "package": "net.vypn.app", "version": "3.1.0", "process": "app",
        "firstAppStart": int(time.time() * 1000),
        "lastAppStart": int(time.time() * 1000), "ipLocation": None,
        "adblockEnabled": True,
        "proxy": {"supported": ["ss"], "engine": "Mu",
                  "enabled": False, "autoServer": True},
        "iap": {"supported": False},
    }
    headers = {
        "User-Agent": BROWSER_UA,
        "Accept": "*/*",
        "Content-Type": "application/json",
    }
    try:
        r = requests.post(VAV_PING_URL, json=payload, headers=headers,
                          timeout=20, verify=False)
        r.raise_for_status()
        data = r.json()
        sig = data.get("addonSig") or data.get("signature")
        if sig:
            return sig
    except Exception as exc:
        print(f"Auth-Signatur konnte nicht geholt werden: {exc}")
    return None


def fetch_vavoo_channels() -> list[dict]:
    sig = _get_auth_signature()
    if not sig:
        raise RuntimeError("Keine Vavoo Auth-Signatur verfügbar.")

    headers = {
        "User-Agent": "okhttp/4.11.0",
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
        "Cache-Control": "no-cache, no-store",
        "Pragma": "no-cache",
        "mediahubmx-signature": sig,
    }

    all_items: list[dict] = []
    cursor = None
    page = 0
    while True:
        params = {"language": "de", "region": "DE", "sort": "name"}
        if cursor:
            params["cursor"] = cursor
        try:
            r = requests.get(VAV_CHANNELS_URL, headers=headers,
                             params=params, timeout=30, verify=False)
            r.raise_for_status()
            data = r.json()
        except Exception as exc:
            print(f"Fehler beim Abruf der Kanalliste (Seite {page + 1}): {exc}")
            break

        items = data.get("items", [])
        all_items.extend(items)
        page += 1
        print(f"  Seite {page}: {len(items)} Sender (insgesamt {len(all_items)})")

        cursor = data.get("nextCursor")
        if not cursor:
            break
        time.sleep(0.3)

    print(f"Vavoo API: {len(all_items)} deutsche Roh-Einträge")
    return all_items


def test_stream(item: dict, sig: str) -> dict | None:
    """Prüft ob ein Stream über /live/resolve auflösbar ist."""
    url = item["url"]
    name = item["name"]

    if is_entfernt(name):
        return None

    # Sky Sport: nur Sky Sport 1 behalten
    if "SKY SPORT" in name.upper() and not is_sky_sport_1(name):
        return None

    headers = {
        "User-Agent": "okhttp/4.11.0",
        "Accept": "application/json",
        "Accept-Encoding": "gzip",
        "Cache-Control": "no-cache, no-store",
        "Pragma": "no-cache",
        "mediahubmx-signature": sig,
    }
    try:
        r = requests.get(VAV_RESOLVE_URL, headers=headers,
                         params={"url": url}, timeout=15, verify=False)
        if r.status_code != 200:
            return None
        data = r.json()
        stream_url = data.get("url")
        if not stream_url:
            return None
        item["_stream_url"] = stream_url
        item["_stream_name"] = data.get("name", name)
        return item
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Hauptlogik
# ---------------------------------------------------------------------------
def filter_german(items: list[dict]) -> list[dict]:
    return [it for it in items if "Germany" in it.get("tags", [])]


def deduplicate(channels: list[dict]) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for it in channels:
        canon = find_canonical(it["name"])
        key = canon if canon else slug_name(it["name"])
        groups.setdefault(key, []).append(it)

    result = []
    for key, variants in groups.items():
        best = None
        for v in variants:
            if v.get("epg"):
                best = v
                break
        if not best:
            best = variants[0]
        result.append(best)
    return result


EXISTING_NAMES: dict[str, str] = {}


def read_existing_playlist(path: Path = PLAYLIST):
    global EXISTING_NAMES
    if not path.exists():
        return {}
    mapping = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(
            r'#EXTINF:-1 tvg-id="([^"]+)"[^>]*tvg-logo="([^"]*)",(.*)$', line
        )
        if match:
            tvg_id, logo, name = match.group(1), match.group(2), match.group(3).strip()
            mapping[tvg_id] = (name, logo)
            EXISTING_NAMES[tvg_id] = name
    return mapping


def assign_tvg_id(
    channel: dict, existing: dict[str, tuple[str, str]]
) -> str | None:
    name = display_name(channel["name"])
    norm = slug_name(name)
    canon = find_canonical(channel["name"])

    # 1. Bestehende ID aus der alten tv.m3u beibehalten
    for tvg_id, (ex_name, _logo) in existing.items():
        if slug_name(ex_name) == norm:
            return tvg_id

    # 2. Für EPG-relevante Sender die richtige ID aus SKY_CHANNELS oder MAGENTA_CHANNELS verwenden
    if canon in SKY_CHANNELS_KEYS:
        return canon  # tvg-id ist der Schlüssel in SKY_CHANNELS
    if canon in MAGENTA_CHANNELS_KEYS:
        return canon

    # 3. Vavoo ids.tvg als Fallback
    tvg = channel.get("ids", {}).get("tvg")
    if tvg:
        return tvg

    # 4. Sinnvolle ID vergeben
    slug = re.sub(r"[^a-z0-9]+", "", name.lower())
    return slug or None


CATEGORY_ORDER = [
    "Favoriten",
    "Öffentlich-rechtlich",
    "Privat Deutschland",
    "Dokumentation",
    "Filme & Serien",
    "Kinder",
    "Musik",
    "Nachrichten",
    "Mainstream",
    "Film 24/7",
    "Serie 24/7",
    "Sport",
    "Österreich / Schweiz",
    "Shopping",
    "Sonstige",
    "Deutschland",
    "Special",
    "Spam",
]

PRIVAT_PRIORITY = {
    "RTL": 1, "RTL 2": 2, "SAT 1": 3, "PRO 7": 4, "VOX": 5, "KABEL 1": 6,
    "DMAX": 7, "NITRO": 8, "SIXX": 9, "SUPER RTL": 10, "TELE 5": 11,
    "RTL CRIME": 12, "RTL PASSION": 13, "RTL LIVING": 14, "RTL UP": 15,
    "SAT 1 GOLD": 16, "PRO 7 MAXX": 17, "PRO 7 FUN": 18, "VOX UP": 19,
    "KABEL 1 CLASSICS": 20, "KABEL 1 DOKU": 21,
}

OEFFENTLICH_PRIORITY = {
    "DAS ERSTE": 1, "ZDF": 2, "3SAT": 3, "ARTE": 4, "ONE": 5,
    "PHOENIX": 6, "WDR": 7, "NDR": 8, "SWR": 9, "MDR": 10, "RBB": 11,
    "KIKA": 12,
    # Unwichtige Sender mit hoher Nummer (stehen unten in Öffentlich-rechtlich)
    "ARD ALPHA": 20, "BR": 21, "HR": 22, "TAGESSCHAU 24": 23, "DW": 24, "EURONEWS": 25,
}

# Sender, die in "Sonstige" (nach unten) geschoben werden
SONSTIGE_PRIORITY = {
    "ARD ALPHA": 1, "BR": 2, "HR": 3, "TAGESSCHAU 24": 4, "DW": 5, "EURONEWS": 6,
}


def sort_key_for(name: str, canonical: str | None, tvg_id: str | None) -> tuple:
    if canonical:
        if canonical in FAVORITEN_PRIORITY:
            return (0, FAVORITEN_PRIORITY[canonical], name)
        if canonical in OEFFENTLICH_PRIORITY:
            return (0, OEFFENTLICH_PRIORITY[canonical], name)
        if canonical in PRIVAT_PRIORITY:
            return (0, PRIVAT_PRIORITY[canonical], name)
        if canonical in MAINSTREAM_PRIORITY:
            return (0, MAINSTREAM_PRIORITY[canonical], name)
        if canonical in SONSTIGE_PRIORITY:
            return (0, SONSTIGE_PRIORITY[canonical], name)
    if tvg_id and tvg_id in SKY_CHANNELS:
        return (0, 100 + SKY_CHANNELS[tvg_id], name)
    return (1, 0, name)


def build_m3u(channels: list[dict], existing: dict[str, tuple[str, str]]) -> str:
    categorized: dict[str, list[tuple]] = {cat: [] for cat in CATEGORY_ORDER}

    for ch in channels:
        canon = find_canonical(ch["name"])
        # Anzeigename: kanonischer Name bevorzugen, sonst Vavoo-Namen normalisiert
        if canon:
            display = canon
        else:
            display = display_name(ch["name"])
        tvg_id = assign_tvg_id(ch, existing)
        group = group_for(display, canon, tvg_id)

        if group not in categorized:
            categorized[group] = []

        categorized[group].append((sort_key_for(display, canon, tvg_id), ch, tvg_id))

    for cat in categorized:
        categorized[cat].sort(key=lambda x: x[0])

    lines = ["#EXTM3U"]
    for cat in CATEGORY_ORDER:
        for _, ch, tvg_id in categorized[cat]:
            canon = find_canonical(ch["name"])
            if canon:
                display = canon
            else:
                display = display_name(ch["name"])
            logo = logo_url_for(display, tvg_id)

            # Stream-URL nutzt den normalisierten Namen (ohne Suffixe), damit
            # das Vavoo-Add-on den Kanal im Cache findet.
            stream_name = quote(display_name(ch["name"]), safe="")
            stream_url = f"plugin://plugin.video.vavooto/?name={stream_name}&type=vavoo"

            tvg_id_attr = f'tvg-id="{tvg_id}"' if tvg_id else 'tvg-id=""'
            logo_attr = f'tvg-logo="{logo}"' if logo else 'tvg-logo=""'
            lines.append(
                f'#EXTINF:-1 {tvg_id_attr} group-title="{group}" {logo_attr},{display}'
            )
            lines.append(stream_url)

    return "\n".join(lines) + "\n"


def main():
    existing = read_existing_playlist()
    print(f"Bestehende tv.m3u: {len(existing)} Sender mit tvg-id")

    items = fetch_vavoo_channels()
    print(f"Vavoo-Rohdaten: {len(items)} Sender")

    german = filter_german(items)
    print(f"Deutsche Sender: {len(german)}")

    deduped = deduplicate(german)
    print(f"Nach Dedup: {len(deduped)} eindeutige Sender")

    sig = _get_auth_signature()
    if not sig:
        raise RuntimeError("Keine Vavoo Auth-Signatur verfügbar.")

    # Streams testen (parallel, aber mit Begrenzung)
    working: list[dict] = []
    failed = 0
    max_workers = 8

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        futures = {pool.submit(test_stream, ch, sig): ch for ch in deduped}
        for i, future in enumerate(as_completed(futures)):
            result = future.result()
            if result:
                working.append(result)
            else:
                failed += 1
            if (i + 1) % 50 == 0:
                print(f"  Getestet: {i + 1}/{len(deduped)}, funktionierend: {len(working)}, fehlgeschlagen: {failed}")

    print(f"\nFunktionierende Streams: {len(working)} von {len(deduped)}")

    m3u = build_m3u(working, existing)
    PLAYLIST.write_text(m3u, encoding="utf-8")
    print(f"Geschrieben: {PLAYLIST} ({len(m3u.splitlines())} Zeilen)")


if __name__ == "__main__":
    main()

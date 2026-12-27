#!/usr/bin/env python3
"""Erzeuge tv.m3u aus der deutschen Vavoo-Kanalliste.

Sortierung (in dieser Reihenfolge):
  1. NORMAL — reguläre TV-Sender (RTL, Sat.1, VOX, DMAX, Eurosport, Kabel 1,
     Sport1, ServusTV, DF1, Auto Motor Sport, Animal Planet, Discovery,
     Sky-Sender mit bekannter Sky-ID usw.)
     - Sky-Sender mit bekannter sid werden nach Sky-Kanalnummer sortiert.
     - Übrige Normal-Sender alphabetisch.
  2. SPECIAL — Spezialkanäle (Serie 24/7, Film 24/7 Genres, Sky Box,
     Sky Select, Sky Premieren, usw.) — alphabetisch.
  3. SPAM — Vielfältige Duplikate ganz unten (DAZN Event/Bar, Telekom
     Bundesliga, Magenta Sport, RTL+ Sport Event, Sky Sport 1–10, usw.)
     — alphabetisch, stören nicht beim Durchzappen.

Jeder Sender bekommt:
  - tvg-id  (bestehende ID aus tv.m3u falls vorhanden, sonst Vavoo ids.tvg)
  - tvg-logo (lokales Logo falls vorhanden, sonst GitHub-URL, sonst leer)
  - group-title (kategorie)
  - Stream: plugin://plugin.video.vavooto/?name=<Name>
"""

import json
import re
import time
from pathlib import Path
from urllib.parse import quote

import requests

REPO = Path(__file__).resolve().parent.parent
PLAYLIST = REPO / "tv.m3u"
LOGOS_DIR = REPO / "logos"
TVS_LOGOS_DIR = REPO / "tvs-logos"
GITHUB_LOGO_BASE = "https://eymarv.github.io/logos/"

# Vavoo / MediaHubMX Endpunkte
VAV_PING_URL = "https://www.vypn.net/api/app/ping"
VAV_CHANNELS_URL = "https://geil.to/live/catalog/live/channels.json"

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

# ---------------------------------------------------------------------------
# Sky-Sender: tvg-id -> Sky-Kanalnummer (sid). Quelle: .epg/make_guide.py
# ---------------------------------------------------------------------------
SKY_CHANNELS = {
    "471": 127, "56": 1150, "537": 1100, "71": 826, "104": 377, "58": 604,
    "115": 3228, "761": 3223, "468": 2027, "778": 2028, "51": 631, "531": 404,
    "148": 28, "532": 8652, "4004": 402, "511": 5503, "12188": 132, "12189": 122,
    "507": 5402, "389": 2502, "154": 22, "452": 113, "49": 650, "218": 401,
    "485": 8667, "44": 1302, "12043": 1306, "57": 1160, "48": 651, "627": 168,
    "70": 829, "66": 1204, "12045": 48, "453": 130, "626": 2026, "47": 635,
    "551": 8680, "146": 605, "54": 4911, "55": 4912, "757": 3308, "759": 3309,
    "194": 609, "40": 1301, "783": 1304, "402": 5303, "PULS24": 5304, "52": 654,
    "771": 3019, "552": 518, "38": 1200, "41": 1205, "763": 1951, "12033": 1206,
    "39": 1300, "338": 2500, "770": 4913, "694": 1303, "767": 110, "613": 116,
    "614": 107, "610": 131, "603": 13, "12148": 112, "615": 23, "12147": 118,
    "12046": 147, "12184": 142, "64": 5505, "564": 4300, "43": 1931, "50": 637,
    "100": 734, "277": 5401, "4003": 100, "601": 2030, "782": 101, "42": 1201,
    "12125": 1207, "12035": 136, "633": 140, "590": 123, "46": 8332, "175": 1108,
    "37": 1110, "276": 1170, "659": 1130,
}

# tvg-id -> deutscher Anzeigename (aus bestehender tv.m3u, falls vorhanden)
EXISTING_NAMES: dict[str, str] = {}


def read_existing_playlist(path: Path = PLAYLIST):
    """Lies tvg-id -> (name, logo) aus der bestehenden tv.m3u."""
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


# ---------------------------------------------------------------------------
# Name-Normalisierung
# ---------------------------------------------------------------------------
QUALITY_SUFFIXES = (
    " HD", " HD+", " RAW", " BACKUP", " BACKUP 2", " BACKUP 3", " FHD",
    " SD", " HEVC", " (LOCAL)", " (MATCH TIME)", " [LIVE DURING EVENTS ONLY]",
    " [ONLY DURING EVENTS]", " [SPIELTAG]",
    " (BACKUP)", " (BACKUP 2)", " (BACKUP 3)",
    " (1)", " (2)", " (3)", " (4)", " (5)", " (6)", " (7)", " (8)", " (9)", " (10)",
    " (ONLY DURING EVENTS)", "(MATCH TIME)", "(SPIELTAG)", " []",
)


def normalize_name(name: str) -> str:
    """Entferne Qualitäts-/Duplikat-Suffixe für die Dedup-Gruppierung."""
    n = name
    changed = True
    while changed:
        changed = False
        m = re.sub(r"\s*\(\d+\)\s*$", "", n)
        if m != n:
            n = m
            changed = True
            continue
        for suf in QUALITY_SUFFIXES:
            if n.endswith(suf):
                n = n[: -len(suf)].strip()
                changed = True
                break
    n = re.sub(r"\s+(DE|AT|CH)$", "", n).strip()
    return n


def display_name(name: str) -> str:
    """Finale Anzeige: normalisiert, doppelte Leerzeichen entfernt."""
    n = normalize_name(name)
    return re.sub(r"\s+", " ", n).strip()


# ---------------------------------------------------------------------------
# Logo-Auflösung
# ---------------------------------------------------------------------------
def logo_filename_for(channel_name: str, tvg_id: str | None = None) -> str | None:
    """Leite einen plausiblen Logodateinamen vom Kanalnamen ab."""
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
SPAM_PATTERNS = [
    # DAZN Event / Bar / Match Time / Sport (viele Duplikate)
    r"^DAZN (EVENT|EVENTS|SPORT|BAR)",
    r"^DAZN \d+ (MATCH TIME|[A-Z])",
    # Telekom Sport / Bundesliga
    r"^TELEKOM (BUNDESLIGA|3 BUNDESLIGA|BBL SPORT|DEL SPORT)",
    # Magenta Sport (viele Duplikate)
    r"^MAGENTA SPORT ",
    # RTL+ Sport Event
    r"^RTL\+ SPORT EVENT",
    # Sportdeutschland Event
    r"^SPORTDEUTSCHLAND EVENT",
    # Sky Sport nummeriert (viele Duplikate)
    r"^SKY SPORT \d+",
    # Sky Sport themenkanäle (außer Sky Sport News)
    r"^SKY SPORT (F1|GOLF|TENNIS|MIX|UHD|AUSTRIA|PREMIER LEAGUE|TOP EVENT)",
    # Sky Box / Sky Select / Sky Premieren (viele Duplikate)
    r"^SKY (BOX|SELECT|PREMIEREN|PREMIEREN 24)",
]


def is_spam(name: str) -> bool:
    upper = name.upper()
    for pat in SPAM_PATTERNS:
        if re.match(pat, upper):
            return True
    return False


SPECIAL_PATTERNS = [
    # Serie 24/7
    r"^SERIE 24/7",
    # Film 24/7
    r"^FILM 24/7",
]


def is_special(name: str) -> bool:
    upper = name.upper()
    for pat in SPECIAL_PATTERNS:
        if re.match(pat, upper):
            return True
    return False


def group_for(name: str, tvg_id: str | None) -> str:
    upper = name.upper()
    if is_spam(name):
        return "Spam"
    if is_special(name):
        return "Special"
    if upper.startswith("SKY "):
        return "Sky"
    if upper.startswith(("DAZN", "MAGENTA SPORT", "SKY SPORT", "TELEKOM", "RTL+ SPORT", "SPORTDEUTSCHLAND")):
        return "Sport"
    if upper.startswith(("QVC", "HSE", "PEARL TV", "JUWELO")):
        return "Shopping"
    if upper.startswith(("ORF ", "SERVUS", "PULS", "ATV")):
        return "Österreich"
    if "SCHWEIZ" in upper or (tvg_id and tvg_id.endswith(".ch")):
        return "Schweiz"
    if upper.startswith(("ARD", "ZDF", "WDR", "NDR", "SWR", "BR ", "HR ", "MDR ", "RBB", "PHOENIX", "DW ", "TAGES")):
        return "Öffentlich-rechtlich"
    if upper.startswith(("RTL", "SAT", "PRO 7", "PROSIEBEN", "VOX", "KABEL", "NITRO", "SIXX", "SUPER RTL")):
        return "Privates Deutschland"
    if upper.startswith(("DISNEY", "NICK", "KIKA", "TOGGO", "CARTOON", "JUNIOR")):
        return "Kinder"
    if upper.startswith(("HISTORY", "DISCOVERY", "NAT GEO", "NATIONAL GEO", "SPIEGEL", "CURIOSITY", "ANIMAL", "PLANET")):
        return "Dokumentation"
    if upper.startswith(("SKY CINEMA", "WARNER", "TNT", "PARAMOUNT", "UNIVERSAL", "SYFY", "13TH", "AXN", "CRIME", "ROMANCE", "FILM")):
        return "Filme & Serien"
    if upper.startswith(("SPORT", "EUROSPORT", "DAZN", "EQUITIA", "SPORT1", "SPORTDIGITAL")):
        return "Sport"
    if upper.startswith(("MTV", "VIVA", "DELUXE", "JUKEBOX", "STINGRAY", "CLASSICA")):
        return "Musik"
    if upper.startswith(("TELE 5", "TELE5")):
        return "Filme & Serien"
    return "Normal"


# ---------------------------------------------------------------------------
# Hauptlogik
# ---------------------------------------------------------------------------
def _get_auth_signature() -> str | None:
    """Holt eine gültige MediaHubMX-Signatur vom Vavoo Ping-Endpoint."""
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
    """Lädt alle deutschen Vavoo-Kanäle über die MediaHubMX API."""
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


def filter_german(items: list[dict]) -> list[dict]:
    return [it for it in items if "Germany" in it.get("tags", [])]


def deduplicate(channels: list[dict]) -> list[dict]:
    groups: dict[str, list[dict]] = {}
    for it in channels:
        norm = normalize_name(it["name"])
        groups.setdefault(norm, []).append(it)

    result = []
    for norm, variants in groups.items():
        best = None
        for v in variants:
            if v.get("epg"):
                best = v
                break
        if not best:
            best = variants[0]
        result.append(best)
    return result


def assign_tvg_id(
    channel: dict, existing: dict[str, tuple[str, str]]
) -> str | None:
    name = display_name(channel["name"])
    for tvg_id, (ex_name, _logo) in existing.items():
        if ex_name and normalize_name(ex_name) == normalize_name(name):
            return tvg_id
    tvg = channel.get("ids", {}).get("tvg")
    if tvg:
        return tvg
    slug = re.sub(r"[^a-z0-9]+", "", name.lower())
    return slug or None


def build_m3u(channels: list[dict], existing: dict[str, tuple[str, str]]) -> str:
    normal_sky: list[tuple[int, dict, str | None]] = []
    normal_alpha: list[tuple[str, dict, str | None]] = []
    special: list[tuple[str, dict, str | None]] = []
    spam: list[tuple[str, dict, str | None]] = []

    for ch in channels:
        name = display_name(ch["name"])
        tvg_id = assign_tvg_id(ch, existing)

        if is_spam(name):
            spam.append((name, ch, tvg_id))
        elif is_special(name):
            special.append((name, ch, tvg_id))
        elif tvg_id and tvg_id in SKY_CHANNELS:
            normal_sky.append((SKY_CHANNELS[tvg_id], ch, tvg_id))
        elif name.upper().startswith("SKY "):
            normal_sky.append((100000, ch, tvg_id))
        else:
            normal_alpha.append((name, ch, tvg_id))

    # Sortieren
    normal_sky.sort(key=lambda x: (x[0], x[1]["name"]))
    normal_alpha.sort(key=lambda x: x[0])
    special.sort(key=lambda x: x[0])
    spam.sort(key=lambda x: x[0])

    ordered = normal_sky + normal_alpha + special + spam

    lines = ["#EXTM3U"]
    for _, ch, tvg_id in ordered:
        name = display_name(ch["name"])
        logo = logo_url_for(name, tvg_id)
        group = group_for(name, tvg_id)

        stream_name = quote(display_name(ch["name"]), safe="")
        stream_url = f"plugin://plugin.video.vavooto/?name={stream_name}&type=vavoo"

        tvg_id_attr = f'tvg-id="{tvg_id}"' if tvg_id else 'tvg-id=""'
        logo_attr = f'tvg-logo="{logo}"' if logo else 'tvg-logo=""'
        lines.append(
            f'#EXTINF:-1 {tvg_id_attr} group-title="{group}" {logo_attr},{name}'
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

    with_epg = sum(1 for c in deduped if c.get("epg"))
    print(f"Davon mit EPG: {with_epg}")

    m3u = build_m3u(deduped, existing)
    PLAYLIST.write_text(m3u, encoding="utf-8")
    print(f"Geschrieben: {PLAYLIST} ({len(m3u.splitlines())} Zeilen)")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""EPG-Grabber via TV Spielfilm Webseite.

Liest die bestehende guide.xml (von make_guide.py mit Sky/TV Digital/Magenta)
und fügt für Sender ohne EPG Programm-Daten von TV Spielfilm hinzu.

Schreibt die kombinierte guide.xml + guide.xml.gz im XMLTV-Format.
"""

import gzip
import re
import time
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape

import requests

REPO = Path(__file__).resolve().parent.parent
PLAYLIST = REPO / "tv.m3u"
EXISTING_GUIDE = REPO / "guide.xml"
GUIDE_OUT = REPO / "guide.xml"
GUIDE_GZ_OUT = REPO / "guide.xml.gz"

TVSPIELFILM_BASE = "https://www.tvspielfilm.de"
TVSPIELFILM_URL = (
    TVSPIELFILM_BASE + "/tv-programm/sendungen/"
    "?page=1&filter=1&order=channel&date={date}"
    "&cat%5B%5D=SP&cat%5B%5D=SE&cat%5B%5D=RE&cat%5B%5D=U"
    "&cat%5B%5D=KIN&cat%5B%5D=SPO&time=now&channel={channel}"
)

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:120.0) "
    "Gecko/20100101 Firefox/120.0",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,"
    "image/webp,*/*;q=0.8",
    "Accept-Language": "de,en-US;q=0.7,en;q=0.3",
    "Referer": "https://www.tvspielfilm.de/",
}

DAYS_TO_GRAB = 3
REQUEST_DELAY = 0.2

# tvg-id -> TV Spielfilm channel-Name
TVSPIELFILM_CHANNELS = {
    "37": "ZDF",
    "38": "RTL",
    "42": "VOX",
    "44": "SAT.1",
    "47": "NDR",
    "48": "MDR",
    "49": "HR",
    "50": "SWR",
    "51": "BR",
    "52": "RBB",
    "56": "3SAT",
    "57": "KiKA",
    "58": "ARTE",
    "64": "WDR",
    "66": "N-TV",
    "70": "MTV",
    "71": "ARD",
    "104": "ARD ALPHA",
    "115": "PHOENIX",
    "146": "ONE",
    "154": "DAS ERSTE",
    "175": "WELT",
    "194": "PHOENIX",
    "277": "TELE 5",
    "4003": "TLC",
    "4004": "CRIME + INVESTIGATION",
    "4005": "WELT DER WUNDER",
    "468": "AXN BLACK",
    "471": "13TH STREET",
    "485": "SKY SHOWCASE",
    "507": "DMAX",
    "511": "DELUXE MUSIC",
    "531": "CARTOON NETWORK",
    "532": "COMEDY CENTRAL",
    "537": "ANIXE",
    "551": "NICKELODEON",
    "552": "ROMANCE TV",
    "564": "SPORTDIGITAL FUSSBALL",
    "590": "WARNER TV SERIE",
    "603": "SKY CRIME",
    "610": "SKY CINEMA PREMIEREN",
    "613": "SKY CINEMA ACTION",
    "614": "SKY CINEMA CLASSICS",
    "615": "SKY KRIMI",
    "625": "SPIEGEL GESCHICHTE",
    "626": "NAT GEO WILD",
    "627": "MOTORVISION",
    "633": "WARNER TV FILM",
    "659": "ZDF NEO",
    "667": "NAT GEO",
    "694": "SIXX",
    "763": "RTL NITRO",
    "766": "SAT 1 EMOTIONS",
    "767": "SKY ATLANTIC",
    "770": "SERVUS TV",
    "771": "RI C",
    "778": "AXN WHITE",
    "782": "UNIVERSAL TV",
    "783": "PRO 7 MAXX",
    "12033": "RTL UP",
    "12035": "WARNER TV COMEDY",
    "12042": "SKY CINEMA FAMILY",
    "12043": "KABEL 1 DOKU",
    "12045": "N24 DOKU",
    "12046": "SKY ONE",
    "12125": "VOX UP",
    "12147": "SKY NATURE",
    "12148": "SKY DOCUMENTARIES",
    "12184": "SKY SHOWCASE",
    "12188": "DAZN 1",
    "12189": "DAZN 2",
    "PULS24": "PULS 24",
}

# tvg-ids die bereits EPG von make_guide.py haben (werden übersprungen)
EPG_COVERED_IDS = {
    "37", "38", "39", "40", "41", "42", "43", "452", "46", "468", "47",
    "471", "48", "49", "50", "51", "52", "531", "532", "537", "54", "55",
    "551", "552", "56", "564", "57", "58", "603", "610", "613", "614", "615",
    "625", "626", "627", "633", "64", "659", "66", "70", "71", "757", "759",
    "761", "763", "766", "767", "770", "771", "778", "782", "783", "104",
    "115", "146", "154", "175", "194", "277", "4003", "4004", "4005",
    "12033", "12035", "12042", "12043", "12045", "12046", "12125", "12147",
    "12148", "12184", "12188", "12189", "PULS24",
}


def read_playlist_channels(path: Path = PLAYLIST) -> dict[str, str]:
    """{tvg-id: Anzeigename} aus tv.m3u."""
    channels = {}
    if not path.exists():
        return channels
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(
            r'#EXTINF:-1 tvg-id="([^"]+)"[^>]*,(.*)$', line
        )
        if match:
            tvg_id, name = match.group(1), match.group(2).strip()
            channels[tvg_id] = name
    return channels


def read_existing_guide(path: Path = EXISTING_GUIDE) -> tuple[str, set[str], str]:
    """Liest bestehende guide.xml.

    Returns: (head, channel_ids, tail)
    - head: alles vor dem ersten <channel
    - channel_ids: Set der tvg-ids die bereits EPG haben
    - tail: alles ab dem letzten </programme> (inkl. </tv>)
    """
    if not path.exists():
        return "", set(), ""

    content = path.read_text(encoding="utf-8")

    # Finde alles vor dem ersten <channel>
    head_match = re.match(r"(.*?<tv[^>]*>\s*)", content, re.DOTALL)
    head = head_match.group(1) if head_match else content

    # Finde alle channel-IDs
    channel_ids = set(re.findall(r'<channel id="([^"]+)"', content))

    # Entferne altes </tv> am Ende
    if content.rstrip().endswith("</tv>"):
        content = content.rsplit("</tv>", 1)[0]

    # tail ist alles nach dem letzten </programme>
    last_programme = content.rfind("</programme>")
    if last_programme >= 0:
        tail = content[last_programme + len("</programme>"):]
    else:
        tail = ""

    return head, channel_ids, tail


def fetch_tvspielfilm_broadcasts(channel_name: str, date_str: str) -> list[dict]:
    """Holt Sendungen für einen Sender an einem Tag von TV Spielfilm."""
    url = TVSPIELFILM_URL.format(date=date_str, channel=quote(channel_name))
    try:
        r = requests.get(url, headers=HEADERS, timeout=30)
        if r.status_code != 200:
            return []
        text = r.text
    except Exception as exc:
        print(f"  Fehler bei {channel_name} {date_str}: {exc}")
        return []

    broadcasts = []

    tr_pattern = re.compile(r'<tr class="hover">.*?</tr>', re.DOTALL)
    for tr in tr_pattern.finditer(text):
        tr_html = tr.group(0)

        time_match = re.search(
            r'<strong>\s*(\d{2}:\d{2})\s*-\s*(\d{2}:\d{2})\s*</strong>', tr_html
        )
        if not time_match:
            continue
        start_time_str, end_time_str = time_match.group(1), time_match.group(2)

        title_match = re.search(
            r'<a[^>]*title="([^"]+)"[^>]*target="_blank"', tr_html
        )
        title = title_match.group(1) if title_match else ""

        if not title:
            continue

        data_info_match = re.search(r'data-info="(\d+):(\d+)"', tr_html)
        if data_info_match:
            start_ts = int(data_info_match.group(1))
            end_ts = int(data_info_match.group(2))
            start = datetime.fromtimestamp(start_ts, timezone.utc).strftime(
                "%Y%m%d%H%M%S"
            )
            stop = datetime.fromtimestamp(end_ts, timezone.utc).strftime(
                "%Y%m%d%H%M%S"
            )
        else:
            try:
                sh, sm = map(int, start_time_str.split(":"))
                eh, em = map(int, end_time_str.split(":"))
                day_match = re.search(r"(\d+)\.(\d+)", date_str)
                if day_match:
                    day, month = int(day_match.group(1)), int(day_match.group(2))
                    year = datetime.now().year
                    start_dt = datetime(year, month, day, sh, sm, tzinfo=timezone.utc)
                    end_dt = datetime(year, month, day, eh, em, tzinfo=timezone.utc)
                    start = start_dt.strftime("%Y%m%d%H%M%S")
                    stop = end_dt.strftime("%Y%m%d%H%M%S")
                else:
                    continue
            except Exception:
                continue

        desc_match = re.search(r'<p[^>]*>([^<]*)</p>', tr_html)
        description = desc_match.group(1).strip() if desc_match else ""
        description = unescape(description)

        fsk_match = re.search(r"ab\s+(\d+)\s+Jahren", tr_html)
        age_rating = fsk_match.group(1) if fsk_match else ""

        jahr_match = re.search(r"\b(19|20)\d{2}\b", tr_html)
        year = jahr_match.group(0) if jahr_match else ""

        genre_match = re.search(
            r"\b(Komödie|Spielfilm|Dokumentation|Serie|Show|Nachrichten|Sport|Krimi|"
            r"Action|Abenteuer|Fantasy|Horror|Western|Thriller|Mystery|"
            r"Science Fiction|Liebesfilm|Familie|Kriegsfilm|TV-Film)\b",
            tr_html,
        )
        genre = genre_match.group(0) if genre_match else ""

        broadcasts.append({
            "start": start,
            "stop": stop,
            "title": unescape(title),
            "description": description,
            "genre": genre,
            "year": year,
            "age_rating": age_rating,
        })

    return broadcasts


def build_epg_additions(
    playlist_channels: dict[str, str],
    existing_guide_channels: set[str],
    days: int,
) -> str:
    """Erzeugt EPG-XML für Sender die noch keine EPG haben."""
    now = datetime.now(timezone.utc)
    today = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)

    lines = []

def build_epg_additions(
    playlist_channels: dict[str, str],
    existing_guide_channels: set[str],
    days: int,
) -> str:
    """Erzeugt EPG-XML für Sender die noch keine EPG haben."""
    now = datetime.now(timezone.utc)
    today = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)

    lines = []

    needed_channels = {}
    for tvg_id, name in playlist_channels.items():
        if tvg_id in EPG_COVERED_IDS:
            continue  # Hat bereits EPG von make_guide.py
        # Versuche TV Spielfilm Channel-Namen zu finden
        tsv_name = TVSPIELFILM_CHANNELS.get(tvg_id)
        if not tsv_name:
            # Versuch: Anzeigename als Channel-Namen nutzen (Suffixes entfernen)
            clean_name = re.sub(r"\s*\(\d+\)\s*$", "", name)
            clean_name = re.sub(
                r"\s+(HD|HD\+|RAW|BACKUP|FHD|SD|HEVC)$", "", clean_name
            ).strip()
            tsv_name = clean_name
        needed_channels[tvg_id] = (name, tsv_name)

    print(f"TV Spielfilm EPG: {len(needed_channels)} Sender ohne bestehendes EPG")

    for tvg_id, (pl_name, tsv_name) in needed_channels.items():
        print(f"  {tvg_id} = {tsv_name} ({pl_name})")

        lines.append(f'\t<channel id="{xml_escape(tvg_id)}">')
        lines.append(f'\t\t<display-name lang="de">{xml_escape(pl_name)}</display-name>')
        lines.append('\t</channel>')

        for i in range(days):
            day = today + timedelta(days=i)
            date_str = day.strftime("%Y-%m-%d")
            broadcasts = fetch_tvspielfilm_broadcasts(tsv_name, date_str)

            for prog in broadcasts:
                esc_title = xml_escape(prog["title"])
                esc_desc = xml_escape(prog["description"]) or "No Program Information available"
                esc_genre = xml_escape(prog["genre"])
                esc_year = xml_escape(prog["year"])
                esc_rating = xml_escape(prog["age_rating"])

                lines.append(
                    f'\t<programme start="{prog["start"]} +0000" '
                    f'stop="{prog["stop"]} +0000" channel="{xml_escape(tvg_id)}">'
                )
                lines.append(f'\t\t<title lang="de">{esc_title}</title>')
                if esc_desc:
                    lines.append(f'\t\t<desc lang="de">{esc_desc}</desc>')
                if esc_genre:
                    lines.append(f'\t\t<category lang="de">{esc_genre}</category>')
                if esc_year:
                    lines.append(f'\t\t<date>{esc_year}</date>')
                if esc_rating:
                    lines.append('\t\t<rating>')
                    lines.append(f'\t\t\t<value>{esc_rating}</value>')
                    lines.append('\t\t</rating>')
                lines.append('\t</programme>')

            time.sleep(REQUEST_DELAY)

    return "\n".join(lines) + "\n"


def main():
    playlist_channels = read_playlist_channels()
    print(f"tv.m3u: {len(playlist_channels)} Sender mit tvg-id")

    # Bestehende guide.xml nur zum Kopieren des Headers lesen
    head, _, tail = read_existing_guide(EXISTING_GUIDE)
    print(f"Bestehende guide.xml: {len(_)} Sender mit EPG")

    additions = build_epg_additions(
        playlist_channels, set(), DAYS_TO_GRAB
    )

    # Kombiniere: head + additions + tail (ohne altes </tv>)
    combined = head + additions + tail + "\n</tv>\n"

    GUIDE_OUT.write_text(combined, encoding="utf-8")
    print(f"Geschrieben: {GUIDE_OUT}")

    with GUIDE_OUT.open("rb") as f_in, gzip.open(GUIDE_GZ_OUT, "wb") as f_out:
        f_out.writelines(f_in)
    print(f"Geschrieben: {GUIDE_GZ_OUT}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""EPG-Grabber via TV Spielfilm API.

Holt Programm-Daten von https://live.tvspielfilm.de für alle Sender
aus der aktuellen tv.m3u und schreibt guide.xml im XMLTV-Format.

Läuft autonom (täglich via GitHub Workflow).
"""

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import requests

REPO = Path(__file__).resolve().parent.parent
PLAYLIST = REPO / "tv.m3u"
GUIDE_OUT = REPO / "guide.xml"
GUIDE_GZ_OUT = REPO / "guide.xml.gz"

TVSPIELFILM_BASE = "https://live.tvspielfilm.de"
TVSPIELFILM_CHANNELS_URL = TVSPIELFILM_BASE + "/api/cms/channels/list"
TVSPIELFILM_BROADCAST_URL = TVSPIELFILM_BASE + "/static/broadcast/list/{channel_id}/{date}"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:120.0) Gecko/20100101 Firefox/120.0",
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "de,en-US;q=0.7,en;q=0.3",
    "Referer": "https://www.tvspielfilm.de/",
}

DAYS_TO_GRAB = 7
LANG = "de"


def slug_name(name: str) -> str:
    n = name.upper()
    n = re.sub(r"[^A-Z0-9]", "", n)
    return n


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


def fetch_tvspielfilm_channels() -> dict[str, dict]:
    """Holt Channel-Liste von TV Spielfilm: {slug: {channelId, name, image}}."""
    try:
        r = requests.get(TVSPIELFILM_CHANNELS_URL, headers=HEADERS, timeout=30)
        r.raise_for_status()
        data = r.json()
    except Exception as exc:
        print(f"TV Spielfilm Channel-Liste konnte nicht geladen werden: {exc}")
        return {}

    channels = {}
    for ch in data:
        channel_id = ch.get("channelId", "")
        name = ch.get("name", "")
        image = ch.get("imageLarge", "")
        if not channel_id or not name:
            continue
        channels[slug_name(name)] = {
            "id": channel_id,
            "name": name,
            "image": image,
        }
    print(f"TV Spielfilm: {len(channels)} Sender geladen")
    return channels


def fetch_broadcasts(channel_id: str, date_str: str) -> list[dict]:
    """Holt Sendungen für einen Sender an einem Tag."""
    url = TVSPIELFILM_BROADCAST_URL.format(channel_id=channel_id, date=date_str)
    try:
        r = requests.get(url, headers=HEADERS, timeout=30)
        if r.status_code != 200:
            return []
        return r.json()
    except Exception:
        return []


def build_guide(playlist_channels: dict[str, str], tvs_channels: dict[str, dict], days: int) -> str:
    now = datetime.now(timezone.utc)
    today = datetime(now.year, now.month, now.day, tzinfo=timezone.utc)

    lines = [
        '<?xml version="1.0" encoding="UTF-8" ?>',
        '<!DOCTYPE tv SYSTEM "xmltv.dtd">',
        f'<!-- created on {now.isoformat()} -->',
        '<tv generator-info-name="tvspielfilm-epg-grabber" generator-info-url="https://github.com/eyMarv/bstv-ultra">',
    ]

    # Zuerst: alle passenden TV Spielfilm Sender als <channel>
    matched_channels: dict[str, dict] = {}
    for tvg_id, pl_name in playlist_channels.items():
        tvs_key = slug_name(pl_name)
        tvs = tvs_channels.get(tvs_key)
        if tvs:
            matched_channels[tvg_id] = tvs

    print(f"TV Spielfilm EPG: {len(matched_channels)} von {len(playlist_channels)} Sendern matchen")

    for tvg_id, tvs in matched_channels.items():
        lines.append(f'\t<channel id="{tvg_id}">')
        lines.append(f'\t\t<display-name lang="{LANG}">{tvs["name"]}</display-name>')
        if tvs["image"]:
            lines.append(f'\t\t<icon src="{tvs["image"]}" />')
        lines.append('\t</channel>')

    # Dann: Programme für jeden Sender und Tag
    for tvg_id, tvs in matched_channels.items():
        channel_id = tvs["id"]
        for i in range(days):
            day = today + timedelta(days=i)
            date_str = day.strftime("%Y-%m-%d")
            broadcasts = fetch_broadcasts(channel_id, date_str)
            for item in broadcasts:
                title = item.get("title") or ""
                if not title:
                    continue

                start_ts = item.get("timestart")
                end_ts = item.get("timeend")
                if not start_ts or not end_ts:
                    continue
                start = datetime.fromtimestamp(int(start_ts), timezone.utc).strftime("%Y%m%d%H%M%S")
                stop = datetime.fromtimestamp(int(end_ts), timezone.utc).strftime("%Y%m%d%H%M%S")

                desc_parts = []
                if item.get("conclusion"):
                    desc_parts.append(item["conclusion"])
                if item.get("preview"):
                    desc_parts.append(item["preview"])
                if item.get("currentTopics"):
                    desc_parts.append(item["currentTopics"])
                if item.get("text"):
                    desc_parts.append(item["text"])
                description = "\n".join(desc_parts) or "No Program Information available"

                country = item.get("country", "")
                picture = ""
                try:
                    picture = item["images"][0]["size4"]
                except (KeyError, IndexError, TypeError):
                    pass
                subtitle = item.get("episodeTitle", "")
                genres = item.get("genre", "")
                date_year = item.get("year", "")
                age_rating = item.get("fsk", item.get("childrenInfo", ""))

                # XML escaping
                esc_title = title.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                esc_desc = description.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                esc_sub = subtitle.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                esc_country = country.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                esc_genre = genres.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                esc_date = str(date_year).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
                esc_rating = str(age_rating).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

                lines.append(
                    f'\t<programme start="{start} +0000" stop="{stop} +0000" channel="{tvg_id}">'
                )
                lines.append(f'\t\t<title lang="{LANG}">{esc_title}</title>')
                if esc_sub:
                    lines.append(f'\t\t<sub-title lang="{LANG}">{esc_sub}</sub-title>')
                if esc_desc:
                    lines.append(f'\t\t<desc lang="{LANG}">{esc_desc}</desc>')
                if esc_country:
                    lines.append(f'\t\t<country>{esc_country}</country>')
                if date_year:
                    lines.append(f'\t\t<date>{esc_date}</date>')
                if esc_genre:
                    lines.append(f'\t\t<category lang="{LANG}">{esc_genre}</category>')
                if picture:
                    lines.append(f'\t\t<icon src="{picture}" />')
                if esc_rating:
                    lines.append('\t\t<rating>')
                    lines.append(f'\t\t\t<value>{esc_rating}</value>')
                    lines.append('\t\t</rating>')
                lines.append('\t</programme>')
            time.sleep(0.1)  # Höflichkeitspause

    lines.append('</tv>')
    return "\n".join(lines) + "\n"


def main():
    playlist_channels = read_playlist_channels()
    print(f"tv.m3u: {len(playlist_channels)} Sender mit tvg-id")

    tvs_channels = fetch_tvspielfilm_channels()
    if not tvs_channels:
        print("TV Spielfilm API nicht erreichbar – EPG-Grabber abgebrochen")
        return

    guide = build_guide(playlist_channels, tvs_channels, DAYS_TO_GRAB)

    GUIDE_OUT.write_text(guide, encoding="utf-8")
    print(f"Geschrieben: {GUIDE_OUT}")

    import gzip
    with GUIDE_OUT.open("rb") as f_in, gzip.open(GUIDE_GZ_OUT, "wb") as f_out:
        f_out.writelines(f_in)
    print(f"Geschrieben: {GUIDE_GZ_OUT}")


if __name__ == "__main__":
    main()

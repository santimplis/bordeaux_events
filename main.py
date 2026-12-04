"""Bot diario: busca eventos de empleo en Burdeos y avisa por Telegram."""
import hashlib
import html
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urljoin

import feedparser
import requests
from bs4 import BeautifulSoup

# ----------------------------- CONFIGURACIÓN -----------------------------

SECTOR = re.compile(
    r"a[ée]ronaut|a[ée]ro\b|spatial|automobile|\bbtp\b|b[âa]timent|travaux publics|"
    r"nucl[ée]aire|industrie|ing[ée]nieur|maintenance|m[ée]canique",
    re.I,
)
EVENT = re.compile(
    r"salon|forum|job.?dating|recrutement|portes? ouvertes?|webinaire|afterwork|"
    r"rencontre|atelier|d[ée]couverte des m[ée]tiers|semaine de l'emploi|conf[ée]rence",
    re.I,
)
LIEU = re.compile(r"bordeaux|gironde|m[ée]rignac|talence|pessac|bruges|nouvelle-aquitaine|\b33\b", re.I)

# Fuente 1: agenda de emploi-bordeaux.fr (todos los eventos son locales).
AGENDA_URL = "https://www.emploi-bordeaux.fr/agenda/"
# Cuando me pases el HTML, pondremos aquí el selector CSS exacto de cada evento,
# p. ej. "article.event a" . Si es None se usa una heurística genérica.
AGENDA_SELECTOR = None

# Fuente 2: feeds RSS (añade los que encuentres; los filtros SECTOR+EVENT+LIEU se aplican).
RSS_FEEDS = [
    # "https://www.aerospace-valley.com/rss.xml",
    # "https://www.bordeaux-metropole.fr/rss",
]

SEEN_FILE = Path("seen.json")
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
}

# ------------------------------- FUENTES ---------------------------------


def fetch_agenda():
    r = requests.get(AGENDA_URL, headers=HEADERS, timeout=30)
    r.raise_for_status()
    soup = BeautifulSoup(r.text, "html.parser")
    items = []

    if AGENDA_SELECTOR:
        nodes = soup.select(AGENDA_SELECTOR)
    else:
        # Heurística: enlaces con texto largo dentro del contenido principal.
        root = soup.find("main") or soup
        nodes = [a for a in root.find_all("a", href=True) if len(a.get_text(strip=True)) > 20]

    for n in nodes:
        a = n if n.name == "a" else n.find("a", href=True)
        if not a:
            continue
        url = urljoin(AGENDA_URL, a["href"])
        if url.rstrip("/") == AGENDA_URL.rstrip("/"):
            continue
        title = " ".join(n.get_text(" ", strip=True).split())[:300]
        items.append({"title": title, "url": url, "source": "emploi-bordeaux.fr", "local": True})
    return items


def fetch_rss():
    items = []
    for feed_url in RSS_FEEDS:
        feed = feedparser.parse(feed_url)
        for e in feed.entries:
            text = f"{e.get('title', '')} {e.get('summary', '')}"
            items.append(
                {
                    "title": e.get("title", "(sin título)"),
                    "url": e.get("link", ""),
                    "source": feed.feed.get("title", feed_url),
                    "text": text,
                    "local": False,
                }
            )
    return items


# ------------------------------- LÓGICA ----------------------------------


def uid(item):
    return hashlib.sha1((item["url"] or item["title"]).encode()).hexdigest()


def relevant(item):
    text = f"{item['title']} {item.get('text', '')}"
    if item.get("local"):
        return True  # fuente ya local: lo mandamos todo, marcando los de tu sector
    return bool(SECTOR.search(text) and EVENT.search(text) and LIEU.search(text))


def telegram(text):
    token, chat = os.environ["TELEGRAM_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    r = requests.post(
        f"https://api.telegram.org/bot{token}/sendMessage",
        json={"chat_id": chat, "text": text, "parse_mode": "HTML", "disable_web_page_preview": True},
        timeout=30,
    )
    r.raise_for_status()


def send_in_chunks(lines, header):
    msg = header
    for line in lines:
        if len(msg) + len(line) > 3800:
            telegram(msg)
            msg = ""
        msg += line
    if msg.strip():
        telegram(msg)


def main():
    seen = set(json.loads(SEEN_FILE.read_text())) if SEEN_FILE.exists() else set()
    items, errors = [], []

    for name, fn in (("agenda", fetch_agenda), ("rss", fetch_rss)):
        try:
            items += fn()
        except Exception as exc:  # no tumbar todo si una fuente falla
            errors.append(f"{name}: {exc}")

    new = []
    for it in items:
        if uid(it) not in seen and relevant(it):
            new.append(it)
            seen.add(uid(it))

    if new:
        lines = []
        for it in new:
            star = "⭐ " if SECTOR.search(f"{it['title']} {it.get('text', '')}") else ""
            lines.append(
                f"{star}<a href=\"{html.escape(it['url'])}\">{html.escape(it['title'])}</a>"
                f"\n<i>{html.escape(it['source'])}</i>\n\n"
            )
        # los de tu sector primero
        lines.sort(key=lambda l: not l.startswith("⭐"))
        send_in_chunks(lines, f"📅 <b>{len(new)} nuevo(s) evento(s) en Burdeos</b>\n\n")

    if errors:
        telegram("⚠️ Fallo en fuentes:\n" + "\n".join(html.escape(e) for e in errors))

    SEEN_FILE.write_text(json.dumps(sorted(seen), indent=0))
    print(f"{len(items)} leídos, {len(new)} nuevos, {len(errors)} errores")
    if errors and not items:
        sys.exit(1)


if __name__ == "__main__":
    main()
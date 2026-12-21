import email.utils
import html
import logging
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path

import feedparser
import requests
from bs4 import BeautifulSoup

# --- Ваши RSS-ленты ---
RSS_FEEDS = [
    "https://3dnews.ru/news/rss",
    "https://www.sports.ru/rss/topnews.xml",
    "https://habr.com/ru/rss/articles/top/monthly/?fl=ru&formats%5B%5D=interview&formats%5B%5D=reportage",
]

OUTPUT_FILE = Path("docs/feed.xml")
MAX_ITEMS = 50
MAX_TEXT_LEN = 1500
HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
}

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
logger = logging.getLogger(__name__)


def clean_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "html.parser")
    for br in soup.find_all(["br", "p"]):
        br.append("\n")
    text = soup.get_text()
    text = html.unescape(text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def _normalize_url(url: str) -> str:
    url = (url or "").strip()
    if url.startswith("//"):
        return "https:" + url
    return url if url.startswith("http") else ""


def extract_image_url(entry: dict, link: str) -> str:
    for enc in entry.get("enclosures", []):
        href = _normalize_url(enc.get("href") or enc.get("url") or "")
        if href and (enc.get("type", "").startswith("image/") or re.search(r"\.(jpe?g|png|webp)", href, re.I)):
            return href

    for media in entry.get("media_content", []) + entry.get("media_thumbnail", []):
        url = _normalize_url(media.get("url", ""))
        if url:
            return url

    html_blocks = [entry.get("summary") or "", entry.get("description") or ""]
    for item in entry.get("content", []):
        if isinstance(item, dict) and item.get("value"):
            html_blocks.append(item["value"])

    for block in html_blocks:
        if "<img" in block:
            soup = BeautifulSoup(block, "html.parser")
            img = soup.find("img", src=True)
            if img:
                url = _normalize_url(img["src"])
                if url:
                    return url

    if link.startswith("http"):
        try:
            resp = requests.get(link, headers=HTTP_HEADERS, timeout=10)
            if resp.ok:
                soup = BeautifulSoup(resp.text, "html.parser")
                og = soup.find("meta", property="og:image")
                if og:
                    url = _normalize_url(og.get("content", ""))
                    if url:
                        return url
        except Exception as exc:
            logger.debug("Не удалось получить og:image для %s: %s", link, exc)

    return ""


def get_timestamp(entry: dict) -> float:
    parsed_time = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed_time:
        return time.mktime(parsed_time)
    return time.time()


def guess_mime_type(url: str) -> str:
    lower = url.lower()
    if ".png" in lower:
        return "image/png"
    if ".webp" in lower:
        return "image/webp"
    return "image/jpeg"


def build_rss_xml(items: list[dict]) -> bytes:
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = "Сигнал News — Объединённая RSS-лента"
    ET.SubElement(channel, "link").text = "https://vk.com/club244037071"
    ET.SubElement(channel, "description").text = "Автоматическая лента из 3DNews, Sports.ru и Habr"
    ET.SubElement(channel, "language").text = "ru"
    ET.SubElement(channel, "lastBuildDate").text = email.utils.formatdate(time.time(), usegmt=True)

    for item_data in items:
        item = ET.SubElement(channel, "item")
        ET.SubElement(item, "title").text = item_data["title"]
        ET.SubElement(item, "link").text = item_data["link"]
        ET.SubElement(item, "guid", isPermaLink="false").text = item_data["guid"]
        ET.SubElement(item, "pubDate").text = email.utils.formatdate(item_data["timestamp"], usegmt=True)
        ET.SubElement(item, "description").text = item_data["description"]

        if item_data["image_url"]:
            ET.SubElement(
                item,
                "enclosure",
                url=item_data["image_url"],
                type=guess_mime_type(item_data["image_url"]),
                length="0",
            )

    return ET.tostring(rss, encoding="utf-8", xml_declaration=True)


def main() -> None:
    collected: list[dict] = []
    seen_links: set[str] = set()

    for feed_url in RSS_FEEDS:
        logger.info("Чтение ленты: %s", feed_url)
        parsed = feedparser.parse(feed_url)
        if parsed.bozo and not parsed.entries:
            logger.warning("Не удалось прочитать %s: %s", feed_url, parsed.bozo_exception)
            continue

        for entry in parsed.entries[:20]:
            link = (entry.get("link") or "").strip()
            guid = (entry.get("id") or link).strip()
            if not link or link in seen_links:
                continue
            seen_links.add(link)

            title = clean_html(entry.get("title", ""))
            raw_summary = entry.get("summary") or entry.get("description") or ""
            summary = clean_html(raw_summary)
            if len(summary) > MAX_TEXT_LEN:
                summary = summary[:MAX_TEXT_LEN].rsplit(" ", 1)[0] + "..."

            image_url = extract_image_url(entry, link)
            collected.append(
                {
                    "title": title or "Новость",
                    "link": link,
                    "guid": guid,
                    "description": summary,
                    "image_url": image_url,
                    "timestamp": get_timestamp(entry),
                }
            )

    collected.sort(key=lambda x: x["timestamp"], reverse=True)
    top_items = collected[:MAX_ITEMS]

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_bytes(build_rss_xml(top_items))
    logger.info("Готово! Записано %d новостей в %s", len(top_items), OUTPUT_FILE)


if __name__ == "__main__":
    main()

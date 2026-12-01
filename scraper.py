
import json
import hashlib
import re
import time
from pathlib import Path
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor, as_completed
from email.utils import format_datetime
from urllib.parse import urljoin, urlparse
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

BASE = "https://biletinial.com"
CURRENT_URL = BASE + "/tr-tr/sinema/"
DOCS = Path("docs")
STATE_FILE = DOCS / "state.json"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; PersonalFilmRSS/1.0)"
}

NS = "http://search.yahoo.com/mrss/"
ET.register_namespace("media", NS)


def get_soup(url):
    response = requests.get(
        url, headers=HEADERS, timeout=30
    )
    response.raise_for_status()
    return BeautifulSoup(response.text, "html.parser")


def get_image(element):
    if not element:
        return ""

    for attr in ("data-src", "data-original", "src"):
        value = element.get(attr)
        if value and not value.startswith("data:"):
            return urljoin(BASE, value)

    srcset = element.get("srcset")
    if srcset:
        return urljoin(BASE, srcset.split(",")[0].strip().split()[0])

    return ""


def find_upcoming_url(soup):
    for a in soup.find_all("a", href=True):
        text = a.get_text(" ", strip=True).lower()

        if "filmleri keşfet" in text or "yakında vizyona" in text:
            return urljoin(BASE, a["href"])

    return None


def extract_movies(soup, category):
    results = {}

    for heading in soup.find_all(["h2", "h3", "h4"]):
        title = heading.get_text(" ", strip=True)

        if not title:
            continue

        link = heading.find_parent("a")

        if not link:
            link = heading.find("a")

        if not link or not link.get("href"):
            continue

        url = urljoin(BASE, link["href"])

        if urlparse(url).netloc not in (
            "biletinial.com", "www.biletinial.com"
        ):
            continue

        if url.rstrip("/") == CURRENT_URL.rstrip("/"):
            continue

        if url in results:
            continue

        image = ""
        node = heading

        for _ in range(5):
            if node is None:
                break

            img = node.find("img")
            if img:
                image = get_image(img)
                if image:
                    break

            node = node.parent

        results[url] = {
            "title": title,
            "url": url,
            "image": image,
            "category": category,
            "description": ""
        }

    return results


def get_details(movie):
    try:
        soup = get_soup(movie["url"])

        description = ""
        image = movie["image"]

        for attr in ("og:description", "description"):
            meta = soup.find("meta", attrs={"property": attr})
            if not meta:
                meta = soup.find("meta", attrs={"name": attr})

            if meta and meta.get("content"):
                description = meta["content"].strip()
                if description:
                    break

        og_image = soup.find(
            "meta", attrs={"property": "og:image"}
        )

        if og_image and og_image.get("content"):
            image = urljoin(movie["url"], og_image["content"])

        return {
            **movie,
            "description": description,
            "image": image
        }

    except Exception as error:
        print("Detay alınamadı:", movie["title"], error)
        return movie


def load_state():
    if STATE_FILE.exists():
        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass

    return {}


def main():
    DOCS.mkdir(exist_ok=True)

    print("Biletinial taranıyor...")

    soup = get_soup(CURRENT_URL)

    movies = extract_movies(soup, "Vizyondaki Film")

    upcoming_url = find_upcoming_url(soup)

    if upcoming_url:
        print("Yakında filmler:", upcoming_url)

        try:
            upcoming_soup = get_soup(upcoming_url)
            upcoming = extract_movies(
                upcoming_soup,
                "Yakında Vizyona Girecek"
            )
            movies.update(upcoming)

        except Exception as error:
            print("Yakında filmler alınamadı:", error)
    else:
        print("Yakında filmler bağlantısı bulunamadı.")

    if not movies:
        raise RuntimeError(
            "Hiç film bulunamadı. Eski RSS verileri korunuyor."
        )

    print("Bulunan film:", len(movies))

    # Film detaylarını sınırlı eşzamanlılıkla al
    detailed = {}

    with ThreadPoolExecutor(max_workers=4) as executor:
        futures = {
            executor.submit(get_details, movie): url
            for url, movie in movies.items()
        }

        for future in as_completed(futures):
            movie = future.result()
            detailed[movie["url"]] = movie

    state = load_state()
    now = datetime.now(timezone.utc)

    for url, movie in detailed.items():
        guid = hashlib.sha256(
            url.encode("utf-8")
        ).hexdigest()

        if guid not in state:
            state[guid] = {
                "first_seen": format_datetime(now)
            }

        movie["guid"] = guid
        movie["pubDate"] = state[guid]["first_seen"]

    # RSS oluştur
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = "Biletinial Film RSS"
    ET.SubElement(channel, "link").text = CURRENT_URL
    ET.SubElement(channel, "description").text = (
        "Biletinial vizyondaki ve yakında vizyona girecek filmler"
    )
    ET.SubElement(channel, "language").text = "tr-TR"
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(now)

    for movie in sorted(
        detailed.values(),
        key=lambda item: item["pubDate"],
        reverse=True
    ):
        item = ET.SubElement(channel, "item")

        ET.SubElement(item, "title").text = movie["title"]
        ET.SubElement(item, "link").text = movie["url"]
        ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = (
            movie["guid"]
        )
        ET.SubElement(item, "pubDate").text = movie["pubDate"]

        ET.SubElement(item, "category").text = movie["category"]

        description = movie["description"] or (
            "Film detaylarını Biletinial sayfasında inceleyebilirsiniz."
        )

        ET.SubElement(item, "description").text = description

        if movie["image"]:
            ET.SubElement(
                item, f"{{{NS}}}thumbnail",
                {"url": movie["image"]}
            )

    tree = ET.ElementTree(rss)
    tree.write(
        DOCS / "feed.xml",
        encoding="utf-8",
        xml_declaration=True
    )

    # JSON oluştur
    (DOCS / "films.json").write_text(
        json.dumps(
            list(detailed.values()),
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    STATE_FILE.write_text(
        json.dumps(state, ensure_ascii=False, indent=2),
        encoding="utf-8"
    )

    print("RSS başarıyla oluşturuldu.")
    print("Film sayısı:", len(detailed))


if __name__ == "__main__":
    main()

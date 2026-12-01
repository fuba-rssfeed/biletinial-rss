
import re
import json
import hashlib
import unicodedata
from pathlib import Path
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from email.utils import format_datetime
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup


# --------------------------------------------------
# AYARLAR
# --------------------------------------------------

DOCS = Path("docs")
DOCS.mkdir(exist_ok=True)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 Chrome/131.0 Safari/537.36"
    ),
    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8"
}

BOX_OFFICE_URLS = [
    "https://boxofficeturkiye.com/seanslar/sehir/istanbul-avrupa",
    "https://boxofficeturkiye.com/seanslar/sehir/istanbul-asya",
]

BILETINIAL_URL = "https://biletinial.com/tr-tr/sinema/istanbul"

BASE_URL = "https://fuba-rssfeed.github.io/biletinial-rss/"

# İstanbul'da takip etmek istediğimiz salonlar.
# Yeni salon eklemek için buraya isim ekleyebilirsin.
SALONLAR = [
    "atlas 1948",
    "beyoğlu majestik",
    "majestik",
    "kadıköy sineması",
    "akm yeşilçam",
    "yeşilçam",
    "caddebostan ckm",
    "ing cinecity etiler",
    "cinecity etiler",
    "üsküdar nevçarşı",
    "nevçarşı",
    "alkazar",
    "ibb beyoğlu sineması",
    "sinematek",
    "paribu cineverse akasya",
    "akasya",
    "paribu cineverse emaar",
    "emaar",
    "paribu cineverse zorlu",
    "zorlu",
    "cinematica metropol",
    "metropol istanbul",
    "babylon",
]

TIME_PATTERN = re.compile(
    r"(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)"
)

MONTHS = {
    "oca": 1, "şub": 2, "mar": 3, "nis": 4,
    "may": 5, "haz": 6, "tem": 7, "ağu": 8,
    "eyl": 9, "eki": 10, "kas": 11, "ara": 12
}


# --------------------------------------------------
# YARDIMCI FONKSİYONLAR
# --------------------------------------------------

def normalize(text):
    text = unicodedata.normalize("NFKD", text.lower())
    text = "".join(
        c for c in text if not unicodedata.combining(c)
    )
    text = text.replace("ı", "i")
    return re.sub(r"\s+", " ", text).strip()


def get_soup(url):
    response = requests.get(
        url,
        headers=HEADERS,
        timeout=40
    )
    response.raise_for_status()
    return BeautifulSoup(response.text, "html.parser")


def get_selected_date(soup):
    """
    Sayfada seçili tarih bulunabiliyorsa kullanır.
    Bulunamazsa bugünün tarihini kullanır.
    """
    today = datetime.now(
        ZoneInfo("Europe/Istanbul")
    ).date()

    for element in soup.select(
        ".active, .selected, [aria-selected='true']"
    ):
        text = element.get_text(" ", strip=True).lower()

        match = re.search(
            r"(\d{1,2})\s+([a-zçğıöşü]{3})",
            text
        )

        if match:
            day = int(match.group(1))
            month = MONTHS.get(match.group(2)[:3])

            if month:
                year = today.year

                if month < today.month - 6:
                    year += 1

                try:
                    return today.replace(
                        year=year,
                        month=month,
                        day=day
                    ).isoformat()
                except ValueError:
                    pass

    return today.isoformat()


def is_target_venue(name):
    normalized = normalize(name)

    return any(
        normalize(salon) in normalized
        for salon in SALONLAR
    )


# --------------------------------------------------
# BILETINIAL FILM LINKLERI
# --------------------------------------------------

def get_biletinial_movies():
    movies = {}

    try:
        soup = get_soup(BILETINIAL_URL)

        for heading in soup.find_all(
            ["h2", "h3", "h4"]
        ):
            link = heading.find("a")

            if not link or not link.get("href"):
                continue

            title = link.get_text(" ", strip=True)

            if not title:
                continue

            url = urljoin(
                BILETINIAL_URL,
                link["href"]
            )

            image = ""

            card = heading.parent

            for _ in range(4):
                if card is None:
                    break

                img = card.find("img")

                if img:
                    image = (
                        img.get("data-src")
                        or img.get("src")
                        or ""
                    )

                    if image:
                        image = urljoin(url, image)
                        break

                card = card.parent

            movies[normalize(title)] = {
                "title": title,
                "url": url,
                "image": image
            }

        print(
            "Biletinial film bağlantısı:",
            len(movies)
        )

    except Exception as error:
        print("Biletinial bağlantı hatası:", error)

    return movies


# --------------------------------------------------
# BOX OFFICE SEANS VERİLERİ
# --------------------------------------------------

def scrape_boxoffice():
    showings = []

    for page_url in BOX_OFFICE_URLS:
        print("Seans sayfası:", page_url)

        try:
            soup = get_soup(page_url)
            selected_date = get_selected_date(soup)

            current_venue = ""

            headings = soup.find_all("h3")

            for heading in headings:

                link = heading.find("a", href=True)

                # Bağlantısız H3: salon başlığı
                if not link:
                    possible_venue = heading.get_text(
                        " ", strip=True
                    )

                    if possible_venue:
                        current_venue = possible_venue

                    continue

                # Film başlığı
                if not current_venue:
                    continue

                if not is_target_venue(current_venue):
                    continue

                title = link.get_text(
                    " ", strip=True
                )

                if not title:
                    continue

                film_url = urljoin(
                    page_url,
                    link["href"]
                )

                # Sonraki H3 başlığına kadar film bilgilerini al.
                parts = []
                node = heading.next_elements

                for element in node:
                    if (
                        getattr(element, "name", None)
                        == "h3"
                    ):
                        break

                    if isinstance(element, str):
                        value = element.strip()

                        if value:
                            parts.append(value)

                detail_text = " ".join(parts)

                times = sorted(
                    set(TIME_PATTERN.findall(detail_text))
                )

                # Gerçek saat yoksa kayıt oluşturma.
                if not times:
                    continue

                showings.append({
                    "title": title,
                    "venue": current_venue,
                    "date": selected_date,
                    "times": times,
                    "boxoffice_url": film_url,
                    "source": "Box Office Türkiye",
                    "detail": detail_text
                })

        except Exception as error:
            print(
                "Box Office sayfası okunamadı:",
                page_url,
                error
            )

    return showings


# --------------------------------------------------
# RSS OLUŞTURMA
# --------------------------------------------------

def make_guid(text):
    return hashlib.sha256(
        text.encode("utf-8")
    ).hexdigest()


def write_feed(filename, title, description, items):
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = title
    ET.SubElement(channel, "link").text = BASE_URL
    ET.SubElement(channel, "description").text = description
    ET.SubElement(channel, "language").text = "tr-TR"

    now = datetime.now(timezone.utc)

    ET.SubElement(channel, "lastBuildDate").text = (
        format_datetime(now)
    )

    for data in items:
        item = ET.SubElement(channel, "item")

        ET.SubElement(item, "title").text = data["rss_title"]

        ET.SubElement(item, "link").text = (
            data.get("ticket_url")
            or data["boxoffice_url"]
        )

        ET.SubElement(
            item,
            "guid",
            {"isPermaLink": "false"}
        ).text = data["guid"]

        ET.SubElement(item, "pubDate").text = (
            format_datetime(now)
        )

        ET.SubElement(item, "category").text = data["venue"]

        description = (
            f"Film: {data['title']}\n"
            f"Salon: {data['venue']}\n"
            f"Tarih: {data['date']}\n"
        )

        if data.get("times"):
            description += (
                "Seanslar: "
                + ", ".join(data["times"])
                + "\n"
            )

        image = data.get("image", "")

if image and not image.lower().split("?")[0].endswith(".svg"):
    description += (
        "Afiş: " + image + "\n"
    )
            )

        description += (
            "Kaynak: Box Office Türkiye\n"
        )

        ET.SubElement(item, "description").text = description

        if image and not image.lower().split("?")[0].endswith(".svg"):
    if image.lower().split("?")[0].endswith((".jpg", ".jpeg", ".png", ".webp")):
        ET.SubElement(
            item,
            "enclosure",
            {
                "url": image,
                "type": "image/jpeg"
            }
        )

    ET.ElementTree(rss).write(
        DOCS / filename,
        encoding="utf-8",
        xml_declaration=True
    )

    print(filename, "oluşturuldu:", len(items))


# --------------------------------------------------
# ANA PROGRAM
# --------------------------------------------------

def main():
    print("İstanbul sinema RSS sistemi başlıyor.")

    biletinial_movies = get_biletinial_movies()
    showings = scrape_boxoffice()

    if not showings:
        raise RuntimeError(
            "Hiç seans bulunamadı. "
            "Eski RSS dosyaları korunuyor."
        )

    enriched = []

    for showing in showings:
        film = biletinial_movies.get(
            normalize(showing["title"]),
            {}
        )

        showing["ticket_url"] = film.get("url", "")
        showing["image"] = film.get("image", "")

        enriched.append(showing)

    # A: Her seans ayrı kayıt
    session_items = []

    for showing in enriched:
        for clock in showing["times"]:

            unique = (
                showing["venue"]
                + "|"
                + showing["title"]
                + "|"
                + showing["date"]
                + "|"
                + clock
            )

            session_items.append({
                **showing,
                "rss_title": (
                    showing["venue"]
                    + " — "
                    + showing["title"]
                    + " — "
                    + clock
                ),
                "times": [clock],
                "guid": make_guid(unique)
            })

    session_items.sort(
        key=lambda x: (
            x["date"],
            x["times"][0],
            x["venue"]
        )
    )

    # B: Film + salon başına tek kayıt
    grouped = {}

    for showing in enriched:
        key = (
            normalize(showing["venue"]),
            normalize(showing["title"]),
            showing["date"]
        )

        if key not in grouped:
            grouped[key] = {
                **showing,
                "times": []
            }

        grouped[key]["times"].extend(
            showing["times"]
        )

    film_items = []

    for key, showing in grouped.items():
        showing["times"] = sorted(
            set(showing["times"])
        )

        showing["rss_title"] = (
            showing["venue"]
            + " — "
            + showing["title"]
        )

        showing["guid"] = make_guid(
            "|".join(key)
        )

        film_items.append(showing)

    film_items.sort(
        key=lambda x: (
            x["date"],
            x["venue"],
            x["title"]
        )
    )

    # Birleşik akış
    write_feed(
        "feed.xml",
        "İstanbul Bağımsız Sinema",
        "İstanbul salonlarındaki tüm takip edilen seanslar",
        session_items
    )

    write_feed(
        "seanslar.xml",
        "İstanbul Sinema - Seans Bazlı",
        "Her seans ayrı RSS kaydı",
        session_items
    )

    write_feed(
        "filmler.xml",
        "İstanbul Sinema - Film Bazlı",
        "Her film ve salon için tek RSS kaydı",
        film_items
    )

    # Kaynak doğrulaması yapılana kadar yanlış
    # dağıtım etiketi vermemek için boş akışlar.
    write_feed(
        "baskasinema.xml",
        "Başka Sinema İstanbul",
        "Doğrulanmış Başka Sinema gösterimleri",
        []
    )

    write_feed(
        "mubi-dagitim.xml",
        "MUBI Dağıtım İstanbul",
        "Doğrulanmış MUBI dağıtımlı film gösterimleri",
        []
    )

    write_feed(
        "mubi-ozel.xml",
        "MUBI Özel Gösterimler",
        "Doğrulanmış MUBI özel gösterimleri",
        []
    )

    # JSON
    (DOCS / "films.json").write_text(
        json.dumps(
            enriched,
            ensure_ascii=False,
            indent=2
        ),
        encoding="utf-8"
    )

    print("--------------------------------")
    print("Toplam salon/film kaydı:", len(enriched))
    print("Toplam ayrı seans:", len(session_items))
    print("Toplam film/salon kaydı:", len(film_items))
    print("RSS dosyaları hazır.")
    print("--------------------------------")


if __name__ == "__main__":
    main()

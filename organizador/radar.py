"""Public RSS headlines and local artist matching. Requests only go to these feed URLs."""
import datetime as dt
import functools
import html
import http.client
import os
import re
import tempfile
import time
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
import json
from concurrent.futures import ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

from .online import UA
from .pipeline import APP_DIR, _read_json

FEEDS = {"Mixmag": "https://mixmag.net/rss.xml", "DJ Mag": "https://djmag.com/rss.xml",
         "Rádio Oxigénio": "https://www.oxigenio.fm/feed/", "Digital DJ Tips": "https://www.digitaldjtips.com/feed/"}
INTERVAL = 15 * 60
CACHE = os.path.join(APP_DIR, "radar.json")
PORTUGAL = {"portugal", "lisboa", "lisbon", "porto", "braga", "algarve", "coimbra", "portugues",
            "portuguesa", "portuguese", "faro", "madeira", "acores", "aveiro", "guimaraes", "caparica", "leiria",
            "evora", "viseu", "setubal", "braganca", "santarem", "portalegre", "funchal"}
CITY_ALIASES = {"oporto": "porto", "lisbon": "lisboa"}


def words(text):
    plain = unicodedata.normalize("NFKD", text.casefold())
    return " ".join(re.findall(r"[^\W_]+", "".join(c for c in plain if not unicodedata.combining(c))))


def plain_text(text):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", text or "")).split())


def teaser(text):
    """The feed's own summary, without the "read more" sentence that some sites add to the end."""
    text = re.sub(r"\s*(?:Continue reading\s*(?:\.{3}|…)?|O conteúdo .+ aparece primeiro em .+|The post .+ appeared first on .+)$",
                  "", text)
    return re.sub(r"\s*\[(?:…|\.{3})\]$", "…", text)[:300]


def in_portugal(text, city=""):
    """Match normalized news text and city names, including English names from international feeds."""
    location = re.sub(r"\bporto alegre\b", " ", text)
    tokens = [CITY_ALIASES.get(word, word) for word in location.split()]
    if city:
        city = CITY_ALIASES.get(city, city)
        return f" {city} " in f" {' '.join(tokens)} "
    return not PORTUGAL.isdisjoint(tokens)


def parse_feed(data, source):
    root = ET.fromstring(data)
    if root.find("channel") is None:
        raise ValueError("RSS")
    articles = []
    for item in root.findall("channel/item")[:100]:
        title = plain_text(item.findtext("title"))
        url = (item.findtext("link") or "").strip()
        try:
            parts = urlsplit(url)
        except ValueError:  # one malformed link must not lose the whole feed
            continue
        if not title or parts.scheme not in ("http", "https") or not parts.hostname:
            continue
        date = item.findtext("pubDate") or item.findtext("{http://purl.org/dc/elements/1.1/}date") or ""
        try:
            published = parsedate_to_datetime(date)
        except (ValueError, TypeError, OverflowError):
            try:
                published = dt.datetime.fromisoformat(date)
            except ValueError:
                published = None
        timestamp = 0
        if published:
            if published.tzinfo is None:
                published = published.replace(tzinfo=dt.timezone.utc)
            seconds = (published - dt.datetime(1970, 1, 1, tzinfo=dt.timezone.utc)).total_seconds()
            if 0 < seconds < 4102444800:
                timestamp = int(seconds)
        description = plain_text(item.findtext("description"))
        summary = description[:1000]
        keywords = " ".join(c.text or "" for c in item.findall("category"))
        text = words(" ".join((title, summary, keywords)))
        tokens = set(re.sub(r"\btech house\b", " ", text).split())  # a music genre, not technology
        groups = []
        if in_portugal(text):
            groups.append("portugal")
        if source == "Digital DJ Tips" or tokens.intersection({
                "firmware", "rekordbox", "serato", "traktor", "cdj", "controller", "controlador", "mixer",
                "headphones", "software", "hardware", "equipment", "tech", "synth", "alphatheta"}):
            groups.append("tech")
        if tokens.intersection({"album", "ep", "remix", "remixes", "set", "sets", "mix", "mixtape", "release",
                                "releases", "single", "lancamento", "lanca", "disco", "tracks", "faixa"}):
            groups.append("music")
        articles.append(dict(title=title, url=url, source=source, date=timestamp, text=text, groups=groups,
                             summary=teaser(description), body=summary))
    return articles


def fetch_feed(source):
    req = urllib.request.Request(FEEDS[source], headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml"})
    with urllib.request.urlopen(req, timeout=10) as response:
        data = response.read(5_000_001)
    if len(data) > 5_000_000:
        raise ValueError("RSS size")
    return parse_feed(data, source)


def cached_news():
    cache = _read_json(CACHE, {})
    clean = {}
    for source, batch in cache.items() if isinstance(cache, dict) else ():
        if (source not in FEEDS or not isinstance(batch, dict) or not isinstance(batch.get("updated"), (int, float))
                or not 0 < batch["updated"] < 4102444800 or not isinstance(batch.get("articles"), list)):
            continue
        articles = [a for a in batch["articles"] if isinstance(a, dict) and a.get("source") == source
                    and all(isinstance(a.get(k), str) for k in ("url", "title", "text"))
                    and a["url"].startswith(("https://", "http://")) and isinstance(a.get("groups"), list)
                    and all(isinstance(a.get(k, ""), str) for k in ("summary", "body"))  # absent in older caches
                    and isinstance(a.get("date"), int) and 0 <= a["date"] < 4102444800]
        clean[source] = {"updated": batch["updated"], "articles": articles}
    return clean


def refresh_news():
    cache, failed = cached_news(), []
    with ThreadPoolExecutor(max_workers=len(FEEDS)) as pool:
        futures = {s: pool.submit(fetch_feed, s) for s in FEEDS}
        for source, future in futures.items():
            try:
                articles = future.result()
                if articles:
                    cache[source] = {"updated": time.time(), "articles": articles}
                else:
                    failed.append(source)
            except (OSError, ValueError, ET.ParseError, EOFError, http.client.HTTPException, OverflowError):
                failed.append(source)
    if len(failed) < len(FEEDS):
        os.makedirs(APP_DIR, exist_ok=True)
        with tempfile.NamedTemporaryFile("w", dir=APP_DIR, encoding="utf-8", delete=False) as f:
            tmp = f.name
            try:
                json.dump(cache, f, ensure_ascii=False)
            except BaseException:
                f.close()
                os.unlink(tmp)
                raise
        try:
            os.replace(tmp, CACHE)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    return cache, failed


def artist_index(tracks):
    index = {}
    for track in tracks:
        for credit in track.artists or (track.artist,):
            parts = re.split(r"\s+(?:feat\.?|ft\.?|featuring|b2b|x|vs\.?|&|/)\s+|[;,]", credit, flags=re.I)
            for name in {credit, *parts}:
                key = words(name)
                if key:
                    index.setdefault(key, set()).add(track.path)
    return index


@functools.lru_cache(maxsize=2048)
def _written(text):
    """[(word, starts like a name, follows the previous word with nothing but a space or hyphen)]."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    out, end = [], None
    for m in re.finditer(r"[^\W_]+", plain):
        out.append((m.group().casefold(), not m.group()[0].islower(), end is not None and not plain[end:m.start()].strip(" -")))
        end = m.end()
    return out


def _parts(article):
    return article["title"], article.get("body") or article.get("summary", "")


def common_words(articles):
    """Words the news themselves write in lower case: 'and', 'first', 'off'... are also names of artists."""
    return {word for a in articles for part in _parts(a) for word, name, _ in _written(part) if not name}


def artists_in(article, names, lengths, common):
    """The artists of the library an article is about. They must be written as names: an artist called 'And' or 'Front'
    is not in every headline with that word, nor is 'James' in one about James Blake."""
    found = set()
    for part in _parts(article):
        tokens = _written(part)
        titled = sum(name for _, name, _ in tokens) > .7 * len(tokens)  # Every Word Of The Headline Like This
        taken = 0  # end of the last match: the longest name at each place counts, not the ones inside it
        for i in range(len(tokens)):
            for n in sorted(lengths, reverse=True):
                here = tokens[i:i + n]
                if len(here) < n or i + n <= taken or (phrase := " ".join(w for w, _, _ in here)) not in names:
                    continue
                if n == 1:
                    word, name, joined = here[0]
                    # 'New York' and 'Joy Orbison' are not York nor Orbison; 'Watch Fisher' may only open the sentence
                    before = (joined and tokens[i - 1][1] and tokens[i - 1][0] not in ("the", "dj", "mc")
                              and (tokens[i - 1][0] not in common or tokens[i - 1][2]))
                    after = i + 1 < len(tokens) and tokens[i + 1][2] and tokens[i + 1][1]
                    ok = (name and len(word) > 1 and not word.isdigit() and word not in common
                          and (titled or not (before or after)))
                else:
                    own = [name for w, name, _ in here if w not in common]
                    ok = bool(own) and all(own) or not titled and all(name for _, name, _ in here)
                if ok:
                    found.add(phrase)
                    taken = i + n
                    break
    return found


def mentions(text, names, lengths):
    """The phrases of a normalized text that are in names, whatever they mean: for names the user typed."""
    tokens = text.split()
    return {phrase for length in lengths for i in range(len(tokens) - length + 1)
            if (phrase := " ".join(tokens[i:i + length])) in names}

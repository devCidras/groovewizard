"""Genre lookup online: Discogs (styles per track), MusicBrainz and Last.fm (tags per artist). Cached in JSON."""
import http.client
import json
import os
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .i18n import t
from .regras import ONLINE_RULES
from .tags import _VERSION_END, _plain, norm, without_guests

UA = f"GrooveWizard/{__version__} (+https://github.com/devCidras/groovewizard)"

LASTFM_NEEDS_PRO = 33  # Last.fm error: since December 2026 only the keys of paid Pro accounts may ask for genres


def check_key(service, key, timeout=15):
    """-> ("ok", detail) | ("invalid", "") | ("pro", "") | ("offline", error). One small request, nothing is cached."""
    key = (key or "").strip()
    if not key:
        return "invalid", ""
    if service == "discogs":
        req = urllib.request.Request("https://api.discogs.com/oauth/identity",
                                     headers={"User-Agent": UA, "Authorization": f"Discogs token={key}"})
    else:
        q = urllib.parse.urlencode({"method": "artist.getinfo", "artist": "Daft Punk", "api_key": key, "format": "json"})
        req = urllib.request.Request("https://ws.audioscrobbler.com/2.0/?" + q, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        refused = e.code in (401, 403)  # Discogs: bad token; Last.fm answers 403 for an invalid key
        try:
            data = json.load(e) if service == "lastfm" and e.code < 429 else None  # Last.fm explains it in the body
        except Exception:
            data = None
        if not isinstance(data, dict) or not data.get("error"):  # busy / server error: we don't know if the key is good
            return ("invalid", "") if refused else ("offline", f"HTTP {e.code}")
    except (OSError, http.client.HTTPException, ValueError) as e:
        return "offline", str(getattr(e, "reason", e))
    if not isinstance(data, dict):
        return "offline", "unexpected response"
    if service == "lastfm" and data.get("error"):
        detail = data.get("message", "")
        if data["error"] == LASTFM_NEEDS_PRO:
            return "pro", ""
        return ("invalid", "") if data["error"] in (10, 26) else ("offline", detail if isinstance(detail, str) else "")
    username = data.get("username", "")
    return "ok", username if service == "discogs" and isinstance(username, str) else ""


def folder_for(tag):
    """Online tag -> (folder, priority) or (None, None). 'electronic' is too generic to mean anything."""
    import re
    if not isinstance(tag, str):
        return None, None
    n = tag.lower()
    if "electronic" in n or re.search(r"\b(?:acid[\s_-]+(?:jazz|rock)|driving[\s_-]+(?:rock|pop)|disco[\s_-]+polo)\b", n):
        return None, None
    for i, (k, g) in enumerate(ONLINE_RULES):
        pat = r"(?<!\w)" + r"[\s_-]+".join(re.escape(x) for x in k.split()) + r"(?!\w)"
        if re.search(pat, n):
            return g, i
    return None, None


def pick(tag_counts):
    """[(tag, count)] -> (count, priority, folder, tag) of the best mapped tag, or None."""
    best = None
    for row in tag_counts if isinstance(tag_counts, list) else []:
        if not isinstance(row, (list, tuple)) or len(row) != 2:
            continue
        name, cnt = row
        if not isinstance(name, str) or not isinstance(cnt, (int, float)):
            continue
        g, prio = folder_for(name)
        if g and (best is None or (cnt, -prio) > (best[0], -best[1])):
            best = (cnt, prio, g, name)
    return best


class Cached:
    """JSON cache + minimum interval between requests + retry on 429/5xx."""

    RETRY_AFTER = 60 * 86400  # seconds: a track that wasn't there may be out by now (promos), so it is asked for again
    busy_retries = 0  # extra tries, 1 second apart, for a server that is often busy (503)

    def __init__(self, path, interval, cancel=None):
        self.path, self.interval, self.last = path, interval, 0.0
        self.cancel = cancel or threading.Event()
        try:
            with open(path, encoding="utf-8") as fh:
                self.cache = json.load(fh)
        except (OSError, ValueError):  # missing or damaged: start empty
            self.cache = {}
        if not isinstance(self.cache, dict):
            self.cache = {}
        self.disabled = False
        self.problem = ""
        self.busy_items = self.unanswered = 0  # items given up on because the server was busy: in a row / in total

    def known(self, key, kind):
        """The cached answer, or None to ask. "Nothing found" is kept as the time of the search, and expires; the ones
        without a time are from versions up to 1.11.4, which missed many tracks."""
        value = self.cache.get(key)
        if isinstance(value, kind) and value:
            return value
        if isinstance(value, (int, float)) and 0 <= time.time() - value < self.RETRY_AFTER:
            return kind()
        return None

    def remember(self, key, value):
        self.cache[key] = value or int(time.time())
        return value

    def refused(self, answer):
        """True if the service says this key can't be used: the source stays off for the rest of the run."""
        return False

    def fetch(self, url, headers):
        if self.disabled:
            return None
        last_error, waits = "offline", [0, *[1] * self.busy_retries, 2, 10]
        while waits:
            delay = max(waits.pop(0), self.interval - (time.time() - self.last))
            if self.cancel.wait(delay):
                return None
            self.last = time.time()
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                    data = json.load(r)
                if not isinstance(data, dict):
                    self.disabled, self.problem = True, "unexpected JSON"
                    return None
                if data.get("error"):  # Deezer quota / Last.fm bad key, with a 200
                    self.refused(data)
                    return None
                self.busy_items = 0
                return data
            except urllib.error.HTTPError as e:
                last_error = f"HTTP {e.code}"
                if self.refused(e):
                    return None
                if e.code in (400, 404):
                    return {}  # this item cannot be found
                if e.code not in (408, 429, 500, 502, 503, 504):
                    self.disabled, self.problem = True, last_error
                    return None  # e.g. a bad key: tried again next time
                if e.code == 503:
                    continue
            except (OSError, http.client.HTTPException, ValueError) as e:  # dropped connection, bad data, timeout
                last_error = str(getattr(e, "reason", e)) or type(e).__name__
            waits = [w for w in waits if w > 1]  # the 1-second tries are only for a busy server
        self.busy_items += 1
        if self.busy_retries and last_error == "HTTP 503" and self.busy_items < 3:
            self.unanswered += 1
            self.problem = t("err.source_busy", n=self.unanswered)
            return None  # only this item is skipped: the server may answer the next one
        self.disabled, self.problem = True, last_error
        return None  # failed: not cached, retried next run

    def save(self):
        """Best effort: a cache that can't be written (disk full) only means asking again next time."""
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(self.cache, fh, ensure_ascii=False)
            os.replace(tmp, self.path)
        except OSError:
            pass


class Discogs(Cached):
    def __init__(self, data_dir, token, cancel=None):
        super().__init__(os.path.join(data_dir, "cache_discogs.json"), 1.05, cancel)  # 60 req/min with token
        self.h = {"User-Agent": UA, "Authorization": f"Discogs token={token}"}

    def tags(self, artist, title):
        artist = _main_name(artist)
        k = f"styles | {artist} | {title}".lower()  # old cached counts included other artists
        found = self.known(k, list)
        if found is None:
            q = urllib.parse.urlencode({"type": "release", "artist": artist, "track": title, "per_page": 10})
            r = self.fetch("https://api.discogs.com/database/search?" + q, self.h)
            if r is None:
                return []
            c = {}
            for rel in _artist_releases(artist, r):
                styles = rel.get("style", [])
                for s in styles if isinstance(styles, list) else []:
                    if isinstance(s, str):
                        c[s] = c.get(s, 0) + 1
            found = self.remember(k, sorted(c.items(), key=lambda kv: -kv[1]))
        return [x for x in found if isinstance(x, (list, tuple)) and len(x) == 2
                and isinstance(x[0], str) and isinstance(x[1], (int, float))]

    def cover(self, artist, title):
        """URL of a cover for this track, '' if none: a release named after the track (its single) first, else any
        release it is on. Cached, like the genre search."""
        artist = _main_name(artist)
        k = f"cover | {artist} | {title}".lower()
        found = self.known(k, str)
        if found is None:
            q = urllib.parse.urlencode({"type": "release", "artist": artist, "track": title, "per_page": 10})
            r = self.fetch("https://api.discogs.com/database/search?" + q, self.h)
            if r is None:
                return None  # failed: not cached, tried again next run
            nt = norm(title)
            # 'Artist - Release': only releases by this artist (a Various Artists compilation cover is not the track's)
            ok = list(_artist_releases(artist, r))
            ok.sort(key=lambda x: nt not in norm(x.get("title", "")))  # its own single first (stable)
            found = self.remember(k, next((x["cover_image"] for x in ok if isinstance(x.get("cover_image"), str)
                                           and x["cover_image"] and "spacer.gif" not in x["cover_image"]), ""))
        return found

    def image(self, url, folder):
        """The image's bytes (kept in `folder`, so tracks of the same release download it once), or None."""
        import hashlib
        import re
        if not re.match(r"^https://[\w.-]+\.(discogs\.com|dzcdn\.net|deezer\.com)/", url or ""):
            return None  # only the services' own image servers
        path = os.path.join(folder, hashlib.sha1(url.encode()).hexdigest()[:20])
        from .tags import image_type
        try:
            with open(path, "rb") as fh:
                data = fh.read()
            if image_type(data):  # checked again: a damaged cache file is fetched anew
                return data
        except OSError:
            pass
        if self.cancel.wait(max(0.0, self.interval - (time.time() - self.last))):
            return None
        self.last = time.time()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=30) as r:
                chunks, total = [], 0
                while True:
                    if self.cancel.is_set():
                        return None
                    chunk = r.read(min(1 << 16, 5 * 1024 * 1024 + 1 - total))
                    if not chunk:
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                    if total > 5 * 1024 * 1024:
                        return None
                data = b"".join(chunks)
        except (OSError, http.client.HTTPException, ValueError):
            return None
        if len(data) > 5 * 1024 * 1024 or not image_type(data):  # only real JPEG/PNG, never huge files
            return None
        tmp = None
        try:
            os.makedirs(folder, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=folder, suffix=".tmp", delete=False) as fh:
                tmp = fh.name
                fh.write(data)
            os.replace(tmp, path)
        except OSError:
            if tmp is not None:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            return None
        return data


def _artist_releases(artist, response):
    results = response.get("results", [])
    for release in results if isinstance(results, list) else []:
        if isinstance(release, dict) and isinstance(title := release.get("title"), str):
            release_artist, sep, _ = title.partition(" - ")
            if sep and _same_artist(artist, release_artist):
                yield release


def _fold(s):
    """For comparing names from two places: no accents, spaces or punctuation ('Tiësto' = 'Tiesto')."""
    for letter, plain in ("ø", "o"), ("ł", "l"), ("đ", "d"), ("æ", "ae"), ("œ", "oe"):  # not an accent for Unicode
        s = s.replace(letter, plain).replace(letter.upper(), plain)
    return _plain(s)


def _main_name(artist):
    """'FISHER (OZ)' (stores) and 'Fisher (3)' (Discogs) -> 'FISHER': the mark tells artists with the same name apart, and
    each site has its own. Only for searches that also ask for the title."""
    import re
    return re.sub(r"(?<=\S)\s*\((?:\d{1,3}|[A-Z]{2,3})\)(?=\s*(?:$|[,&/+]|(?:feat|ft|vs|x)\b))", "", artist).strip() or artist


def _same_artist(ours, theirs):
    """Same name ('Fisher' = 'FISHER'), or one of the names of a collaboration ('Marten Hørger & James Carter',
    'A, B', 'A feat. B', 'A x B'). Never part of a name: 'Fisher' is not 'Fisher Price'."""
    import re
    if not isinstance(theirs, str):
        return False
    ours, theirs = _main_name(ours), _main_name(theirs)
    joins = r"\s*(?:,|&|\+|\b(?:featuring|feat|ft|vs|x|and|with)\b\.?)\s*"  # whole words only: 'FTampa' stays
    names = lambda s: {_fold(s), *(_fold(x) for x in re.split(joins, s, flags=re.I))} - {""}
    a, b = _fold(ours), _fold(theirs)
    return bool(a and b) and (a in names(theirs) or b in names(ours))


def _base_title(t):
    """The song without anything in brackets: 'Losing It (Extended Mix)' -> 'losing it'."""
    import re
    return norm(_VERSION_END.sub("", re.sub(r"[\(\[][^\)\]]*[\)\]]?", " ", without_guests(t))))


class Deezer(Cached):
    """Cover art without a key (good for new electronic releases). 500x500: enough for rekordbox, small in the file."""

    def __init__(self, data_dir, cancel=None):
        super().__init__(os.path.join(data_dir, "cache_deezer.json"), 0.15, cancel)  # limit: 50 requests / 5 s
        self.h = {"User-Agent": UA}

    def cover(self, artist, title):
        """URL of the cover of the release this track is on, '' if no result matches artist and title."""
        artist = _main_name(artist)
        k = f"{artist} | {title}".lower()
        found = self.known(k, str)
        if found is None:
            base = _base_title(title)  # 'That Acid (X Extended Remix)' is listed as 'That Acid (X Remix)'
            r = self.fetch("https://api.deezer.com/search?" + urllib.parse.urlencode({"q": f"{artist} {base}", "limit": 15}),
                           self.h)
            if r is None:
                return None  # failed: not cached, tried again next run
            words = set(norm(title).split())
            rows = r.get("data", [])
            hits = [x for x in rows if isinstance(x, dict) and isinstance(x.get("artist"), dict)
                    and isinstance(x.get("title"), str)
                    and _same_artist(artist, x["artist"].get("name", ""))
                    and _fold(base) and _fold(_base_title(x["title"])) == _fold(base)] if isinstance(rows, list) else []
            # same song: the version whose title shares most words with ours (the remix, not the original)
            hit = max(hits, key=lambda x: len(words & set(norm(x.get("title", "")).split())), default=None)
            album = (hit or {}).get("album")
            url = album.get("cover_big") if isinstance(album, dict) else ""
            found = self.remember(k, url if isinstance(url, str) else "")
        return found

    image = Discogs.image  # same download + disk cache


class LastFM(Cached):
    def __init__(self, data_dir, key, cancel=None):
        super().__init__(os.path.join(data_dir, "cache_lastfm.json"), 0.25, cancel)
        self.key = key

    def refused(self, answer):
        try:
            code = (answer if isinstance(answer, dict) else json.load(answer)).get("error")
        except Exception:  # not JSON: the HTTP status decides
            return False
        if code != LASTFM_NEEDS_PRO:
            return False
        self.disabled, self.problem = True, t("err.lastfm_pro")
        return True

    def tags(self, artist):
        k = artist.lower()
        found = self.known(k, list)
        if found is None:
            q = urllib.parse.urlencode({"method": "artist.gettoptags", "artist": artist, "api_key": self.key,
                                        "format": "json", "autocorrect": 1})
            r = self.fetch("https://ws.audioscrobbler.com/2.0/?" + q, {"User-Agent": UA})
            if r is None:
                return []
            top = r.get("toptags", {})
            rows = top.get("tag", []) if isinstance(top, dict) else []
            out = []
            for tag in rows[:15] if isinstance(rows, list) else []:
                try:
                    if isinstance(tag, dict) and isinstance(tag.get("name"), str):
                        out.append((tag["name"], int(tag.get("count", 0))))
                except (TypeError, ValueError):
                    continue
            found = self.remember(k, out)
        return [x for x in found if isinstance(x, (list, tuple)) and len(x) == 2]


class MusicBrainz(Cached):
    """Free and without a key, but 1 request/second and often busy: slow for big libraries."""

    busy_retries = 6

    def __init__(self, data_dir, cancel=None):
        super().__init__(os.path.join(data_dir, "cache_musicbrainz.json"), 1.1, cancel)
        self.h = {"User-Agent": UA, "Accept": "application/json"}

    def tags(self, artist):
        k = norm(artist)
        found = self.known(k, list)
        if found is None:
            escaped = artist.replace("\\", "\\\\").replace('"', '\\"')
            r = self.fetch("https://musicbrainz.org/ws/2/artist/?fmt=json&limit=5&query="
                           + urllib.parse.quote(f'artist:"{escaped}"'), self.h)
            if r is None:
                return []
            artists = r.get("artists", [])
            named = [a for a in artists if isinstance(a, dict) and isinstance(a.get("name"), str)
                     and _fold(a["name"]) == _fold(artist) != "" and isinstance(a.get("score", 0), (int, float))
                     and a.get("score", 0) >= 90 and isinstance(a.get("id"), str)] if isinstance(artists, list) else []
            hit = next((a for a in named if norm(a["name"]) == k), named[0] if named else None)  # 'Ame' before 'Âme'
            tags = (hit or {}).get("tags", [])  # genres are tags too, and the search already brings them
            found = self.remember(k, sorted(((x["name"], x["count"]) for x in (tags if isinstance(tags, list) else [])
                                             if isinstance(x, dict) and isinstance(x.get("name"), str)
                                             and isinstance(x.get("count"), (int, float))), key=lambda tag: -tag[1]))
        return [x for x in found if isinstance(x, (list, tuple)) and len(x) == 2]


class Lookup:
    """genre(artist, title) -> (folder, source) or (None, None). Discogs per track wins; else best artist tag."""

    def __init__(self, data_dir, discogs_token="", lastfm_key="", musicbrainz=False, cancel=None):
        self.dg = Discogs(data_dir, discogs_token, cancel) if discogs_token else None
        self.lf = LastFM(data_dir, lastfm_key, cancel) if lastfm_key else None
        self.mb = MusicBrainz(data_dir, cancel) if musicbrainz else None

    @property
    def available(self):
        return bool(self.dg or self.lf or self.mb)

    def genre(self, artist, title):
        if self.dg:
            d = pick(self.dg.tags(artist, title))
            if d:
                return d[2], f"Discogs: {d[3]}"
        found = []
        if self.lf:
            found += [(b, "Last.fm") for b in [pick(self.lf.tags(artist))] if b]
        if self.mb:
            found += [(b, "MusicBrainz") for b in [pick(self.mb.tags(artist))] if b]
        if not found:
            return None, None
        (cnt, prio, g, tag), src = max(found, key=lambda x: (x[0][0], -x[0][1]))
        return g, f"{src}: {tag}"

    def save(self):
        for s in (self.dg, self.lf, self.mb):
            if s:
                s.save()

    @property
    def problems(self):
        return [f"{name}: {s.problem}" for name, s in (("Discogs", self.dg), ("Last.fm", self.lf), ("MusicBrainz", self.mb))
                if s and s.problem]

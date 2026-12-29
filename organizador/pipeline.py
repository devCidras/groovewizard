"""The organizer: extract packs, sort by genre, drop duplicates, look up missing genres, tidy tags.

Every change is logged before it happens so the last run can be undone: extractions, moves, tag edits
(original tags are saved) and removals. Removed files go to a quarantine folder inside the library (same
drive, instant), kept 30 days, then sent to the Recycle Bin. Nothing is ever deleted outright.
"""
import base64
import csv
import ctypes
import errno
import hashlib
import io
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
import zipfile
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field, replace

from send2trash import send2trash

from . import bpm as bpm_mod
from .i18n import t
from .capas import SiteCovers, repeated
from .online import Deezer, Discogs, Lookup
from .regras import ALIAS, FAMILY_OF, FOLDER_NAMES, GENERIC_CYRILLIC_GENRES, NO_GENRE, OTHER
from .tags import (SPAM, LIST_SEP, LOSSLESS, canonical_genre_tag, clean_file_name, clean_sites, fix_tags,
                   genre_from_folder, genre_from_name, genre_tag_choice,
                   is_ambiguous_genre_tag, is_audio, normalize_genre, pack_file_name, raw_genre, read_info, remove_cover, restore, search_terms,
                   set_cover, snapshot, already_restored, snapshot_matches, track_key, version_label, cover_digest, pictures,
                   picture_records, put_back_cover, shared_read_opener)

APP_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "GrooveWizard")
for _old in ("Cratekeeper", "OrganizadorMusica"):  # names before v1.2 / v0.2
    _old = os.path.join(os.path.dirname(APP_DIR), _old)
    if os.path.isdir(_old) and not os.path.exists(APP_DIR):
        try:
            os.rename(_old, APP_DIR)
        except OSError:
            APP_DIR = _old  # in use (old version still open): keep using it, moved on a later start
ARCHIVES = {".zip", ".rar", ".7z"}
RAR_PART = re.compile(r"\.part(\d+)\.rar$", re.I)  # one pack split in files: 7-Zip reads the rest from the first
# what packs bring besides music; anything else left in _entrada is kept for the user to check
JUNK_EXT = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".txt", ".nfo", ".url", ".htm", ".html", ".m3u", ".m3u8",
            ".sfv", ".md5", ".cue", ".log", ".pdf", ".db", ".ini", ".ds_store"}
SKIP_DIRS = {"downloading", "incomplete"}  # transfers still in progress (Soulseek / Nicotine+)
INBOX = "_entrada"  # where packs are extracted before sorting
QUARANTINE = "_quarentena"  # removed files, one subfolder per run
QUARANTINE_DAYS = 30
REMOVED_COVERS = "capas_tiradas"  # in the library's data folder: site covers taken out (few, shared by many tracks), for Undo
MARKED_COVERS = os.path.join(APP_DIR, "capas_marcadas.json")  # covers the user said are not real ones
INVENTORY = "faixas_conhecidas.json"  # tracks the app has seen: anything else is new (see Organizer.is_new)
BPM_CACHE = "bpm_medidos.json"
DEFERRED_FILE = "por_rever.json"
BPM_CACHE_VERSION = 1
QUARANTINE_MARK = ".quarentena-da-app"  # written by the app; a _quarentena without it is not ours
RUN_DIR = re.compile(r"^\d{8}-\d{6}-\d+-\d+$")  # run_id format
TEMP_COPY = re.compile(r"\.ck-(?:undo-)?\d{8}-\d{6}-\d+-\d+(?:\.[^.]+)?$", re.I)
KEEP_LOGS = 30
# extraction guards (zip bombs, full disks), per run
MAX_MEMBERS = 100_000
MAX_ARCHIVES = 500
MAX_RATIO = 200
RATIO_MIN_BYTES = 200 * 1024 * 1024
MAX_RUN_EXTRACTED = 100 * (1 << 30)
FREE_MARGIN = 1 << 30  # keep 1 GB free
SAME_VERSION_TOLERANCE = 15  # s: same artist/title/version but this much longer/shorter = a different recording
csv.field_size_limit(1 << 30)  # tag snapshots are long
SEVEN_ZIP = [r"C:\Program Files\7-Zip\7z.exe", r"C:\Program Files (x86)\7-Zip\7z.exe", "7z"]


@dataclass
class Options:
    root: str = ""
    extract: bool = True
    delete_archives: bool = False
    dedupe: bool = True
    online: bool = True
    musicbrainz: bool = True  # free and without a key; settings already saved keep their own value
    write_tags: bool = True
    clean_sites: bool = True
    bpm_folders: bool = True
    families: bool = True
    folder_lang: str = "pt"  # language of Sem Genero / Outros / BPM folder names, fixed on first use
    merge_versions: bool = True  # Radio Edit / Club Mix count as the same song as the Extended Mix
    rename_packs: bool = False  # new tracks (packs / _entrada) get 'Artist - Title (Mix)' names; never tracks elsewhere
    covers: bool = False  # tracks without cover art get one (Deezer, then Discogs with its key)
    site_covers: bool = False  # covers that are a site's ad or generic store art are taken out and the real one looked up
    site_names: bool = False  # tracks you already had lose the download site from their file name (asked first)
    only_new: bool = False  # only _entrada and tracks never seen before; the rest of the library is left as it is
    organize_all: bool = False  # per-step overrides of only_new; ineffective when the corresponding step is off
    dedupe_all: bool = False
    online_all: bool = False
    bpm_all: bool = False
    write_tags_all: bool = False
    clean_sites_all: bool = False
    covers_all: bool = False
    site_covers_all: bool = False
    protected: list = field(default_factory=list)  # folders (absolute paths) the app never reads, moves or edits


class Cancelled(Exception):
    pass


class Busy(Exception):
    pass


class StalePlan(ValueError):
    pass


def data_dir_for(root, create=True):
    """Caches and logs live in %APPDATA%, not in the music folder (which may be shared on Soulseek)."""
    canon = os.path.normcase(os.path.realpath(root))  # d:\ == D:\
    tag = hashlib.sha1(canon.encode("utf-8")).hexdigest()[:12]
    safe = re.sub(r"[^\w.-]+", "_", os.path.basename(canon.rstrip("\\/")) or "raiz")[:40]
    d = os.path.join(APP_DIR, "bibliotecas", f"{safe}-{tag}")
    if create:
        os.makedirs(os.path.join(d, "execucoes"), exist_ok=True)
    return d


def has_completed_full_run(root):
    """Read-only eligibility check for the Only new tracks control."""
    if not root or not os.path.isdir(root):
        return False
    inv = _read_json(os.path.join(data_dir_for(root, create=False), INVENTORY), None)
    return isinstance(inv, dict) and bool(inv.get("full_done", True))


READINGS, READINGS_VERSION = "leituras.json", 1  # bump the version when read_info() answers something new
_READINGS_LOCK = threading.Lock()
_COPY_NUMBER = re.compile(r" ?\(\d{1,2}\)(?=\.\w+$)")


def replace_file(tmp, path):
    """os.replace for the app's own files. An antivirus or the search index may have the file open right after it was
    written: worth a short wait."""
    for wait in (.05, .1, .2, .4, None):
        try:
            return os.replace(tmp, path)
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def _write_json(path, obj):
    """Atomic: a crash leaves the old file, never half a file."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", errors="surrogatepass") as fh:
        json.dump(obj, fh, ensure_ascii=False)
        fh.flush()
        os.fsync(fh.fileno())
    replace_file(tmp, path)


def _read_json(path, default):
    try:
        with open(path, encoding="utf-8", errors="surrogatepass", opener=shared_read_opener) as fh:
            return json.load(fh)
    except (OSError, ValueError):  # missing/busy/bad JSON or bad bytes: cache/state can be rebuilt
        return default


def read_deferred(root):
    path = os.path.join(data_dir_for(root, create=False), DEFERRED_FILE)
    # A sharing violation at os.replace can leave the complete updated decisions beside the previous file.
    for candidate in (path + ".tmp", path):
        items = _read_json(candidate, None)
        if isinstance(items, dict):
            return items
    return {}


@contextmanager
def library_lock(root):
    """One operation per library at a time (two windows, or the app twice, would move the same files)."""
    path = os.path.join(data_dir_for(root), "em_uso.lock")
    fh = open(path, "a+")
    try:
        try:
            import msvcrt
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except ImportError:  # not Windows
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        raise Busy(t("err.busy"))
    try:
        yield
    finally:
        fh.close()  # releases the lock


def _norm(p):
    return os.path.normcase(os.path.realpath(p)).rstrip("\\/")


def _inside(path, parent):
    try:
        return os.path.commonpath([path, parent]) == parent
    except ValueError:  # different drives
        return False


def _direct_library_path(root, path, resolved_root=None):
    """Allow an alias for the selected root, while rejecting links below that root."""
    root = os.path.normcase(os.path.abspath(root))
    full = os.path.normcase(os.path.abspath(path))
    if not _inside(full, root):
        return False
    relative = os.path.relpath(full, root)
    expected = os.path.normpath(os.path.join(resolved_root or _norm(root), relative))
    return _norm(path) == expected


def too_broad(root):
    """Drive roots, the user profile itself and anything inside system/program folders are refused."""
    r = _norm(root)
    home = _norm(os.path.expanduser("~"))
    if os.path.dirname(r) == r or len(r) <= 3 or r in (home, os.path.dirname(home)):
        return True
    for var in ("SystemRoot", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432", "ProgramData", "APPDATA",
                "LOCALAPPDATA"):
        if os.environ.get(var) and _inside(r, _norm(os.environ[var])):
            return True
    return False


_last_run_ns = 0  # last run id time handed out in this process


def _content_fp(path, size):
    """'size:hash' of 32 KB from the middle of the file: the music, not the tags at its ends."""
    with open(path, "rb", opener=shared_read_opener) as fh:
        fh.seek(max(0, size // 2 - 16384))
        return f"{size}:{hashlib.sha1(fh.read(32768)).hexdigest()[:20]}"


STAGING = ".gw-parte"  # a pack being unpacked: renamed to its real name only once it is complete
OWN_STAGING = re.compile(r"^\d{8}-\d{6}-\d+-\d+-\d+\.gw-parte$")  # run id and pack number: never a user's folder


def _descend(dp, d, root):
    """Folders the app walks into: not a junction / symlink (it could lead outside the library), not a pack still
    being unpacked, and at the library's top level no '_' folder except _entrada."""
    p = os.path.join(dp, d)
    if os.path.islink(p) or getattr(os.path, "isjunction", lambda _: False)(p) or d.endswith(STAGING):
        return False
    if dp == root and d.startswith("_") and os.path.normcase(d) != os.path.normcase(INBOX):
        return False
    return d.lower() not in SKIP_DIRS


def _batched(ex, fn, files, size=64):
    """(file, fn(file)) in parallel, a few at a time: results with images in them never pile up in memory."""
    for i in range(0, len(files), size):
        yield from zip(files[i:i + size], ex.map(fn, files[i:i + size]))


def protectable(root, dirs):
    """The protected folders that count (normcase): inside the library, not the library itself and not the app's own
    _entrada / _quarentena (it must be able to extract, quarantine, undo and empty them)."""
    here = os.path.normcase(os.path.abspath(root))
    own = [os.path.join(here, os.path.normcase(n)) for n in (INBOX, QUARANTINE)]
    out = set()
    for d in dirs or []:
        d = os.path.normcase(os.path.abspath(d)) if d else ""
        if d and d != here and _inside(d, here) and not any(d == o or _inside(d, o) for o in own):
            out.add(d)
    return out


def _rar_part(name):
    """(pack, number) of 'Pack.part2.rar', else (None, 0)."""
    m = RAR_PART.search(name)
    return (name[:m.start()].lower(), int(m[1])) if m else (None, 0)


def _later_parts(first):
    """The other files of a split RAR, given its first one; [] for any other archive."""
    folder, name = os.path.split(first)
    pack, number = _rar_part(name)
    if number != 1:
        return []
    return [os.path.join(folder, n) for n in os.listdir(folder) if _rar_part(n)[0] == pack and _rar_part(n)[1] > 1]


def _find_7zip():
    for p in SEVEN_ZIP:
        if os.path.isfile(p):
            return p
        found = shutil.which(p)
        if found:
            return found
    return None


def _remove_temp(path):
    """Best-effort removal of a copy2() temporary, including copies of read-only tracks."""
    if not path or not os.path.exists(path):
        return
    try:
        os.chmod(path, os.stat(path).st_mode | stat.S_IWRITE)
        os.remove(path)
    except OSError:
        pass


def _hide(path):
    try:
        ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x2)  # FILE_ATTRIBUTE_HIDDEN
    except Exception:
        pass


def _move_file(src, dst):
    """On Windows rename fails if dst is occupied, including when publishing a cross-volume copy."""
    try:
        os.rename(src, dst)
        return
    except OSError as e:
        if getattr(e, "winerror", None) != 17 and e.errno != errno.EXDEV:
            raise

    with tempfile.NamedTemporaryFile(dir=os.path.dirname(dst), suffix=".part", delete=False) as staging:
        tmp = staging.name
    try:
        shutil.copy2(src, tmp)
        copy_stat = os.stat(tmp)
        os.rename(tmp, dst)
        tmp = None
        try:
            os.remove(src)
        except OSError:
            try:
                current = os.stat(dst)
                if (os.path.samestat(copy_stat, current) and copy_stat.st_size == current.st_size
                        and copy_stat.st_mtime_ns == current.st_mtime_ns):
                    _remove_temp(dst)
            except OSError:
                pass  # the published copy moved or became inaccessible
            raise
    finally:
        _remove_temp(tmp)


@dataclass(frozen=True)
class LibrarySnapshot:
    files: frozenset
    # Inventory equality checks for added/removed/modified paths. Approved content is checked again at quarantine.
    # What each reviewed copy must still be: the digest of its contents, or (size, modified) when no other copy could be
    # identical to it. None or missing: it could not be read or was never compared, so it is not removed.
    digests: dict = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class DuplicateTrack:
    version: str
    duration: float
    digest: bytes | None
    removable: bool
    audio: bytes | None = None  # digest of the audio only, so copies that differ only in tags match
    sizes: tuple = ()  # whole file and audio only

    def same_size(self, other):
        """A cheap sign that two copies are identical, before their contents are read. Never enough to remove one."""
        return any(a and a == b for a, b in zip(self.sizes, other.sizes))

    def identical(self, other):
        return ((self.digest is not None and self.digest == other.digest)
                or (self.audio is not None and self.audio == other.audio))


def mp3_audio_range(path):
    """(start, end) of an MP3's audio, without ID3v2 at the start or APEv2 / ID3v1 at the end.
    None when it isn't an MP3 or a tag looks wrong: then only whole-file equality counts."""
    if not path.lower().endswith(".mp3"):
        return None
    with open(path, "rb") as f:
        end = os.fstat(f.fileno()).st_size
        start = 0
        while True:
            f.seek(start)
            h = f.read(10)
            if h[:3] != b"ID3":
                break
            if len(h) < 10 or 0xFF in h[3:5] or any(b & 0x80 for b in h[6:10]):
                return None
            start += 10 + (h[6] << 21 | h[7] << 14 | h[8] << 7 | h[9]) + (10 if h[5] & 0x10 else 0)
        if end - start >= 128:
            f.seek(end - 128)
            v1 = f.read(128)
            # text fields (title..comment) hold no control bytes; "TAG" inside audio frames almost never passes this
            if v1[:3] == b"TAG" and all(b == 0 or b >= 0x20 for b in v1[3:125]):
                end -= 128
        if end - start >= 32:
            f.seek(end - 32)
            foot = f.read(32)
            if foot[:8] == b"APETAGEX":
                end -= int.from_bytes(foot[12:16], "little") + (32 if foot[23] & 0x80 else 0)
    return (start, end) if start < end else None


def audio_range(path):
    """(start, end) of the sound in a track, without its tags. None when it can't be told apart from them (M4A, a
    damaged file): then only whole-file equality counts."""
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".wav", ".aif", ".aiff", ".flac"):
        return mp3_audio_range(path)
    with open(path, "rb") as f:
        end, head = os.fstat(f.fileno()).st_size, f.read(12)
        if head[:4] == b"fLaC":
            f.seek(4)
            last = 0
            while not last:
                block = f.read(4)
                if len(block) < 4:
                    return None
                last = block[0] & 0x80
                f.seek(int.from_bytes(block[1:], "big"), 1)
            return (f.tell(), end) if f.tell() < end else None
        if head[:4] == b"RIFF" and head[8:] == b"WAVE":
            order, sound = "little", b"data"
        elif head[:4] == b"FORM" and head[8:] in (b"AIFF", b"AIFC"):
            order, sound = "big", b"SSND"
        else:
            return None
        for _ in range(1000):  # a damaged file must not keep us here
            chunk = f.read(8)
            if len(chunk) < 8:
                break
            size = int.from_bytes(chunk[4:], order)
            if chunk[:4] == sound:
                start = f.tell()
                return (start, start + size) if 0 < size <= end - start else None
            f.seek(size + (size & 1), 1)
    return None


_COMMON_IN_NAMES = {"+", "dj", "mc", "the", "of", "and", "de", "la", "el", "feat", "ft", "vs", "x", "uk", "us"}


def join_spellings(groups):
    """{track_key: [(path, duration)]} -> the same, with one key for a song whose artists are written in another way
    ('Chapter & Verse' and 'Chapter Verse', 'Vil' and 'Vil & Cravo', a broken accent). The title must have the same
    words, the artists one name in common and the recordings the same length: many songs share a title."""
    joined, seen = {}, defaultdict(list)

    def root(key):
        while key in joined:
            key = joined[key]
        return key

    for key, copies in groups.items():
        artists, _, title = key.partition(" | ")
        words = frozenset(title.split())
        for name in set(artists.split()) - _COMMON_IN_NAMES:
            for other in seen[words, name]:
                if root(key) != root(other) and any(a and b and abs(a - b) <= 1 for _, a in copies for _, b in groups[other]):
                    joined[root(key)] = root(other)
            seen[words, name].append(key)
    out = defaultdict(list)
    for key, copies in groups.items():
        out[root(key)] += copies
    return out


def compatible_versions(version, duration, other_version, other_duration):
    return (version != other_version or not duration or not other_duration
            or abs(duration - other_duration) <= SAME_VERSION_TOLERANCE)


class Organizer:
    def __init__(self, opts, keys=None, progress=None, cancel=None, ask_rename=None, skip=None, *,
                 reviewed_duplicates=None, keeper_choices=None):
        self.opts = opts
        self.root = os.path.abspath(opts.root)
        self.resolved_root = _norm(self.root)
        if not os.path.isdir(self.root):
            raise ValueError(t("err.no_folder", root=self.root))
        if too_broad(self.root):
            raise ValueError(t("err.too_broad", root=self.root))
        self.keys = keys or {}
        self.progress = progress or (lambda step, i, n, msg="": None)
        self.cancel = cancel or threading.Event()
        self.data = data_dir_for(self.root)
        self.names = FOLDER_NAMES.get(opts.folder_lang, FOLDER_NAMES["pt"])
        self.report = Counter()
        self.errors = []
        self._log = None
        # sorts by name in time order (Undo relies on it): fixed-width nanoseconds before the pid
        global _last_run_ns
        now = _last_run_ns = max(time.time_ns(), _last_run_ns + 1)  # Windows clock ticks are coarse: never repeat
        self.run_id = time.strftime("%Y%m%d-%H%M%S", time.localtime(now // 10**9)) + f"-{now % 10**9:09d}-{os.getpid()}"
        self.qdir = os.path.join(self.root, QUARANTINE, self.run_id)
        self._overrides_path = os.path.join(self.data, "generos_corrigidos.json")
        overrides = _read_json(self._overrides_path, {})  # track id -> genre found online
        self.overrides = overrides if isinstance(overrides, dict) else {}
        self._extracted_bytes = self._extracted_members = self._extracted_archives = 0
        # new tracks outside _entrada are renamed only if this says yes: ask_rename([(path, new name), ...]) -> bool
        self.ask_rename = ask_rename
        self._inventory_path = os.path.join(self.data, INVENTORY)
        self._bpm_cache_path = os.path.join(self.data, BPM_CACHE)
        bpm_cache = _read_json(self._bpm_cache_path, {})
        self._bpm_cache = bpm_cache.get("items", {}) if isinstance(bpm_cache, dict) and (
            bpm_cache.get("version") == BPM_CACHE_VERSION and isinstance(bpm_cache.get("items"), dict)) else {}
        inv = _read_json(self._inventory_path, None)  # tracks seen in earlier runs; None before the first run
        self.known = None if not isinstance(inv, dict) else (set(inv.get("paths", [])), set(inv.get("sizes", [])))
        inv = inv if isinstance(inv, dict) else {}
        # content fingerprints (1.5.0+): a never-seen path with a known size is known only if its content matches.
        # Sizes recorded before fingerprints existed ('legacy') still count as known on their own (safe side).
        self._has_fps = "fps" in inv
        self._fps = set(inv.get("fps", []))
        self._legacy_sizes = set(inv.get("legacy_sizes", []))
        self._fp_cache = inv.get("cache", {}) if isinstance(inv.get("cache"), dict) else {}  # rel -> [size, mtime, fp]
        # a full organize reached its end at least once (lists from before 1.5.3 came from full organizes)
        self._full_done = self.known is not None and bool(inv.get("full_done", True))
        self._finished = False
        self._pending = set()  # never-seen tracks not settled yet (no answer, or the rename failed): stay new
        self._start = []
        self._settled = []
        self._start_paths = set()  # normcase paths of the tracks there when the run began
        self._moved_from = {}  # normcase dst -> original src, for tracks this run moved
        self._run_infos = None  # during a run: normcase path -> ((size, modified), what read_info() said)
        self._numbered_moves = {}  # destination -> name before adding a collision suffix
        # left alone: protected folders inside the library (the library itself can't be one) and files the user
        # unticked in the preview list
        self._protected = protectable(self.root, opts.protected)
        self._skip_paths = list(skip or [])
        self._skip = {os.path.normcase(p) for p in self._skip_paths}
        self._reviewed_duplicates = None if reviewed_duplicates is None else {
            os.path.normcase(p): os.path.normcase(keep) for p, keep in reviewed_duplicates.items()
        }
        self._keeper_choices = {os.path.normcase(p): os.path.normcase(keep) for p, keep in (keeper_choices or {}).items()}
        self.dup_details = {}
        self._audio_keys = {}
        self._expected_digests = None
        self._deferred_pairs = {}
        self._deferred_members = set()
        self._fresh = set()  # only_new: tracks this run works on besides _entrada (followed when moved)
        # 'Only new tracks' needs one full organize that reached its end (first time, or the first one was cancelled):
        # until then the whole library is sorted
        self.only_new = opts.only_new and self._full_done
        self.only_new_first = opts.only_new and not self.only_new  # reported, so the user knows why it took longer
        self.plan = []  # filled by preview(): (kind, path, detail) rows for the review list
        self.snapshot = None  # filled by preview(): library_snapshot() the list was made from
        self.dup_best = {}  # duplicate -> the copy that stays
        self._dup_groups = {}  # duplicate -> every copy of that song, best first

    # ---------- helpers ----------

    def _tick(self, step, i, n, msg=""):
        if self.cancel.is_set():
            raise Cancelled()
        self.progress(step, i, n, msg)

    def _write_log(self, *row):
        if self._log is None:
            path = os.path.join(self.data, "execucoes", self.run_id + ".csv")
            self._log = open(path, "x", newline="", encoding="utf-8", errors="surrogatepass")
            self._logw = csv.writer(self._log)
        self._logw.writerow(row)
        self._log.flush()

    def _close_log(self):
        """The last row says every entry was dealt with. Without it the app died, and the entry it was on may never
        have happened (see _undo_last)."""
        if self._log:
            try:
                self._write_log("fim")
            finally:
                self._log.close()

    def target_dir(self, genre):
        if genre in (NO_GENRE, OTHER):
            return os.path.join(self.root, self.names[genre])
        fam = FAMILY_OF.get(genre) if self.opts.families else None
        return os.path.join(self.root, fam, genre) if fam else os.path.join(self.root, genre)

    def label(self, genre):
        return self.names.get(genre, genre)

    def in_place(self, path, genre):
        target = os.path.normcase(self.target_dir(genre))
        here = os.path.normcase(os.path.dirname(path))
        if genre in (NO_GENRE, OTHER):  # may sit in a BPM subfolder
            return here == target or here.startswith(target + os.sep)
        return here == target

    @staticmethod
    def name_usable(src, dst_dir, name):
        """A new name is used only when it is free in the target folder (any case) and the path stays short enough
        for Windows without long-path support."""
        if not name or os.path.normcase(name) == os.path.normcase(os.path.basename(src)):
            return False
        full = os.path.join(dst_dir, name)
        u16 = lambda s: len(s.encode("utf-16-le")) // 2  # Windows limits count UTF-16 units (emoji = 2)
        return not os.path.exists(full) and u16(full) + 4 < 255 and u16(name) < 250

    def _rel(self, p):
        return os.path.normcase(os.path.relpath(p, self.root))

    def is_new(self, p):
        """Never seen by the app: path unknown and no known file of the same size (moved/renamed by hand = known).
        Before the first run nothing outside _entrada counts as new: we can't tell what rekordbox already has."""
        if self.known is None or self._in_inbox(p):
            return False
        paths, sizes = self.known
        if self._rel(p) in paths:
            return False
        try:
            size = os.path.getsize(p)
            if size not in sizes:
                return True
            if not self._has_fps or size in self._legacy_sizes:
                return False  # size known from before fingerprints were kept: can't tell, so known (safe side)
            return self._fingerprint(p) not in self._fps  # same size, different music: a new track
        except OSError:
            return False

    def _known_content(self, p):
        """Music the app has seen before (same fingerprint), wherever the file is now. A matching fingerprint is enough;
        a size known only from before fingerprints is not (a pack track is never held back by an old size alone)."""
        if self.known is None or not self._has_fps:
            return False
        try:
            return os.path.getsize(p) in self.known[1] and self._fingerprint(p) in self._fps
        except OSError:
            return False

    def _fingerprint(self, p):
        """'size:hash' of 32 KB from the middle of the file (the music, not the tags at its ends). Cached by path,
        size and modified time: only new or changed files are read."""
        st = os.stat(p)
        rel = self._rel(p)
        c = self._fp_cache.get(rel)
        if isinstance(c, list) and len(c) == 3 and c[0] == st.st_size and c[1] == st.st_mtime_ns:
            return c[2]
        fp = _content_fp(p, st.st_size)
        self._fp_cache[rel] = [st.st_size, st.st_mtime_ns, fp]
        return fp

    def _wanted_names(self, p, info, known):
        """New names for one track, best first. New tracks: 'Artist - Title (Mix)' (option), then the same name
        without the download site, track number or tempo suffix when names are cleaned. Known tracks can only
        use this cleanup, and only with site_names."""
        if known:
            return [clean_file_name(p, info["artist"], info["bpm"])] if self.opts.site_names else []
        return [n for n in (pack_file_name(p, info) if self.opts.rename_packs else None,
                            clean_file_name(p, info["artist"], info["bpm"]) if self.opts.clean_sites else None) if n]

    def rename_plan(self, files, infos):
        """(names for _entrada tracks, names for never-seen tracks elsewhere, site-free names for tracks you already
        had): one plan, so two tracks never count on the same new name and Preview says what Organize will do.
        _entrada is renamed without asking; the other two groups are asked about (rekordbox may have them)."""
        inbox, outside, sites, planned = {}, {}, {}, set()
        if not (self.opts.rename_packs or self.opts.clean_sites or self.opts.site_names):
            return inbox, outside, sites
        for p in sorted(files, key=lambda p: not self._in_inbox(p)):  # _entrada first: renamed without asking
            info = infos[p]
            if info["unreadable"]:
                continue
            if self._in_inbox(p):
                # a track you already had, put in _entrada by hand: rekordbox may have it, so it's asked about
                group = sites if self._known_content(p) else inbox
            elif self.is_new(p):
                group = outside
            else:
                group = sites
            names = [n for n in self._wanted_names(p, info, group is sites) if n]
            if not names:
                continue
            g = self.plan_genre(p, info)
            # With Only new on, the separate old-name option must not silently reorganize old tracks.
            rename_only = group is sites and self.only_new and not self.opts.organize_all
            dst_dir = os.path.dirname(p) if rename_only or self.in_place(p, g) else self.target_dir(g)
            if self.left_alone(dst_dir):
                continue  # headed for a protected folder: it stays as it is, so there is nothing to ask
            for name in names:  # the first one that is free
                key = os.path.normcase(os.path.join(dst_dir, name))
                if self.name_usable(p, dst_dir, name) and key not in planned:
                    planned.add(key)
                    group[p] = name
                    break
        return inbox, outside, sites

    def _settle(self, p):
        """A never-seen track is dealt with (renamed, or the user said No): known, even if dedupe removes it later."""
        self._pending.discard(os.path.normcase(p))
        try:
            self._settled.append((self._rel(p), os.path.getsize(p)))
        except OSError:
            pass

    def _track_moves(self, src, dst):
        """Keeps where each track that was new at the start went, so the inventory follows it."""
        k = os.path.normcase(src)
        self._moved_from[os.path.normcase(dst)] = self._moved_from.pop(k, k)
        if self._run_infos is not None:
            self._run_infos[os.path.normcase(dst)] = self._run_infos.pop(k, None)
        self._follow_deferred(src, dst)
        if self.only_new and (k in self._fresh or self._in_inbox(src)):
            self._fresh.add(os.path.normcase(dst))
        if k in self._pending:
            self._pending.discard(k)
            self._pending.add(os.path.normcase(dst))

    def _origin(self, p):
        k = os.path.normcase(p)
        return self._moved_from.get(k, k)

    def _identities(self, end=False):
        """(relative path, size) of every track not waiting to be renamed.
        A known path, or a known size whose content fingerprint matches (see is_new), counts as known.
        shortcut: sizes recorded before 1.5.0 have no fingerprint and still count as known on their own; this can only
        miss a new track (never asked about), never rename a known one."""
        out = []
        inbox = os.path.normcase(os.path.join(self.root, INBOX)) + os.sep
        for p in self.audio_files():
            if os.path.normcase(p) in self._pending:
                continue
            if end:
                o = self._origin(p)
                # arrived while this run was going: still new, asked next time.
                # shortcut: a new file put at a path the run just emptied passes as known (safe side: not asked)
                if o not in self._start_paths and not o.startswith(inbox) and (self.known is None or self.is_new(p)):
                    continue
            try:
                out.append((self._rel(p), os.path.getsize(p)))
            except OSError:
                pass
        return out

    def _protected_identities(self):
        """Tracks in protected folders are the user's, not new: known, so removing the protection later never makes
        'Only new tracks' or the rename question treat them as new."""
        out = []
        for d in self._protected:
            for dp, _, fs in os.walk(d):
                for n in fs:
                    if is_audio(n):
                        p = os.path.join(dp, n)
                        try:
                            out.append((self._rel(p), os.path.getsize(p)))
                        except OSError:
                            pass
        return out

    def _unticked_identities(self):
        """Tracks unticked in the review list that were not new (old ones, or any outside _entrada before the first
        run): known, like the rest of the library. Unticked new tracks stay new and are dealt with next time."""
        out = []
        for p in self._skip_paths:
            if os.path.isfile(p) and is_audio(p) and not self._in_inbox(p) and not self.is_new(p):
                try:
                    out.append((self._rel(p), os.path.getsize(p)))
                except OSError:
                    pass
        return out

    def save_inventory(self):
        """Runs at the end of every run that was not cancelled (see _remember_moves). The list only grows: every track in
        the library becomes known, except never-seen ones still waiting for an answer or whose rename failed (asked again
        next time).
        Growing only means Undo, cancel or a half-done Undo can never make an old track look new."""
        paths, sizes = self.known if self.known is not None else (set(), set())
        # first save with fingerprints: every size known so far stays 'legacy' (known on its own) for good, because a
        # known track that is not here right now (or shares a size with one that is) has no fingerprint to compare
        legacy = set(self._legacy_sizes) | (set(sizes) if self.known is not None and not self._has_fps else set())
        paths, sizes = set(paths), set(sizes)
        fps, cache = set(self._fps), {}
        pending = {self._rel(path) for path in self._pending}
        pending.update(self._rel(self._origin(path)) for path in self._pending)
        settled = [item for item in self._start + self._settled if item[0] not in pending]
        ids = settled + self._identities(end=True) + self._protected_identities() + self._unticked_identities()
        for i, (rel, size) in enumerate(ids, 1):
            paths.add(rel)
            sizes.add(size)
            if i % 200 == 0:
                self.progress("inventory", i, len(ids), "")  # first 1.5 run reads every track once: show it
            p = os.path.join(self.root, rel)
            if not os.path.exists(p):
                q = os.path.join(self.qdir, rel)  # removed by this run: its copy waits in quarantine
                try:
                    if os.path.getsize(q) == size:
                        fps.add(_content_fp(q, size))  # restored somewhere else later: still known
                except OSError:
                    pass  # moved during the run: its new place is in ids too
                continue
            try:
                if os.path.getsize(p) != size:  # changed during the run (tags, cover): its new size is in ids too
                    continue
                fps.add(self._fingerprint(p))
                cache[rel] = self._fp_cache[rel]
            except (OSError, KeyError):
                legacy.add(size)  # here but no fingerprint: its size alone must keep counting as known
        full_done = self._full_done or (self._finished and not self.only_new)
        _write_json(self._inventory_path, {"paths": sorted(paths), "sizes": sorted(sizes), "fps": sorted(fps),
                                           "legacy_sizes": sorted(legacy), "cache": cache, "full_done": full_done})

    def _remember_moves(self):
        """After a cancel: only notes where the known tracks went, so they never look new. Reads no track (quick)."""
        inv = _read_json(self._inventory_path, None)
        if self.known is None or not isinstance(inv, dict):
            return
        moved = {self._rel(dst) for dst, src in self._moved_from.items() if self._rel(src) in self.known[0]}
        if moved:
            _write_json(self._inventory_path, {**inv, "paths": sorted(moved.union(inv.get("paths", [])))})

    def _in_inbox(self, p):
        return os.path.normcase(p).startswith(os.path.normcase(os.path.join(self.root, INBOX)) + os.sep)

    def left_alone(self, p, *, include_unticked=False):
        """Inside a protected folder, or unticked in the preview list: never read, moved, renamed or edited."""
        k = os.path.normcase(p)
        return ((not include_unticked and k in self._skip) or k in self._protected
                or any(k.startswith(d + os.sep) for d in self._protected))

    def _in_scope(self, p):
        """'Only new tracks': _entrada and the tracks never seen before (where they went during this run)."""
        return not self.only_new or self._in_inbox(p) or os.path.normcase(p) in self._fresh

    def _step_scope(self, p, all_tracks=False):
        return all_tracks or self._in_scope(p)

    def _walk(self, base=None):
        """os.walk of the library without protected folders, transfers in progress and the root-level '_' folders
        (except _entrada)."""
        base = base or self.root
        for dp, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if _descend(dp, d, self.root) and not self.left_alone(os.path.join(dp, d))]
            yield dp, dirs, files

    def _free_move_target(self, src, target, reserved=(), freed=()):
        """reserved / freed: names the Preview already gave away, and names its earlier moves leave empty."""
        def occupied(path):
            key = os.path.normcase(path)
            return key in reserved or (key not in freed and os.path.lexists(path))

        if not occupied(target):
            return target
        if self._in_inbox(src):
            stem, ext = os.path.splitext(target)
            number = 2
            while occupied(candidate := f"{stem} ({number}){ext}"):
                number += 1
            if self.name_usable(src, os.path.dirname(candidate), os.path.basename(candidate)):
                return candidate
        return None

    def move(self, src, dst_dir, name=None, *, reason=""):
        """Use a proposed name when free. Number colliding inbox tracks."""
        if self.left_alone(dst_dir):  # never into a protected folder: the track stays where it is
            if self.is_new(src):
                self._pending.add(os.path.normcase(src))  # not dealt with: still new once the protection is gone
            self.errors.append(t("err.protected_target", path=src))
            return None
        logged = False
        try:
            os.makedirs(dst_dir, exist_ok=True)
            if not self.name_usable(src, dst_dir, name):
                name = None
            target = os.path.join(dst_dir, name or os.path.basename(src))
            if os.path.normcase(src) == os.path.normcase(target):
                return None
            dst = self._free_move_target(src, target)
            if dst is None:
                self._pending.add(os.path.normcase(src))
                self.errors.append(t("err.name_conflict", path=src, target=target))
                return None
            self._write_log("mover", src, dst, reason or ("rename" if os.path.dirname(src) == dst_dir else "genre"))
            logged = True
            _move_file(src, dst)
        except OSError as e:
            if logged:
                self._write_log("falhou", src, dst)
            if isinstance(e, FileExistsError) and logged:
                self._pending.add(os.path.normcase(src))
                self.errors.append(t("err.name_conflict", path=src, target=dst))
            else:
                self.errors.append(f"{src}: {e}")
            return None
        self._track_moves(src, dst)  # only after it really moved
        if dst != target:
            self._numbered_moves[dst] = target
        return dst

    def trash(self, path):
        """Into this run's quarantine folder (Undo brings it back). Same drive: a rename, no copy."""
        rel = os.path.relpath(path, self.root)
        dst = os.path.join(self.qdir, rel)
        # (raises if a user folder called _quarentena already exists: stops before touching anything)
        qroot = os.path.join(self.root, QUARANTINE)
        if self.left_alone(qroot):
            self.errors.append(t("err.protected_target", path=path))
            return False
        _ensure_quarantine(self.root)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        self._write_log("quarentena", path, dst)
        try:
            os.rename(path, dst)
        except OSError as e:
            self._write_log("falhou", path, dst)
            self.errors.append(f"{path}: {e}")
            return False
        return True

    def _forget(self, p):
        """Its content is about to change: never reuse its old fingerprint or tags (coarse mtimes)."""
        self._fp_cache.pop(self._rel(p), None)
        if self._run_infos is not None:
            self._run_infos.pop(os.path.normcase(p), None)

    def _edit_tags(self, p, genre=None, clean=False, *, credits=None):
        """Original tags go to the run log first; the edit is made on a copy that must reopen with the same
        length before it replaces the original, so a failed save can never damage the track."""
        snap = snapshot(p)
        self._forget(p)
        before = read_info(p)["duration"]
        tmp = f"{p}.ck-{self.run_id}{os.path.splitext(p)[1]}"
        logged = False
        try:
            shutil.copy2(p, tmp)
            changed = fix_tags(tmp, genre=genre, clean=clean, **({"credits": credits} if credits else {}))
            check = read_info(tmp)
            # length unknown before (some AIFF without tags report 0) only needs to be readable after
            if check["unreadable"] or not check["duration"] or (before and abs(check["duration"] - before) > 0.5):
                raise RuntimeError(t("err.tag_check"))
            self._write_log("tags", p, snap, snapshot(tmp))
            logged = True
            os.replace(tmp, p)
        except BaseException:
            if logged:
                self._write_log("falhou", p, snap)  # not changed: Undo skips this entry
            raise
        finally:
            _remove_temp(tmp)
        self._follow_deferred(p, p)
        return changed

    def audio_files(self, base=None, *, include_unticked=False):
        for dp, _, files in self._walk(base):
            for n in files:
                p = os.path.join(dp, n)
                if is_audio(n) and not TEMP_COPY.search(n) and not self.left_alone(p, include_unticked=include_unticked):
                    yield p

    def _info(self, p):
        """read_info(), but a file that did not change since this run read it is not read again. Never across runs."""
        if self._run_infos is None:
            return read_info(p)
        key = os.path.normcase(p)
        try:
            st = os.stat(p)
            hit = self._run_infos.get(key)
            if hit and hit[0] == (st.st_size, st.st_mtime_ns):
                return dict(hit[1])
            info = read_info(p)
            after = os.stat(p)
            if not info["unreadable"] and (st.st_size, st.st_mtime_ns) == (after.st_size, after.st_mtime_ns):
                self._run_infos[key] = ((st.st_size, st.st_mtime_ns), dict(info))
            return info
        except OSError:
            return read_info(p)

    def _read_all(self, files, step, *, reuse=False, remember=False, library=None):
        """{path: info} read in parallel, cancellable.
        remember: keep the answers on disk. reuse: also take them from there for files with the same size and time.
        A tag editor can be told to keep a file's time, so reuse is only for lists (review, Radar) and for removals
        whose contents are checked anyway. Preview and Organize always read the files.
        library: every track there is, when files is only a part of it; the others are forgotten."""
        remember = remember or reuse
        known = self._readings() if reuse else {}
        out, fresh = {}, {}

        def read(p):
            if not remember:
                return self._info(p)
            key = os.path.normcase(p)
            try:
                st = os.stat(p)
                sig = [st.st_size, st.st_mtime_ns]
                hit = known.get(key)
                if hit and hit[:2] == sig:
                    return dict(hit[2], artists=tuple(hit[2]["artists"]))
                info = read_info(p)
                span = audio_range(p)
                info["audio_size"] = span[1] - span[0] if span else 0
                after = os.stat(p)
                if not info["unreadable"] and sig == [after.st_size, after.st_mtime_ns]:
                    fresh[key] = [*sig, info]  # an unreadable file may only be busy: always try it again
                return info
            except OSError:
                return read_info(p)

        ex = ThreadPoolExecutor(8)
        saved, done = 0, False
        try:
            for i, (p, info) in enumerate(zip(files, ex.map(read, files)), 1):
                if i % 50 == 0 or i == len(files):
                    self._tick(step, i, len(files), os.path.basename(p))
                if len(fresh) - saved >= 2000:  # minutes of work on a hard disk: keep it even if the app is closed
                    self._keep_readings(dict(fresh))
                    saved = len(fresh)
                out[p] = info
            done = True
        finally:
            ex.shutdown(wait=True, cancel_futures=True)
            if remember:
                self._keep_readings(fresh, only=(library or files) if done else None)
        return out

    def _readings(self):
        saved = _read_json(os.path.join(self.data, READINGS), {})
        items = saved.get("items") if isinstance(saved, dict) and saved.get("version") == READINGS_VERSION else None
        return {k: v for k, v in items.items() if isinstance(v, list) and len(v) == 3 and isinstance(v[2], dict)
                and v[2].keys() >= {"artist", "artists", "title", "genre", "duration", "audio_size"}
                } if isinstance(items, dict) else {}

    def _keep_readings(self, fresh, only=None):
        with _READINGS_LOCK:  # the Radar reads in the background while another tool may be saving
            items = self._readings()
            before = len(items)
            if only is not None:  # a complete pass: forget files that are gone
                names = {os.path.normcase(p) for p in only}
                items = {k: v for k, v in items.items() if k in names}
            if not fresh and len(items) == before:
                return
            items.update(fresh)
            try:
                _write_json(os.path.join(self.data, READINGS), {"version": READINGS_VERSION, "items": items})
            except (OSError, ValueError):
                pass  # only a shortcut: without it the files are read again

    def _check_cancel(self):
        if self.cancel.is_set():
            raise Cancelled()

    def override_key(self, p, info):
        """Online genres are remembered per track (artist + title + length), not per file name."""
        return f"{track_key(p, False, info) or os.path.basename(p).lower()}|{round(info['duration'])}"

    def remove_empty_dirs(self):
        found = []
        for dp, _, _ in self._walk():  # never protected folders, transfers in progress or root-level "_" folders
            if dp != self.root:
                found.append(dp)
        for dp in reversed(found):  # deepest first
            try:
                if not os.listdir(dp):
                    os.rmdir(dp)
            except OSError:
                pass

    def _clear_leftovers(self):
        """What a run that died (power cut) was still writing: a half-unpacked pack, or the copy of a track being
        edited. The pack and the track are intact. The names carry a run id, so no file of the user's matches."""
        for dp, dirs, files in os.walk(self.root):
            for d in dirs:
                p = os.path.join(dp, d)
                if OWN_STAGING.match(d) and self._in_inbox(p) and not self.left_alone(p) and not os.path.isjunction(p):
                    shutil.rmtree(p, ignore_errors=True)
            dirs[:] = [d for d in dirs if _descend(dp, d, self.root) and not self.left_alone(os.path.join(dp, d))]
            for n in files:
                p = os.path.join(dp, n)
                if TEMP_COPY.search(n) and os.path.isfile(TEMP_COPY.sub("", p)) and not self.left_alone(p):
                    _remove_temp(p)

    # ---------- archives ----------

    def pending_archives(self):
        done = self._done_archives()
        out = []
        for dp, dirs, files in os.walk(self.root):
            self._check_cancel()
            # _entrada included (packs inside packs); _quarentena, _Backup, junctions excluded
            dirs[:] = [d for d in dirs if _descend(dp, d, self.root) and not self.left_alone(os.path.join(dp, d))]
            split = {pack for pack, number in map(_rar_part, files) if number == 1}
            for n in files:
                p = os.path.join(dp, n)
                if self.left_alone(p):
                    continue
                pack, number = _rar_part(n)
                if number > 1 and pack in split:
                    continue  # comes out with the first file of the pack
                aid = self._archive_id(p) if os.path.splitext(n)[1].lower() in ARCHIVES else None
                if aid and aid not in done:
                    out.append(p)
        return sorted(out)

    def _archive_id(self, p):
        try:
            st = os.stat(p)
            rel = os.path.normcase(os.path.relpath(p, self.root))
            return f"{rel}|{st.st_size}|{st.st_mtime_ns}"
        except OSError:  # vanished (e.g. moved by the download client)
            return None

    def _done_archives(self):
        value = _read_json(os.path.join(self.data, "extraidos.json"), [])
        return set(value) if isinstance(value, list) else set()

    def step_extract(self):
        seven = _find_7zip()
        tried = set()
        while True:  # again for archives found inside the packs just extracted (CD1.zip, CD2.zip...)
            archives = [a for a in self.pending_archives() if a not in tried]
            if not archives:
                return
            tried.update(archives)
            self._extract(archives, seven)

    def _extract(self, archives, seven):
        done = self._done_archives()
        inbox = os.path.join(self.root, INBOX)
        for i, a in enumerate(archives, 1):
            self._tick("extract", i, len(archives), os.path.basename(a))
            stem = os.path.splitext(RAR_PART.sub(".rar", os.path.basename(a)))[0].strip(" .")
            # an archive inside a pack is extracted next to it, so the pack name still gives the genre
            parent = os.path.dirname(a) if self._in_inbox(a) else inbox
            if self.left_alone(parent):  # _entrada protected: nowhere to extract to
                self.errors.append(t("err.protected_target", path=a))
                continue
            out, k = os.path.join(parent, stem), 2
            while os.path.lexists(out):
                out, k = os.path.join(parent, f"{stem} ({k})"), k + 1
            aid = self._archive_id(a)
            part, part_created, logged = "", False, False
            try:
                later = _later_parts(a)
                self._extracted_archives += 1
                if self._extracted_archives > MAX_ARCHIVES:
                    raise RuntimeError(t("err.archive_many", n=self._extracted_archives))
                os.makedirs(parent, exist_ok=True)
                part = os.path.join(parent, f"{self.run_id}-{self._extracted_archives}{STAGING}")
                os.mkdir(part)  # only this run's newly created folder may be removed on failure
                part_created = True
                if a.lower().endswith(".zip"):
                    self._unzip(a, part)
                elif seven:
                    self._un7z(seven, a, part)
                else:
                    raise RuntimeError(t("err.need_7zip"))
                members = {os.path.relpath(p, part): _file_identity(p) for p in _regular_files(part)}
                self._write_log("extraido", aid or a, out, json.dumps(members, ensure_ascii=True))
                logged = True
                os.rename(part, out)
            except Cancelled:
                if part_created:
                    shutil.rmtree(part, ignore_errors=True)
                raise
            except Exception as e:
                if part_created:
                    shutil.rmtree(part, ignore_errors=True)
                if logged:
                    self._write_log("falhou", aid or a, out)
                self.errors.append(f"{os.path.basename(a)}: {e}")
                continue
            done.update([aid or a, *filter(None, map(self._archive_id, later))])
            _write_json(os.path.join(self.data, "extraidos.json"), sorted(done))
            self.report["archives_extracted"] += 1
            if self.opts.delete_archives and self.trash(a):
                self.report["archives_trashed"] += 1
                for other in later:
                    self.trash(other)

    def _check_archive(self, total, count, packed):
        members, unpacked = self._extracted_members + count, self._extracted_bytes + total
        if members > MAX_MEMBERS:
            raise RuntimeError(t("err.archive_many", n=members))
        if packed and total > RATIO_MIN_BYTES and total / packed > MAX_RATIO:
            raise RuntimeError(t("err.archive_bomb"))
        if unpacked > MAX_RUN_EXTRACTED:
            raise RuntimeError(t("err.archive_run_size"))
        if total > shutil.disk_usage(self.root).free - FREE_MARGIN:
            raise RuntimeError(t("err.no_space", gb=round(total / (1 << 30), 1)))
        self._extracted_members, self._extracted_bytes = members, unpacked  # a refused pack doesn't use up the limits

    def _unzip(self, a, out):
        with zipfile.ZipFile(a) as z:
            infos = z.infolist()
            if any(i.flag_bits & 1 for i in infos):
                raise RuntimeError(t("err.archive_password"))
            self._check_archive(sum(i.file_size for i in infos), len(infos), sum(i.compress_size for i in infos))
            names = [os.path.normcase(os.path.normpath(i.filename.replace("/", os.sep))) for i in infos]
            if len(names) != len(set(names)):
                raise RuntimeError(t("err.archive_names"))
            written = set()
            for info in infos:
                if self.cancel.is_set():
                    raise Cancelled()
                target = os.path.normcase(z.extract(info, out))  # drops absolute paths and '..'
                if not info.is_dir():
                    if target in written:  # 'Who?.wav' and 'Who_.wav' get the same name on Windows
                        raise RuntimeError(t("err.archive_names"))
                    written.add(target)

    def _un7z(self, seven, a, out):
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        listing = subprocess.run([seven, "l", "-slt", "-ba", a], capture_output=True, text=True, errors="replace",
                                 stdin=subprocess.DEVNULL, creationflags=flags)
        if re.search(r"^Encrypted = \+$|^Enter password", listing.stdout, re.M):
            raise RuntimeError(t("err.archive_password"))
        sizes = [int(m) for m in re.findall(r"^Size = (\d+)$", listing.stdout, re.M)]
        if listing.returncode != 0 or not sizes:  # can't see inside: don't extract blind
            raise RuntimeError(t("err.archive_list"))
        packed = sum(int(m) for m in re.findall(r"^Packed Size = (\d+)$", listing.stdout, re.M))
        self._check_archive(sum(sizes), len(sizes), packed)
        # -aou: 'Track.mp3' and 'track.mp3' are the same name on Windows; the second gets a number, never skipped
        proc = subprocess.Popen([seven, "x", a, f"-o{out}", "-aou", "-y", "-bso0", "-bsp0", "-snl-"],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                creationflags=flags)
        while True:
            try:
                err = proc.communicate(timeout=0.5)[1]
                break
            except subprocess.TimeoutExpired:
                if self.cancel.is_set():
                    proc.kill()
                    proc.communicate()
                    raise Cancelled()
        if proc.returncode != 0:
            raise RuntimeError(err.decode(errors="replace").strip()[:200] or f"7-Zip erro {proc.returncode}")

    # ---------- genre ----------

    def plan_genre(self, path, info=None):
        info = info or read_info(path)
        rel = os.path.relpath(path, self.root).split(os.sep)
        pack = rel[1] if os.path.normcase(rel[0]) == os.path.normcase(INBOX) and len(rel) > 2 else None
        g = self.overrides.get(self.override_key(path, info))
        if g == NO_GENRE:  # taken out of a guessed genre on purpose
            return NO_GENRE
        g = ALIAS.get(g) or g  # found online by an older version, in a folder that is now part of another
        g = normalize_genre(info["genre"]) or g
        if g:
            return g
        folder, name = genre_from_folder(path, pack), normalize_genre(genre_from_name(path) or "")
        # a remix says more about itself than the pack it came in; a track already in a genre folder stays there
        return (name or folder if self._in_inbox(path) else folder or name) or NO_GENRE

    def step_organize(self):
        files = [p for p in self.audio_files() if self._step_scope(p, self.opts.organize_all)
                 or self.opts.site_names]
        infos = self._read_all(files, "organize")
        inbox_names, outside, sites = self.rename_plan(files, infos)
        self._pending -= {os.path.normcase(p) for p in files if p not in outside}  # nothing to ask about them
        # without 'Artist - Title' names only the site comes out: the question must say so
        kind = "new_sites" if all(n == clean_file_name(p, infos[p]["artist"], infos[p]["bpm"])
                                  for p, n in outside.items()) else "new"
        answer = bool(outside and self.ask_rename) and self.ask_rename(sorted(outside.items()), kind)
        if outside and not answer:
            for p in outside if answer is not None else ():  # "No": known from now on, never asked again
                self._settle(p)
            outside = {}  # None: nobody was there to answer, so they stay new and the next run asks again
        # tracks you already had: the site comes out of the name only after a yes (asked every run while it's on)
        if sites and not (self.ask_rename and self.ask_rename(sorted(sites.items()), "sites")):
            sites = {}
        names = {**inbox_names, **outside, **sites}
        for i, p in enumerate(files, 1):
            self._tick("organize", i, len(files), os.path.basename(p))
            if not self._step_scope(p, self.opts.organize_all):
                name = sites.get(p)  # explicit old-name option only; never move it to another folder
                if name and self.move(p, os.path.dirname(p), name):
                    self.report["site_names"] += 1
                continue
            if infos[p]["unreadable"] and not self._in_inbox(p):
                # damaged tags: we can't tell its genre, so it stays where it is (it may have been placed by hand)
                self.report["unreadable"] += 1
                self.errors.append(t("err.unreadable", path=p))
                continue
            g = self.plan_genre(p, infos[p])
            name = names.get(p)
            if self.in_place(p, g):
                dst = self.move(p, os.path.dirname(p), name) if name else None  # right folder: only the new name
            else:
                dst = self.move(p, self.target_dir(g), name)
                if dst:
                    self.report[f"moved|{self.label(g)}"] += 1
            if dst and name and os.path.basename(dst) == name:
                self.report["site_names" if p in sites else "renamed"] += 1
                self._settle(dst)  # done: known from now on
        inbox = os.path.join(self.root, INBOX)
        if os.path.isdir(inbox):
            done = self._done_archives()
            for dp, _, fs in self._walk(inbox):  # covers, .nfo, .url... and inner archives already extracted
                for n in fs:
                    p = os.path.join(dp, n)
                    ext = os.path.splitext(n)[1].lower()
                    if self.left_alone(p):
                        continue
                    leftover_pack = (ext in ARCHIVES and self._archive_id(p) in done
                                     and (os.path.normcase(dp) != os.path.normcase(inbox) or self.opts.delete_archives))
                    if (ext in JUNK_EXT or leftover_pack) and self.trash(p):
                        self.report["junk_trashed"] += 1
        self.remove_empty_dirs()

    # ---------- duplicates ----------

    @staticmethod
    def _score(path, dur, title="", format_hint=""):
        # DJ preference: Extended Mix (file name or title tag), then longest, then lossless, then bigger file
        ext = bool(re.search(r"extended", os.path.basename(path) + " " + (title or ""), re.I))
        try:
            size = os.path.getsize(path)
        except OSError:  # vanished during the run
            size = -1
        return ext, round(dur), (format_hint or os.path.splitext(path)[1].lower()) in LOSSLESS, size

    def _losers(self, group, infos):
        """Sorted best first. The same version (e.g. two 'Original Mix') with clearly different lengths is
        a different recording, not a copy: it stays."""
        best, rest = group[0], group[1:]
        best_version = version_label(best[0], infos[best[0]])
        out = []
        for p, dur in rest:
            if compatible_versions(version_label(p, infos[p]), dur, best_version, best[1]):
                out.append(p)
        return out

    def _load_deferred(self):
        """Read the inbox decisions under the library lock. Changed or missing pairs can be reviewed afresh."""
        self._deferred_items = read_deferred(self.root)
        self._deferred_pairs = {}
        for key, signature in self._deferred_items.items():
            if not key.startswith("dup|") or not isinstance(signature, list) or len(signature) != 5:
                continue
            path, keep = key[4:], signature[2]
            if not isinstance(keep, str) or not all(_direct_library_path(self.root, p, self.resolved_root)
                    and not self.left_alone(p, include_unticked=True) for p in (path, keep)):
                continue
            try:
                a, b = os.stat(path), os.stat(keep)
            except OSError:
                continue
            if signature == [a.st_size, a.st_mtime_ns, keep, b.st_size, b.st_mtime_ns]:
                self._deferred_pairs[os.path.normcase(path)] = os.path.normcase(keep)
        self._deferred_members = set(self._deferred_pairs) | set(self._deferred_pairs.values())

    def _follow_deferred(self, source, destination):
        """Keep deferred pairs attached to the same copies when this organizer moves or edits them."""
        src, dst = os.path.normcase(source), os.path.normcase(destination)
        if src not in self._deferred_members:
            return
        state_path = os.path.join(self.data, DEFERRED_FILE)
        items = self._deferred_items  # the library lock spans this operation, including every subsequent move
        st = os.stat(destination)
        stamp = [st.st_size, st.st_mtime_ns]
        for path, keep in list(self._deferred_pairs.items()):
            if src not in (path, keep):
                continue
            signature = items.pop("dup|" + path)
            del self._deferred_pairs[path]
            if path == src:
                path = dst
                signature[:2] = stamp
            if keep == src:
                keep = dst
                signature[2:] = [destination, *stamp]
            self._deferred_pairs[path] = keep
            items["dup|" + path] = signature
        self._deferred_members = set(self._deferred_pairs) | set(self._deferred_pairs.values())
        _write_json(state_path, items)

    def _file_digest(self, path, start=0, end=None):
        try:
            with open(path, "rb") as f:
                before = os.fstat(f.fileno())
                digest = hashlib.sha256()
                f.seek(start)
                left = (before.st_size if end is None else end) - start
                while left > 0 and (chunk := f.read(min(1024 * 1024, left))):
                    if self.cancel.is_set():
                        raise Cancelled()
                    digest.update(chunk)
                    left -= len(chunk)
                after = os.stat(path)
                if (os.path.samestat(before, after) and before.st_size == after.st_size
                        and before.st_mtime_ns == after.st_mtime_ns):
                    return digest.digest()
        except OSError:
            pass
        return None

    def _audio_key(self, path):
        """Digest of a track's audio only (tags left out), or None. Remembers size and modified time
        from before reading, so _unchanged_since_hash can tell if the file changed afterwards."""
        if path not in self._audio_keys:
            digest = sig = None
            try:
                st = os.stat(path)
                sig = (st.st_size, st.st_mtime_ns)
                span = audio_range(path)
                digest = self._file_digest(path, *span) if span else None
            except OSError:
                pass
            self._audio_keys[path] = (digest, sig)
        return self._audio_keys[path][0]

    @staticmethod
    def _audio_size(path, info):
        """Bytes of audio (0: unknown, -1: can't read it), noted in info when it did not come with the tags.
        Readings kept by versions up to 1.11.6 only have it for MP3s."""
        if not info.get("audio_size"):
            try:
                span = audio_range(path)
                info["audio_size"] = span[1] - span[0] if span else 0
            except OSError:
                return -1
        return info["audio_size"]

    def _unchanged_since_hash(self, *paths):
        for p in paths:
            sig = self._audio_keys.get(p, (None, None))[1]
            if sig is None:
                continue
            try:
                st = os.stat(p)
            except OSError:
                return False
            if (st.st_size, st.st_mtime_ns) != sig:
                return False
        return True

    def _placed(self, p):
        """In a genre folder: not in _entrada, Sem Genero or Outros, nor loose at the top of the library."""
        k = os.path.normcase(p)
        return os.path.dirname(k) != os.path.normcase(self.root) and not self._in_inbox(p) and not any(
            k.startswith(os.path.normcase(self.target_dir(g)) + os.sep) for g in (NO_GENRE, OTHER))

    def _duplicate_details(self, infos, copies=None, *, review=False, contents=True, step="dedupe_scan"):
        """Remember every recording of the songs with duplicates (copies: only of these), whatever its version or size.
        Only copies with the size of another one (whole file, or its audio) can be identical: only those are read
        in full. contents=False: not even those; whoever needs identical() reads that pair later."""
        self.dup_details = {}
        groups = defaultdict(set)
        for p in self.dup_best if copies is None else copies:
            groups[self._dup_groups[p][0]].update(self._dup_groups[p])
        total, done, reviewed = sum(map(len, groups.values())), 0, {}
        for paths in groups.values():
            stamps, counts = {}, Counter()
            for p in paths:
                try:
                    st = os.stat(p)
                    stamps[p] = st.st_size, st.st_mtime_ns
                    if contents:
                        self._audio_size(p, infos[p])
                except OSError:
                    stamps[p] = None, None
                counts.update({("file", stamps[p][0]), ("audio", infos[p].get("audio_size"))})
            for p, (size, modified) in stamps.items():
                done += 1
                self._tick(step, done, total, os.path.basename(p))
                same_file = size is not None and counts["file", size] > 1
                same_audio = bool(infos[p].get("audio_size")) and counts["audio", infos[p]["audio_size"]] > 1
                audio = digest = None
                if contents and (same_file or same_audio):
                    audio = self._audio_key(p)  # first: notes size and modified time before any read
                    if same_file or review:
                        digest = self._file_digest(p)
                    reviewed[os.path.normcase(p)] = digest
                elif contents and size is not None:
                    self._audio_keys.setdefault(p, (None, (size, modified)))
                    reviewed[os.path.normcase(p)] = size, modified
                self.dup_details[p] = DuplicateTrack(version_label(p, infos[p]), infos[p]["duration"], digest,
                                                     self._step_scope(p, self.opts.dedupe_all)
                                                     and os.path.normcase(p) not in self._deferred_members, audio,
                                                     (size, infos[p].get("audio_size")))
        if review and contents:
            self.snapshot = LibrarySnapshot(self.snapshot.files, reviewed)

    def find_duplicates(self, infos, *, include_deferred=False):
        """Copies to remove (best kept: see _score). 'Only new tracks': only new copies are removed.
        Also fills self.dup_best (copy removed -> copy kept) for the review list."""
        groups = defaultdict(list)
        names = {os.path.basename(p).casefold() for p in infos}
        for p, info in infos.items():
            if info["unreadable"] or os.path.normcase(p) in self._deferred_pairs:
                continue
            name = self._numbered_moves.get(p, p)
            plain = _COPY_NUMBER.sub("", name)
            if os.path.basename(plain).casefold() in names:  # 'Luz (1).wav' next to 'Luz.wav': downloaded again
                name = plain
            key = track_key(name, self.opts.merge_versions, info)
            if key:
                groups[key].append((p, info["duration"]))

        def keep_priority(entry):
            path, duration = entry
            origin = self._origin(path)
            score = self._score(path, duration, infos[path]["title"], infos[path].get("format", ""))
            payload_size = self._audio_size(path, infos[path]) or score[3]
            return (not self._step_scope(path, self.opts.dedupe_all), os.path.normcase(path) in self._deferred_members,
                    score[:3], payload_size, score[3], not self._in_inbox(origin), origin)

        out = []
        self.dup_best, self._dup_groups = {}, {}
        for v in join_spellings(groups).values():
            self._check_cancel()
            if len(v) > 1 and any(self._step_scope(p, self.opts.dedupe_all) for p, _ in v):
                priorities = {p: keep_priority((p, duration)) for p, duration in v}
                ranked = sorted(v, key=lambda entry: priorities[entry[0]], reverse=True)
                best = ranked[0][0]
                if not self._placed(self._origin(best)):
                    # Preserve the library path when the top-ranked recording already has an identical copy there.
                    best_digest = None
                    for index, (p, _) in enumerate(ranked[1:], 1):
                        if priorities[p][:4] != priorities[best][:4]:
                            break
                        if self._placed(self._origin(p)):
                            best_digest = best_digest or self._audio_key(best) or self._file_digest(best)
                            if best_digest and best_digest == (self._audio_key(p) or self._file_digest(p)):
                                ranked.insert(0, ranked.pop(index))
                                break
                chosen = self._keeper_choices.get(self._origin(ranked[0][0]))
                if chosen:
                    for index, (p, _) in enumerate(ranked):
                        if self._origin(p) == chosen:
                            ranked.insert(0, ranked.pop(index))
                            break
                # Only new tracks: an existing copy outside the removal scope always stays.
                losers = [p for p in self._losers(ranked, infos)
                          if self._step_scope(p, self.opts.dedupe_all) and os.path.normcase(p) not in self._deferred_members
                          and not self.left_alone(p, include_unticked=self._origin(p) in (self._reviewed_duplicates or {}))]
                self.dup_best.update((p, ranked[0][0]) for p in losers)
                self._dup_groups.update(dict.fromkeys(losers, [p for p, _ in ranked]))
                out += losers
        if include_deferred and self._deferred_pairs:
            by_key = {os.path.normcase(p): p for p in infos}
            for path, keep in self._deferred_pairs.items():
                if path in by_key and keep in by_key:
                    self.dup_best[by_key[path]] = by_key[keep]
                    self._dup_groups[by_key[path]] = [by_key[keep], by_key[path]]
                    out.append(by_key[path])
        return out

    def _pair_identical(self, copies, approved=(), same=DuplicateTrack.identical):
        """Pair each copy with one that has the same contents, when there is one, even if the best copy of that song is
        another recording: three equal MP3s next to a WAV are two too many. Of several alike, the one that already was in
        a genre folder stays. approved: copies the user agreed to remove; another one like them goes for the same reason.
        -> the copies that have a pair. Needs _duplicate_details()."""
        paired = set()
        for p in sorted(reversed(copies), key=lambda p: self._placed(self._origin(p))):
            twin = next((q for q in self._dup_groups[p] if q != p and q not in paired
                         and same(self.dup_details[p], self.dup_details[q])), None)
            if twin:
                paired.add(p)
                self.dup_best[p] = self.dup_best[twin] if twin in approved else twin
        return paired

    def step_dedupe(self, reviewed_only=False):
        # unticked tracks still count as copies (the list promised 'X goes, Y stays' even if Y was unticked),
        # they are just never the one removed (find_duplicates skips left_alone)
        kept = [p for p in self._skip_paths if not self.left_alone(p, include_unticked=True)
                and os.path.isfile(p) and is_audio(p)]
        if self.only_new:
            self._fresh.update(os.path.normcase(p) for p in kept if self.is_new(p))
        # A reviewed removal compares the contents of both files again right before it moves one.
        infos = self._read_all(list(self.audio_files()) + kept, "dedupe_scan", reuse=reviewed_only)
        self._audio_keys = {}  # path -> (audio digest, (size, mtime) before reading)
        losers = [p for p in self.find_duplicates(infos) if os.path.exists(p)]
        approved, unlisted = {}, losers
        pending = {self._origin(p) for p in losers}
        if self._reviewed_duplicates is not None:
            # Moves, renames and newly extracted tracks can change the match after Preview.
            unlisted = []
            pending.update(self._reviewed_duplicates)
            for p in losers:
                original = self._origin(p)
                keep = self._reviewed_duplicates.get(original)
                keep = keep and next((q for q in self._dup_groups[p] if q != p and self._origin(q) == keep), None)
                if keep and os.path.isfile(keep):
                    approved[p] = self.dup_best[p] = keep
                elif not reviewed_only and self._in_inbox(original) and original not in self._start_paths:
                    unlisted.append(p)  # it was still inside its pack when the list was made: nobody could tick it
        self._duplicate_details(infos, unlisted)
        identical = self._pair_identical(unlisted, approved)
        losers = [p for p in losers if p in approved or p in identical]
        losers.sort(key=lambda p: self.dup_best[p] not in approved and self.dup_best[p] not in identical)
        pending -= {self._origin(p) for p in losers}
        if pending:
            self.report["dups_review"] += len(pending)
        for i, p in enumerate(losers, 1):
            self._tick("dedupe_remove", i, len(losers), os.path.basename(p))
            keep = self.dup_best[p]
            if not os.path.isfile(keep) or not self._unchanged_since_hash(p, keep):
                self.report["dups_review"] += 1
            elif self._expected_digests is not None and p in approved and not all(
                    self._matches_reviewed_file(path) for path in (p, keep)):
                self.report["dups_review"] += 1
                self.errors.append(t("plan.stale") + " " + p)
            elif self.trash(p):
                self.report["dups_trashed"] += 1

    def _matches_reviewed_file(self, path):
        expected = self._expected_digests.get(self._origin(path))
        if isinstance(expected, tuple):
            try:
                st = os.stat(path)
            except OSError:
                return False
            return expected == (st.st_size, st.st_mtime_ns)
        return expected is not None and expected == self._file_digest(path)

    # ---------- online ----------

    def step_online(self):
        look = Lookup(self.data, self.keys.get("discogs_token", ""), self.keys.get("lastfm_api_key", ""),
                      self.opts.musicbrainz, self.cancel)
        if not look.available:
            self.errors.append(t("err.online_skipped"))
            return
        base = self.target_dir(NO_GENRE)
        files = [p for p in self.audio_files(base) if self._step_scope(p, self.opts.online_all)] if os.path.isdir(base) else []
        try:
            for i, p in enumerate(files, 1):
                self._tick("online", i, len(files), os.path.basename(p))
                info = self._info(p)
                write_genre = self.opts.write_tags and self._step_scope(p, self.opts.write_tags_all)
                okey = self.override_key(p, info)
                if info["unreadable"] or self.overrides.get(okey) == NO_GENRE:
                    continue
                terms = search_terms(p)
                g, src = look.genre(*terms) if terms else (None, None)
                if not g:
                    continue
                dst = self.move(p, self.target_dir(g), reason="online")
                if not dst:
                    continue
                self._write_log("genero", dst, g, src, okey, self.overrides.get(okey, ""))
                self.overrides[okey] = g
                self.report[f"online|{g}"] += 1
                if write_genre:
                    try:
                        self._edit_tags(dst, genre=g)  # the tag is what other apps (rekordbox) read
                    except Exception as e:
                        self.errors.append(f"{os.path.basename(dst)}: {e}")
                if i % 25 == 0:
                    look.save()
                    _write_json(self._overrides_path, self.overrides)
        finally:
            look.save()
            _write_json(self._overrides_path, self.overrides)
            for problem in look.problems:
                msg = t("err.online_source", error=problem)
                if msg not in self.errors:
                    self.errors.append(msg)

    # ---------- BPM ----------

    def _loose_unsorted(self):
        files = []
        for top in (NO_GENRE, OTHER):
            d = self.target_dir(top)
            for d in (d, os.path.join(d, self.names["bpm_unknown"])):  # loose ones, and those nobody could measure yet
                if os.path.isdir(d) and not self.left_alone(d):
                    for n in os.listdir(d):
                        p = os.path.join(d, n)
                        if (is_audio(n) and os.path.isfile(p) and not os.path.islink(p)
                                and not getattr(os.path, "isjunction", lambda _: False)(p) and not TEMP_COPY.search(n)):
                            hit, value = self._cached_bpm(p)
                            if os.path.basename(d) != self.names["bpm_unknown"] or not hit or value:
                                files.append(p)
        return [p for p in files if self._step_scope(p, self.opts.bpm_all) and not self.left_alone(p)]

    def _cached_bpm(self, p):
        try:
            st = os.stat(p)
            key = f"{st.st_mtime_ns}:{_content_fp(p, st.st_size)}"
            if key in self._bpm_cache:
                return True, self._bpm_cache[key]
        except OSError:
            pass
        return False, None

    def _measure_bpm(self, p):
        hit, value = self._cached_bpm(p)
        if not hit:
            value = bpm_mod.bpm_of(p)
            try:
                st = os.stat(p)
                self._bpm_cache[f"{st.st_mtime_ns}:{_content_fp(p, st.st_size)}"] = value
            except OSError:
                pass
        return value

    def step_bpm(self):
        files = self._loose_unsorted()
        ex = ThreadPoolExecutor(4)
        try:
            for done, (p, b) in enumerate(zip(files, ex.map(self._measure_bpm, files)), 1):
                self._tick("bpm", done, len(files), os.path.basename(p))
                here = os.path.dirname(p)
                unknown = os.path.basename(here) == self.names["bpm_unknown"]
                if unknown and not b:
                    continue  # still unknown
                if self.move(p, os.path.join(os.path.dirname(here) if unknown else here, bpm_mod.bucket(b, self.names)), reason="bpm"):
                    self.report["bpm_sorted"] += 1
        finally:
            ex.shutdown(wait=True, cancel_futures=True)  # on cancel: don't measure the rest
            try:
                _write_json(self._bpm_cache_path, {"version": BPM_CACHE_VERSION, "items": self._bpm_cache})
            except OSError as e:
                self.errors.append(f"{self._bpm_cache_path}: {e}")

    # ---------- tags ----------

    def site_cover_map(self, files, infos):
        """{track: ids of its images that are a site's ad or generic store art} (the images themselves are not kept)."""
        site = SiteCovers(MARKED_COVERS)
        files = [p for p in files if not infos[p]["unreadable"] and infos[p]["cover"]]
        out = {}
        ex = ThreadPoolExecutor(8)
        try:
            for i, (p, pics) in enumerate(_batched(ex, pictures, files), 1):
                if i % 50 == 0 or i == len(files):
                    self._tick("covers", i, len(files), os.path.basename(p))
                bad = [cover_digest(d) for d in pics if site.is_site(d)]
                if bad:
                    out[p] = bad
        finally:
            ex.shutdown(wait=True, cancel_futures=True)
        return out

    def step_covers(self):
        """Tracks without cover art get the cover of a release they are on: Deezer first (no key), then Discogs (with
        its key). Only a result whose artist and title match is used. A real cover is never replaced; a site's ad
        comes out (with site_covers) and stays out even when no real cover is found."""
        token = self.keys.get("discogs_token", "")
        sources = [Deezer(self.data, self.cancel)] + ([Discogs(self.data, token, self.cancel)] if token else [])
        files = [p for p in self.audio_files() if self._in_scope(p)
                 or (self.opts.covers and self.opts.covers_all)
                 or (self.opts.site_covers and self.opts.site_covers_all)]
        infos = self._read_all(files, "covers")
        bad = self.site_cover_map([p for p in files if self._step_scope(p, self.opts.site_covers_all)], infos) if self.opts.site_covers else {}
        todo = [p for p in files if p in bad
                or (self.opts.covers and self._step_scope(p, self.opts.covers_all)
                    and not infos[p]["unreadable"] and not infos[p]["cover"])]
        site = SiteCovers(MARKED_COVERS)
        try:
            for i, p in enumerate(todo, 1):
                self._tick("covers", i, len(todo), os.path.basename(p))
                drop = bad.get(p, [])
                try:
                    data, asked = None, True
                    if not drop or all(cover_digest(d) in drop for d in pictures(p)):  # no real cover left
                        data, asked = self._find_cover(p, sources, site)
                    if drop and not asked:
                        self.report["site_covers_later"] += 1  # no answer from the internet: next time
                        continue
                    if (drop or data) and self._change_cover(p, drop, data):
                        self.report["site_covers_out"] += bool(drop)
                        self.report["covers_added"] += bool(data)
                except Cancelled:
                    raise
                except Exception as e:
                    self.errors.append(f"{os.path.basename(p)}: {e}")
                if i % 25 == 0:
                    for src in sources:
                        src.save()
        finally:
            for src in sources:
                src.save()
                if getattr(src, "problem", ""):
                    msg = t("err.online_source", error=src.problem)
                    if msg not in self.errors:
                        self.errors.append(msg)
        self.report = +self.report  # no zero lines in the summary

    def _find_cover(self, p, sources, site):
        """(image or None, True when every source answered). Generic art from a source doesn't count as an answer."""
        terms = search_terms(p)
        asked = True
        for src in sources if terms else []:
            url = src.cover(*terms)
            data = src.image(url, os.path.join(self.data, "capas")) if url else None
            if data and not site.is_site(data):
                return data, True
            if url is None or (url and not data):  # couldn't ask, or the image didn't come
                asked = False
        if self.cancel.is_set():
            raise Cancelled()
        return None, asked

    def _change_cover(self, p, drop, data):
        """Takes the images with the `drop` ids out and puts `data` in (only if no other cover is left), on a verified copy; logged
        first, with the removed images kept, so Undo puts everything back. False when there was nothing to change."""
        tmp = f"{p}.ck-{self.run_id}{os.path.splitext(p)[1]}"
        rows, logged = [], []
        try:
            shutil.copy2(p, tmp)
            before = read_info(tmp)["duration"]
            records = picture_records(tmp)
            gone = [r for r in records if cover_digest(base64.b64decode(r["data"])) in drop]
            for digest in set(drop):
                remove_cover(tmp, digest)
            left = len(pictures(tmp))
            data = None if left else data
            if not gone and not data:
                return False
            for record in reversed(gone):  # Undo reverses rows: covers are reinserted in their original order
                packed = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
                key = hashlib.sha1(packed).hexdigest()[:20] + ".json"
                keep = os.path.join(self.data, REMOVED_COVERS, key)
                if not os.path.exists(keep):
                    os.makedirs(os.path.dirname(keep), exist_ok=True)
                    with open(keep + ".tmp", "wb") as fh:
                        fh.write(packed)
                    os.replace(keep + ".tmp", keep)
                rows.append(("capa_fora", p, key))
            if data:
                rows.append(("capa", p, cover_digest(data)))
            for r in rows:
                self._write_log(*r)
                logged.append(r)
            self._forget(p)
            if data:
                set_cover(tmp, data)
            check = read_info(tmp)
            if check["unreadable"] or check["cover"] != bool(left or data) or (
                    before and abs(check["duration"] - before) > 0.5):
                raise RuntimeError(t("err.tag_check"))
            os.replace(tmp, p)
        except BaseException:
            for _, a, b in logged:
                self._write_log("falhou", a, b)  # not changed: Undo skips these entries
            raise
        finally:
            _remove_temp(tmp)
        self._follow_deferred(p, p)
        return True

    def repeated_covers(self):
        """For 'Repeated covers': read-only look at every embedded image."""
        files = list(self.audio_files())

        def one(p):
            pics = pictures(p)
            return [(d, read_info(p)["artist"]) for d in pics] if pics else []

        def covers():
            ex = ThreadPoolExecutor(8)
            try:
                for i, (p, found) in enumerate(_batched(ex, one, files), 1):
                    if i % 50 == 0 or i == len(files):
                        self._tick("covers_scan", i, len(files), os.path.basename(p))
                    yield from found
            finally:
                ex.shutdown(wait=True, cancel_futures=True)
        return repeated(covers(), SiteCovers(MARKED_COVERS))

    def step_tags(self):
        files = [p for p in self.audio_files() if self._in_scope(p)
                 or (self.opts.write_tags and self.opts.write_tags_all)
                 or (self.opts.clean_sites and self.opts.clean_sites_all)]
        for i, p in enumerate(files, 1):
            self._tick("tags", i, len(files), os.path.basename(p))
            try:
                info = self._info(p)
                if info["unreadable"]:
                    continue  # damaged tags: never write into them
                genre, key = (self._genre_decision(p, info["genre"])
                              if self.opts.write_tags and self._step_scope(p, self.opts.write_tags_all)
                              else (None, None))
                clean = bool(self.opts.clean_sites and self._step_scope(p, self.opts.clean_sites_all)
                             and (clean_sites(p, write=False) if info["sites"] is None else info["sites"]))
                if genre is None and not clean:
                    continue
                g, s = self._edit_tags(p, genre=genre, clean=clean)
                if g:
                    self.report[key] += 1
                if s:
                    self.report["sites_cleaned"] += 1
            except Exception as e:
                self.errors.append(f"{os.path.basename(p)}: {e}")

    def _genre_decision(self, p, raw=None):
        """-> (new genre or None to leave it, report key)."""
        raw = raw_genre(p) if raw is None else raw
        canonical = canonical_genre_tag(raw)
        if canonical is not None and canonical != raw:
            return canonical, "genre_tag_fixed"
        top = os.path.relpath(p, self.root).split(os.sep)[0]
        if top in (self.names[NO_GENRE], self.names[OTHER]):
            multiple = bool(LIST_SEP.search(raw))
            if multiple:
                first, _ = genre_tag_choice(raw)
                if first is not None:
                    return first, "genre_tag_fixed"
            if SPAM.search(raw):
                return "", "genre_spam_cleared"
            if (multiple or raw.strip().isdecimal() or is_ambiguous_genre_tag(raw)
                    or " ".join(raw.split()).title() in GENERIC_CYRILLIC_GENRES):
                return "", "genre_tag_fixed"
            return None, None
        here = os.path.basename(os.path.dirname(p))
        if not self.in_place(p, here):
            return None, None  # not inside a genre folder
        # keep a more specific tag that maps to this folder (e.g. "Afro House" inside House)
        genre = canonical_genre_tag(here) or here
        named = "" if raw.strip() else genre_from_name(p) or ""
        if normalize_genre(named) == here:
            genre = named  # 'Schranz', not just the folder it goes to (Hard Techno)
        if genre != raw and (normalize_genre(raw) != here or LIST_SEP.search(raw) or SPAM.search(raw)):
            return genre, "genre_tag_fixed"
        return None, None

    # ---------- run / preview ----------

    def run(self, expect=None, *, duplicates_only=False):
        """expect: library_snapshot() of the Preview whose list the user reviewed; checked under the lock, so a track
        arriving after the review is never organized on the strength of a list it was not on."""
        with library_lock(self.root):
            if duplicates_only and (not self.opts.dedupe or expect is None or self._reviewed_duplicates is None):
                raise StalePlan(t("plan.stale"))
            if expect is not None:
                try:
                    same = self.library_snapshot() == expect
                except (OSError, ValueError):
                    same = False
                if not same:
                    raise StalePlan(t("plan.stale"))
            self._run_infos = {}
            self._expected_digests = expect.digests if expect is not None and self._reviewed_duplicates is not None else None
            qroot = os.path.join(self.root, QUARANTINE)
            if os.path.lexists(qroot) and not _owns_quarantine(self.root):
                raise ValueError(t("err.quarantine_taken", path=qroot))
            self._load_deferred()
            if duplicates_only:
                self._fresh = self._new_tracks()
                try:
                    self.step_dedupe(reviewed_only=True)
                finally:
                    self._close_log()
                return self.report, self.errors
            _purge_quarantine(self.root, QUARANTINE_DAYS)  # here, not in __init__: Preview must not change anything
            prune_logs(self.data)
            return self._run()

    def _run(self):
        steps = [(self.opts.extract, self.step_extract), (True, self.step_organize), (self.opts.dedupe, self.step_dedupe),
                 (self.opts.online, self.step_online), (self.opts.bpm_folders, self.step_bpm),
                 (self.opts.write_tags or self.opts.clean_sites, self.step_tags), (self.opts.covers or self.opts.site_covers, self.step_covers)]
        self._clear_leftovers()
        renames = self.opts.rename_packs or self.opts.clean_sites
        if renames and self.known is not None:  # never-seen at the start: stay new if we stop before the question
            self._pending = {os.path.normcase(p) for p in self.audio_files() if self.is_new(p)}
        self._fresh = self._new_tracks()
        if self.only_new_first:
            self.report["only_new_first"] = 1
        self._start = self._identities()  # where/what every track was before this run: Undo puts them back there
        self._start_paths = {os.path.normcase(p) for p in self.audio_files()}
        try:
            for on, fn in steps:
                if on:
                    fn()
            self.remove_empty_dirs()
            self._finished = True  # not cancelled, no crash
        finally:
            try:
                if self.cancel.is_set() and not self._finished:
                    self._remember_moves()
                else:
                    self.save_inventory()
            except OSError as e:
                self.errors.append(f"{self._inventory_path}: {e}")
            finally:
                self._close_log()
        return self.report, self.errors

    def preview(self):
        """What a run would do with the files as they are now, without touching anything.
        Not included: tracks still inside packs, online results, site cleaning in tags (see log.preview_limits)."""
        with library_lock(self.root):
            return self._preview()

    def library_snapshot(self, files=None):
        """Tracks and packs as they are now (path, size, modified): the review list only holds while this is unchanged
        (a download finishing after the Preview would otherwise be organized without ever being on the list)."""
        out = {("only_new", self.only_new)}  # another window finishing a first organize changes what Organize does
        tracks = self.audio_files(include_unticked=True) if files is None else files
        for p in list(tracks) + self.pending_archives():
            self._check_cancel()
            try:
                st = os.stat(p)
                out.add((os.path.normcase(p), st.st_size, st.st_mtime_ns))
            except OSError:
                pass
        return LibrarySnapshot(frozenset(out))

    def _new_tracks(self):
        """'Only new tracks': the never-seen tracks outside _entrada (before the first run: none)."""
        new = set()
        for p in self.audio_files() if self.only_new else ():
            self._check_cancel()
            if self.is_new(p):
                new.add(os.path.normcase(p))
        return new

    def _preview(self):
        """Counts for the summary, and self.plan: one row per track that will change, for the review list
        ("move": new path, "rename_ask": new name if you say yes, "dup": the copy that stays, "tags": new genre)."""
        rep = Counter()
        self.plan, self.dup_best, self.dup_details = [], {}, {}  # repeat previews start clean
        if self.opts.extract:
            rep["archives_pending"] = len(self.pending_archives())
        self._fresh = self._new_tracks()
        files = list(self.audio_files())
        self.snapshot = self.library_snapshot(None if self._skip else files)
        infos = self._read_all(files, "preview", remember=True)  # all of them: duplicates are looked for in the whole library
        inbox_names, outside, sites = self.rename_plan(
            [p for p in files if self._step_scope(p, self.opts.organize_all) or self.opts.site_names], infos)
        move_targets, freed = set(), set()
        for p, info in infos.items():
            dst = p
            if self._step_scope(p, self.opts.organize_all):
                if info["unreadable"] and not self._in_inbox(p):
                    rep["unreadable"] += 1
                    continue
                g = self.plan_genre(p, info)
                name = inbox_names.get(p)
                needs_move = not self.in_place(p, g)
                if needs_move and self.left_alone(self.target_dir(g)):
                    rep["protected_target"] += 1  # Organize leaves it where it is
                elif needs_move or name:
                    target_dir = self.target_dir(g) if needs_move else os.path.dirname(p)
                    if name and os.path.normcase(os.path.join(target_dir, name)) in move_targets:
                        name = None
                    target = self._free_move_target(p, os.path.join(target_dir, name or os.path.basename(p)),
                                                    move_targets, freed)
                    if not needs_move and not name:
                        pass  # the proposed rename is no longer available
                    elif target is None:
                        rep["name_conflicts"] += 1
                    else:
                        if needs_move:
                            rep[f"to_move|{self.label(g)}"] += 1
                        if name:
                            rep["rename_pending"] += 1
                        move_targets.add(os.path.normcase(target))
                        freed.add(os.path.normcase(p))
                        dst = target
                        self.plan.append(("move", p, dst))
            elif p in sites:
                dst = os.path.join(os.path.dirname(p), sites[p])
            # the tag step runs after the move, on the new place (decided from the path and the tag text only)
            new_genre = (self._genre_decision(dst, info["genre"])[0]
                         if self.opts.write_tags and self._step_scope(p, self.opts.write_tags_all)
                         and not info["unreadable"] else None)
            if new_genre is not None:
                rep["tags_pending"] += 1
                self.plan.append(("tags", p, new_genre))
            if p in outside:
                self.plan.append(("rename_ask", p, outside[p]))
            if p in sites:
                self.plan.append(("site_name", p, sites[p]))
        rep["tracks"] = len(files)
        if self.only_new_first:
            rep["only_new_first"] = 1
        # counted from the list: tracks headed for a protected folder were left out above (Organize leaves them)
        rep["site_names_ask"] = sum(1 for k, _, _ in self.plan if k == "site_name")
        rep["rename_ask"] = sum(1 for k, _, _ in self.plan if k == "rename_ask")
        if self.opts.dedupe:
            self._load_deferred()
            dups = self.find_duplicates(infos)
            self._audio_keys = {}
            self._duplicate_details(infos, review=True, step="preview")
            self._pair_identical(dups)
            rep["dups_pending"] = len(dups)
            self.plan += [("dup", p, self.dup_best[p]) for p in dups]
        if self.opts.bpm_folders:
            rep["bpm_pending"] = len(self._loose_unsorted())
        if self.opts.covers:
            bare = [p for p, i in infos.items() if self._step_scope(p, self.opts.covers_all)
                    and not i["unreadable"] and not i["cover"]]
            rep["covers_pending"] = len(bare)
            self.plan += [("cover", p, t("plan.cover_detail")) for p in bare]
        if self.opts.site_covers:
            bad = self.site_cover_map([p for p in files if self._step_scope(p, self.opts.site_covers_all)], infos)
            rep["site_covers_pending"] = len(bad)
            self.plan += [("site_cover", p, t("plan.cover_detail")) for p in bad]
        if self.opts.online and os.path.isdir(self.target_dir(NO_GENRE)):
            rep["online_pending"] = sum(1 for p in self.audio_files(self.target_dir(NO_GENRE))
                                        if self._step_scope(p, self.opts.online_all))
        inbox = os.path.join(self.root, INBOX)
        if os.path.isdir(inbox):
            rep["junk_pending"] = sum(1 for dp, _, fs in self._walk(inbox) for n in fs  # same filters as the run
                                      if os.path.splitext(n)[1].lower() in JUNK_EXT
                                      and not self.left_alone(os.path.join(dp, n)))
        return Counter({k: v for k, v in rep.items() if v or k == "tracks"})


# ---------- quarantine / logs ----------

def _file_identity(path):
    st = os.stat(path)
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns]


def _regular_files(root):
    for folder, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(folder, d))
                   and not os.path.isjunction(os.path.join(folder, d))]
        for name in names:
            path = os.path.join(folder, name)
            if not os.path.islink(path) and os.path.isfile(path):
                yield path


def _ensure_quarantine(root):
    qroot = os.path.join(root, QUARANTINE)
    if not os.path.lexists(qroot):
        os.mkdir(qroot)
        _hide(qroot)
        open(os.path.join(qroot, QUARANTINE_MARK), "w").close()
    elif not os.path.isdir(qroot) or not _owns_quarantine(root):
        raise ValueError(t("err.quarantine_taken", path=qroot))


def purge_quarantine(root, older_than_days=None):
    """Quarantined runs -> Recycle Bin. Takes the library lock (never while an Undo is running)."""
    with library_lock(root):
        return _purge_quarantine(root, older_than_days)


def _owns_quarantine(root):
    """The app's mark is there, or the folder was made by a version before the mark existed (< 1.2.0): it then holds
    only run folders, and our own run log shows the app moving files into one of them. Such a folder gets the mark
    now, and so does an empty one (the app died before marking it); anything else is the user's.
    shortcut: one proven run is enough (older logs may be pruned), the other folders only need the run-id name."""
    qroot = os.path.join(root, QUARANTINE)
    if os.path.islink(qroot) or getattr(os.path, "isjunction", lambda _: False)(qroot):
        return False  # never follow a redirected quarantine outside the chosen library
    mark = os.path.join(qroot, QUARANTINE_MARK)
    if os.path.exists(mark):
        return True
    logs = os.path.join(data_dir_for(root), "execucoes")
    try:
        entries = os.listdir(qroot)
        if not all(RUN_DIR.match(d) and os.path.isdir(os.path.join(qroot, d)) for d in entries):
            return False
        if entries and not any(_log_quarantined_into(logs, d, os.path.join(qroot, d)) for d in entries):
            return False
        open(mark, "w").close()
    except OSError:
        return False
    return True


def _log_quarantined_into(logs, run_id, run_dir):
    """True when that run's log has a 'quarentena' row whose destination is inside run_dir."""
    inside = os.path.normcase(run_dir) + os.sep
    for name in (run_id + ".csv", run_id + ".desfeito.csv"):
        try:
            if any(r and r[0] == "quarentena" and len(r) > 2 and os.path.normcase(r[2]).startswith(inside)
                   for r in _read_log_rows(os.path.join(logs, name))):
                return True
        except (OSError, csv.Error):
            continue
    return False


def _purge_quarantine(root, older_than_days=None):
    qroot = os.path.join(root, QUARANTINE)
    if not os.path.isdir(qroot):
        return 0
    if not _owns_quarantine(root):
        return 0  # not created by this app: never touch it
    limit = time.time() - older_than_days * 86400 if older_than_days is not None else None
    n = 0
    for d in os.listdir(qroot):
        p = os.path.join(qroot, d)
        if not (RUN_DIR.match(d) and os.path.isdir(p)) or os.path.islink(p) or getattr(os.path, "isjunction", lambda _: False)(p):
            continue  # only the per-run folders the app made
        try:
            if limit is None or os.path.getmtime(p) < limit:
                send2trash(p)
                n += 1
        except OSError:
            pass
    try:
        if os.listdir(qroot) == [QUARANTINE_MARK]:
            os.remove(os.path.join(qroot, QUARANTINE_MARK))
            os.rmdir(qroot)
    except OSError:
        pass
    return n


def prune_logs(data_dir):
    d = os.path.join(data_dir, "execucoes")
    logs = [f for f in os.listdir(d) if f.endswith(".csv") and not f.endswith(".returned.csv")]
    for group in ((f for f in logs if not f.endswith(".desfeito.csv")),
                  (f for f in logs if f.endswith(".desfeito.csv"))):
        for f in sorted(group, key=lambda f: _log_time_key(d, f))[:-KEEP_LOGS]:
            path = os.path.join(d, f)
            if not f.endswith(".desfeito.csv"):
                if os.path.isfile(path + ".restore.json") or any(
                        len(r) >= 3 and r[0] == "quarentena" and is_audio(r[1]) and os.path.isfile(r[2])
                        for r in _read_log_rows(path)):
                    # Keep individual recoveries after the full-undo retention window closes.
                    open(path + ".historico", "a").close()
                    continue
            for extra in ("", ".feito", ".historico", ".returned", ".restore.json"):
                try:
                    os.remove(os.path.join(d, f + extra))
                except OSError:
                    pass


def _remove_empty(top):
    for dp, _, _ in sorted(os.walk(top), key=lambda w: -len(w[0])):
        try:
            os.rmdir(dp)  # only succeeds when empty
        except OSError:
            pass


# ---------- undo ----------

def _safe_restore(path, snap, run_id):
    """Undo of tags on a copy that must reopen with the same length before it replaces the original."""
    before = read_info(path)["duration"]
    tmp = f"{path}.ck-undo-{run_id}{os.path.splitext(path)[1]}"
    shutil.copy2(path, tmp)
    try:
        restore(tmp, snap)
        check = read_info(tmp)
        # length 0 is allowed here: an AIFF put back to "no tags" reports 0 again, as it did before the run
        if check["unreadable"] or (before and abs(check["duration"] - before) > 0.5):
            raise RuntimeError(t("err.tag_check"))
        os.replace(tmp, path)
    finally:
        _remove_temp(tmp)


def _safe_uncover(path, digest, run_id):
    """Undo of a cover the app added (only that image: one the user added later stays), on a copy that must still play
    before it replaces the track."""
    before = read_info(path)["duration"]
    tmp = f"{path}.ck-undo-{run_id}{os.path.splitext(path)[1]}"
    shutil.copy2(path, tmp)
    try:
        if not remove_cover(tmp, digest):
            return False  # not there any more (replaced by hand): nothing of ours to take out
        check = read_info(tmp)
        if check["unreadable"] or (before and abs(check["duration"] - before) > 0.5):
            raise RuntimeError(t("err.tag_check"))
        os.replace(tmp, path)
        return True
    finally:
        _remove_temp(tmp)


def _safe_put_back(path, image, run_id):
    """Undo of a site cover taken out, on a copy that must still play before it replaces the track."""
    if isinstance(image, dict):
        target = {k: v for k, v in image.items() if k not in ("ordinal", "position")}
        have = sum({k: v for k, v in r.items() if k not in ("ordinal", "position")} == target
                   for r in picture_records(path))
        if have >= int(image.get("ordinal", 1)):
            return
    elif any(cover_digest(d) == cover_digest(image) for d in pictures(path)):
        return
    before = read_info(path)["duration"]
    tmp = f"{path}.ck-undo-{run_id}{os.path.splitext(path)[1]}"
    shutil.copy2(path, tmp)
    try:
        put_back_cover(tmp, image)
        check = read_info(tmp)
        if check["unreadable"] or (before and abs(check["duration"] - before) > 0.5):
            raise RuntimeError(t("err.tag_check"))
        os.replace(tmp, path)
    finally:
        _remove_temp(tmp)


def _move_back(src, dst, errors, retry):
    """dst -> src; True when moved. retry[0] = True when trying again later could succeed."""
    if not os.path.exists(dst):
        errors.append(t("err.undo_missing", path=dst))
        retry[0] = True
        return False
    if os.path.exists(src):
        errors.append(t("err.undo_conflict", path=src))
        retry[0] = True
        return False
    try:
        os.makedirs(os.path.dirname(src), exist_ok=True)
        _move_file(dst, src)
        return True
    except OSError as e:
        errors.append(f"{dst}: {e}")
        retry[0] = True  # e.g. file open in rekordbox
        return False


def _undo_extraction(root, run_id, folder, row, returned):
    """Only put aside known members. A new file can since have appeared at any path in this folder."""
    if not os.path.isdir(folder):
        return
    inbox = os.path.join(root, INBOX)
    if not _direct_library_path(inbox, folder) or not _direct_library_path(root, folder):
        raise ValueError(t("err.undo_conflict", path=folder))
    # Older runs had no manifest. Files returned by this Undo are independently proven members.
    members = json.loads(row[3]) if len(row) > 3 else {}
    members = {os.path.normcase(os.path.join(folder, rel)): identity for rel, identity in members.items()}
    members.update((p, identity) for p, identity in returned.items()
                   if (p in members if len(row) > 3 else _inside(p, os.path.normcase(folder))))
    base = os.path.join(root, QUARANTINE, run_id, "_extracoes_desfeitas", os.path.relpath(folder, inbox))
    for path in _regular_files(folder):
        if members.get(os.path.normcase(path)) != _file_identity(path):
            continue
        _ensure_quarantine(root)
        dest = os.path.join(base, os.path.relpath(path, folder))
        if not _direct_library_path(root, dest):
            raise ValueError(t("err.undo_conflict", path=dest))
        if os.path.lexists(dest):
            raise FileExistsError(t("err.undo_conflict", path=dest))
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        os.rename(path, dest)
    _remove_empty(folder)


def _log_time_key(runs_dir, f):
    try:
        st = os.stat(os.path.join(runs_dir, f))
        # creation time: st_birthtime (Python 3.12+); st_ctime is creation time on older Windows Pythons only
        return getattr(st, "st_birthtime_ns", None) or st.st_ctime_ns, f
    except OSError:
        return 0, f


def _pending_logs(runs_dir):
    """Run logs not undone yet, oldest first. By creation time, not by name: run ids carry the local time, which
    jumps back an hour when summer time ends (the name breaks ties)."""
    return sorted((f for f in os.listdir(runs_dir) if f.endswith(".csv") and not f.endswith(".desfeito.csv")
                   and not os.path.exists(os.path.join(runs_dir, f) + ".historico")),
                  key=lambda f: _log_time_key(runs_dir, f))


def _read_log_rows(path):
    """Complete CSV rows from a log. A last row cut short (power cut, full disk) is left out: moves, tag edits and
    removals are logged before they happen, so that one never did."""
    with open(path, "rb") as fh:
        raw = fh.read()
    raw = raw[:raw.rfind(b"\n") + 1]
    try:
        text = raw.decode("utf-8", "surrogatepass")
    except UnicodeDecodeError as e:
        end = raw.rfind(b"\n", 0, e.start) + 1
        text = raw[:end].decode("utf-8", "surrogatepass") if end else ""
    # not splitlines(): it also breaks at U+2028 or U+0085, which Windows allows in file names
    return [r for r in csv.reader(io.StringIO(text, newline="")) if r]


def _failed_log_rows(rows):
    """Each failure marker cancels one preceding operation with the same pair."""
    pending = Counter()
    failed = set()
    for i in range(len(rows) - 1, -1, -1):
        row = rows[i]
        if len(row) < 3:
            continue
        pair = tuple(row[1:3])
        if row[0] == "falhou":
            pending[pair] += 1
        elif pending[pair]:
            failed.add(i)
            pending[pair] -= 1
    return failed


def list_runs(root):
    """Runs that can still be undone, newest first: [(run_id, Counter of what each did)]."""
    d = os.path.join(data_dir_for(root), "execucoes")
    out = []
    for f in reversed(_pending_logs(d)):
        kinds = Counter()
        try:
            log = os.path.join(d, f)
            rows = _read_log_rows(log)
            done = _checkpointed_rows(log)
            failed = _failed_log_rows(rows)
            for index, r in enumerate(rows):
                if index not in done and r[0] != "falhou" and len(r) > 2 and index not in failed:
                    kinds[r[0]] += 1
        except OSError:
            continue
        if kinds or not done:  # legacy failed-only logs can still be inspected
            out.append((f[:-4], kinds))
    return out


@dataclass(frozen=True)
class HistoryEntry:
    run: str
    row: int
    source: str
    destination: str
    reason: str
    status: str
    restorable: bool
    aliases: tuple = ()


def _checkpointed_rows(log_path, mark=""):
    """Entries already undone; with mark=">", the ones whose move back was at least started."""
    try:
        with open(log_path + ".feito", encoding="utf-8") as f:
            return {int(i[len(mark):]) for i in f.read().split() if i.startswith(mark) and i[len(mark):].isdecimal()}
    except FileNotFoundError:
        return set()


def _done_rows(log_path):
    """Reconcile an interrupted restore while holding the library lock."""
    done = _checkpointed_rows(log_path)
    intent = log_path + ".restore.json"
    pending = _read_json(intent, None)
    if not isinstance(pending, list) or len(pending) != 4:
        return done
    idx, source, quarantine, identity = pending
    if not (isinstance(idx, int) and isinstance(source, str) and isinstance(quarantine, str)):
        return done
    if idx not in done and not os.path.lexists(quarantine):
        try:
            restored = _file_identity(source) == identity
        except FileNotFoundError:
            restored = False
        except OSError:
            return done  # an inaccessible source can be checked again on the next visit
        if restored:
            with open(log_path + ".feito", "a", encoding="utf-8") as f:
                f.write(f"{idx}\n")
                f.flush()
                os.fsync(f.fileno())
            done.add(idx)
        # An externally moved/replaced file has no provable destination. Its row shows
        # "unavailable" while other tracks in this and other runs remain recoverable.
    os.remove(intent)
    return done


def _fully_checkpointed(rows, done):
    if not done:
        return False
    failed = _failed_log_rows(rows)
    return all(i in done or len(r) < 3 or r[0] == "falhou" or i in failed
               for i, r in enumerate(rows))


def _archive_undo_log(path):
    os.replace(path, path[:-4] + ".desfeito.csv")
    for extra in (".feito", ".historico", ".returned"):
        try:
            os.remove(path + extra)
        except FileNotFoundError:
            pass


def _recover_missing_logs(root, directory):
    """Older versions dropped Undo logs while the actual quarantined files still existed."""
    qroot = os.path.join(root, QUARANTINE)
    if not os.path.isdir(qroot) or not _owns_quarantine(root):
        return
    for run in os.listdir(qroot):
        base = os.path.join(qroot, run)
        log = os.path.join(directory, run + ".csv")
        if (not RUN_DIR.fullmatch(run) or not _direct_library_path(root, base) or not os.path.isdir(base)
                or os.path.exists(log) or os.path.exists(log[:-4] + ".desfeito.csv")):
            continue
        paths = []
        for path in _regular_files(base):
            rel = os.path.relpath(path, base)
            if (is_audio(path) and os.path.normcase(rel.split(os.sep)[0]) != "_extracoes_desfeitas"
                    and _direct_library_path(root, path)):
                paths.append(("quarentena", os.path.join(root, rel), path))
        if paths:
            open(log + ".historico", "a").close()  # never offer these synthetic rows as a full run
            with open(log + ".tmp", "w", newline="", encoding="utf-8", errors="surrogatepass") as f:
                csv.writer(f).writerows(sorted(paths))
                f.flush()
                os.fsync(f.fileno())
            os.replace(log + ".tmp", log)


def track_history(opts):
    org = Organizer(opts)
    with library_lock(org.root):
        directory = os.path.join(org.data, "execucoes")
        _recover_missing_logs(org.root, directory)
        entries, locations, names = [], {}, []
        logs = (f for f in os.listdir(directory) if f.endswith(".csv"))
        for name in sorted(logs, key=lambda f: _log_time_key(directory, f)):
            run = name.split(".")[0]
            if not RUN_DIR.fullmatch(run) or name not in (run + ".csv", run + ".desfeito.csv"):
                continue
            archived = name.endswith(".desfeito.csv")
            log = os.path.join(directory, name)
            done = set() if archived else _done_rows(log)
            rows = _read_log_rows(log)
            if not archived and _fully_checkpointed(rows, done):
                _archive_undo_log(log)
                archived = True
            failed = _failed_log_rows(rows)
            reverse_moves = []
            for i, row in enumerate(rows):
                if len(row) < 3 or not is_audio(row[1]) or row[0] not in ("tags", "mover", "quarentena", "capa", "capa_fora", "genero"):
                    continue
                kind, a, b = row[:3]
                reason = kind
                if kind == "mover" and len(row) > 3 and row[3] in ("genre", "online", "bpm", "rename"):
                    reason = row[3]
                status = "failed" if i in failed else "undone" if archived or i in done else "done"
                restore = kind == "quarentena" and status == "done" and os.path.isfile(b)
                if kind == "quarentena" and status == "done" and not restore:
                    status = "unavailable"
                destination = b if kind in ("mover", "quarentena") else a
                src, dst = os.path.normcase(a), os.path.normcase(destination)
                group = locations.get(src)
                if group is None:
                    group = locations[src] = len(names)
                    names.append(set())
                names[group].add(os.path.basename(a))
                if src != dst and status != "failed":
                    # Consume the source: a later import can legitimately reuse that exact path.
                    del locations[src]
                    locations[dst] = group
                    names[group].add(os.path.basename(destination))
                    if status == "undone":
                        reverse_moves.append((src, dst, group))
                entries.append((HistoryEntry(run, i, a, destination, reason, status, restore), group))
            for src, dst, group in reversed(reverse_moves):
                if locations.get(dst) == group:
                    del locations[dst]
                    locations[src] = group
        aliases = [tuple(sorted(v)) for v in names]
        return [replace(entry, aliases=aliases[group]) for entry, group in reversed(entries)]


def restore_track(opts, entry):
    org = Organizer(opts)
    with library_lock(org.root):
        if not RUN_DIR.fullmatch(entry.run):
            raise ValueError(t("dj.restore_changed"))
        log = os.path.join(org.data, "execucoes", entry.run + ".csv")
        rows = _read_log_rows(log)
        if entry.row in _done_rows(log) or not 0 <= entry.row < len(rows):
            raise ValueError(t("dj.restore_changed"))
        a, b = entry.source, entry.destination
        # The same library can be re-opened through a different drive alias or junction.
        # The recorded paths branch at its root, into the original folder and _quarentena.
        recorded_root = os.path.commonpath((a, b))
        relative = os.path.relpath(a, recorded_root)
        source = os.path.join(org.root, relative)
        destination = os.path.join(org.root, QUARANTINE, entry.run, relative)
        if (rows[entry.row][:3] != ["quarentena", a, b] or entry.row in _failed_log_rows(rows)
                or not is_audio(a) or _norm(recorded_root) != _norm(org.root)
                or not _direct_library_path(recorded_root, a) or not _direct_library_path(recorded_root, b)
                or os.path.normcase(b) != os.path.normcase(os.path.join(recorded_root, QUARANTINE, entry.run, relative))
                or org.left_alone(source) or org.left_alone(destination) or not _owns_quarantine(org.root)):
            raise ValueError(t("dj.restore_changed"))
        if os.path.lexists(a):
            raise ValueError(t("err.undo_conflict", path=a))
        os.makedirs(os.path.dirname(a), exist_ok=True)
        _write_json(log + ".restore.json", [entry.row, a, b, _file_identity(b)])
        os.rename(b, a)
        done = _done_rows(log)
        if _fully_checkpointed(rows, done):
            _archive_undo_log(log)
    return a


def undo_until(root, run_id, progress=None, cancel=None, protected=(), newest_seen=None):
    """Undoes the runs from the newest back to run_id (included), one at a time: an older run can only be undone
    after the newer ones, or a file moved twice would go back to the wrong place. Stops at the first run that
    could not be fully undone (it stays the newest, so trying again continues from there).
    newest_seen: the newest run the user saw when choosing; if another one finished since, nothing is undone."""
    with library_lock(root):
        rep, errors = Counter(), []
        runs = list_runs(root)
        if newest_seen and runs and runs[0][0] != newest_seen:
            return rep, [t("err.undo_changed")]
        Organizer(Options(root=root, protected=protected))._clear_leftovers()
        while True:
            pending = [r for r, _ in list_runs(root)]
            if run_id not in pending:
                return rep, errors
            newest = pending[0]
            r, e = _undo_last(root, progress, cancel, protected, expected=newest)
            rep.update(r)
            errors += e
            if newest in [x for x, _ in list_runs(root)]:  # still there: something must be retried first
                errors.append(t("err.undo_stuck"))
                return rep, errors


def track_problems(info):
    if info["unreadable"]:
        return ["report_unreadable"]
    problems = []
    if not (info["artist"] and info["title"]):
        problems.append("report_no_artist_title")
    if not normalize_genre(info["genre"]):
        problems.append("report_no_genre")
    if info["format"] == ".mp3" and 0 < info.get("bitrate", 0) < 320000:
        problems.append("report_low_bitrate")
    if 0 < info["duration"] < 60:
        problems.append("report_short")
    return problems


def library_report(organizer, csv_path):
    """Read-only look at the whole library: counts per problem and a CSV list (problem; file) at csv_path.
    Problems: damaged tags, no artist or title tag, no genre tag, MP3 under 320 kbps, shorter than 1 minute."""
    files = list(organizer.audio_files())
    infos = organizer._read_all(files, "report")
    rep, rows = Counter({"tracks": len(files)}), []
    for p, info in infos.items():
        for k in track_problems(info):
            rep[k] += 1
            rows.append((t("rep." + k), p))
    with open(csv_path, "w", encoding="utf-8-sig", errors="replace", newline="") as fh:  # BOM: Excel opens accents right
        w = csv.writer(fh, delimiter=";")
        w.writerow((t("report.col_problem"), t("report.col_file")))
        w.writerows(sorted(rows))
    return rep


def undo_last(root, progress=None, cancel=None):
    """Undoes the last run: tags back to the originals, removed files out of quarantine, moves reversed,
    extracted packs put aside."""
    with library_lock(root):
        Organizer(Options(root=root))._clear_leftovers()
        return _undo_last(root, progress, cancel)


def _undo_last(root, progress, cancel, protected=(), *, expected=None):
    """protected: folders the user protected since that run. Their entries are not undone; the run stays pending
    (it can be undone once the folder is no longer protected)."""
    shielded = protectable(root, protected)
    inside = lambda p: any(os.path.normcase(os.path.abspath(p)) == d or os.path.normcase(os.path.abspath(p)).startswith(d + os.sep)
                           for d in shielded)
    progress = progress or (lambda *a: None)
    data = data_dir_for(root)
    runs_dir = os.path.join(data, "execucoes")
    runs = _pending_logs(runs_dir)
    for filename in reversed(runs):
        run_id = filename[:-4]
        path = os.path.join(runs_dir, filename)
        rows = _read_log_rows(path)
        done = _done_rows(path)
        if not _fully_checkpointed(rows, done):
            break
        _archive_undo_log(path)
        if run_id == expected:
            return Counter(), []  # this was the selected run; never undo an older one on its behalf
    else:
        return Counter({"undo_nothing": 1}), []
    done_path = path + ".feito"  # entries already undone by an earlier (partial) attempt
    review = None
    retry_deferred_save = False
    if os.path.isfile(os.path.join(data, DEFERRED_FILE)):
        review = Organizer(Options(root=root, protected=protected))
        review._load_deferred()
    rep, errors, retry = Counter(), [], [False]
    blocked_paths = set()
    failed = _failed_log_rows(rows)
    # If the app died, these may be back already: the last entry of the run and the moves an Undo had started.
    unsure = _checkpointed_rows(path, ">") | {len(rows) - 1}
    kinds = ("tags", "quarentena", "mover", "extraido", "genero", "capa", "capa_fora")
    todo = [(i, r) for i, r in enumerate(rows) if r[0] in kinds and len(r) > 2 and i not in failed
            and i not in done]
    overrides_path = os.path.join(data, "generos_corrigidos.json")
    overrides = _read_json(overrides_path, {})
    overrides = overrides if isinstance(overrides, dict) else {}
    extracted_value = _read_json(os.path.join(data, "extraidos.json"), [])
    extracted = set(extracted_value) if isinstance(extracted_value, list) else set()
    extraction_dirs = {os.path.normcase(r[2]) for _, r in todo if r[0] == "extraido"}
    unpacked = set()
    for _, r in todo:
        if r[0] == "extraido" and len(r) > 3:
            try:
                unpacked.update(os.path.normcase(os.path.join(r[2], rel)) for rel in json.loads(r[3]))
            except (ValueError, TypeError):
                pass  # reported when that entry's turn comes, after the rest is undone
    returned_path = path + ".returned"
    returned = {}
    if extraction_dirs and os.path.exists(returned_path):
        with open(returned_path, encoding="utf-8") as receipts:
            for line in receipts:
                try:
                    p, identity = json.loads(line)
                    returned[p] = identity
                except ValueError:  # an incomplete final write cannot establish ownership
                    continue
    try:  # cancelled halfway: the entries already undone are kept on disk too
        with open(done_path, "a", encoding="utf-8") as done_fh:
            for n, (i, r) in enumerate(reversed(todo), 1):  # newest first: replays the chain backwards
                if cancel is not None and cancel.is_set():
                    raise Cancelled()
                kind, a, b = r[:3]
                progress("undo", n, len(todo), os.path.basename(a))
                paths = (a, b) if kind in ("mover", "quarentena", "extraido") else (a,)
                touched = {os.path.normcase(p) for p in paths if os.path.isabs(p)}
                # A failed later action leaves this track at a different path, or another file in its place.
                # Keep that chain and any enclosing extraction pending while undoing unrelated tracks.
                if (blocked_paths.intersection(touched) or
                        (kind == "extraido" and any(p.startswith(os.path.normcase(b) + os.sep) for p in blocked_paths))):
                    blocked_paths.update(touched)
                    continue
                if any(inside(p) for p in touched):
                    errors.append(t("err.undo_protected", path=a))
                    retry[0] = True  # stays pending: undone later, when the folder is no longer protected
                    blocked_paths.update(touched)
                    continue
                ok = False
                if kind == "tags":
                    if not os.path.exists(a):
                        errors.append(t("err.undo_missing", path=a))
                        retry[0] = True
                    elif len(r) > 3 and not snapshot_matches(a, r[3]) and already_restored(a, b):
                        ok = True  # already as it was: the app died just before the edit, or just after undoing it
                    elif len(r) > 3 and not snapshot_matches(a, r[3]):
                        errors.append(t("err.undo_tags_changed", path=a))
                        retry[0] = True
                    else:
                        try:
                            _safe_restore(a, b, run_id)
                            rep["undo_tags"] += 1
                            ok = True
                        except Exception as e:  # e.g. file open in another program: try again later
                            errors.append(f"{a}: {e}")
                            retry[0] = True
                elif kind == "capa":  # the track had no cover before this run
                    if not os.path.exists(a):
                        errors.append(t("err.undo_missing", path=a))
                        retry[0] = True
                    else:
                        try:
                            if _safe_uncover(a, b, run_id):
                                rep["undo_covers"] += 1
                            ok = True
                        except Exception as e:
                            errors.append(f"{a}: {e}")
                            retry[0] = True
                elif kind == "capa_fora":  # a site's cover taken out: put back
                    if not os.path.exists(a):
                        errors.append(t("err.undo_missing", path=a))
                        retry[0] = True
                    else:
                        try:
                            with open(os.path.join(data, REMOVED_COVERS, b), "rb") as fh:
                                stored = fh.read()
                            image = json.loads(stored.decode("utf-8")) if b.endswith(".json") else stored
                            _safe_put_back(a, image, run_id)
                            rep["undo_site_covers"] += 1
                            ok = True
                        except Exception as e:
                            errors.append(f"{a}: {e}")
                            retry[0] = True
                elif kind == "genero":
                    okey, prev = (r[4], r[5]) if len(r) > 5 else (None, "")
                    if okey:
                        if prev:
                            overrides[okey] = prev
                        else:
                            overrides.pop(okey, None)
                    ok = True
                elif kind == "extraido":
                    try:
                        _undo_extraction(root, run_id, b, r, returned)
                    except (OSError, ValueError, RuntimeError) as e:
                        errors.append(f"{b}: {e}")
                        retry[0] = True
                        blocked_paths.update(touched)
                        continue
                    extracted.discard(a)
                    rep["undo_extract"] += 1
                    ok = True
                elif i in unsure and os.path.exists(a) and not os.path.lexists(b):
                    ok = True
                else:
                    if os.path.exists(b) and not os.path.exists(a):
                        done_fh.write(f">{i}\n")
                        done_fh.flush()
                    ok = _move_back(a, b, errors, retry)
                    if ok:
                        rep["undo_from_quarantine" if kind == "quarentena" else "undo_returned"] += 1
                if not ok:
                    blocked_paths.update(touched)
                else:
                    if review is not None and kind in ("mover", "tags", "capa", "capa_fora"):
                        try:
                            review._follow_deferred(b if kind == "mover" else a, a)
                        except OSError as e:
                            # The file has already been restored. Checkpoint it even if saving the preference fails.
                            retry_deferred_save = True
                            errors.append(f"{DEFERRED_FILE}: {e}")
                    key = os.path.normcase(a)
                    returned_to_pack = kind in ("quarentena", "mover") and any(
                        _inside(key, folder) for folder in extraction_dirs)
                    if returned_to_pack or (key in returned or key in unpacked) and kind in ("tags", "capa", "capa_fora"):
                        # Editing tags and undoing it change the file ID, also of a track that never left the pack's
                        # folder. Keep proof for an interrupted retry too.
                        returned[key] = _file_identity(a)
                        with open(returned_path, "a", encoding="utf-8") as receipt:
                            receipt.write(json.dumps([key, returned[key]], ensure_ascii=True) + "\n")
                            receipt.flush()
                            os.fsync(receipt.fileno())
                    if kind == "genero":
                        _write_json(overrides_path, overrides)  # saved before the entry counts as done
                    elif kind == "extraido":
                        _write_json(os.path.join(data, "extraidos.json"), sorted(extracted))
                    done_fh.write(f"{i}\n")
                    done_fh.flush()
    finally:
        if retry_deferred_save:
            try:
                _write_json(os.path.join(data, DEFERRED_FILE), review._deferred_items)
            except OSError as e:
                errors.append(f"{DEFERRED_FILE}: {e}")
        _write_json(overrides_path, overrides)
        _write_json(os.path.join(data, "extraidos.json"), sorted(extracted))
    legacy = sum(1 for r in rows if r[0] == "reciclagem")  # runs before the quarantine existed
    if legacy:
        rep["undo_in_trash"] = legacy
    if not retry[0]:  # conflicts, missing files and files in use keep the run pending for another attempt
        _archive_undo_log(path)
        qroot = os.path.join(root, QUARANTINE)
        _remove_empty(qroot)
        if os.path.isdir(qroot) and os.listdir(qroot) == [QUARANTINE_MARK]:
            os.remove(os.path.join(qroot, QUARANTINE_MARK))
            os.rmdir(qroot)
        _remove_empty(os.path.join(root, INBOX))
    return rep, errors

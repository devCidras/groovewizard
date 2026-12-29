"""Library review and rekordbox playlist references."""
import os
import ntpath
import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from contextlib import nullcontext
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import unquote, urlsplit

from . import pipeline as pl
from .i18n import t
from .tags import artist_title, is_audio, normalize_genre

PLAYLIST_FILE = "rekordbox_playlists.json"
DEFERRED_FILE = pl.DEFERRED_FILE


def stamp(path):
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


def library_file(org, path):
    if not pl._direct_library_path(org.root, path, org.resolved_root):
        return False
    parts = Path(os.path.relpath(path, org.root)).parts
    if len(parts) > 1 and parts[0].startswith("_") and parts[0].lower() != pl.INBOX:
        return False
    return not org.left_alone(path) and is_audio(path)


@dataclass(frozen=True)
class Track:
    path: str
    artist: str
    title: str
    genre: str
    bpm: float | None
    duration: float
    stamp: tuple
    problems: tuple
    raw_artist: str
    raw_title: str
    raw_genre: str
    artists: tuple = ()


def catalogue(opts, cancel, duplicates=False, previous=None, *, background_index=False, progress=lambda *_: None):
    """Interactive reviews use an exclusive snapshot. The Radar only reads and discards moved/changed tracks."""
    org = pl.Organizer(opts, progress=progress, cancel=cancel)
    if background_index and duplicates:
        raise ValueError("Duplicate review requires a locked snapshot")
    with nullcontext() if background_index else pl.library_lock(org.root):
        files, folders = [], {}
        for p in org.audio_files():  # already leaves out protected and '_' folders; what is left to refuse are links
            if cancel.is_set():
                raise pl.Cancelled()
            folder = os.path.dirname(p)
            if folder not in folders:
                folders[folder] = pl._direct_library_path(org.root, folder, org.resolved_root)
            if folders[folder] and not os.path.islink(p):
                files.append(p)
        snapshot = org.library_snapshot()
        stamps = {v[0]: v[1:] for v in snapshot.files if len(v) == 3}
        tracks = {p: previous[p] for p in files if previous and not duplicates and p in previous
                  and previous[p].stamp == stamps.get(os.path.normcase(p))}
        infos = org._read_all([p for p in files if p not in tracks], "review_read", reuse=True, library=files)
        for path, info in infos.items():
            if cancel.is_set():
                raise pl.Cancelled()
            identity = stamps.get(os.path.normcase(path))
            if not identity:
                continue
            problems = pl.track_problems(info)
            inferred_artist, inferred_title = artist_title(path, info) or ("", Path(path).stem)
            artist = info["artist"].strip() or inferred_artist
            title = info["title"].strip() or inferred_title
            genre = info["genre"] if normalize_genre(info["genre"]) else org.plan_genre(path, info)
            tracks[path] = Track(path, artist, title, genre, info["bpm"], info["duration"], identity, tuple(problems),
                                 info["artist"], info["title"], info["genre"], info["artists"])
        if background_index:
            for path, track in list(tracks.items()):
                try:
                    if stamp(path) == track.stamp:
                        continue
                except OSError:
                    pass  # disappeared while a foreground operation was running
                del tracks[path]
        if duplicates:
            org._fresh = org._new_tracks()
            org._load_deferred()
            copies = org.find_duplicates(infos, include_deferred=True)
            org.snapshot = snapshot
            org._duplicate_details(infos, review=True, contents=False, step="review_compare")
            org._pair_identical(copies, same=pl.DuplicateTrack.same_size)
    return tracks, org.dup_best, org.dup_details, snapshot


def read_copies(opts, tracks, details, paths, cancel, progress=lambda *_: None):
    """The details of these copies with their contents read, which is what tells identical files from similar ones."""
    org = pl.Organizer(opts, cancel=cancel)
    out = {}
    with pl.library_lock(org.root):
        for i, path in enumerate(paths, 1):
            progress("review_hash", i, len(paths), os.path.basename(path))
            if not library_file(org, path) or stamp(path) != tracks[path].stamp:
                raise ValueError(t("plan.stale"))
            out[path] = details[path] if details[path].digest else replace(
                details[path], audio=org._audio_key(path), digest=org._file_digest(path))
    return out


def with_measured_bpm(opts, tracks):
    """Tracks without a BPM tag take the value the app measured before, if there is one."""
    org = pl.Organizer(opts)
    return [tr if tr.bpm else replace(tr, bpm=org._cached_bpm(tr.path)[1]) for tr in tracks]


def edit_metadata(opts, track, artist, title, genre):
    org = pl.Organizer(opts)
    with pl.library_lock(org.root):
        if not library_file(org, track.path) or stamp(track.path) != track.stamp:
            raise ValueError(t("plan.stale"))
        credits = {k: v for k, v, old in (("artist", artist, track.raw_artist), ("title", title, track.raw_title))
                   if v != old}
        try:
            if credits or genre != track.raw_genre:
                org._edit_tags(track.path, genre=genre if genre != track.raw_genre else None, credits=credits)
        finally:
            if org._log:
                org._close_log()


def saved_map(root, filename):
    if filename == DEFERRED_FILE:
        return pl.read_deferred(root)
    value = pl._read_json(os.path.join(pl.data_dir_for(root, create=False), filename), {})
    return value if isinstance(value, dict) else {}


def defer_issue(root, key, signature, defer):
    with pl.library_lock(root):
        items = saved_map(root, DEFERRED_FILE)
        if defer:
            items[key] = signature
        else:
            items.pop(key, None)
        pl._write_json(os.path.join(pl.data_dir_for(root), DEFERRED_FILE), items)


def playlist_path(value):
    """Match by full location only. A second copy with the same basename is a different track."""
    if not value:
        return ""
    if value.lower().startswith("file:"):
        uri = urlsplit(value)
        value = unquote(uri.path)
        if uri.netloc and uri.netloc.lower() != "localhost":
            value = "//" + uri.netloc + value
        elif re.match(r"^/[A-Za-z]:", value):
            value = value[1:]
    return ntpath.normcase(ntpath.normpath(value)) if ntpath.isabs(value) else ""


def import_playlists(root, filename, cancel=None):
    try:
        tree = ET.parse(filename).getroot()
    except (ET.ParseError, LookupError) as e:  # not XML, or an export cut short
        raise ValueError(t("dj.bad_xml")) from e
    collection, lists = tree.find("COLLECTION"), tree.find("PLAYLISTS")
    if tree.tag != "DJ_PLAYLISTS" or collection is None or lists is None:
        raise ValueError(t("dj.bad_xml"))
    locations = {}
    known_paths = set()
    for entry in collection.iterfind("TRACK"):
        path = playlist_path(entry.get("Location"))
        if path:
            known_paths.add(path)
            if entry.get("TrackID"):
                locations[entry.get("TrackID")] = path
    memberships = defaultdict(set)
    def visit(node, folders):
        if cancel is not None and cancel.is_set():
            raise pl.Cancelled()
        name = node.get("Name") or "?"
        route = folders + [name]
        if node.get("Type") == "1":
            for track in node.findall("TRACK"):
                key = track.get("Key", "")
                path = playlist_path(key) if node.get("KeyType") == "1" else locations.get(key)
                if path and path in known_paths:
                    memberships[path].add(" / ".join(route))
        else:
            for child in node.findall("NODE"):
                visit(child, route)
    for node in lists.findall("NODE"):
        if node.get("Name") == "ROOT" and node.get("Type") == "0":
            for child in node.findall("NODE"):
                visit(child, [])
        else:
            visit(node, [])
    result = {"xml": os.path.basename(filename), "tracks": {p: sorted(memberships.get(p, ())) for p in known_paths if p}}
    with pl.library_lock(root):
        if cancel is not None and cancel.is_set():
            raise pl.Cancelled()
        pl._write_json(os.path.join(pl.data_dir_for(root), PLAYLIST_FILE), result)
    return result


def playlist_description(playlists, path):
    names = playlists.get("tracks", {}).get(playlist_path(path))
    if names is None:
        return t("dj.path_not_in_xml")
    return t("dj.memberships", n=len(names), names=", ".join(names)).rstrip()

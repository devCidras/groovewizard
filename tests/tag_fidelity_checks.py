"""What an edit must leave as it was in the file, and titles with the version written without brackets."""
import json
import os
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from mutagen.aiff import AIFF
from mutagen.id3 import ID3, IPLS, TALB, TCON, TDAT, TDRC, TIT2, TPE1, TSIZ, TSOP, TYER
from mutagen.mp3 import MP3
from mutagen.wave import WAVE

from organizador import online, pipeline as pl
from organizador.tags import (already_restored, fix_tags, pack_file_name, read_info, remove_cover, restore, search_terms,
                              set_cover, snapshot, title_key, track_key, version_label, cover_digest)

IMAGE = b"\xff\xd8\xff\xc0\x00\x11\x08\x00\x10\x00\x10\x03" + b"\x00" * 9 + b"\xff\xd9"


def audio(path):
    """One second of a quiet tone, in the format of the name."""
    import numpy as np
    import soundfile
    path.parent.mkdir(parents=True, exist_ok=True)
    soundfile.write(path, np.sin(np.arange(44100) / 20) * .1, 44100)


def check_tag_fidelity(tmp):
    tmp = Path(tmp)
    for kind, name in ((MP3, "a.mp3"), (WAVE, "a.wav"), (AIFF, "a.aiff")):
        year(tmp / "years" / name, kind)
    undo_of_a_run(tmp / "library")
    bare_versions()
    searches(tmp / "cache")


def frames(path, kind):
    """Names and texts as they are in the file, not under the names mutagen gives them."""
    tags = kind(path, translate=False).tags
    return {k: [str(x) for x in getattr(tags[k], "text", None) or [tags[k]]] for k in tags.keys() if not k.startswith("APIC")}


def tagged(path, kind, *extra):
    audio(path)
    f = kind(path)
    f.add_tags()
    for frame in (TALB(encoding=1, text=["Disco"]), TPE1(encoding=1, text=["Ana", "Rui"]), TIT2(encoding=1, text=["Luz"]),
                  TCON(encoding=1, text=["Pop"]), *extra):
        f.tags.add(frame)
    f.save(v2_version=3, v23_sep=None)


def year(path, kind):
    """ID3v2.3 keeps the year in TYER. Loading renames it to TDRC, a frame that version does not have."""
    tagged(path, kind, TYER(encoding=0, text=["2024"]), TDAT(encoding=0, text=["1503"]), TSIZ(encoding=0, text=["9"]),
           TSOP(encoding=1, text=["Ana"]), IPLS(encoding=1, people=[["producer", "Zé"]]))
    before = frames(path, kind)
    assert before["TYER"] == ["2024"] and before["TPE1"] == ["Ana", "Rui"], before
    snap = snapshot(path)
    fix_tags(path, genre="Techno")
    assert frames(path, kind) == {**before, "TCON": ["Techno"]}, frames(path, kind)
    assert kind(path).tags.version[1] == 3
    set_cover(path, IMAGE)
    remove_cover(path, cover_digest(IMAGE))
    assert frames(path, kind) == {**before, "TCON": ["Techno"]}
    restore(path, snap)
    assert frames(path, kind) == before and already_restored(path, snap)

    # left like this by versions up to 1.11.4: nothing is lost, and the year is back where v2.3 programs look
    tagged(path, kind, TDRC(encoding=0, text=["2023-05-12"]))
    fix_tags(path, genre="Techno")
    after = frames(path, kind)
    assert after["TYER"] == ["2023"] and after["TDRC"] == ["2023-05-12"], after


def undo_of_a_run(root):
    """The frames of a file come in any order; saving sorts them. An Undo that died after putting the tags back must see that."""
    track = root / "_entrada" / "a.mp3"
    audio(track)
    ID3().delete(track)
    data = b"".join(name + (len(text) + 1).to_bytes(4, "big") + b"\0\0\0" + text for name, text in
                    ((b"TALB", b"Disco"), (b"TYER", b"2024"), (b"TCON", b"house"), (b"TPE1", b"Ana"), (b"TIT2", b"Luz")))
    size = len(data)
    track.write_bytes(b"ID3\x03\0\0" + bytes([0, 0, size >> 7, size & 127]) + data + track.read_bytes())
    assert list(ID3(track, translate=False)) == ["TALB", "TYER", "TCON", "TPE1", "TIT2"]
    before = frames(track, MP3)
    opts = pl.Options(root=str(root), online=False, bpm_folders=False)
    pl.Organizer(opts).run()
    placed = root / "House" / "House" / "a.mp3"
    assert placed.is_file() and frames(placed, MP3) == {**before, "TCON": ["House"]}, frames(placed, MP3)
    really = pl._safe_restore

    def dies(*args):
        really(*args)
        raise KeyboardInterrupt  # the PC goes off before the entry is noted as undone

    run = pl.list_runs(str(root))[0][0]
    with patch.object(pl, "_safe_restore", dies):
        try:
            pl.undo_until(str(root), run)
        except KeyboardInterrupt:
            pass
    _, errors = pl.undo_until(str(root), run)
    assert not errors, errors
    assert frames(track, MP3) == before and not pl.list_runs(str(root))


def bare_versions():
    for title in ("Movement Original Mix", "Movement - Original Mix", "Movement (Original Mix)", "Movement Original Mix (Original Mix)"):
        assert title_key(title) == title_key(title, False) == "movement", title
    assert title_key("Movement Radio Edit") == "movement" and title_key("Movement Radio Edit", False) == "movement radio edit"
    assert title_key("Luz Extended Club Mix") == title_key("Luz (Extended Club Mix)")
    assert title_key("Original Mix") == "original mix" and title_key("Clubmix") == "clubmix"
    info = dict(artist="Hyri", title="Movement Original Mix", bpm=None)
    assert version_label("x.mp3", info) == "original mix"
    assert track_key("x.mp3", True, info) == track_key("x.mp3", True, {**info, "title": "Movement (Original Mix)"})
    for name in ("01. Hyri - Movement (Original Mix).mp3", "hyri-movement-original_mix.mp3", "x.mp3"):
        assert pack_file_name(name, info) == "Hyri - Movement (Original Mix).mp3", name
    assert search_terms("Hyri - Movement Original Mix.mp3") == ("Hyri", "Movement")


def answers(*bodies):
    """urlopen that gives these answers in turn and keeps the addresses asked."""
    asked, left = [], list(bodies)

    def urlopen(request, timeout=None):
        asked.append(request.full_url)
        return BytesIO(json.dumps(left.pop(0)).encode())
    return asked, patch.object(online.urllib.request, "urlopen", urlopen)


def searches(folder):
    folder.mkdir()
    same = online._same_artist
    for ours, theirs in (("Tiesto", "Tiësto"), ("Marten Horger", "Marten Hørger & James Carter"), ("FISHER (OZ)", "Fisher"),
                         ("FISHER", "Fisher (3)"), ("Eli Brown", "Eli Brown (2) & Calyx"), ("RUFUS DU SOL", "RÜFÜS DU SOL")):
        assert same(ours, theirs), (ours, theirs)
    for ours, theirs in (("Fisher", "Fisher Price"), ("DJ X", "???"), ("Ana", None), ("Ana", "Ana (Live Band)"), ("", "Ana")):
        assert not same(ours, theirs), (ours, theirs)

    hit = {"artist": {"name": "Tiësto"}, "title": "Adágio (Original Mix)", "album": {"cover_big": "https://x.dzcdn.net/a.jpg"}}
    service = online.Deezer(str(folder))
    service.interval = 0
    service.cache = {"zzz | luz": "", "ana | nada": ""}  # not found by an older version: worth another look
    asked, network = answers({"data": [hit]}, {"data": [{**hit, "album": None}, "?"]}, {"data": []}, {"data": [hit]})
    with network:
        assert service.cover("Tiesto", "Adagio Original Mix") == service.cover("Tiesto", "Adagio Original Mix") == hit["album"]["cover_big"]
        assert "tiesto" in asked[0].lower() and "original" not in asked[0].lower() and len(asked) == 1
        assert service.cover("Tiesto", "Adágio") == "" and len(asked) == 2
        assert service.cover("Ana", "Nada") == service.cover("Ana", "Nada") == "" and len(asked) == 3
        service.save()
        with patch.object(online.time, "time", return_value=os.path.getmtime(service.path) + service.RETRY_AFTER + 60):
            later = online.Deezer(str(folder))
            later.interval = 0
            assert later.cover("Tiesto", "Adagio Original Mix") == hit["album"]["cover_big"] and len(asked) == 3
            assert later.cover("Tiesto", "Adágio") == hit["album"]["cover_big"] and len(asked) == 4  # it came out since

    artists = [{"name": "Âme", "score": 100, "id": "1", "tags": [{"name": "deep house", "count": 9}]},
               {"name": "Ame", "score": 95, "id": "2", "tags": [{"name": "trance", "count": 1}]}]
    service = online.MusicBrainz(str(folder))
    service.interval = 0
    asked, network = answers({"artists": artists}, {"artists": artists[:1]})
    with network:
        assert service.tags("Ame") == [("trance", 1)]  # the exact name first
        service.cache.clear()
        assert service.tags("Ame") == [("deep house", 9)]

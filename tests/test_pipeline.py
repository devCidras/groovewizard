"""End-to-end check on a temporary library of tiny WAV files. Run: python -m pytest tests  (or python tests/test_pipeline.py)"""
import os
import shutil
import sys
import tempfile
import wave
import zipfile

_FIXED_TMP = os.environ.get("GROOVEWIZARD_TEST_TMP")
TMP = os.path.abspath(_FIXED_TMP) if _FIXED_TMP else tempfile.mkdtemp(prefix="organizador-teste-")
os.makedirs(TMP, exist_ok=True)
if _FIXED_TMP:  # managed sandboxes may only allow descendants of a directory that already existed
    for _name in os.listdir(TMP):
        if _name == ".gitkeep":
            continue
        _p = os.path.join(TMP, _name)
        shutil.rmtree(_p, ignore_errors=True) if os.path.isdir(_p) else os.remove(_p)
os.environ["APPDATA"] = os.path.join(TMP, "appdata")  # keep caches/logs out of the real profile
os.environ["LOCALAPPDATA"] = os.path.join(TMP, "localappdata")  # %TEMP% lives under it; libraries there are refused
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from mutagen.id3 import TALB, TBPM, TCON, TIT2, TPE1  # noqa: E402
from mutagen.wave import WAVE  # noqa: E402

import organizador.pipeline as pl  # noqa: E402
from organizador.tags import (canonical_genre_tag, genre_from_folder, genre_of, normalize_genre, raw_genre,  # noqa: E402
                             strip_bpm_suffix, strip_sites, title_key)

trashed = []
pl.send2trash = lambda p: (trashed.append(p), shutil.rmtree(p) if os.path.isdir(p) else os.remove(p))


def make(path, seconds=1, artist=None, title=None, genre=None, album=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000)
        w.writeframes(b"\0\0" * 8000 * seconds)
    f = WAVE(path)
    f.add_tags()
    for frame, v in ((TPE1, artist), (TIT2, title), (TCON, genre), (TALB, album)):
        if v:
            f.tags.add(frame(encoding=3, text=[v]))
    f.save()
    return path


def test_rules():
    assert normalize_genre("Afro House") == "House"
    assert normalize_genre("Techno (Peak Time / Driving)") == "Techno (Peak Time - Driving)"
    assert normalize_genre("https://electronicfresh.com") is None
    assert normalize_genre("Electronic") is None
    assert normalize_genre("Tech House, Deep House") == "Tech House"
    assert normalize_genre("House Tech / Latin Tech") == "Tech House"
    assert normalize_genre("Melodic House & Techno / Melodic Techno") == "Melodic House & Techno"
    assert normalize_genre("Minimal / Deep Tech / Deep Tech") == "Minimal - Deep Tech"
    assert normalize_genre("Techno (Peak Time / Driving) / Psy-Techno") == "Techno (Peak Time - Driving)"
    assert normalize_genre("Trance (Main Floor) / Uplifting Trance") == "Trance"
    assert normalize_genre("Trance (Raw / Deep / Hypnotic) / Deep Trance") == "Trance"
    assert normalize_genre("Custom Genre - Custom Style") == "Custom Genre - Custom Style"
    assert normalize_genre("Custom/Style") == "Custom-Style"
    assert normalize_genre("Techno (Hypnotic / Ambient)") == "Techno (Hypnotic - Ambient)"
    assert normalize_genre("Organic House - Downtempo") is None
    assert genre_from_folder("track.wav", "Best New Trance (Main Floor)") == "Trance"
    assert genre_from_folder("track.wav", "Best New Techno (Raw / Deep / Hypnotic)") == "Techno (Raw - Deep - Hypnotic)"
    for separator in ("/", " /", "/ ", "\\", " – ", "—", "- ", " -"):
        for genre, expected in (
            ("House Tech / Latin Tech", "Tech House"),
            ("Melodic House & Techno / Melodic Techno", "Melodic House & Techno"),
            ("Minimal / Deep Tech / Deep Tech", "Minimal - Deep Tech"),
            ("Techno (Peak Time / Driving) / Psy-Techno", "Techno (Peak Time - Driving)"),
            ("Trance (Raw / Deep / Hypnotic) / Deep Trance", "Trance"),
            ("UK Garage / Bassline", "Uk Garage"),
        ):
            variant = genre.replace(" / ", separator)
            assert normalize_genre(variant) == expected, variant
    assert normalize_genre("UK GARAGE") == "Uk Garage"
    assert canonical_genre_tag("Hardgroove | Techno/HardGroove") == "Hard Groove"
    assert canonical_genre_tag("Techno (Raw / Deep / Hypnotic)") == "Techno (Raw - Deep - Hypnotic)"
    for same in ("TECHNO HOUSE", "Techno/House", "Techno-House", "Tech/House", "tech house", "TechHouse", "Tech House | Techno House"):
        assert canonical_genre_tag(same) == "Tech House" == normalize_genre(same), same
    assert canonical_genre_tag("#deep #industrial #techno") == "Techno"
    assert canonical_genre_tag("Электронная Музыка Техно-Хаус") == "Tech House"
    assert canonical_genre_tag("Электронная Музыка") is None
    assert normalize_genre("Танцевальная музыка") is None
    assert canonical_genre_tag("Techno-Schranz | Hard Techno-Schranz") == "Schranz"
    assert normalize_genre("Techno-Schranz") == "Hard Techno"
    assert canonical_genre_tag("Techno ((Raw / Deep / Hypnotic)") == "Techno (Raw - Deep - Hypnotic)"
    assert canonical_genre_tag("Hard Techno | Schranz") is None
    assert canonical_genre_tag("Electro (Classic / Detroit / Modern) | ELECTRO") == "Electro"
    assert canonical_genre_tag("UK Garage / Bassline") == "UK Garage"
    assert canonical_genre_tag("Trance (Main Floor) / Uplifting Trance") == "Trance (Main Floor)"
    assert canonical_genre_tag("Electro House") == "Electro House"
    assert canonical_genre_tag("Deep Tech") == "Minimal - Deep Tech"
    assert canonical_genre_tag("Minimal House") == "Minimal House"
    assert canonical_genre_tag("Melodic House") == "Melodic House & Techno"
    for genre, folder, spellings in (
        ("Drum & Bass", "Drum & Bass", "Drum and Bass|Drum n Bass|Drum'n'Bass|Drum 'n' Bass|DRUM + BASS|DnB|D&B|D'n'B"),
        ("Melodic House & Techno", "Melodic House & Techno", "Melodic House and Techno|Melodic House/Techno|Melodic Techno & House"),
        ("Nu Disco - Disco", "Nu Disco - Disco", "Nu Disco|Nu-Disco|NuDisco|Nu Disco / Disco|Disco / Nu Disco"),
        ("Psy-Trance", "Trance", "Psytrance|Psy Trance|Psychedelic Trance"),
        ("Trance (Main Floor)", "Trance", "Trance Main Floor|Trance (Main Floor) / Progressive Trance"),
        ("Techno (Peak Time - Driving)", "Techno (Peak Time - Driving)",
         "Techno (Peak Time / Driving, Hard)|Techno Peak Time / Driving|Peak Time Techno|Techno (Peak Time)"),
        ("Techno (Raw - Deep - Hypnotic)", "Techno (Raw - Deep - Hypnotic)", "Raw Techno|Deep Techno|Techno (Raw / Deep / Hypnotic) / Broken"),
        ("Breaks - Breakbeat - UK Bass", "Breaks - Breakbeat - Uk Bass", "Breaks|Breakbeat|Breaks / Breakbeat"),
        ("Latin House", "House", "Latin-House|LatinHouse"), ("Jackin House", "House", "Jackin' House|Jackin’ House|Jacking House"),
        ("Hard Techno", "Hard Techno", "Techno (Hard)|HardTechno"), ("Tech House", "Tech House", "Tech House.|House/Techno|Techno & House"),
        ("Hip-Hop", "Hip-Hop", "Hip Hop|HipHop"), ("UK Garage", "Uk Garage", "UKG|UK-Garage"),
        ("R&B", "R&B", "RnB|R'n'B|R & B"),
    ):
        for spelling in (genre, *spellings.split("|")):
            assert (canonical_genre_tag(spelling), normalize_genre(spelling)) == (genre, folder), spelling
    assert normalize_genre("Techhouse / Minimal") == "Tech House" and canonical_genre_tag("Techhouse / Minimal") is None
    assert normalize_genre("Cool | House)") == "Cool"  # never a | in the name of a folder
    assert normalize_genre("Hip-Hop / Rap") == "Hip-Hop - Rap" and normalize_genre("Hip-Hop/Rap") == pl.OTHER  # as before
    for pack, folder in (("Hype Chart Toppers 2026 Organic House", "Organic House"), ("Best New Indie Dance", "Indie Dance"),
                         ("Best_New_Bass_House", "Bass House"), ("Best Deep Tech 2026", "Minimal - Deep Tech"),
                         ("Deep Techno 2026", "Techno (Raw - Deep - Hypnotic)"), ("Techno House 2026", None), ("House 2026", None)):
        assert genre_from_folder("x/track.wav", pack) == folder, pack
    for mixed in ("Electro Techno/House", "Electro | Techno/House", "Electro/Techno/House/Dance",
                  "Electro Techno-House Rock Hard Rock", "Dance - House", "Dance / Electronic", "EDM",
                  "Afro / Latin", "Organic House / Downtempo", "Tech", "Tribal"):
        assert canonical_genre_tag(mixed) is None
        assert normalize_genre(mixed) is None
    assert strip_sites("Rockin' (Extended Mix) - www.djsoundtop.com") == "Rockin' (Extended Mix)"
    assert strip_sites("djsoundtop.com") == ""
    assert strip_sites("Crazy (Extended Mix) [4DJsonline.com]") == "Crazy (Extended Mix)"
    assert strip_sites("Dance - Kiss.Me") == "Dance - Kiss.Me"
    assert strip_sites("Rock - www.site.ru - Extended") == "Rock - Extended"
    assert strip_sites("https://electronicfresh.com") == ""
    assert strip_sites("Iglesias, Sharing-DB.club") == "Iglesias"  # site last in a list of artists: no comma left
    assert strip_sites(" Groove ") == " Groove " and strip_sites("A, B") == "A, B"  # no site: untouched
    assert strip_sites("Various Artists, Toolroom.Club") == "Various Artists, Toolroom.Club"
    assert strip_sites("Artist, Love.me") == "Artist, Love.me" and strip_sites("A, djsoundtop.com") == "A"
    for real in ("Love.me (Extended Mix)", "Back.to Life", "Toolroom Records", "Original Mix", "Kiss.Me", "Toolroom.Club"):
        assert strip_sites(real) == real, real
    assert title_key("Go Back feat. Julia (Extended Mix)") != title_key("Go Back (Original Mix)")
    assert title_key("Go Back (Extended Mix)") == title_key("Go Back (Original Mix)")
    assert title_key("Ocean (Marlon Hoffstadt Remix)") != title_key("Ocean")


def test_guards():
    assert pl.too_broad("C:\\") and pl.too_broad(os.path.expanduser("~"))
    assert not pl.too_broad(os.path.join(TMP, "musica"))
    assert pl.too_broad(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Media"))  # inside a system folder
    assert pl.data_dir_for("C:\\DJ Sets") != pl.data_dir_for("C:\\DJ_Sets")
    from organizador.tags import artists_key
    assert artists_key("Кино") and artists_key("Кино") != artists_key("Ария")


def test_full_run_and_undo():
    root = os.path.join(TMP, "musica")
    make(os.path.join(root, "solta", "A - Groove (Original Mix).wav"), 1, "A", "Groove (Original Mix)", "Tech House, Deep House")
    make(os.path.join(root, "solta", "A - Groove (Extended Mix).wav"), 2, "A", "Groove (Extended Mix)", "Tech House")
    make(os.path.join(root, "B - Spam.wav"), 1, "B", "Spam", "https://djsoundtop.com", album="djsoundtop.com")
    make(os.path.join(root, "C - Afro.wav"), 1, "C", "Afro", "Afro House")
    pack = make(os.path.join(TMP, "pack", "D - Dark.wav"), 1, "D", "Dark")  # untagged, genre from pack name
    inner = os.path.join(TMP, "pack", "CD2.zip")
    with zipfile.ZipFile(inner, "w") as z:  # pack inside a pack
        z.write(make(os.path.join(TMP, "pack", "E - Deep.wav"), 1, "E", "Deep"), "E - Deep.wav")
    with zipfile.ZipFile(os.path.join(root, "Best New Hard Techno Nov.zip"), "w") as z:
        z.write(pack, "D - Dark.wav")
        z.write(inner, "CD2.zip")
        z.writestr("cover.txt", "x")
        z.writestr("bonus.ogg", "not handled")  # unknown format: must not be thrown away

    broken = os.path.join(root, "Techno", "Techno", "broken.mp3")  # unreadable tags inside a genre folder
    os.makedirs(os.path.dirname(broken))
    open(broken, "wb").write(b"not really audio")

    opts = pl.Options(root=root, online=False, bpm_folders=True)
    org = pl.Organizer(opts)
    assert org.preview()["archives_pending"] == 1
    assert not os.path.exists(os.path.join(root, pl.QUARANTINE)) and os.path.exists(os.path.join(root, "solta")), "preview changed files"
    reviewed = {p: keep for kind, p, keep in org.plan if kind == "dup"}
    rep, errs = pl.Organizer(opts, reviewed_duplicates=reviewed).run(org.snapshot)
    assert os.path.exists(broken), "unreadable file must stay where it is"
    errs = [e for e in errs if "broken.mp3" not in e]
    assert not errs, errs

    house = os.path.join(root, "House")
    kept = os.path.join(house, "Tech House", "A - Groove (Extended Mix).wav")
    assert os.path.exists(kept)
    assert not os.path.exists(os.path.join(house, "Tech House", "A - Groove (Original Mix).wav"))  # duplicate gone
    assert raw_genre(kept) == "Tech House"
    afro = os.path.join(house, "House", "C - Afro.wav")
    assert raw_genre(afro) == "Afro House"  # specific tag kept, it belongs to this folder
    assert os.path.exists(os.path.join(root, "Techno", "Hard Techno", "D - Dark.wav"))
    assert os.path.exists(os.path.join(root, "Techno", "Hard Techno", "E - Deep.wav"))  # from the inner zip
    assert any(p.endswith("bonus.ogg") for p in map(str, __import__("pathlib").Path(root).rglob("*"))), "ogg kept"
    spam = os.path.join(root, "Sem Genero", "BPM desconhecido", "B - Spam.wav")
    assert os.path.exists(spam) and raw_genre(spam) == "" and "djsoundtop" not in str(WAVE(spam).tags.get("TALB"))
    assert not os.path.exists(os.path.join(root, "solta"))

    rep2, _ = pl.Organizer(opts).run()  # second run: nothing to move
    assert not any(k.startswith("moved") for k in rep2), rep2

    assert os.path.isdir(os.path.join(root, pl.QUARANTINE))  # the duplicate is kept there, not deleted

    rep, errs = pl.undo_last(root)  # the second run changed nothing, so this undoes the first
    assert not errs, errs
    assert rep["undo_returned"] >= 1 and rep["undo_from_quarantine"] >= 1 and rep["undo_tags"] >= 1, rep
    assert os.path.exists(os.path.join(root, "solta", "A - Groove (Original Mix).wav"))  # duplicate is back
    b = os.path.join(root, "B - Spam.wav")
    assert raw_genre(b) == "https://djsoundtop.com" and "djsoundtop" in str(WAVE(b).tags.get("TALB"))  # tags restored
    assert genre_of(os.path.join(root, "C - Afro.wav")) == "House"
    # only the undone pack extraction may remain in quarantine (put aside whole); nothing else
    left = [os.path.relpath(os.path.join(dp, f), root) for dp, _, fs in os.walk(os.path.join(root, pl.QUARANTINE))
            for f in fs if f != pl.QUARANTINE_MARK]
    assert left and all("_extracoes_desfeitas" in f for f in left), left
    assert rep["undo_extract"] >= 1 and not os.path.exists(os.path.join(root, pl.INBOX))  # extraction put aside
    assert pl.Organizer(opts).preview()["archives_pending"] == 1  # the pack would be extracted again
    assert pl.undo_last(root)[0]["undo_nothing"] == 1


def test_rename_packs():
    root = os.path.join(TMP, "ren")
    loose = make(os.path.join(root, "solta", "x_minha.wav"), 1, "A", "Mine", "Tech House")  # already in the library
    taken = make(os.path.join(root, "House", "Tech House", "C - Taken.wav"), 3, "Z", "Other", "Tech House")
    src = os.path.join(TMP, "renpack")
    files = [make(os.path.join(src, "01-fisher-losing_it_(extended_mix)-tr.wav"), 1, "Fisher", "Losing It", "Tech House"),
             make(os.path.join(src, "02 - sem tags.wav"), 1, None, None, "Tech House"),
             make(os.path.join(src, "03-c-taken.wav"), 1, "C", "Taken", "Tech House"),  # name already used there
             make(os.path.join(src, "04 - x.wav"), 1, "AC/DC", "What? Now", "Tech House")]
    with zipfile.ZipFile(os.path.join(root, "pack.zip"), "w") as z:
        for f in files:
            z.write(f, os.path.basename(f))
    make(os.path.join(root, pl.INBOX, "solta nova.wav"), 1, "Bob", "New One (Club Mix)", "Tech House")  # loose, not a pack
    opts = pl.Options(root=root, online=False, bpm_folders=False, dedupe=False, rename_packs=True)
    rep, errs = pl.Organizer(opts).run()
    assert not errs, errs
    th = os.path.join(root, "House", "Tech House")
    names = sorted(os.listdir(th))
    assert "Fisher - Losing It (Extended Mix).wav" in names, names
    assert "AC DC - What Now.wav" in names, names
    assert "Bob - New One (Club Mix).wav" in names, names
    # unsure / taken: only an unambiguous number followed by whitespace comes off; "03-c" may be an artist
    assert "sem tags.wav" in names and "03-c-taken.wav" in names, names
    assert "x_minha.wav" in names, "a track already in the library is never renamed"
    assert rep["renamed"] == 4, rep  # 3 Artist - Title + one that only lost an unambiguous track number
    assert os.path.exists(taken)
    rep, errs = pl.undo_last(root)
    assert not errs, errs
    assert os.path.exists(loose) and not os.path.exists(os.path.join(th, "Fisher - Losing It (Extended Mix).wav"))
    # default: off
    assert pl.Options().rename_packs is False

    # the Extended only said so in its old name: renaming must not make it lose against the Original
    root = os.path.join(TMP, "ren2")
    make(os.path.join(root, "House", "Tech House", "A - Track (Original Mix).wav"), 2, "A", "Track", "Tech House")
    make(os.path.join(root, pl.INBOX, "a-track-extended_mix.wav"), 2, "A", "Track", "Tech House")
    make(os.path.join(root, pl.INBOX, "b-song-extended.wav"), 1, "B", "Song", "Tech House")  # no way to carry it
    org = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, rename_packs=True))
    assert org.preview()["rename_pending"] == 1
    rep, errs = org.run()
    assert not errs, errs
    names = sorted(os.listdir(os.path.join(root, "House", "Tech House")))
    assert names == ["A - Track (Extended Mix).wav", "b-song-extended.wav"], names
    # preview and run agree when the new name is taken
    root = os.path.join(TMP, "ren3")
    make(os.path.join(root, "House", "Tech House", "fisher - losing it.wav"), 3, "X", "Y", "Tech House")
    make(os.path.join(root, pl.INBOX, "01.wav"), 1, "Fisher", "Losing It", "Tech House")
    org = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, dedupe=False, rename_packs=True))
    assert "rename_pending" not in org.preview()
    assert org.run()[0]["renamed"] == 0
    # two new tracks wanting the same name: preview counts one, like the run
    root = os.path.join(TMP, "ren4")
    make(os.path.join(root, pl.INBOX, "x1.wav"), 1, "Q", "Same", "Tech House")
    make(os.path.join(root, pl.INBOX, "x2.mp3".replace(".mp3", ".wav")), 3, "Q", "Same", "Tech House")
    org = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, dedupe=False, rename_packs=True))
    assert org.preview()["rename_pending"] == 1
    assert org.run()[0]["renamed"] == 1


def test_new_tracks_outside_inbox():
    root = os.path.join(TMP, "inv")
    th = os.path.join(root, "House", "Tech House")
    old = make(os.path.join(th, "old one.wav"), 2, "Old", "One", "Tech House")
    make(os.path.join(root, "antes.wav"), 3, "Pre", "Existing", "Tech House")  # there before the 1st run
    opts = pl.Options(root=root, online=False, bpm_folders=False, dedupe=False, write_tags=False, clean_sites=False,
                      rename_packs=True)
    asked = []
    yes = lambda items, kind="new": asked.append(items) or True

    def cancel(items, kind="new"):
        raise pl.Cancelled()

    pl.Organizer(opts, ask_rename=yes).run()
    assert not asked, "first run: nothing outside _entrada counts as new"
    assert os.path.exists(os.path.join(th, "antes.wav"))

    make(os.path.join(root, "nova.wav"), 1, "Fisher", "Losing It (Extended Mix)", "Tech House")  # new, loose in root
    make(os.path.join(th, "ja no sitio.wav"), 4, "Bob", "Placed", "Tech House")  # new, already in the right folder
    os.rename(old, os.path.join(root, "movida a mao.wav"))  # known track moved by hand: same size, not new
    assert pl.Organizer(opts).preview()["rename_ask"] == 2

    try:  # stopped while the question is open: the new tracks stay new
        pl.Organizer(opts, ask_rename=cancel).run()
        raise AssertionError("expected Cancelled")
    except pl.Cancelled:
        pass
    assert pl.Organizer(opts).preview()["rename_ask"] == 2
    pl.undo_last(root)  # undoing never makes known tracks new (antes.wav goes back to the root)
    assert os.path.exists(os.path.join(root, "antes.wav"))
    assert pl.Organizer(opts).preview()["rename_ask"] == 2

    rep, errs = pl.Organizer(opts, ask_rename=yes).run()
    assert not errs, errs
    assert len(asked) == 1 and len(asked[0]) == 2, asked
    assert sorted(os.listdir(th)) == ["Bob - Placed.wav", "Fisher - Losing It (Extended Mix).wav", "antes.wav",
                                      "movida a mao.wav"], os.listdir(th)
    assert rep["renamed"] == 2, rep
    assert not pl.Organizer(opts).preview().get("rename_ask"), "renamed tracks are known now"
    rep, errs = pl.undo_last(root)
    assert not errs and os.path.exists(os.path.join(root, "nova.wav")) and os.path.exists(os.path.join(th, "ja no sitio.wav"))

    # same new name wanted by a track in _entrada and one outside: one plan, preview = run
    make(os.path.join(root, pl.INBOX, "a.wav"), 6, "Zed", "Same", "Tech House")
    make(os.path.join(root, "b.wav"), 7, "Zed", "Same", "Tech House")
    prev = pl.Organizer(opts).preview()
    assert prev["rename_pending"] == 1 and not prev.get("rename_ask"), prev
    rep, _ = pl.Organizer(opts, ask_rename=yes).run()
    assert rep["renamed"] == 1 and os.path.exists(os.path.join(th, "Zed - Same.wav")) and os.path.exists(os.path.join(th, "b.wav"))

    # a track that arrives while a run is going is not taken as known
    late = os.path.join(root, "chegou tarde.wav")
    org = pl.Organizer(opts, ask_rename=yes)
    org.step_bpm = lambda: make(late, 8, "Late", "Comer", "Tech House")  # runs after organize
    org.opts.bpm_folders = True
    org.run()
    org.opts.bpm_folders = False
    assert pl.Organizer(opts).preview()["rename_ask"] == 1

    make(os.path.join(root, "outra.wav"), 5, "Ann", "Other", "Tech House")
    rep, errs = pl.Organizer(opts, ask_rename=lambda items, kind="new": False).run()  # "No": kept, and never asked again
    assert not errs and not rep["renamed"] and os.path.exists(os.path.join(th, "outra.wav")), (rep, errs)
    assert not pl.Organizer(opts).preview().get("rename_ask")


def test_quarantine_ownership():
    root = os.path.join(TMP, "qown")
    user_q = os.path.join(root, pl.QUARANTINE)
    make(os.path.join(user_q, "minha faixa.wav"), 1, "X", "Mine")  # a user folder that happens to have this name
    os.utime(user_q, (0, 0))
    assert pl.purge_quarantine(root, 0) == 0 and os.path.exists(os.path.join(user_q, "minha faixa.wav"))
    # made by a version before the mark: only run folders, each with its log in our data dir -> adopted
    root = os.path.join(TMP, "qold")
    run = "20261123-020440-17508-320412300"
    make(os.path.join(root, pl.QUARANTINE, run, "pack.wav"), 1, "X", "Y")
    logs = os.path.join(pl.data_dir_for(root), "execucoes")
    os.makedirs(logs, exist_ok=True)
    assert not pl._owns_quarantine(root)  # no log yet: could be the user's
    open(os.path.join(logs, run + ".csv"), "w").close()
    assert not pl._owns_quarantine(root)  # a log alone proves nothing: it must show a move into that folder
    import csv
    with open(os.path.join(logs, run + ".csv"), "w", encoding="utf-8", newline="") as fh:
        csv.writer(fh).writerow(["quarentena", os.path.join(root, "pack.wav"),
                                 os.path.join(root, pl.QUARANTINE, run, "pack.wav")])
    os.makedirs(os.path.join(root, pl.QUARANTINE, "minhas coisas"))
    assert not pl._owns_quarantine(root)  # something that is not a run folder: the user's
    os.rmdir(os.path.join(root, pl.QUARANTINE, "minhas coisas"))
    assert pl._owns_quarantine(root) and os.path.exists(os.path.join(root, pl.QUARANTINE, pl.QUARANTINE_MARK))
    from organizador.tags import normalize_genre
    assert normalize_genre("_quarentena") is None and normalize_genre("_Entrada") is None


def test_lock():
    root = os.path.join(TMP, "lock")
    os.makedirs(root)
    with pl.library_lock(root):
        try:
            with pl.library_lock(root):
                raise AssertionError("second lock should fail")
        except pl.Busy:
            pass
    with pl.library_lock(root):  # free again
        pass


def test_duplicate_rules():
    root = os.path.join(TMP, "dups")
    good = make(os.path.join(root, "A - Song (Original Mix).wav"), 1, "A", "Song (Original Mix)", "House")
    broken = os.path.join(root, "A - Song (Original Mix).mp3")
    open(broken, "wb").write(b"damaged")  # unreadable: never chosen as the copy to remove
    long_ = make(os.path.join(root, "B - Other (Original Mix).wav"), 1, "B", "Other (Original Mix)")
    short = make(os.path.join(root, "B - Other (Original Mix) (1).wav"), 20, "B", "Other (Original Mix)")
    ext = make(os.path.join(root, "C - Tune (Extended Mix).wav"), 3, "C", "Tune (Extended Mix)")
    radio = make(os.path.join(root, "C - Tune (Radio Edit).wav"), 1, "C", "Tune (Radio Edit)")
    remix = make(os.path.join(root, "C - Tune (Bob Remix).wav"), 1, "C", "Tune")  # generic tag title, remix in name
    org = pl.Organizer(pl.Options(root=root))
    from organizador.tags import read_info
    losers = org.find_duplicates({p: read_info(p) for p in (good, broken, long_, short, ext, radio, remix)})
    assert broken not in losers and good not in losers
    assert long_ not in losers and short not in losers  # same version, 1 s vs 20 s: different recordings
    assert losers == [radio], losers  # radio edit goes, extended stays, the remix is another track


def test_reviewed_duplicates():
    from pathlib import Path

    root = Path(TMP) / "reviewed-duplicates"
    keep = root / "House" / "A - Tune (Extended Mix).wav"
    duplicate = root / "_entrada" / "A - Tune (Radio Edit).wav"
    other = root / "House" / "B - Track (Extended Mix).wav"
    packed = Path(TMP) / "B - Track (Radio Edit).wav"
    make(str(keep), 20, "A", "Tune (Extended Mix)", "House")
    make(str(duplicate), 5, "A", "Tune (Radio Edit)", "House")
    make(str(other), 20, "B", "Track (Extended Mix)", "House")
    make(str(packed), 5, "B", "Track (Radio Edit)", "House")
    with zipfile.ZipFile(root / "new.zip", "w") as pack:
        pack.write(packed, packed.name)

    opts = pl.Options(root=str(root), online=False, bpm_folders=False, write_tags=False, clean_sites=False, families=False)
    org = pl.Organizer(opts)
    assert org.preview()["dups_pending"] == 1
    reviewed = {path: best for kind, path, best in org.plan if kind == "dup"}
    assert reviewed == {str(duplicate): str(keep)}
    run = pl.Organizer(opts, reviewed_duplicates=reviewed)
    rep, errors = run.run(org.snapshot)
    assert not errors, errors
    assert rep["dups_trashed"] == rep["dups_review"] == 1
    assert {p.name for p in Path(run.qdir).rglob("*.wav")} == {duplicate.name}
    assert keep.is_file() and other.is_file() and (other.parent / packed.name).is_file()


def test_duplicate_content_check():
    root = os.path.join(TMP, "duplicate-content")
    directory = os.path.join(root, "House")
    original = make(os.path.join(directory, "Artist - Tune (Extended Mix).wav"), 30, "Artist", "Tune", "House")
    identical = shutil.copyfile(original, os.path.join(directory, "Copy.wav"))
    edit = shutil.copyfile(original, os.path.join(directory, "Different recording.wav"))
    with open(edit, "r+b") as audio:
        audio.seek(180000)  # same tags, size and duration, one different PCM sample inside the recording
        audio.write(b"\x01")
    opts = pl.Options(root=root, extract=False, online=False, bpm_folders=False, write_tags=False,
                      clean_sites=False, families=False)
    org = pl.Organizer(opts)
    assert org.preview()["dups_pending"] == 2
    assert org.dup_details[original].identical(org.dup_details[identical])
    assert not org.dup_details[original].identical(org.dup_details[edit])
    rep, errors = pl.Organizer(opts).run()
    assert not errors and rep["dups_trashed"] == rep["dups_review"] == 1
    assert os.path.isfile(edit) and os.path.isfile(original) and not os.path.exists(identical)


def test_duplicate_mp3_tags_only():
    """Two packs, same MP3, only the tags differ (one has a site): the copy left in _entrada goes, the one in
    its genre folder stays even with smaller tags; a different recording with the same name is only reviewed."""
    from mutagen.id3 import COMM, ID3

    def mp3(path, genre, comment="", noise=False):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        frame = b"\xff\xfb\x90\x64" + b"\0" * 413  # MPEG-1 Layer III, 128 kbps, 44.1 kHz: 417 bytes
        with open(path, "wb") as f:
            f.write(frame * (399 if noise else 400))  # noise: one frame less, so other audio and a smaller file
        tags = ID3()
        tags.add(TPE1(encoding=3, text=["Artist"]))
        tags.add(TIT2(encoding=3, text=["Tune (Extended Mix)"]))
        tags.add(TCON(encoding=3, text=[genre]))
        if comment:
            tags.add(COMM(encoding=3, lang="eng", desc="", text=[comment]))
        tags.save(path)
        return path

    root = os.path.join(TMP, "duplicate-mp3-tags")
    name = "Artist - Tune (Extended Mix).mp3"
    placed = mp3(os.path.join(root, "Tech House", name), "Tech House")
    inbox = mp3(os.path.join(root, pl.INBOX, "pack", name), "Tech House", "https://djsoundtop.com " * 20)
    other = mp3(os.path.join(root, "Tech House", "Other", name), "Tech House", noise=True)
    assert os.path.getsize(inbox) > os.path.getsize(placed)  # bigger tags would win on size alone
    opts = pl.Options(root=root, extract=False, online=False, bpm_folders=False, write_tags=False,
                      clean_sites=False, families=False)
    org = pl.Organizer(opts)
    org.preview()
    assert org.dup_best == {inbox: placed, other: placed}  # the list proposes what Organize does
    assert org.dup_details[inbox].identical(org.dup_details[placed])
    assert not org.dup_details[other].identical(org.dup_details[placed])
    run = pl.Organizer(opts)
    rep, errors = run.run()
    assert rep["dups_trashed"] == rep["dups_review"] == 1, (rep, errors)
    assert os.path.isfile(placed) and os.path.isfile(other) and not os.path.exists(inbox)
    numbered = "Artist - Tune (Extended Mix) (2).mp3"
    assert os.path.isfile(os.path.join(run.qdir, "Tech House", numbered))
    # "TAG" by chance inside the audio is not an ID3v1 tag: those bytes stay in the comparison
    fake = os.path.join(TMP, "tag-in-audio.mp3")
    with open(fake, "wb") as f:
        f.write(b"\xff\xfb\x90\x64" + b"\0" * 413 + b"TAG" + bytes(range(1, 126)))
    assert pl.mp3_audio_range(fake) == (0, os.path.getsize(fake))
    loose = os.path.join(root, name)  # loose at the top of the library: not in a genre folder
    assert not run._placed(loose) and run._placed(placed)


def test_update_versions():
    from organizador import atualizacoes as a
    assert a.newer("v1.0.10", "1.0.9") and a.newer("2.0.0", "1.9.9")
    assert not a.newer("v1.0.7", "1.0.7") and not a.newer("1.0.6", "1.0.7") and not a.newer("", "1.0.7")
    for url, sha in (("https://evil.example.com/x.exe", "0" * 64), ("https://github.com/x/setup.exe", None)):
        try:
            a.download(url, sha)
            raise AssertionError("must refuse: not GitHub, or nothing to verify against")
        except ValueError:
            pass


def test_versions_option():
    assert title_key("Song (Radio Edit)") == title_key("Song (Extended Mix)")
    assert title_key("Song (Radio Edit)", False) != title_key("Song (Extended Mix)", False)
    assert title_key("Song (Original Mix)", False) == title_key("Song (Extended Mix)", False)


def test_protected_and_skip():
    root = os.path.join(TMP, "prot")
    mine = os.path.join(root, "Os Meus Edits")
    # lengths no other test file has: the inventory must know them by path, not by a size match
    edit = make(os.path.join(mine, "A - Song (Original Mix).wav"), 7, "A", "Song (Original Mix)", "Tech House")
    spam = make(os.path.join(mine, "B - X.wav"), 8, "B", "X", "https://site.com")
    make(os.path.join(root, "A - Song (Extended Mix).wav"), 2, "A", "Song (Extended Mix)", "Tech House")
    untick = make(os.path.join(root, "C - Y.wav"), 1, "C", "Y", "Techno")
    opts = pl.Options(root=root, online=False, bpm_folders=False,
                      protected=[mine, root, r"C:\fora", os.path.join(root, pl.INBOX, "x"), os.path.join(root, pl.QUARANTINE)])
    org = pl.Organizer(opts, skip=[untick])
    assert org._protected == {os.path.normcase(mine)}  # the library, outside it, _entrada and _quarentena are ignored
    org.preview()
    assert not any(p in (edit, spam, untick) for _, p, _ in org.plan), org.plan
    rep, errs = pl.Organizer(opts, skip=[untick]).run()
    assert not errs, errs
    assert os.path.exists(edit) and os.path.exists(spam) and raw_genre(spam) == "https://site.com"  # not touched
    assert os.path.exists(untick)  # unticked in the list: stays where it is
    assert os.path.exists(os.path.join(root, "House", "Tech House", "A - Song (Extended Mix).wav"))
    assert "dups_trashed" not in rep  # the protected copy is not compared, never removed

    # unticking the copy that stays: the other copy still goes (the list said so), the unticked one is never removed
    keep = make(os.path.join(root, "K - Song (Extended Mix).wav"), 3, "K", "Song (Extended Mix)", "Tech House")
    dup = make(os.path.join(root, "solta", "K - Song (Original Mix).wav"), 1, "K", "Song (Original Mix)", "Tech House")
    org = pl.Organizer(opts)
    org.preview()
    assert ("dup", dup, keep) in org.plan
    snap = org.snapshot
    assert pl.Organizer(opts).library_snapshot() == snap  # nothing changed: the list holds
    make(os.path.join(root, "novo.wav"), 1, "N", "Novo", "Techno")
    assert pl.Organizer(opts).library_snapshot() != snap  # a new download: the list no longer holds
    try:
        pl.Organizer(opts).run(expect=snap)
        raise AssertionError("ran on a stale list")
    except ValueError:
        pass
    os.remove(os.path.join(root, "novo.wav"))
    rep, errs = pl.Organizer(opts, skip=[keep, untick], reviewed_duplicates={dup: keep}).run(expect=snap)
    assert rep["dups_trashed"] == 1 and not os.path.exists(dup) and os.path.exists(keep)

    # a protected target folder: nothing is moved into it
    techno = os.path.join(root, "Techno")
    os.makedirs(techno, exist_ok=True)
    new = make(os.path.join(root, "D - Z.wav"), 1, "D", "Z", "Techno")
    opts.protected = [mine, techno]
    assert pl.Organizer(opts).preview()["protected_target"] == 2  # D - Z and the unticked C - Y
    rep, errs = pl.Organizer(opts).run()
    assert os.path.exists(new) and any("D - Z.wav" in e for e in errs)
    # Undo leaves protected folders alone and keeps the run pending
    house = os.path.join(root, "House")
    runs = pl.list_runs(root)
    rep, errs = pl.undo_until(root, runs[-1][0], protected=[house])
    assert any(pl.t("err.undo_stuck") == e for e in errs)
    assert os.path.exists(os.path.join(house, "Tech House", "A - Song (Extended Mix).wav"))
    a = pl.Organizer(opts).run_id
    assert a < pl.Organizer(opts).run_id  # run ids sort in time order
    # protected tracks are known: unprotected later, 'Only new tracks' still leaves them alone
    opts.protected, opts.only_new = [], True
    rep, errs = pl.Organizer(opts).run()
    assert os.path.exists(edit) and os.path.exists(spam), "unprotected old tracks were treated as new"


def test_only_new():
    root = os.path.join(TMP, "novas")
    peak_time = os.path.join(root, "Techno", "Techno (Peak Time - Driving)")
    old = make(os.path.join(root, "solta", "A - Old.wav"), 1, "A", "Old", "Techno (Peak Time / Driving)")
    opts = pl.Options(root=root, online=False, bpm_folders=False, dedupe=True, only_new=True)
    org = pl.Organizer(opts)
    assert org.preview()["only_new_first"] == 1

    def stop(*a):
        raise pl.Cancelled()
    org = pl.Organizer(opts, progress=stop)  # first organize cancelled straight away: nothing sorted yet
    try:
        org.run()
    except pl.Cancelled:
        pass
    assert os.path.exists(old) and pl.Organizer(opts).only_new_first  # still sorts everything next time
    rep, _ = pl.Organizer(opts).run()  # first organize of this library: everything is sorted, and the user is told
    assert rep["only_new_first"] == 1 and not os.path.exists(old)
    old = os.path.join(peak_time, "A - Old.wav")
    assert os.path.exists(old) and "only_new_first" not in pl.Organizer(opts).run()[0]  # from now on: only new
    compound_genre = "Techno (Peak Time / Driving) / Psy-Techno"
    new = make(os.path.join(root, "B - New.wav"), 3, "B", "New", compound_genre)
    dup_old = make(os.path.join(root, "solta", "C - Same (Original Mix).wav"), 2, "C", "Same (Original Mix)", "House")
    org = pl.Organizer(opts)
    org.known[0].add(org._rel(dup_old))  # pretend it was there before
    org.known[1].add(os.path.getsize(dup_old))
    pl._write_json(org._inventory_path, {"paths": sorted(org.known[0]), "sizes": sorted(org.known[1])})
    make(os.path.join(root, pl.INBOX, "C - Same (Extended Mix).wav"), 4, "C", "Same (Extended Mix)", "House")
    org = pl.Organizer(opts)
    org.preview()
    assert ("move", new, os.path.join(peak_time, "B - New.wav")) in org.plan
    rep, errs = pl.Organizer(opts).run()
    assert not errs, errs
    assert os.path.exists(old) and os.path.exists(dup_old)  # old tracks: not moved, not removed as duplicates
    assert raw_genre(os.path.join(peak_time, "B - New.wav")) == "Techno (Peak Time - Driving)"
    assert os.path.exists(os.path.join(root, "House", "House", "C - Same (Extended Mix).wav"))
    assert not os.path.exists(new)


def test_compound_genres_in_packs():
    for families in (True, False):
        root = os.path.join(TMP, f"compound-pack-{families}")
        target = os.path.join(root, "House", "Tech House") if families else os.path.join(root, "Tech House")
        trance = os.path.join(root, "Dance & Mainstage", "Trance") if families else os.path.join(root, "Trance")
        protected = os.path.join(root, "Edits")
        old = make(os.path.join(target, "A - Old.wav"), 1, "A", "Old", "Tech House")
        edit = make(os.path.join(protected, "B - Edit.wav"), 2, "B", "Edit", "House Tech/Latin Tech")
        opts = pl.Options(root=root, families=families, only_new=True, protected=[protected], dedupe=False,
                          online=False, bpm_folders=False, clean_sites=False)
        _, errors = pl.Organizer(opts).run()
        assert not errors, errors

        direct_tag = "House Tech/Latin Tech"
        pack_tag = "Tech House — Latin Tech"
        new = make(os.path.join(root, "C - New.wav"), 3, "C", "New", direct_tag)
        pack_track = make(os.path.join(TMP, "compound-pack-input", "D - Pack.wav"), 4, "D", "Pack", pack_tag)
        archive = os.path.join(root, "New release.zip")
        with zipfile.ZipFile(archive, "w") as bundle:
            bundle.write(pack_track, arcname=os.path.basename(pack_track))
        untagged = make(os.path.join(TMP, "compound-pack-input", "E - Untagged.wav"), 5, "E", "Untagged")
        trance_archive = os.path.join(root, "Best New Trance (Raw - Deep - Hypnotic).zip")
        with zipfile.ZipFile(trance_archive, "w") as bundle:
            bundle.write(untagged, arcname=os.path.basename(untagged))

        preview = pl.Organizer(opts)
        assert preview.only_new and preview.preview()["archives_pending"] == 2
        direct_destination = os.path.join(target, os.path.basename(new))
        pack_destination = os.path.join(target, os.path.basename(pack_track))
        trance_destination = os.path.join(trance, os.path.basename(untagged))
        assert preview.plan == [("move", new, direct_destination), ("tags", new, "Tech House")]
        _, errors = pl.Organizer(opts).run(expect=preview.snapshot)
        assert not errors, errors
        assert raw_genre(direct_destination) == raw_genre(pack_destination) == "Tech House"
        assert raw_genre(trance_destination) == "Trance"
        assert raw_genre(old) == "Tech House" and raw_genre(edit) == direct_tag

        complete = pl.Organizer(opts)
        assert not complete.preview()["archives_pending"] and not complete.plan
        _, errors = pl.undo_last(root)
        assert not errors, errors
        assert os.path.exists(new) and os.path.exists(archive) and os.path.exists(trance_archive)
        assert raw_genre(new) == direct_tag
        assert not os.path.exists(direct_destination) and not os.path.exists(pack_destination)
        assert not os.path.exists(trance_destination)


def test_appended_bpm_cleanup():
    from organizador.tags import clean_file_name, read_info

    assert strip_bpm_suffix("Zig Zag (Original Mix) 137", 137) == "Zig Zag (Original Mix)"
    assert strip_bpm_suffix("Track (Len Faki Reassembly 1) 135", 135) == "Track (Len Faki Reassembly 1)"
    assert strip_bpm_suffix("Track (Extended) 137", 137) == "Track (Extended)"
    assert strip_bpm_suffix("Track (Artist (BE) Remix) 137", 137) == "Track (Artist (BE) Remix)"
    assert strip_bpm_suffix("Track (Extended Mix) (Clean) 9A 130", 130) == "Track (Extended Mix) (Clean) 9A"
    assert strip_bpm_suffix("Track [BPM: 137.5]") == "Track"
    assert strip_bpm_suffix("Track (Original Mix) 137,5", 137.5) == "Track (Original Mix)"
    assert strip_bpm_suffix("Tor 8 (Original Mix) 137", 137) == "Tor 8 (Original Mix)"
    assert strip_bpm_suffix("Title 137", 137) == "Title 137"
    assert strip_bpm_suffix("Original Mix 137", 136) == "Original Mix 137"
    assert strip_bpm_suffix("Track (Original Mix) 137") == "Track (Original Mix) 137"
    assert strip_bpm_suffix("Track (Original Mix) 2016", 137) == "Track (Original Mix) 2016"
    assert clean_file_name("A - 137 BPM.wav", "A", 137) is None

    def track(path, seconds, name):
        path = make(path, seconds, "Artist", name + " (Original Mix) 137", "Techno")
        audio = WAVE(path)
        audio.tags.add(TBPM(encoding=3, text=["137"]))
        audio.save()
        return path

    root = os.path.join(TMP, "bpm-title-cleanup")
    target = os.path.join(root, "Techno", "Techno")
    old = track(os.path.join(target, "Artist - Old (Original Mix) 137.wav"), 1, "Old")
    opts = pl.Options(root=root, only_new=True, extract=False, online=False, bpm_folders=False,
                      dedupe=False, clean_sites=False)
    _, errors = pl.Organizer(opts).run()
    assert not errors, errors

    opts.clean_sites = opts.rename_packs = True
    track(os.path.join(root, pl.INBOX, "Artist - New (Original Mix) 137.wav"), 2, "New")
    _, errors = pl.Organizer(opts).run()
    assert not errors, errors
    info = read_info(os.path.join(target, "Artist - New (Original Mix).wav"))
    assert info["title"] == "New (Original Mix)" and info["bpm"] == 137
    assert read_info(old)["title"] == "Old (Original Mix) 137"

    opts.clean_sites_all = True
    _, errors = pl.Organizer(opts).run()
    assert not errors, errors
    info = read_info(old)
    assert info["title"] == "Old (Original Mix)" and info["bpm"] == 137
    _, errors = pl.undo_last(root)
    assert not errors, errors
    assert read_info(old)["title"] == "Old (Original Mix) 137"


def test_numbered_copy_cleanup_and_conflicts():
    from organizador.tags import clean_file_name, clean_sites, read_info, strip_copy_suffix

    assert strip_copy_suffix("Repeat Original Mix(1)") == "Repeat Original Mix"
    assert strip_copy_suffix("Repeat (Original Mix) (2)") == "Repeat (Original Mix)"
    assert strip_copy_suffix("Part (1)") == "Part (1)"
    assert clean_file_name("Joeski, Sama (1) - Track Original Mix(1).wav") == "Joeski, Sama - Track Original Mix.wav"

    root = os.path.join(TMP, "numbered-copy-tags")
    track = make(os.path.join(root, "Track.wav"), 1, "Joeski, Sama (1)", "Track Original Mix(1)")
    assert clean_sites(track, write=False) == 2
    assert clean_sites(track) == 2
    assert read_info(track)["artist"] == "Joeski, Sama"
    assert read_info(track)["title"] == "Track Original Mix"

    root = os.path.join(TMP, "numbered-copy-conflicts")
    target = make(os.path.join(root, "Techno", "Track.wav"), 1, "A", "Older track", "Techno")
    opts = pl.Options(root=root, families=False, only_new=True, extract=False, online=False, bpm_folders=False,
                      dedupe=False, write_tags=False, clean_sites=False)
    _, errors = pl.Organizer(opts).run()
    assert not errors, errors
    incoming = make(os.path.join(root, "Downloads", "Track.wav"), 3, "B", "Different track", "Techno")
    preview = pl.Organizer(opts)
    assert preview.preview()["name_conflicts"] == 1 and not preview.plan
    _, errors = pl.Organizer(opts).run(expect=preview.snapshot)
    assert len(errors) == 1 and target in errors[0] and incoming in errors[0]
    assert read_info(target)["title"] == "Older track" and read_info(incoming)["title"] == "Different track"
    assert not os.path.exists(os.path.join(root, "Techno", "Track (1).wav"))
    assert pl.Organizer(opts).is_new(incoming)

    os.rename(target, os.path.join(root, "Techno", "Older track.wav"))
    _, errors = pl.Organizer(opts).run()
    assert not errors, errors
    assert read_info(target)["title"] == "Different track" and not os.path.exists(incoming)


def test_undo_history_and_report():
    root = os.path.join(TMP, "hist")
    a = make(os.path.join(root, "A - One.wav"), 1, "A", "One", "Techno")
    opts = pl.Options(root=root, online=False, bpm_folders=False)
    pl.Organizer(opts).run()
    b = make(os.path.join(root, "B - Two.wav"), 1, "B", "Two", "House")
    pl.Organizer(opts).run()
    runs = pl.list_runs(root)
    assert len(runs) == 2 and runs[0][1]["mover"] == 1
    rep, errs = pl.undo_until(root, runs[1][0])  # the older one: both are undone, newest first
    assert not errs, errs
    assert os.path.exists(a) and os.path.exists(b) and pl.list_runs(root) == []
    assert pl.undo_until(root, runs[1][0]) == (pl.Counter(), [])  # nothing left: does nothing
    pl.Organizer(opts).run()
    assert pl.undo_until(root, pl.list_runs(root)[0][0], newest_seen="outra") == (pl.Counter(), [pl.t("err.undo_changed")])
    pl.undo_until(root, pl.list_runs(root)[0][0])
    # preview: a track that is moved and gets its genre tag fixed shows both; a second preview does not double the list
    multi = make(os.path.join(root, "M - Multi.wav"), 1, "M", "Multi", "Tech House, Deep House")
    org = pl.Organizer(opts)
    org.preview()
    assert ("tags", multi, "Tech House") in org.plan and any(k == "move" and p == multi for k, p, _ in org.plan)
    n = len(org.plan)
    org.preview()
    assert len(org.plan) == n
    os.remove(multi)

    make(os.path.join(root, "Sem Tags.wav"), 1)
    short = make(os.path.join(root, "C - Short.wav"), 1, "C", "Short", "Techno")
    out = os.path.join(TMP, "relatorio.csv")
    rep = pl.library_report(pl.Organizer(opts), out)
    assert rep["tracks"] == 4 and rep["report_no_artist_title"] == 1 and rep["report_no_genre"] == 1
    text = open(out, encoding="utf-8-sig").read()
    assert "Sem Tags.wav" in text and os.path.exists(short)  # read only
    assert any(short in line and pl.t("rep.report_short") in line for line in text.splitlines())  # 1 s long


def test_site_names():
    from organizador.tags import site_free_name
    assert site_free_name("A - B (Extended Mix) - www.djsoundtop.com.MP3") == "A - B (Extended Mix).mp3"
    assert site_free_name("Carla - Red Ambition-www.groovytunes.org.wav") == "Carla - Red Ambition.wav"
    assert site_free_name("DAMEN - Games (Original Mix) [4DJsonline.com] .aiff") == "DAMEN - Games (Original Mix).aiff"
    assert site_free_name("Love.me (Extended Mix).wav") is None and site_free_name("www.site.com.wav") is None
    from organizador.tags import clean_file_name as cfn
    assert cfn("05. Kaufmann (DE) - In Control.mp3", "Kaufmann (DE)") == "Kaufmann (DE) - In Control.mp3"
    assert cfn("01. A - B - www.djsoundtop.com.mp3", "A") == "A - B.mp3"
    assert cfn("02 - 6 Sense - X.wav", "6 Sense") == "6 Sense - X.wav"
    for keep, art in (("3.14 (AR) - Peter.mp3", "3.14 (AR)"), ("808 State - Cubik.mp3", "808 State"),
                      ("6 Sense - X.wav", "6 Sense"), ("1-2-3 Go.mp3", ""), ("936 - Pasion.mp3", "936")):
        assert cfn(keep, art) is None, keep  # the number belongs to the artist / isn't a track number
    assert cfn("[Live] 01 - A - B.mp3", "A") == "[Live] A - B.mp3"  # only the number comes off
    assert cfn("01 - Баста - Песня.mp3", "Баста") == "Баста - Песня.mp3"  # any script
    assert cfn("www.site.com - 05. A - B.mp3", "A") == "A - B.mp3"
    # a track you already had, put back in _entrada by hand: asked about like any old track, not renamed silently
    root = os.path.join(TMP, "entrada_antiga")
    import random
    old = make(os.path.join(root, "Techno", "Techno", "07. Z - Old.wav"), 2, "Z", "Old", "Techno")
    with open(old, "r+b") as fh:
        fh.seek(4000)
        fh.write(random.Random(9).randbytes(20000))
    o = pl.Options(root=root, online=False, bpm_folders=False, dedupe=False)
    pl.Organizer(o).run()
    pl.Organizer(o).run()  # fingerprints recorded
    back = os.path.join(root, pl.INBOX, "07. Z - Old.wav")
    os.makedirs(os.path.dirname(back))
    os.rename(old, back)
    asked2 = []
    pl.Organizer(o, ask_rename=lambda items, kind="new": asked2.append(kind) or False).run()
    assert os.path.exists(os.path.join(root, "Techno", "Techno", "07. Z - Old.wav")) and asked2 == []
    assert site_free_name("Artist - Love.me.wav") is None and site_free_name("Artist  -  Title.wav") is None
    assert site_free_name("Clouds - Mutate On-Site-www.groovytunes.org.mp3") == "Clouds - Mutate On-Site.mp3"
    assert site_free_name("A - Title-www.site.com (Extended Mix).mp3") == "A - Title (Extended Mix).mp3"
    assert site_free_name("Artist-www.site.com-Extended-Mix.mp3") == "Artist-Extended-Mix.mp3"  # the mix stays
    assert strip_sites("DUMBO-www.groovytunes.org") == "DUMBO"  # tag: a glued site never takes the title with it
    # 'Artist - Title' taken: the original name without the site is used instead
    root = os.path.join(TMP, "sites2")
    make(os.path.join(root, "Techno", "Techno", "Z - Taken.wav"), 2, "Q", "Other", "Techno")
    make(os.path.join(root, pl.INBOX, "z_taken - www.djsoundtop.com.wav"), 1, "Z", "Taken", "Techno")
    pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, dedupe=False, rename_packs=True)).run()
    assert sorted(os.listdir(os.path.join(root, "Techno", "Techno"))) == ["Z - Taken.wav", "z_taken.wav"]

    root = os.path.join(TMP, "sites")
    old = make(os.path.join(root, "Techno", "Techno", "A - Old (Original Mix) - www.djsoundtop.com.wav"), 1, "A", "Old", "Techno")
    opts = pl.Options(root=root, online=False, bpm_folders=False, dedupe=False)  # clean_sites on by default
    asked = []
    ask = lambda items, kind="new": (asked.append((kind, len(items))), True)[1]
    pl.Organizer(opts, ask_rename=ask).run()  # first run: the old track is known and keeps its name
    assert os.path.exists(old) and asked == []
    make(os.path.join(root, pl.INBOX, "pack", "B - New (Extended Mix) [4DJsonline.com].wav"), 1, "B", "New", "Techno")
    make(os.path.join(root, "C - Loose - www.electronicfresh.com.wav"), 3, "C", "Loose", "Techno")
    rep, errs = pl.Organizer(opts, ask_rename=ask).run()
    assert not errs, errs
    here = os.path.join(root, "Techno", "Techno")
    assert os.path.exists(os.path.join(here, "B - New (Extended Mix).wav"))  # _entrada: no question
    assert os.path.exists(os.path.join(here, "C - Loose.wav")) and asked == [("new_sites", 1)]  # new outside: asked
    assert os.path.exists(old)  # option for existing tracks is off

    opts.site_names = True
    org = pl.Organizer(opts)
    org.preview()
    assert ("site_name", old, "A - Old (Original Mix).wav") in org.plan
    rep, _ = pl.Organizer(opts, ask_rename=lambda items, kind="new": False).run()  # "No": stays
    assert os.path.exists(old)
    rep, errs = pl.Organizer(opts, ask_rename=ask).run()
    assert rep["site_names"] == 1 and asked[-1] == ("sites", 1)
    assert os.path.exists(os.path.join(here, "A - Old (Original Mix).wav")) and not os.path.exists(old)
    pl.undo_last(root)
    assert os.path.exists(old)  # Undo puts the old name back


def test_same_size_new_track():
    """A new track with exactly the size of a known one is new if its music differs; a known one moved by hand isn't."""
    import random

    def music(path, seed, artist, title):
        make(path, 2, artist, title, "Techno")
        with open(path, "r+b") as fh:  # same length and tags, different audio in the middle
            fh.seek(4000)
            fh.write(random.Random(seed).randbytes(20000))
        return path

    root = os.path.join(TMP, "fps")
    a = music(os.path.join(root, "Techno", "Techno", "A - One.wav"), 1, "A", "One")
    opts = pl.Options(root=root, online=False, bpm_folders=False, dedupe=False, only_new=True)
    pl.Organizer(opts).run()  # first run: list of known tracks with fingerprints
    pl.Organizer(opts).run()
    moved = os.path.join(root, "pasta", "A - One.wav")
    os.makedirs(os.path.dirname(moved))
    os.rename(a, moved)  # moved by hand: same music -> still known
    b = music(os.path.join(root, "B - Two.wav"), 2, "B", "Two")  # same size, other music -> new
    assert os.path.getsize(b) == os.path.getsize(moved)
    org = pl.Organizer(opts)
    assert not org.is_new(moved) and org.is_new(b)
    pl.Organizer(opts).run()
    assert os.path.exists(moved) and os.path.exists(os.path.join(root, "Techno", "Techno", "B - Two.wav"))
    # an inventory from before fingerprints: a known size alone still counts as known (safe side)
    inv = pl._read_json(org._inventory_path, {})
    pl._write_json(org._inventory_path, {"paths": [], "sizes": inv["sizes"]})
    assert not pl.Organizer(opts).is_new(moved)
    # migrating such an inventory: a known track that is away during the first 1.5 run (same size as one that is
    # here) must still be known when it comes back somewhere else
    away = os.path.join(TMP, "fora.wav")
    os.rename(moved, away)
    c = music(os.path.join(root, "C - Three.wav"), 3, "C", "Thr")  # same size, present during the migration run
    assert os.path.getsize(c) == os.path.getsize(away)
    pl._write_json(org._inventory_path, {"paths": [org._rel(c)], "sizes": inv["sizes"]})
    opts.only_new = False
    pl.Organizer(opts).run()  # migration: fingerprints written
    back = os.path.join(root, "outra", "A - One.wav")
    os.makedirs(os.path.dirname(back))
    os.rename(away, back)
    assert not pl.Organizer(opts).is_new(back), "a known track became new after the migration"


def test_covers():
    """Tracks without cover art get one (Discogs faked: no network in tests); existing covers stay; Undo removes it."""
    import struct
    import zlib
    from organizador.tags import read_info, set_cover

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))
    asked = []
    from organizador.online import _same_artist
    for ours, theirs, same in (("Fisher", "FISHER", True), ("Fisher", "Fisher Price", False), ("B", "A Featuring B", True),
                               ("Marten Hørger", "Marten Hørger & James Carter", True), ("Ampa", "FTampa", False)):
        assert _same_artist(ours, theirs) == same, (ours, theirs)

    class FakeDiscogs:
        def __init__(self, data, token, cancel=None):
            pass

        def cover(self, artist, title):
            asked.append((artist, title))
            return "https://img/x.png"

        def image(self, url, folder):
            return png

        def save(self):
            pass

    class FakeDeezer(FakeDiscogs):
        def __init__(self, data, cancel=None):
            pass

        def cover(self, artist, title):
            asked.append(("deezer", artist, title))
            return ""  # not found there: Discogs is tried next

    real = pl.Discogs, pl.Deezer
    pl.Discogs, pl.Deezer = FakeDiscogs, FakeDeezer
    try:
        root = os.path.join(TMP, "capas")
        bare = make(os.path.join(root, "Techno", "Techno", "A - Bare.wav"), 1, "A", "Bare", "Techno")
        has = make(os.path.join(root, "Techno", "Techno", "B - Has.wav"), 2, "B", "Has", "Techno")
        set_cover(has, png)
        opts = pl.Options(root=root, online=False, bpm_folders=False, covers=True)
        assert pl.Organizer(opts).preview()["covers_pending"] == 1
        rep, errs = pl.Organizer(opts, keys={"discogs_token": "x"}).run()
        assert not errs and rep["covers_added"] == 1, (rep, errs)
        assert asked == [("deezer", "A", "Bare"), ("A", "Bare")], asked  # only the track without a cover; Deezer first
        assert read_info(bare)["cover"] and read_info(has)["cover"]
        rep, errs = pl.undo_last(root)
        assert not errs and rep["undo_covers"] == 1 and not read_info(bare)["cover"] and read_info(has)["cover"]
        rep, errs = pl.Organizer(opts).run()  # no Discogs key, Deezer finds nothing: no cover, no error
        assert not errs and "covers_added" not in rep and not read_info(bare)["cover"]
        # the user replaced our cover after the run: Undo leaves theirs alone
        pl.Organizer(opts, keys={"discogs_token": "x"}).run()
        from organizador.tags import remove_cover, cover_digest
        assert remove_cover(bare, cover_digest(png))
        mine = png[:-12] + b"\x00\x00\x00\x00tEXt" + png[-12:]  # another (still valid) image
        set_cover(bare, mine)
        rep, errs = pl.undo_last(root)
        assert not errs and read_info(bare)["cover"], "Undo took out a cover the user added"
        from organizador.tags import image_type
        assert image_type(png) and not image_type(png[:-12]) and not image_type(b"\xff\xd8\xff\xe0" + b"x" * 50)
    finally:
        pl.Discogs, pl.Deezer = real


def test_undo_mp3_id3v1():
    from pathlib import Path

    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImage
    from mutagen.id3 import ID3
    from organizador.tags import (_pack_snapshot, _snapshot_data, cover_digest, fix_tags, picture_records, put_back_cover,
                                  remove_cover, set_cover, snapshot, snapshot_matches)

    root = Path(TMP, "id3v1")
    track = root / "Techno" / "Techno" / "Artist - Song.mp3"
    track.parent.mkdir(parents=True)
    audio = (b"\xff\xfb\x90\x64" + bytes(413)) * 12
    track.write_bytes(audio)
    tags = ID3()
    for frame in (TIT2(encoding=3, text=["Song"]), TPE1(encoding=3, text=["Artist"]),
                  TALB(encoding=3, text=["Modern album"]), TCON(encoding=3, text=["Techno"])):
        tags.add(frame)
    tags.save(track)
    trailer = (b"TAG" + b"Song".ljust(30, b"\0") + b"Artist".ljust(30, b"\0")
               + b"Different legacy album".ljust(30, b"\0") + b"2026"
               + b"https://djsoundtop.com".ljust(28, b"\0") + b"\0\x07\x12")
    with track.open("ab") as fh:
        fh.write(trailer)

    im = QImage(2, 2, QImage.Format_RGB888)
    im.fill(0)
    buffer = QBuffer()
    buffer.open(QIODevice.WriteOnly)
    assert im.save(buffer, "PNG")
    cover = bytes(buffer.data())
    set_cover(track, cover)
    record = picture_records(track)[0]
    assert track.read_bytes().endswith(audio + trailer)
    assert remove_cover(track, cover_digest(cover)) and track.read_bytes().endswith(audio + trailer)
    put_back_cover(track, record)
    assert track.read_bytes().endswith(audio + trailer)

    fix_tags(track, genre="Dance")
    assert raw_genre(track) == "Dance" and track.read_bytes().endswith(audio + trailer[:-1] + b"\x03")
    fix_tags(track, genre="Techno")
    assert track.read_bytes().endswith(audio + trailer)

    opts = pl.Options(root=str(root), online=False, bpm_folders=False, dedupe=False)
    report, errors = pl.Organizer(opts).run()
    assert not errors and report["sites_cleaned"] == 1, (report, errors)
    edited = track.read_bytes()
    assert not edited.endswith(trailer)
    expected = snapshot(track)
    old_log = _pack_snapshot(_snapshot_data(track)[:3])
    assert snapshot_matches(track, old_log)
    track.write_bytes(edited[:-65] + b"Manual legacy-only change".ljust(30, b"\0") + edited[-35:])
    assert not snapshot_matches(track, expected) and snapshot_matches(track, old_log)
    track.write_bytes(edited)
    report, errors = pl.undo_last(str(root))
    assert not errors and report["undo_tags"] == 1, (report, errors)
    assert track.read_bytes().endswith(audio + trailer)
    assert picture_records(track) == [record]


def test_audio_format_and_aiff_padding():
    from pathlib import Path

    import numpy as np
    import soundfile as sf
    from mutagen.aiff import AIFF, AIFFFile
    from mutagen.flac import FLAC
    from mutagen.id3._util import BitPaddedInt
    from organizador.tags import _pack_snapshot, _snapshot_data, read_info, snapshot, snapshot_matches

    root = Path(TMP, "audio-format")
    loose = root / "loose"
    loose.mkdir(parents=True)
    audio = np.arange(8000, dtype=np.int16)
    flac = loose / "Wrong suffix.wav"
    sf.write(flac, audio, 8000, format="FLAC")
    media = FLAC(flac)
    media["artist"], media["title"], media["genre"] = "Artist", "Wrong suffix", "Techno | House"
    media.save()

    aiff = loose / "ID3 padding.aiff"
    sf.write(aiff, audio, 8000, format="AIFF")
    media = AIFF(aiff)
    media.add_tags()
    media.tags.add(TIT2(encoding=3, text=["ID3 padding"]))
    media.tags.add(TCON(encoding=3, text=["Techno | House"]))
    media.save()
    with aiff.open("r+b") as file:
        chunk = AIFFFile(file)["ID3"]
        declared = BitPaddedInt.to_str(chunk.data_size - 10 + 14, width=4)
        file.seek(chunk.data_offset + 6)
        file.write(declared)

    broken = Path(TMP, "Incomplete ID3 frame.aiff")
    shutil.copy2(aiff, broken)
    with broken.open("r+b") as file:
        file.seek(chunk.data_offset + 14)
        file.write(declared)  # the first frame now claims data beyond the chunk, not just missing padding
    assert read_info(broken)["unreadable"]

    files = (flac, aiff)
    originals = {path: path.read_bytes() for path in files}
    tags = {path: snapshot(path) for path in files}
    id3, fields, version = _snapshot_data(flac)
    old_order = dict(reversed(tuple(fields.items())))
    assert snapshot_matches(flac, _pack_snapshot((id3, old_order, version)))
    old_order["artist"] = ["A different artist"]
    assert not snapshot_matches(flac, _pack_snapshot((id3, old_order, version)))
    assert [read_info(path)["format"] for path in files] == [".flac", ".aiff"]
    assert read_info(flac)["artist"] == "Artist"
    opts = pl.Options(root=str(root), online=False, bpm_folders=False, dedupe=False)
    org = pl.Organizer(opts)
    report = org.preview()
    assert report["tracks"] == 2 and not report["unreadable"], report
    assert {path: path.read_bytes() for path in files} == originals
    report, errors = pl.Organizer(opts).run()
    assert not errors and report["genre_tag_fixed"] == 2, (report, errors)
    for path in files:
        moved = next(root.rglob(path.name))
        assert moved != path and raw_genre(moved) == "Techno"
        assert np.array_equal(sf.read(moved, dtype="int16")[0], audio)
    report, errors = pl.undo_last(str(root))
    assert not errors and report["undo_tags"] == 2, (report, errors)
    for path in files:
        assert snapshot(path) == tags[path]
        assert np.array_equal(sf.read(path, dtype="int16")[0], audio)


def test_covers_all_with_only_new():
    """The cover override reaches old bare tracks, without widening any other step."""
    import struct
    import zlib
    from organizador.tags import read_info, set_cover

    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff))

    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))
    root = os.path.join(TMP, "capas-todas")
    techno = os.path.join(root, "Techno")
    old = make(os.path.join(techno, "Old.wav"), 1, "A", "Old", "Techno")
    missing = make(os.path.join(techno, "Missing.wav"), 2, "B", "Missing", "Techno")
    has = make(os.path.join(techno, "Has.wav"), 3, "C", "Has", "Techno")
    protected_dir = os.path.join(root, "Protegida")
    protected = make(os.path.join(protected_dir, "Private.wav"), 4, "D", "Private", "Techno")
    set_cover(has, png)
    base = pl.Options(root=root, extract=False, dedupe=False, online=False, bpm_folders=False,
                      write_tags=False, clean_sites=False, covers=False, families=False,
                      protected=[protected_dir])
    rep, errs = pl.Organizer(base).run()  # build the inventory with a completed full run
    assert not errs, (rep, errs)
    moved_old = os.path.join(root, "Deslocada", "Old.wav")
    os.makedirs(os.path.dirname(moved_old))
    os.rename(old, moved_old)  # still known by content; Only new must not re-sort it
    new = make(os.path.join(root, "Solta", "New.wav"), 5, "E", "New", "Techno")
    base.only_new = base.covers = True
    org = pl.Organizer(base)
    assert not org.is_new(moved_old) and org.is_new(new)
    assert org.preview()["covers_pending"] == 1  # old behaviour remains the default
    base.covers_all = True
    org = pl.Organizer(base)
    assert org.preview()["covers_pending"] == 3
    assert {p for kind, p, _ in org.plan if kind == "cover"} == {moved_old, missing, new}
    assert not any(kind == "move" and p == moved_old for kind, p, _ in org.plan)

    asked = []

    class FakeDeezer:
        def __init__(self, *args):
            pass

        def cover(self, artist, title):
            asked.append(title)
            return "" if title == "Missing" else "https://example.invalid/cover.png"

        def image(self, url, folder):
            return png

        def save(self):
            pass

    real = pl.Deezer
    pl.Deezer = FakeDeezer
    try:
        rep, errs = pl.Organizer(base).run()
    finally:
        pl.Deezer = real
    new_place = os.path.join(techno, "New.wav")
    assert not errs and rep["covers_added"] == 2, (rep, errs)
    assert set(asked) == {"Old", "Missing", "New"}, asked
    assert os.path.exists(moved_old) and not os.path.exists(new) and os.path.exists(new_place)
    assert read_info(moved_old)["cover"] and read_info(new_place)["cover"]
    assert not read_info(missing)["cover"] and read_info(has)["cover"]
    assert not read_info(protected)["cover"]


def test_old_step_scopes():
    """Old-track opt-ins are independent: a tag repair must not also move or dedupe old files."""
    from organizador.tags import read_info

    root = os.path.join(TMP, "old-step-tags")
    here = os.path.join(root, "Techno")
    genre = make(os.path.join(here, "Genre.wav"), 1, "A", "Genre", "Techno")
    site = make(os.path.join(here, "Site.wav"), 2, "B", "Site", "Techno")
    opts = pl.Options(root=root, extract=False, dedupe=False, online=False, bpm_folders=False,
                      write_tags=False, clean_sites=False, families=False)
    assert not pl.has_completed_full_run(root)
    assert not pl.Organizer(opts).run()[1]
    assert pl.has_completed_full_run(root)
    f = WAVE(genre)
    f.tags.setall("TCON", [TCON(encoding=3, text=["House"])])
    f.save()
    f = WAVE(site)
    f.tags.add(TALB(encoding=3, text=["www.djsoundtop.com"]))
    f.save()
    opts.only_new = opts.write_tags = opts.clean_sites = True
    assert not pl.Organizer(opts).run()[1]
    assert raw_genre(genre) == "House" and "djsoundtop.com" in str(WAVE(site).tags)
    opts.write_tags_all = True
    org = pl.Organizer(opts)
    org.preview()
    assert ("tags", genre, "Techno") in org.plan and not any(k == "move" for k, _, _ in org.plan)
    assert not pl.Organizer(opts).run()[1]
    assert raw_genre(genre) == "Techno" and "djsoundtop.com" in str(WAVE(site).tags)
    opts.write_tags_all, opts.clean_sites_all = False, True
    assert not pl.Organizer(opts).run()[1]
    assert "djsoundtop.com" not in str(WAVE(site).tags) and os.path.exists(genre)

    root = os.path.join(TMP, "old-step-organize")
    old = make(os.path.join(root, "Techno", "Old - www.djsoundtop.com.wav"), 1, "C", "Old", "Techno")
    opts = pl.Options(root=root, extract=False, dedupe=False, online=False, bpm_folders=False,
                      write_tags=False, clean_sites=False, families=False)
    assert not pl.Organizer(opts).run()[1]
    displaced = os.path.join(root, "Loose", os.path.basename(old))
    os.makedirs(os.path.dirname(displaced))
    os.rename(old, displaced)
    opts.only_new = opts.site_names = True
    org = pl.Organizer(opts)
    assert not org.is_new(displaced)
    org.preview()
    assert any(k == "site_name" and p == displaced for k, p, _ in org.plan)
    assert not any(k == "move" and p == displaced for k, p, _ in org.plan)
    assert not pl.Organizer(opts, ask_rename=lambda items, kind="new": True).run()[1]
    renamed = os.path.join(root, "Loose", "Old.wav")
    assert os.path.exists(renamed) and not os.path.exists(old)
    opts.site_names, opts.organize_all = False, True
    org = pl.Organizer(opts)
    org.preview()
    assert any(k == "move" and p == renamed for k, p, _ in org.plan)
    assert not pl.Organizer(opts).run()[1]
    assert os.path.exists(os.path.join(root, "Techno", "Old.wav"))

    root = os.path.join(TMP, "old-step-dedupe")
    original = make(os.path.join(root, "House", "D - Tune (Original Mix).wav"), 1, "D", "Tune (Original Mix)", "House")
    extended = make(os.path.join(root, "House", "D - Tune (Extended Mix).wav"), 2, "D", "Tune (Extended Mix)", "House")
    opts = pl.Options(root=root, extract=False, dedupe=False, online=False, bpm_folders=False,
                      write_tags=False, clean_sites=False, families=False)
    assert not pl.Organizer(opts).run()[1]
    opts.only_new = opts.dedupe = True
    assert pl.Organizer(opts).preview()["dups_pending"] == 0
    opts.dedupe_all = True
    assert pl.Organizer(opts).preview()["dups_pending"] == 1
    assert not pl.Organizer(opts, reviewed_duplicates={original: extended}).run()[1]
    assert not os.path.exists(original) and os.path.exists(extended)

    root = os.path.join(TMP, "old-step-online")
    old = make(os.path.join(root, "Sem Genero", "E - Unknown.wav"), 1, "E", "Unknown")
    opts = pl.Options(root=root, extract=False, dedupe=False, online=False, bpm_folders=False,
                      write_tags=False, clean_sites=False, families=False)
    assert not pl.Organizer(opts).run()[1]
    opts.only_new = opts.online = opts.write_tags = True
    assert pl.Organizer(opts).preview()["online_pending"] == 0
    opts.online_all = True
    assert pl.Organizer(opts).preview()["online_pending"] == 1

    class FakeLookup:
        available = True
        problems = []

        def __init__(self, *args):
            pass

        def genre(self, artist, title):
            return "Techno", "test"

        def save(self):
            pass

    real = pl.Lookup
    pl.Lookup = FakeLookup
    try:
        assert not pl.Organizer(opts).run()[1]
    finally:
        pl.Lookup = real
    online_moved = os.path.join(root, "Techno", "E - Unknown.wav")
    assert not os.path.exists(old) and os.path.exists(online_moved)
    assert not raw_genre(online_moved), "online_all alone must not also write an old track's genre tag"
    opts.online = False
    opts.write_tags_all = True
    assert not pl.Organizer(opts).run()[1]
    assert raw_genre(online_moved) == "Techno"

    root = os.path.join(TMP, "old-step-bpm")
    old = make(os.path.join(root, "Sem Genero", "F - Beat.wav"), 1, "F", "Beat")
    opts = pl.Options(root=root, extract=False, dedupe=False, online=False, bpm_folders=False,
                      write_tags=False, clean_sites=False, families=False)
    assert not pl.Organizer(opts).run()[1]
    opts.only_new = opts.bpm_folders = True
    assert pl.Organizer(opts).preview()["bpm_pending"] == 0
    opts.bpm_all = True
    assert pl.Organizer(opts).preview()["bpm_pending"] == 1
    real = pl.bpm_mod.bpm_of
    pl.bpm_mod.bpm_of = lambda p: 125
    try:
        assert not pl.Organizer(opts).run()[1]
    finally:
        pl.bpm_mod.bpm_of = real
    assert not os.path.exists(old) and os.path.exists(os.path.join(root, "Sem Genero", "BPM 122-128", "F - Beat.wav"))


def test_site_covers():
    """A site's ad comes out (the real cover is put in when found), real covers stay, Undo puts the ad back."""
    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QColor, QImage, QPainter
    from organizador import capas
    from mutagen.id3 import APIC
    from organizador.tags import cover_digest, picture_records, pictures, put_back_cover, set_cover

    def image(color, box, side=300, fmt="JPG"):
        im = QImage(side, side, QImage.Format_RGB888)
        im.fill(QColor(color))
        p = QPainter(im)
        x, y, w, h = (int(v * side) for v in box)
        p.fillRect(x, y, w, h, QColor("white"))
        p.end()
        b = QBuffer()
        b.open(QIODevice.WriteOnly)
        assert im.save(b, fmt)
        return bytes(b.data())

    ad, ad_small = image("black", (.2, .4, .6, .2)), image("black", (.2, .4, .6, .2), 90, "PNG")  # same ad, other file
    logo = image("black", (.4, .1, .2, .6))  # a real label cover, also white on black
    found = image("red", (.1, .1, .3, .3))
    text = image("black", (.2, .4, .55, .2))  # same background, slightly different text: not the same cover
    f = capas.fingerprint(ad)
    assert capas.same(f, capas.fingerprint(ad_small)) and not capas.same(f, capas.fingerprint(logo))
    assert not capas.same(f, capas.fingerprint(text))
    assert capas.fingerprint(b"not an image") is None
    shipped = capas.SiteCovers("none").shipped
    assert len(shipped) >= 30
    root = os.path.join(TMP, "capas-sites")
    here = os.path.join(root, "Techno", "Techno")
    a, b, c, d, e = (make(os.path.join(here, n + " - Song.wav"), i + 1, n, "Song", "Techno") for i, n in enumerate("ABCDE"))
    for p, pic in ((a, ad), (b, ad_small), (c, logo), (d, ad), (e, ad)):
        set_cover(p, pic)
    fa = WAVE(a)
    fa.tags.delall("APIC")
    fa.tags.add(APIC(encoding=1, mime="image/jpeg", type=4, desc="Original back cover", data=ad))
    fa.save(v2_version=3)
    put_back_cover(d, logo)  # D: the ad and a real cover
    answer = {"A": "u", "B": "", "E": None}  # found / nothing there / no internet

    class Fake:
        def __init__(self, *a):
            pass

        def cover(self, artist, title):
            return answer[artist]  # KeyError (an error in the report) if C or D were looked up

        def image(self, url, folder):
            return ad_small  # Deezer answers with the ad itself: Discogs is still asked

        def save(self):
            pass

    class FakeDiscogs(Fake):
        def image(self, url, folder):
            return found

    real = pl.Deezer, pl.Discogs
    pl.Deezer, pl.Discogs = Fake, FakeDiscogs
    try:
        capas.SiteCovers(pl.MARKED_COVERS).save_marked([f])
        opts = pl.Options(root=root, online=False, bpm_folders=False, dedupe=False, site_covers=True)
        org = pl.Organizer(opts)
        assert org.preview()["site_covers_pending"] == 4
        assert {p for k, p, _ in org.plan if k == "site_cover"} == {a, b, d, e}
        before = {p: picture_records(p) for p in (a, b, c, d, e)}
        rep, errs = pl.Organizer(opts, keys={"discogs_token": "x"}).run()
        assert not errs and (rep["site_covers_out"], rep["covers_added"], rep["site_covers_later"]) == (3, 1, 1), (rep, errs)
        assert [pictures(p) for p in (a, b, c, d, e)] == [[found], [], [logo], [logo], [ad]]
        rep, errs = pl.undo_last(root)
        assert not errs and rep["undo_site_covers"] == 3, (rep, errs)
        after_records = {p: picture_records(p) for p in before}
        assert after_records == before, [(p, before[p], after_records[p]) for p in before if before[p] != after_records[p]]
        assert WAVE(a).tags.version[1] == 3
        # unticked in the list: left alone
        pl.Organizer(opts, skip=[a, b, d]).run()
        assert pictures(a) == [ad]
        opts.only_new = True
        assert pl.Organizer(opts).preview()["site_covers_pending"] == 0
        opts.site_covers_all = True
        assert pl.Organizer(opts).preview()["site_covers_pending"] == 4
        rep, errs = pl.Organizer(opts, keys={"discogs_token": "x"}).run()
        assert not errs and rep["site_covers_out"] == 3, (rep, errs)
        assert [pictures(p) for p in (a, b, c, d, e)] == [[found], [], [logo], [logo], [ad]]
        many = [(ad, str(i)) for i in range(6)] + [(ad_small, "x"), (logo, "y")]
        groups = capas.repeated(many, capas.SiteCovers("none"))
        assert len(groups) == 1 and groups[0][2] == 6 and groups[0][3] == 6, groups
    finally:
        pl.Deezer, pl.Discogs = real
        os.remove(pl.MARKED_COVERS)
    # A bad item is cached as empty. A forbidden request still disables the source.
    import urllib.error
    import urllib.request
    from organizador import online
    real_open, code = urllib.request.urlopen, [0]

    def fail(*a, **k):
        raise urllib.error.HTTPError("u", code[0], "", {}, None)
    urllib.request.urlopen = fail
    try:
        for code[0], answer in ((400, ""), (403, None), (404, "")):
            dz = online.Deezer(os.path.join(TMP, f"http-{code[0]}"))
            os.makedirs(dz.path.rsplit(os.sep, 1)[0], exist_ok=True)
            assert dz.cover("A", f"T{code[0]}") == answer, code
    finally:
        urllib.request.urlopen = real_open


def test_bpm():
    from organizador import bpm

    def clicks(path, tempo, seconds=48):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        beat = round(44100 * 60 / tempo)
        with wave.open(path, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(44100)
            w.writeframes((b"\xff\x3f\x01\xc0" * 300 + bytes(beat * 2 - 1200)) * (seconds * 44100 // beat))
        return path

    root = os.path.join(TMP, "bpm")
    for tempo in (98, 122, 127, 128, 174):
        got = bpm.measure(clicks(os.path.join(TMP, "bpm-src", f"{tempo}.wav"), tempo))
        assert got and abs(got - tempo) <= .1, (tempo, got)
    assert bpm.measure(make(os.path.join(TMP, "bpm-src", "mudo.wav"), 30)) is None  # silence
    assert bpm.measure(clicks(os.path.join(TMP, "bpm-src", "curta.wav"), 125, 5)) is None  # too short to tell
    bad = os.path.join(TMP, "bpm-src", "bad.mp3")
    open(bad, "wb").write(b"not really audio")
    assert bpm.measure(bad) is None
    # tracks left in 'unknown' by older versions are measured now; what still has no beat stays there
    unknown = os.path.join(root, "Sem Genero", "BPM desconhecido")
    old = clicks(os.path.join(unknown, "A - Old.wav"), 127)
    mute = make(os.path.join(unknown, "B - Mute.wav"), 9)
    out = clicks(os.path.join(root, "Outros", "BPM desconhecido", "C - Out.wav"), 130)
    rep, errs = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=True, dedupe=False)).run()
    assert not errs and rep["bpm_sorted"] == 2, (rep, errs)
    moved = os.path.join(root, "Sem Genero", "BPM 122-128", "A - Old.wav")
    assert not os.path.exists(old) and os.path.exists(moved)
    assert not os.path.exists(out), os.listdir(root)
    assert os.path.exists(mute)
    real_measure, calls = bpm.measure, []
    bpm.measure = lambda p: calls.append(p) or real_measure(p)
    try:
        again = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=True, dedupe=False))
        assert again.preview().get("bpm_pending", 0) == 0
        again.run()
        assert not calls, "a permanently unknown track was measured again"
    finally:
        bpm.measure = real_measure
    rep, errs = pl.undo_last(root)
    assert not errs and os.path.exists(old) and os.path.exists(out), errs


def test_review_fixes():
    from organizador import bpm
    from organizador.tags import artist_title, artists_key, clean_sites
    assert strip_sites("!!!") == "!!!" and strip_sites("...") == "..."  # no site: never emptied
    root = os.path.join(TMP, "revisao")
    band = make(os.path.join(root, "Techno", "Techno", "x.wav"), 1, "!!!", "...", "Techno")
    assert clean_sites(band, write=False) == 0
    bare = {"artist": "", "title": ""}
    assert artist_title("808 State - Pacific.wav", bare) == ("808 State", "Pacific")
    assert artist_title("01. Fisher - Losing It.wav", bare) == ("Fisher", "Losing It")
    assert artists_key("Mr. X") != artists_key("Mr") and artists_key("A x B") == artists_key("B, A")
    assert artists_key("Ft. Lauderdale") != artists_key("Lauderdale")
    assert bpm.fold(float("nan")) is None and bpm.fold(float("inf")) is None
    # half a pack left by a crash is never sorted; a '_' root folder is left alone; a pack dropped in _entrada stays
    make(os.path.join(root, pl.INBOX, "P" + pl.STAGING, "half.wav"), 2, "H", "Half", "House")
    make(os.path.join(root, "_Backup", "mine.wav"), 3, "M", "Mine", "House")
    src = make(os.path.join(TMP, "revisao-src", "t.wav"), 4, "T", "Track", "House")
    for d in (os.path.join(root, "_Backup"), os.path.join(root, pl.INBOX)):
        with zipfile.ZipFile(os.path.join(d, "pack.zip"), "w") as z:
            z.write(src, "t.wav")
    rep, errs = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, dedupe=False)).run()
    assert not errs and rep["archives_extracted"] == 1, (rep, errs)
    assert os.path.exists(os.path.join(root, "House", "House", "t.wav"))
    assert not os.path.exists(os.path.join(root, "House", "House", "half.wav"))
    assert os.path.exists(os.path.join(root, "_Backup", "mine.wav")) and os.path.exists(os.path.join(root, "_Backup", "pack.zip"))
    assert os.path.exists(os.path.join(root, pl.INBOX, "pack.zip"))


def test_unticked_on_first_run_stay_known():
    root = os.path.join(TMP, "untick1")
    old = make(os.path.join(root, "Misc", "A - One.wav"), 9, "A", "One", "House")  # unique length: known by path only
    opts = pl.Options(root=root, online=False, bpm_folders=False)
    pl.Organizer(opts, skip=[old]).run()  # first run ever, the old track unticked
    assert os.path.exists(old)
    opts.only_new = True
    pl.Organizer(opts).run()
    assert os.path.exists(old), "an old track unticked on the first run became 'new' and was moved"


def test_audit_names_config_and_online():
    import builtins
    import io
    import json
    from unittest.mock import patch
    from mutagen.id3 import WXXX
    from organizador import config, online
    from organizador.tags import (artist_title, clean_file_name, clean_sites, genre_from_folder, norm, pack_file_name,
                                  read_info, snapshot)

    assert title_key("Ready (feat. Ramona)") != title_key("Ready (feat. Sam)")
    assert title_key("Anthem (1995)") != title_key("Anthem (2003)")
    assert title_key("Lost - Extended Mix") == title_key("Lost (Extended Mix)")
    assert norm("Ma") != norm("Mà") and norm("ไม่") != norm("ไม้")
    assert artist_title("Artist - Oh.Organic.wav", {"artist": "", "title": ""}) == ("Artist", "Oh.Organic")
    for name in ("2-Step - Sample.mp3", "50.Cent - Candy Shop.mp3", "808_State - Pacific.mp3"):
        assert clean_file_name(name) is None, name
    assert clean_file_name("01. Artist - Track.mp3") == "Artist - Track.mp3"
    assert online.folder_for("Lighthouse Family") == (None, None)
    assert online.folder_for("Breakdance") == (None, None)
    assert online.folder_for("Nu-Disco")[0] == "Nu Disco - Disco"
    assert online.folder_for("Techno House")[0] == "Tech House"
    assert genre_from_folder(r"X:\_entrada\Deep_House_Vol1\a.wav", "Deep_House_Vol1") == "Deep House"
    assert pack_file_name("Dave (Edit Master) - Tune.wav", {"artist": "Dave", "title": "Tune"}) == "Dave - Tune.wav"

    tagged = make(os.path.join(TMP, "url-tags", "A.wav"), 2, "A", "T", "House")
    f = WAVE(tagged)
    f.tags.add(WXXX(encoding=3, desc="publisher", url="https://label.example/release"))
    f.tags.add(WXXX(encoding=3, desc="djsoundtop", url="https://djsoundtop.com/x"))
    f.save(v2_version=3)
    clean_sites(tagged)
    f = WAVE(tagged)
    assert f.tags.version[1] == 3
    urls = [x.url for x in f.tags.getall("WXXX")]
    assert urls == ["https://label.example/release"], urls
    assert snapshot(tagged)

    old_path = config.PATH
    config.PATH = os.path.join(TMP, "cfg", "config.json")
    os.makedirs(os.path.dirname(config.PATH), exist_ok=True)
    with open(config.PATH, "w", encoding="utf-8") as fh:
        json.dump({"opcoes": {"root": 5, "dedupe": "false", "protected": ["ok", 2]},
                   "chaves": {"discogs_token": 5, "lastfm_api_key": "x"}}, fh)
    opts, keys = config.load()
    assert opts.root == "" and opts.dedupe is True and opts.protected == ["ok"] and keys == {"lastfm_api_key": "x"}
    with patch.object(builtins, "open", side_effect=OSError("busy")):
        assert config._read() is None
    assert os.path.exists(config.PATH) and not os.path.exists(config.PATH + ".estragado")
    with open(config.PATH, "w", encoding="utf-8") as fh:
        json.dump({"chaves": {"discogs_token": "dpapi:AAAA"}}, fh)
    assert config.load()[1]["discogs_token"] == ""
    assert config.clear_key("discogs_token") and "discogs_token" not in config._read()["chaves"]
    config.PATH = old_path

    class Response(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *args): return False
    source = online.Cached(os.path.join(TMP, "odd-cache.json"), 0, cancel=type("C", (), {"wait": lambda self, n: False})())
    with patch.object(online.urllib.request, "urlopen", return_value=Response(b"[]")):
        assert source.fetch("https://example.invalid", {}) is None and source.disabled
    calls = []
    source = online.Cached(os.path.join(TMP, "offline-cache.json"), 0, cancel=type("C", (), {"wait": lambda self, n: False})())
    def offline(*args, **kwargs):
        calls.append(1)
        raise OSError("offline")
    with patch.object(online.urllib.request, "urlopen", side_effect=offline):
        assert source.fetch("https://example.invalid", {}) is None
        assert source.fetch("https://example.invalid", {}) is None
    assert len(calls) == 3, "an offline source was retried for every track"


def test_audit_pipeline_and_undo():
    import stat
    from unittest.mock import patch
    from organizador.tags import read_info

    # A destination that is a regular file is a per-track warning, not a run crash.
    root = os.path.join(TMP, "dest-conflict")
    os.makedirs(root)
    open(os.path.join(root, "House"), "wb").write(b"mine")
    src = make(os.path.join(root, "A.wav"), 2, "A", "T", "Tech House")
    rep, errs = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, dedupe=False)).run()
    assert errs and os.path.exists(src)

    # Cancellation does not start the expensive full inventory rebuild.
    root = os.path.join(TMP, "cancel-inventory")
    make(os.path.join(root, "A.wav"), 1)
    cancel = __import__("threading").Event()
    cancel.set()
    org = pl.Organizer(pl.Options(root=root, online=False), cancel=cancel)
    try:
        org.run()
        raise AssertionError("cancel was ignored")
    except pl.Cancelled:
        pass
    assert not os.path.exists(org._inventory_path)

    # A failed cross-drive source deletion rolls back the completed copy (no duplicate is left behind).
    root = os.path.join(TMP, "cross-drive")
    src = make(os.path.join(root, "src", "A.wav"), 1)
    dst_dir = os.path.join(root, "dst")
    org = pl.Organizer(pl.Options(root=root, online=False))
    real_rename, real_remove = pl.os.rename, pl.os.remove
    rename_calls = [0]
    def cross_rename(a, b):
        rename_calls[0] += 1
        if rename_calls[0] == 1:
            raise OSError(__import__("errno").EXDEV, "cross drive")
        return real_rename(a, b)
    def locked_remove(path):
        if path == src:
            raise PermissionError("locked")
        return real_remove(path)
    with patch.object(pl.os, "rename", side_effect=cross_rename), patch.object(pl.os, "remove", side_effect=locked_remove):
        assert org.move(src, dst_dir) is None
    assert os.path.exists(src) and not os.path.exists(os.path.join(dst_dir, "A.wav"))
    org._log.close()
    assert pl.list_runs(root)[0][1].get("mover", 0) == 0

    # A sync client may replace the published copy before the source deletion fails.
    foreign = os.path.join(root, "other-download")
    with open(foreign, "wb") as fh:
        fh.write(b"another download")
    dst = os.path.join(dst_dir, "A.wav")
    def replaced_then_locked(path):
        if path == src:
            os.replace(foreign, dst)
            raise PermissionError("locked")
        return real_remove(path)
    rename_calls[0] = 0
    with patch.object(pl.os, "rename", side_effect=cross_rename), patch.object(pl.os, "remove", side_effect=replaced_then_locked):
        try:
            pl._move_file(src, dst)
            raise AssertionError("source deletion unexpectedly succeeded")
        except PermissionError:
            pass
    with open(dst, "rb") as fh:
        assert fh.read() == b"another download" and os.path.exists(src)

    # A read-only destination may reject the edit, but no full .ck- copy is left behind.
    root = os.path.join(TMP, "readonly")
    ro = make(os.path.join(root, "House", "House", "A.wav"), 2, "A", "T", "House", "djsoundtop.com")
    os.chmod(ro, stat.S_IREAD)
    try:
        pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, dedupe=False)).run()
        assert not [n for n in os.listdir(os.path.dirname(ro)) if ".ck-" in n]
    finally:
        os.chmod(ro, stat.S_IWRITE)

    # Windows accepts an unpaired UTF-16 surrogate in a file name; logging it must not abort the run.
    root = os.path.join(TMP, "surrogate")
    odd = make(os.path.join(root, "House", "House", "bad\ud800.wav"), 1, "A", "T", "House", "djsoundtop.com")
    rep, errs = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, dedupe=False)).run()
    assert rep["sites_cleaned"] == 1 and os.path.exists(odd), errs

    # Case-insensitive member collisions reject the pack instead of silently losing one track.
    root = os.path.join(TMP, "zip-collision")
    os.makedirs(root)
    sample = make(os.path.join(TMP, "zip-src", "x.wav"), 1)
    pack = os.path.join(root, "pack.zip")
    with zipfile.ZipFile(pack, "w") as z:
        z.write(sample, "Song.wav")
        z.write(sample, "song.wav")
    rep, errs = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, dedupe=False)).run()
    assert errs and os.path.exists(pack) and rep["archives_extracted"] == 0

    # A directory disguised with an audio extension and a legitimate '.ck-' name are handled correctly.
    root = os.path.join(TMP, "loose")
    os.makedirs(os.path.join(root, "Sem Genero", "crate.mp3", "inside"))
    legit = make(os.path.join(root, "Sem Genero", "Artist - Track.ck-edit.wav"), 1)
    org = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=True, dedupe=False))
    assert legit in list(org.audio_files()) and os.path.join(root, "Sem Genero", "crate.mp3") not in org._loose_unsorted()

    # A temporarily missing result keeps Undo pending and can be retried.
    root = os.path.join(TMP, "undo-missing")
    original = make(os.path.join(root, "loose", "A.wav"), 2, "A", "T", "Techno")
    pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, dedupe=False)).run()
    moved = next(p for p in pl.Organizer(pl.Options(root=root)).audio_files() if os.path.basename(p) == "A.wav")
    away = moved + ".away"
    os.rename(moved, away)
    _, errs = pl.undo_last(root)
    assert errs and pl.list_runs(root)
    os.rename(away, moved)
    _, errs = pl.undo_last(root)
    assert not errs and os.path.exists(original)

    # Later user tag edits are never overwritten by Undo.
    root = os.path.join(TMP, "undo-tags")
    track = make(os.path.join(root, "House", "House", "A.wav"), 2, "A", "Before", "House", "djsoundtop.com")
    pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, dedupe=False)).run()
    f = WAVE(track)
    f.tags.delall("TIT2")
    f.tags.add(TIT2(encoding=3, text=["User edit"]))
    f.save()
    _, errs = pl.undo_last(root)
    assert errs and read_info(track)["title"] == "User edit" and pl.list_runs(root)

    # A truncated final UTF-8 row leaves all complete rows readable.
    log = os.path.join(TMP, "truncated.csv")
    with open(log, "wb") as fh:
        fh.write('mover,"a","b"\nquarentena,"ç'.encode("utf-8")[:-1])
    assert pl._read_log_rows(log) == [["mover", "a", "b"]]


def test_gui_settings():
    from unittest.mock import patch
    from PySide6.QtWidgets import QApplication, QPushButton
    from organizador import config, gui

    app = QApplication.instance() or QApplication([])
    profile = os.path.join(TMP, "gui-settings-profile")
    language = gui.lang()
    with patch.object(config, "APP_DIR", profile), patch.object(config, "PATH", os.path.join(profile, "config.json")):
        untouched, first, second = (gui.Window() for _ in range(3))
        first.folder.setText(os.path.join(TMP, "library"))
        first.protected.addItem(os.path.join(TMP, "library", "sets"))
        first.close()
        second.toggles["covers"].setChecked(True)
        second.close()
        with patch.object(config, "save", side_effect=AssertionError("unchanged window wrote settings")):
            untouched.close()
        w = gui.Window()
        assert w.folder.text() == os.path.join(TMP, "library") and w.protected.count() == 1
        assert w.toggles["covers"].isChecked()

        w._show_update({"version": "2.0", "page": "", "installer": None})
        later = next(b for b in w.banner.findChildren(QPushButton) if b.text() == gui.t("upd.later"))
        later.click()
        with patch("threading.Thread") as thread, patch("organizador.online.check_key", side_effect=[
            ("ok", ""), ("invalid", "")
        ]):
            w.discogs.setText("old-key")
            w.check_key("discogs", w.discogs)
            old_request = thread.call_args.kwargs["target"]
            w.lang_combo.setCurrentIndex(1 - w.lang_combo.currentIndex())
            assert w.banner.isHidden()
            w.discogs.setText("new-key")
            w.check_key("discogs", w.discogs)
            new_request = thread.call_args.kwargs["target"]
            check, status = w._key_ui["discogs"]
            old_request()
            assert not check.isEnabled() and status.text() == gui.t("key.checking")
            w.busy(True)
            w.busy(False)
            assert not check.isEnabled()
            w.busy(True)
            new_request()
            assert status.text() == gui.t("key.invalid", detail="").strip() and not check.isEnabled()
            w.busy(False)
            assert check.isEnabled()
        w.close()
        assert config.load()[1]["discogs_token"] == "new-key"
    gui.set_lang(language)


def test_audit_7z_update_and_dialogs():
    import hashlib
    import io
    from unittest.mock import patch
    from PySide6.QtWidgets import QApplication, QPushButton
    from organizador import atualizacoes, gui
    from organizador.janelas import HistoryDialog, PlanDialog

    class Listed:
        returncode, stdout = 0, "Size = 10\nPacked Size = 5\n"
    class Proc:
        returncode = 0
        def communicate(self, timeout=None): return (b"", b"")
    seen = {}
    def fake_run(*args, **kwargs):
        seen["run"] = kwargs
        return Listed()
    def fake_popen(*args, **kwargs):
        seen["popen"] = kwargs
        return Proc()
    with patch.object(pl.subprocess, "run", side_effect=fake_run), \
         patch.object(pl.subprocess, "Popen", side_effect=fake_popen):
        org = object.__new__(pl.Organizer)
        org.cancel = type("C", (), {"is_set": lambda self: False})()
        org._extracted_members = org._extracted_bytes = 0
        org.root = TMP
        org._un7z("7z.exe", "x.7z", "out")
    assert seen["run"]["stdin"] is pl.subprocess.DEVNULL and seen["popen"]["stdin"] is pl.subprocess.DEVNULL
    org._extracted_members = org._extracted_bytes = 0
    try:
        org._check_archive(int(1.9 * (1 << 30)), 1, 1024)
        raise AssertionError("a sub-2GB compression bomb was accepted")
    except RuntimeError:
        pass

    payload = b"installer"
    class Download(io.BytesIO):
        headers = {"Content-Length": str(len(payload))}
        def __enter__(self): return self
        def __exit__(self, *args): return False
        def geturl(self): return "https://github.com/x/setup.exe"
    with patch.object(atualizacoes.urllib.request, "urlopen", return_value=Download(payload)):
        try:
            atualizacoes.download("https://github.com/x/setup.exe", "0" * 64)
            raise AssertionError("wrong installer hash accepted")
        except ValueError:
            pass
    class JsonList(io.BytesIO):
        def __enter__(self): return self
        def __exit__(self, *args): return False
    with patch.object(atualizacoes.urllib.request, "urlopen", return_value=JsonList(b"[]")):
        assert atualizacoes.check() is None

    app = QApplication.instance() or QApplication([])
    plan = PlanDialog([("move", "C:\\x.wav", "C:\\y.wav")], "C:\\")
    assert plan.run_btn.isDefault()
    history = HistoryDialog([("20260101-000000-x", {"mover": 1})])
    undo = next(b for b in history.findChildren(QPushButton) if b.text() == pl.t("history.undo"))
    assert undo.isDefault()
    called, shown = [], []
    toggle = type("T", (), {"isChecked": lambda self: True, "setChecked": lambda self, v: None})()
    folder = os.path.join(TMP, "shut-lib")
    from PySide6.QtWidgets import QWidget
    fake = QWidget()  # the countdown box needs a real parent window
    fake.shutdown_toggle, fake.folder = toggle, type("F", (), {"text": lambda self: folder})()
    with patch.object(gui, "shutdown_pc", side_effect=lambda n: called.append(n) or True), \
         patch.object(gui.QMessageBox, "exec", lambda box: shown.append(box.text())):
        gui.Window._maybe_shutdown(fake, "preview", ["x"])  # only a real Organize run shuts down
        assert not called
        gui.Window._maybe_shutdown(fake, "run", ["A.mp3: unreadable"])  # warnings don't stop it, they are saved
    saved = os.path.join(pl.data_dir_for(folder), "avisos.txt")
    assert called == [60] and saved in shown[0] and "A.mp3: unreadable" in open(saved, encoding="utf-8").read()
    window = gui.Window()
    window._plan = [("move", os.path.join(TMP, "a.wav"), os.path.join(TMP, "b.wav"))]
    window.log.setPlainText("kept log")
    window.build()  # same rebuild used by a language change
    assert not window.btn_plan.isHidden() and window.log.toPlainText() == "kept log"
    fresh_root = os.path.join(TMP, "gui-first-run")
    make(os.path.join(fresh_root, "Techno", "Fresh.wav"), 1, "A", "Fresh", "Techno")
    window.folder.setText(fresh_root)
    assert not window.toggles["only_new"].isEnabled()
    assert not pl.Organizer(pl.Options(root=fresh_root, extract=False, dedupe=False, online=False,
                                       bpm_folders=False, write_tags=False, clean_sites=False,
                                       families=False)).run()[1]
    window._update_new_only_availability()
    assert window.toggles["only_new"].isEnabled()
    window.toggles["only_new"].setChecked(True)
    window.scope_options["write_tags_all"] = True
    assert window.current()[0].write_tags_all
    window.folder.setText(os.path.join(TMP, "gui-other-library"))
    window._update_new_only_availability()
    assert not window.toggles["only_new"].isEnabled() and window.toggles["only_new"].isChecked()
    window.folder.setText(fresh_root)
    window._update_new_only_availability()
    assert window.toggles["only_new"].isEnabled() and window.toggles["only_new"].isChecked()
    plan.close(), history.close(), window.close()


def test_gui_preview_state():
    import threading
    from unittest.mock import patch
    from PySide6.QtCore import QEventLoop, QTimer, Qt
    from PySide6.QtWidgets import QApplication, QMessageBox
    from organizador import gui
    from organizador.janelas import PlanDialog

    app = QApplication.instance() or QApplication([])
    window = gui.Window()
    root = os.path.join(TMP, "gui-preview-state")
    make(os.path.join(root, "_entrada", "Fresh.wav"), 1, "A", "Fresh", "Techno")
    window.folder.setText(root)
    for toggle in window.toggles.values():
        toggle.setChecked(False)

    def wait_for_worker():
        loop = QEventLoop()
        timeout = QTimer(singleShot=True)
        timeout.timeout.connect(loop.quit)
        window.thread.finished.connect(loop.quit)
        timeout.start(10000)
        loop.exec()
        assert timeout.isActive() and window.thread is None
        app.processEvents()

    def preview():
        window.btn_preview.click()
        wait_for_worker()

    preview()
    assert window.stats_grid.count() and not window.btn_plan.isHidden()
    assert window.rows["extract"].current == window.rows["dedupe_scan"].current == "off"
    window.toggles["dedupe"].setChecked(True)
    with patch.object(QMessageBox, "information"):
        window.show_plan()
    window.build()
    assert window.btn_plan.isHidden()

    preview()
    late = make(os.path.join(root, "_entrada", "Late.wav"), 1, "B", "Late", "House")
    snapshot = gui.Organizer.library_snapshot
    checked_on = []

    def check_snapshot(org):
        checked_on.append(threading.get_ident())
        return snapshot(org)

    with patch.object(PlanDialog, "exec", return_value=PlanDialog.Accepted), \
         patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), \
         patch.object(QMessageBox, "information") as info, \
         patch.object(gui.Organizer, "library_snapshot", check_snapshot):
        window.show_plan()
        wait_for_worker()
        info.assert_called_once_with(window, gui.t("plan.title"), gui.t("plan.stale"))
    assert len(checked_on) == 1 and checked_on[0] != threading.get_ident()
    assert os.path.isfile(late) and len(os.listdir(os.path.join(root, "_entrada"))) == 2
    window.build()
    assert window.btn_plan.isHidden() and window.thread is None

    preview()
    with patch.object(gui.Organizer, "preview", side_effect=pl.Busy("busy")):
        preview()
    window.lang_combo.setCurrentIndex(1 - window.lang_combo.currentIndex())
    assert window.btn_plan.isHidden() and window.stats_grid.count() == 0
    assert window.status.text() == gui.t("status.stopped")

    root = os.path.join(TMP, "gui-duplicates")
    window.folder.setText(root)
    window.toggles["merge_versions"].setChecked(True)
    keep = make(os.path.join(root, "House", "A - Groove (Extended Mix).wav"), 20, "A", "Groove (Extended Mix)", "House")
    duplicate = make(os.path.join(root, "House", "A - Groove (Radio Edit).wav"), 5, "A", "Groove (Radio Edit)", "House")
    second_keep = make(os.path.join(root, "House", "B - Tune (Extended Mix).wav"), 20, "B", "Tune (Extended Mix)", "House")
    second_dup = make(os.path.join(root, "House", "B - Tune (Radio Edit).wav"), 5, "B", "Tune (Radio Edit)", "House")
    preview()
    assert window.btn_plan.text() == gui.t("btn.plan_duplicates", n=2), window._plan

    def review(dialog):
        row = dialog.paths.index(duplicate)
        dialog.table.setCurrentCell(row, 1)
        assert dialog.table.item(row, 1).text() == os.path.basename(duplicate)
        assert dialog.table.item(row, 2).text() == os.path.basename(keep)
        assert duplicate in dialog.pair.text() and keep in dialog.pair.text()
        assert dialog.table.item(row, 0).checkState() == Qt.Unchecked
        dialog.play_remove.click()
        if dialog.player is None:
            assert dialog.audio_status.text() == gui.t("plan.no_audio_device")
        else:
            assert os.path.normcase(dialog.player.source().toLocalFile()) == os.path.normcase(duplicate)
            dialog.play_keep.click()
            assert os.path.normcase(dialog.player.source().toLocalFile()) == os.path.normcase(keep)
            dialog.stop.click()
            assert dialog.player.source().isEmpty()
        dialog.table.item(dialog.paths.index(second_dup), 0).setCheckState(Qt.Checked)
        return PlanDialog.Accepted

    with patch.object(PlanDialog, "exec", review), patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        window.btn_run.click()
        wait_for_worker()
    assert os.path.isfile(duplicate) and os.path.isfile(keep) and os.path.isfile(second_keep)
    assert not os.path.exists(second_dup) and window._last_rep["dups_trashed"] == 1

    # The dedicated action keeps other checked moves, tags and archives out of this run.
    loose = make(os.path.join(root, "_entrada", "Loose.wav"), 3, "C", "Loose", "Techno")
    copy = os.path.join(root, "_entrada", "Groove copy.wav")
    shutil.copy2(keep, copy)
    archive = os.path.join(root, "Pack.zip")
    with zipfile.ZipFile(archive, "w") as pack:
        pack.write(loose, "Packed.wav")
    window.toggles["extract"].setChecked(True)
    preview()

    swapped = {}
    def swap_and_quarantine(dialog):
        row = next(i for i, survivor in dialog._duplicate_rows.items() if {dialog.paths[i], survivor} == {copy, keep})
        kept, removed = dialog.paths[row], dialog._duplicate_rows[row]
        swapped[removed] = kept
        dialog.table.setCurrentCell(row, 1)
        assert dialog.table.item(row, 0).checkState() == Qt.Checked
        assert gui.t("plan.reason_exact") in dialog.pair.text()
        dialog.swap.click()
        assert dialog.reviewed_duplicates() == swapped
        dialog.quarantine_btn.click()
        return dialog.result()

    with patch.object(PlanDialog, "exec", swap_and_quarantine), patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        window.btn_plan.click()
        wait_for_worker()
    removed, kept = next(iter(swapped.items()))
    assert all(os.path.isfile(p) for p in (loose, kept, duplicate, archive)) and not os.path.exists(removed)
    assert window._last_rep["dups_trashed"] == 1 and window.rows["organize"].current == "off"
    assert not any("Packed.wav" in files for _, _, files in os.walk(root))
    _, errors = pl.undo_last(root)
    assert not errors and os.path.isfile(keep) and os.path.isfile(copy)
    window.close()


def test_cancel_reopen_and_undo():
    from pathlib import Path
    from unittest.mock import patch
    from PySide6.QtCore import QEventLoop, QObject, QTimer, Qt, Signal
    from PySide6.QtWidgets import QApplication, QMessageBox
    from organizador import gui

    app = QApplication.instance() or QApplication([])
    root = Path(TMP, "cancel-after-move")
    original = {}
    for title in ("One", "Two", "Three"):
        path = Path(make(str(root / "loose" / (title + ".wav")), 1, "DJ", title, "Techno"))
        original[path] = path.read_bytes()
    window = gui.Window()
    window.folder.setText(str(root))
    for toggle in window.toggles.values():
        toggle.setChecked(False)

    class FirstMove(QObject):
        completed = Signal()

    moved = FirstMove()
    moved.completed.connect(window.btn_cancel.click, Qt.QueuedConnection)
    move = pl.Organizer.move

    def move_then_pause(org, *args):
        destination = move(org, *args)
        assert destination
        moved.completed.emit()
        assert org.cancel.wait(5)
        return destination

    def wait_for_worker(w):
        loop = QEventLoop()
        timeout = QTimer(singleShot=True)
        timeout.timeout.connect(loop.quit)
        w.thread.finished.connect(loop.quit)
        timeout.start(10000)
        loop.exec()
        assert timeout.isActive() and w.thread is None
        app.processEvents()

    with patch.object(pl.Organizer, "move", move_then_pause), patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
        window.btn_run.click()
        wait_for_worker(window)
    assert window.rows["organize"].current == "cancelled"
    assert window.status.text() == gui.t("status.cancelled")
    assert sum(not path.exists() for path in original) == 1
    window.lang_combo.setCurrentIndex(1 - window.lang_combo.currentIndex())
    assert window.rows["organize"].state.text() == gui.t("state.cancelled")
    window.close()

    reopened = gui.Window()
    assert reopened.folder.text() == str(root)
    run_id = pl.list_runs(str(root))[0][0]
    reopened.start("undo", extra={"until": run_id, "newest": run_id})
    wait_for_worker(reopened)
    assert {p: p.read_bytes() for p in root.rglob("*.wav")} == original
    assert not pl.list_runs(str(root))
    reopened.close()


def test_deep_audit_regressions():
    from unittest.mock import patch
    from organizador.tags import duration, read_info, restore, snapshot

    # Untagged audio still has a duration; same-name recordings of 2 and 30 seconds are not duplicates.
    root = os.path.join(TMP, "untagged-durations")
    paths = []
    for folder, seconds in (("Sem Genero", 2), (os.path.join("Sem Genero", "BPM desconhecido"), 30)):
        p = os.path.join(root, folder, "A - Track.wav")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with wave.open(p, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000)
            w.writeframes(bytes(16000 * seconds))
        assert duration(p) == read_info(p)["duration"] == seconds
        paths.append(p)
    rep, errs = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False,
                                       write_tags=False, clean_sites=False)).run()
    assert not errs and rep["dups_trashed"] == 0 and all(os.path.exists(p) for p in paths), (rep, errs)

    # Undo must reject a copy that remains readable but has lost all of its audio.
    p = make(os.path.join(TMP, "undo-duration", "A.wav"), 2, "A", "T", "House")
    def broken_restore(temp, _):
        with wave.open(temp, "wb") as w:
            w.setnchannels(1), w.setsampwidth(2), w.setframerate(8000)
            w.writeframes(b"")
    with patch.object(pl, "restore", side_effect=broken_restore):
        try:
            pl._safe_restore(p, snapshot(p), "audit")
            raise AssertionError("Undo accepted a zero-length replacement")
        except RuntimeError:
            pass
    assert read_info(p)["duration"] == 2

    # A user's similarly named folder is never treated as an interrupted extraction.
    root = os.path.join(TMP, "staging-owned")
    stage = os.path.join(root, pl.INBOX, "personal.gw-parte")
    os.makedirs(stage)
    sentinel = os.path.join(stage, "keep.txt")
    with open(sentinel, "w") as fh:
        fh.write("mine")
    with zipfile.ZipFile(os.path.join(root, pl.INBOX, "pack.zip"), "w") as z:
        z.writestr("inside.txt", "pack")
    org = pl.Organizer(pl.Options(root=root, online=False))
    org.step_extract()
    assert not org.errors and os.path.exists(sentinel)

    # A quarantine redirected through a junction cannot move files outside the library.
    root = os.path.join(TMP, "quarantine-junction")
    qroot = os.path.join(root, pl.QUARANTINE)
    os.makedirs(qroot)
    open(os.path.join(qroot, pl.QUARANTINE_MARK), "w").close()
    source = make(os.path.join(root, "A.wav"))
    org = pl.Organizer(pl.Options(root=root, online=False))
    with patch.object(pl.os.path, "isjunction", side_effect=lambda path: os.path.normcase(path) == os.path.normcase(qroot),
                      create=True):
        try:
            org.trash(source)
            raise AssertionError("a redirected quarantine was accepted")
        except ValueError:
            pass
    assert os.path.exists(source)

    # Completed logs must not displace the last pending Undo log from the retention window.
    data = os.path.join(TMP, "prune-pending")
    runs = os.path.join(data, "execucoes")
    os.makedirs(runs)
    for name in ("1.csv", "2.desfeito.csv", "3.desfeito.csv"):
        open(os.path.join(runs, name), "w").close()
    with patch.object(pl, "KEEP_LOGS", 2), patch.object(pl, "_log_time_key", side_effect=lambda d, f: int(f[0])):
        pl.prune_logs(data)
    assert os.path.exists(os.path.join(runs, "1.csv"))

    # If later tag edits prevent Undo, its earlier move must wait too; a retry can then succeed.
    root = os.path.join(TMP, "undo-edited-moved")
    source = make(os.path.join(root, "loose", "A.wav"), 2, "A", "Before", "Tech House", "djsoundtop.com")
    rep, errs = pl.Organizer(pl.Options(root=root, online=False, bpm_folders=False, dedupe=False)).run()
    assert not errs, errs
    moved = next(p for p in pl.Organizer(pl.Options(root=root)).audio_files() if os.path.basename(p) == "A.wav")
    after = snapshot(moved)
    f = WAVE(moved)
    f.tags.delall("TIT2")
    f.tags.add(TIT2(encoding=3, text=["User edit"]))
    f.save(v2_version=3)
    _, errors = pl.undo_last(root)
    assert errors and os.path.exists(moved) and not os.path.exists(source) and pl.list_runs(root), errors
    _, errors = pl.undo_last(root)
    assert errors and os.path.exists(moved) and not any("não encontrado" in e for e in errors), errors
    restore(moved, after)
    _, errors = pl.undo_last(root)
    assert not errors and os.path.exists(source) and not pl.list_runs(root), errors


def test_concurrent_move_and_undo_conflicts():
    from pathlib import Path
    from unittest.mock import patch

    root = os.path.join(TMP, "move-race")
    original = Path(make(os.path.join(root, "original", "Song.wav"), 1))
    org = pl.Organizer(pl.Options(root=root))
    final_dir = Path(root, "final")
    def arriving_file(src, dst):
        Path(dst).write_bytes(b"separate download")
        raise FileExistsError(dst)
    with patch.object(pl.os, "rename", side_effect=arriving_file):
        assert org.move(str(original), str(final_dir)) is None
    org._log.close()
    assert original.is_file() and (final_dir / original.name).read_bytes() == b"separate download"

    root = os.path.join(TMP, "undo-chain")
    original = Path(make(os.path.join(root, "in", "Song.wav"), 1))
    other = Path(make(os.path.join(root, "in", "Other.wav"), 2))
    org = pl.Organizer(pl.Options(root=root))
    moved_other = org.move(str(other), os.path.join(root, "final"))
    middle = Path(org.move(str(original), os.path.join(root, "unsorted")))
    end = Path(org.move(str(middle), os.path.join(root, "final")))
    org._log.close()
    middle.write_bytes(b"user track")
    _, errors = pl.undo_last(root)
    assert errors and middle.read_bytes() == b"user track" and end.is_file() and not original.exists()
    assert other.is_file() and not os.path.exists(moved_other)
    middle.unlink()
    _, errors = pl.undo_last(root)
    assert not errors and original.is_file() and not end.exists() and not middle.exists()


def test_dj_tools():
    from dj_tools_checks import check_dj_tools, check_catalogue_regressions
    from duplicate_review_fixes import check_duplicate_review_fixes
    from history_review_fixes import check_history_fixes
    from radar_review_fixes import check_radar_review
    from radar_cards_checks import check_radar_cards
    from large_library_checks import check_large_library
    check_dj_tools(TMP, make)
    check_catalogue_regressions(TMP, make)
    check_history_fixes(TMP)
    check_radar_review(TMP, make)
    check_radar_cards()
    check_large_library(TMP, make)
    check_duplicate_review_fixes(TMP, make)


def test_repeat_runs():
    from repeat_run_checks import check_repeat_runs
    check_repeat_runs(TMP, make)


def test_pack_copies():
    from pack_copies_checks import check_pack_copies
    check_pack_copies(TMP, make)


def test_interrupted():
    from interrupted_checks import check_interrupted
    check_interrupted(TMP, make)


def test_unattended():
    from unattended_checks import check_unattended
    check_unattended(TMP, make)


def test_radar_names():
    from radar_names_checks import check_radar_names
    check_radar_names()


def test_audit_fixes():
    from audit_fixes import check_audit_fixes
    check_audit_fixes(TMP, make)


def test_genre_spelling_preview_and_undo():
    root = os.path.join(TMP, "genre-spelling")
    electro = make(os.path.join(root, "Dance & Mainstage", "Electro", "Electro.wav"),
                   genre="Electro (Classic / Detroit / Modern)")
    ambiguous = make(os.path.join(root, "Sem Genero", "Mixed.wav"), genre="Electro | Techno/House")
    hard_groove = make(os.path.join(root, "Techno", "Hard Groove", "Groove.wav"), genre="Hardgroove")
    peak_time = make(os.path.join(root, "Techno", "Techno (Peak Time - Driving)", "Peak.wav"),
                     genre="Techno (Peak Time / Driving)")
    uk_garage = make(os.path.join(root, "Bass & Breaks", "Uk Garage", "Garage.wav"), genre="Uk Garage")
    afro = make(os.path.join(root, "House", "House", "Afro.wav"), genre="Afro House")
    schranz = make(os.path.join(root, "Techno", "Hard Techno", "Schranz.wav"), genre="Schranz")
    schranz_variant = make(os.path.join(root, "Techno", "Hard Techno", "Variant.wav"), genre="Hard Techno-Schranz")
    generic_dance = make(os.path.join(root, "Sem Genero", "Dance.wav"), genre="Танцевальная музыка")
    generic_electronic = make(os.path.join(root, "Sem Genero", "Electronic.wav"), genre="Электронная Музыка")
    opts = pl.Options(root=root, extract=False, dedupe=False, online=False, bpm_folders=False, clean_sites=False)
    expected = {("tags", hard_groove, "Hard Groove"), ("tags", peak_time, "Techno (Peak Time - Driving)"),
                ("tags", uk_garage, "UK Garage"), ("tags", schranz_variant, "Schranz"),
                ("tags", electro, "Electro"), ("tags", generic_dance, ""), ("tags", generic_electronic, ""),
                ("tags", ambiguous, "")}
    org = pl.Organizer(opts)
    assert org.preview()["tags_pending"] == len(expected)
    assert set(org.plan) == expected
    report, errors = org.run(expect=org.snapshot)
    assert not errors and report["genre_tag_fixed"] == len(expected)
    for _, path, genre in expected:
        assert raw_genre(path) == genre
    assert raw_genre(afro) == "Afro House" and raw_genre(schranz) == "Schranz"
    assert not pl.Organizer(opts).preview()["tags_pending"]
    _, errors = pl.undo_last(root)
    assert not errors
    assert raw_genre(hard_groove) == "Hardgroove"
    assert raw_genre(peak_time) == "Techno (Peak Time / Driving)"
    assert raw_genre(uk_garage) == "Uk Garage"
    assert raw_genre(electro) == "Electro (Classic / Detroit / Modern)"
    assert raw_genre(ambiguous) == "Electro | Techno/House"
    assert raw_genre(schranz_variant) == "Hard Techno-Schranz"
    assert raw_genre(generic_dance) == "Танцевальная музыка"
    assert raw_genre(generic_electronic) == "Электронная Музыка"


def test_inbox_name_conflicts_preview_and_undo():
    root = os.path.join(TMP, "inbox-conflicts")
    target = make(os.path.join(root, "Techno", "Artist - Intro.wav"), 1, genre="Techno")
    occupied = make(os.path.join(root, "Techno", "ARTIST - INTRO (2).wav"), 3, genre="Techno")
    same = os.path.join(root, pl.INBOX, "Pack A", "Artist - Intro.wav")
    os.makedirs(os.path.dirname(same))
    shutil.copyfile(target, same)  # filename is the only artist/title for this duplicate
    different = make(os.path.join(root, pl.INBOX, "Pack B", "Artist - Intro.wav"), 2, "B", "Other", "Techno")
    opts = pl.Options(root=root, families=False, extract=False, online=False, bpm_folders=False,
                      clean_sites=False, write_tags=False)
    preview = pl.Organizer(opts)
    rep = preview.preview()
    assert not rep["name_conflicts"] and rep["to_move|Techno"] == 2
    moves = {p: dst for kind, p, dst in preview.plan if kind == "move"}
    assert {os.path.basename(p) for p in moves.values()} == {"Artist - Intro (3).wav", "Artist - Intro (4).wav"}
    assert ("dup", same, target) in preview.plan
    run = pl.Organizer(opts)
    rep, errs = run.run(expect=preview.snapshot)
    assert not errs and rep["dups_trashed"] == 1
    assert os.path.isfile(moves[different]) and not os.path.exists(moves[same])
    assert os.path.isfile(target) and os.path.isfile(occupied)
    log = os.path.join(run.data, "execucoes", run.run_id + ".csv")
    assert {tuple(row[1:3]) for row in pl._read_log_rows(log) if row[0] == "mover"} == set(moves.items())
    _, errs = pl.undo_last(root)
    assert not errs and os.path.isfile(same) and os.path.isfile(different)
    assert not any(os.path.exists(p) for p in moves.values())

    from unittest.mock import patch
    with patch.object(pl.Organizer, "name_usable", return_value=False):
        assert run._free_move_target(same, target) is None


def test_duplicate_mp3_keeper_quality():
    from mutagen.id3 import COMM, ID3

    def mp3(path, frame, comment=""):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(frame * 300)
        tags = ID3()
        tags.add(TPE1(encoding=3, text=["Artist"]))
        tags.add(TIT2(encoding=3, text=["Tune"]))
        tags.add(TCON(encoding=3, text=["Techno"]))
        if comment:
            tags.add(COMM(encoding=3, lang="eng", desc="", text=[comment]))
        tags.save(path)
        return path

    frame128 = b"\xff\xfb\x90\x00" + b"\0" * 413
    frame320 = b"\xff\xfb\xe0\x00" + b"\0" * 1040
    root = os.path.join(TMP, "mp3-keeper-quality")
    older = mp3(os.path.join(root, "Techno", "Artist - Tune.mp3"), frame128)
    incoming = os.path.join(root, pl.INBOX, "Artist - Tune.mp3")
    opts = pl.Options(root=root, families=False, extract=False, online=False, bpm_folders=False,
                      clean_sites=False, write_tags=False)
    for frame in (frame320, frame128[:-1] + b"\x01"):
        mp3(incoming, frame, "extra tags " * 80)
        preview = pl.Organizer(opts)
        preview.preview()
        assert preview.dup_best == {older: incoming}
        assert not preview.dup_details[older].identical(preview.dup_details[incoming])


def test_undo_retried_tag_edit():
    from unittest.mock import patch

    root = os.path.join(TMP, "undo-retried-edit")
    path = make(os.path.join(root, "Techno", "Retry.wav"), genre="Tech")
    opts = pl.Options(root=root)
    run = pl.Organizer(opts)
    with patch.object(pl.os, "replace", side_effect=PermissionError("locked")):
        try:
            run._edit_tags(path, genre="Techno")
            assert False, "the first edit unexpectedly succeeded"
        except PermissionError:
            pass
    run._edit_tags(path, genre="Techno")
    run._log.close()
    assert raw_genre(path) == "Techno" and pl.list_runs(root)[0][1] == {"tags": 1}
    assert [entry.status for entry in pl.track_history(opts)] == ["done", "failed"]
    rep, errs = pl.undo_last(root)
    assert not errs and rep["undo_tags"] == 1 and raw_genre(path) == "Tech"
    assert not pl.list_runs(root)
    assert [entry.status for entry in pl.track_history(opts)] == ["undone", "failed"]


def test_genre_spam_and_numbers():
    for tag in ("djsoundtop.ru", "Djsoundtop.info", "sharing-db.club", "4djsonline.to", "electronicfresh",
                "example.cc", "Example.Me", "example.io", "example.pl", "13", "(13)"):
        assert normalize_genre(tag) is None, tag
    assert normalize_genre("Custom Genre - Custom Style") == "Custom Genre - Custom Style"
    assert normalize_genre("(13)Pop") == pl.OTHER


def test_genre_uses_first_valid_value():
    assert normalize_genre("https://djsoundtop.com; House") == "House"
    assert normalize_genre("Electronic; House") == "House"
    assert normalize_genre("13 | Example.io | Tech House") == "Tech House"
    assert normalize_genre("House; Techno") == "House"
    assert normalize_genre("Electronic; example.io") is None

    root = os.path.join(TMP, "genre-first-valid")
    path = make(os.path.join(root, "Sem Genero", "Valid.wav"), genre="https://djsoundtop.com; House")
    bad = make(os.path.join(root, "Sem Genero", "Invalid.wav"), genre="Electronic; example.io")
    opts = pl.Options(root=root, families=False, online=False, extract=False, bpm_folders=False, write_tags=True)
    preview = pl.Organizer(opts)
    preview.preview()
    assert ("tags", path, "House") in preview.plan and ("tags", bad, "") in preview.plan
    _, errs = pl.Organizer(opts).run(expect=preview.snapshot)
    assert not errs and raw_genre(os.path.join(root, "House", "Valid.wav")) == "House" and raw_genre(bad) == ""


def test_bare_site_edges():
    from organizador.tags import clean_file_name

    for name in ("Artist - Title - djsoundtop.com", "Artist - Title_djsoundtop.com",
                 "djsoundtop.com - Artist - Title", "Artist - Title - djsoundtop.ru",
                 "Artist - Title-sharing-db.club", "Artist - Title example.info"):
        assert clean_file_name(name + ".mp3") == "Artist - Title.mp3", name
    assert strip_sites("Title (Original Mix) djsoundtop.com") == "Title (Original Mix)"
    assert strip_sites("Downloaded from djsoundtop.com") == ""
    for text in ("Love.me", "Title (Original Mix) Love.me", "Title - Kiss.Me", "Title Toolroom.Club", "Title (Love.me)"):
        assert strip_sites(text) == text and clean_file_name(text + ".mp3") is None, text


def test_clean_sites_preserves_title_and_artist():
    from organizador.tags import clean_sites, read_info

    root = os.path.join(TMP, "site-text-fields")
    path = make(os.path.join(root, "Track.wav"), artist="Something.net", title="Title_djsoundtop.com")
    assert clean_sites(path) == 1
    info = read_info(path)
    assert info["title"] == "Title" and info["artist"] == "Something.net"
    assert strip_sites("djsoundtop.com") == strip_sites("www.something.net") == ""
    assert strip_sites("(Something.net)") == "(Something.net)"


def test_musicbrainz_escapes_search_and_caches_bad_items():
    import io
    import urllib.error
    import urllib.parse
    from unittest.mock import patch
    from organizador import online

    mb = online.MusicBrainz(TMP)
    mb.interval = 0
    with patch.object(online.urllib.request, "urlopen", side_effect=[
        urllib.error.HTTPError("u", 400, "", {}, None),
        io.BytesIO(b'{"artists":[{"name":"Next","score":100,"id":"next","tags":[{"name":"house","count":1},'
                   b'{"name":"techno","count":3},{"name":5,"count":9},{"name":"bad"}]}]}'),
    ]) as query:
        artist = r'A "Quote" \ Band'
        assert mb.tags(artist) == mb.tags(artist) == []
        assert not mb.disabled and query.call_count == 1
        url = urllib.parse.urlsplit(query.call_args.args[0].full_url)
        assert urllib.parse.parse_qs(url.query)["query"] == [r'artist:"A \"Quote\" \\ Band"']
        assert mb.tags("Next") == [("techno", 3), ("house", 1)] and query.call_count == 2  # one request per artist


def test_free_genre_sources():
    from free_sources_checks import check_free_sources
    check_free_sources(os.path.join(TMP, "free-sources"))


def test_online_genre_specificity():
    from organizador.online import folder_for

    assert folder_for("Drum & Bass")[0] == "Drum & Bass"
    for tag in ("Acid Jazz", "Acid Rock", "Driving Rock", "Disco Polo"):
        assert folder_for(tag) == (None, None), tag
    assert folder_for("Acid House")[0] == "House"
    assert folder_for("Hardcore Techno")[0] == "Techno"
    assert folder_for("Italo-Disco")[0] == "House"


def test_discogs_styles_match_artist():
    from unittest.mock import patch
    from organizador.online import Discogs

    source = Discogs(TMP, "test")
    source.cache["fisher | tune"] = [["House", 10]]  # unfiltered counts from a previous version
    with patch.object(source, "fetch", return_value={"results": [
        {"title": "Fisher Price - Tune", "style": ["House"]},
        {"title": "Various - Tune", "style": ["Trance"]},
        {"title": "FISHER - Tune", "style": ["Techno"]},
        {"title": "Fisher & A - Tune", "style": ["Techno"]},
        {"style": ["Disco"]},
    ]}) as fetch:
        assert source.tags("Fisher", "Tune") == source.tags("Fisher", "Tune") == [("Techno", 2)]
        fetch.assert_called_once()


def test_discogs_image_cache_write_failure():
    import base64
    import io
    from unittest.mock import patch
    from organizador import online

    folder = os.path.join(TMP, "image-write-failure")
    source = online.Discogs(TMP, "test")
    source.interval = 0
    data = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+a0AAAAABJRU5ErkJggg==")
    url = "https://i.discogs.com/cover.jpg"
    with patch.object(online.urllib.request, "urlopen", side_effect=lambda *a, **k: io.BytesIO(data)):
        with patch.object(online.tempfile, "NamedTemporaryFile", side_effect=OSError("disk full")) as create:
            assert source.image(url, folder) is None
            create.assert_called_once()
        with patch.object(online.os, "replace", side_effect=OSError("disk full")):
            assert source.image(url, folder) is None
            assert not os.listdir(folder)
        assert source.image(url, folder) == data


def test_installer_launch_failure_restores_update_button():
    from unittest.mock import patch
    from PySide6.QtWidgets import QApplication
    from organizador import gui

    app = QApplication.instance() or QApplication([])
    window = gui.Window()
    page = "https://example.invalid/release"
    window._show_update({"version": "2.0", "page": page, "installer": "installer.exe", "sha256": "test"})
    window._updating = True
    window.upd_btn.setEnabled(False)
    window.upd_btn.setText(gui.t("upd.downloading", pct=99))
    with patch.object(gui.os, "startfile", side_effect=OSError("blocked")), \
         patch.object(gui.QMessageBox, "warning") as warn, \
         patch.object(gui.QDesktopServices, "openUrl") as open_page, \
         patch.object(QApplication, "quit") as quit_app:
        window._run_installer("installer.exe")
        warn.assert_called_once_with(window, gui.t("app.title"), gui.t("upd.launch_failed"))
        assert open_page.call_args.args[0].toString() == page
        quit_app.assert_not_called()
    assert not window._updating and window.upd_btn.isEnabled() and window.upd_btn.text() == gui.t("upd.install")
    window.close()


def test_shutdown_retry_and_failure_dialog():
    import subprocess
    from types import SimpleNamespace
    from unittest.mock import patch
    from PySide6.QtWidgets import QApplication
    from organizador import gui

    app = QApplication.instance() or QApplication([])
    window = gui.Window()
    for retry_code in (0, 5, 1190):
        with patch.object(subprocess, "run", side_effect=[SimpleNamespace(returncode=code)
                          for code in (1190, 0, retry_code)]) as command:
            assert gui.shutdown_pc(60) == (retry_code == 0)
            commands = [call.args[0] for call in command.call_args_list]
            assert [cmd[1] for cmd in commands] == ["/s", "/a", "/s"] and commands[0] == commands[2]
    with patch.object(gui.QMessageBox, "question", return_value=gui.QMessageBox.Yes):
        window.shutdown_toggle.setChecked(True)
    with patch.object(subprocess, "run", return_value=SimpleNamespace(returncode=5)) as command, \
         patch.object(gui.QMessageBox, "warning") as warning, patch.object(gui.QMessageBox, "exec") as countdown:
        window._maybe_shutdown("run")
        command.assert_called_once()
        warning.assert_called_once_with(window, gui.t("shut.toggle"), gui.t("shut.failed"))
        countdown.assert_not_called()
    assert not window.shutdown_toggle.isChecked()
    window.close()


def test_new_only_folder_check_is_debounced():
    from unittest.mock import patch
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtWidgets import QApplication
    from organizador import gui

    app = QApplication.instance() or QApplication([])
    window = gui.Window()
    completed = os.path.join(TMP, "debounced-library")
    loop = QEventLoop()
    timer = window._new_only_timer
    assert timer.isSingleShot() and timer.interval() == 300
    timer.timeout.connect(loop.quit)
    with patch.object(gui, "has_completed_full_run", return_value=True) as read:
        for path in (completed + "-a", completed + "-b", completed):
            window.folder.setText(path)
            app.processEvents()
        read.assert_not_called()
        QTimer.singleShot(2000, loop.quit)
        loop.exec()
        read.assert_called_once_with(completed)
    assert window.toggles["only_new"].isEnabled()
    window.close()


def test_tag_fidelity():
    from tag_fidelity_checks import check_tag_fidelity
    check_tag_fidelity(os.path.join(TMP, "fidelity"))


if __name__ == "__main__":
    try:
        for name, test in list(globals().items()):  # every test above: a list kept by hand had missed some
            if name.startswith("test_"):
                test()
        print("ok")
    finally:
        if os.environ.get("GROOVEWIZARD_TEST_TMP"):
            for name in os.listdir(TMP):
                if name == ".gitkeep":
                    continue
                p = os.path.join(TMP, name)
                shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.remove(p)
        else:
            shutil.rmtree(TMP, ignore_errors=True)

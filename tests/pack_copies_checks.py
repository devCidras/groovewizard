"""Copies that come out of a pack, copies alike but not like the best one, and the genre written in a remix's name."""
import os
import random
import shutil
import zipfile
from pathlib import Path

from mutagen.aiff import AIFF
from mutagen.flac import FLAC
from mutagen.id3 import ID3, TCON, TIT2, TPE1, TRCK
from mutagen.wave import WAVE

from organizador import biblioteca as lib
from organizador import pipeline as pl
from organizador.tags import genre_from_name, raw_genre, read_info, write_genre
from repeat_run_checks import options, tree


def mp3(path, seed, title, artist, genre="Deep House", track="1", frames=60):
    noise = random.Random(seed)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"".join(b"\xff\xfb\xe0\x64" + bytes(32) + bytes(noise.randrange(255) for _ in range(1008))
                              for _ in range(frames)))
    tags = ID3()
    for frame, value in ((TIT2, title), (TPE1, artist), (TCON, genre), (TRCK, track)):
        tags.add(frame(encoding=3, text=[value]))
    tags.save(path)
    return str(path)


def pack(root, name, *files):
    with zipfile.ZipFile(root / name, "w") as z:
        for f in files:
            z.write(f, Path(name).stem + "/" + os.path.basename(f))


def check_pack_copies(tmp, make):
    tmp = Path(tmp)
    after_review(tmp / "after review")
    alike(tmp / "alike")
    approved_and_packed(tmp / "approved and packed")
    unticked(tmp / "unticked")
    lossless(tmp / "lossless", make)
    remix_names(tmp / "remix names", make)
    numbered_and_sites(tmp / "numbered and sites", make)
    spellings(tmp / "spellings", make)


def after_review(root):
    """A pack can't be on the Preview's list: its copies of what the library has go anyway, like without a list."""
    house = root / "House" / "Deep House"
    mp3(house / "Franky - Marido (Extended Mix).mp3", 1, "Marido (Extended Mix)", "Franky", track="14")
    keep = mp3(house / "Ana - Praia (Extended Mix).mp3", 2, "Praia (Extended Mix)", "Ana")
    shutil.copy2(keep, house / "Ana - Praia (Extended Mix) (1).mp3")
    away = root.parent / "pack"
    pack(root, "Top 100.zip",
         mp3(away / "50. Franky - Marido (Extended Mix).mp3", 1, "Marido (Extended Mix)", "Franky", track="50"),
         mp3(away / "51. Rui - Novo (Extended Mix).mp3", 3, "Novo (Extended Mix)", "Rui"),
         mp3(away / "52. Ana - Praia (Radio Edit).mp3", 4, "Praia (Radio Edit)", "Ana", frames=30))
    opts = options(root)
    preview = pl.Organizer(opts)
    preview.preview()
    assert len(preview.dup_best) == 1
    run = pl.Organizer(opts, reviewed_duplicates=preview.dup_best)
    report, errors = run.run(preview.snapshot)
    assert not errors and report["dups_trashed"] == 2 and report["dups_review"] == 1, (report, errors)
    names = sorted(p.name for p in house.iterdir())
    assert names[:2] == ["51. Rui - Novo (Extended Mix).mp3", "52. Ana - Praia (Radio Edit).mp3"], names  # new, another version
    assert len(names) == 4 and names[2].startswith("Ana - Praia (Extended Mix)"), names
    assert names[3] == "Franky - Marido (Extended Mix).mp3", names


def alike(root):
    """Three equal MP3s and a better recording of the same song: two of the three are too many, whoever is the best."""
    house = root / "House" / "Deep House"
    best = mp3(house / "Franky - Marido (Extended Mix) (1).mp3", 9, "Marido (Extended Mix)", "Franky", frames=61)
    first = mp3(house / "Franky - Marido (Extended Mix).mp3", 1, "Marido (Extended Mix)", "Franky", track="14")
    mp3(house / "50. Franky - Marido (Extended Mix).mp3", 1, "Marido (Extended Mix)", "Franky", track="50")
    mp3(house / "50. Franky - Marido (Extended Mix) (2).mp3", 1, "Marido (Extended Mix)", "Franky", track="50")
    opts = options(root)
    preview = pl.Organizer(opts)
    assert preview.preview()["dups_pending"] == 3
    exact = {p: keep for p, keep in preview.dup_best.items()
             if preview.dup_details[p].identical(preview.dup_details[keep])}  # ticked in the list
    assert len(exact) == 2 and len(set(exact.values())) == 1 and best not in exact.values(), preview.dup_best
    survivor = next(iter(exact.values()))
    assert preview.dup_best[survivor] == best
    _, queue, details, _ = lib.catalogue(opts, pl.threading.Event(), duplicates=True)
    assert queue == preview.dup_best and all(details[p].same_size(details[keep]) for p, keep in exact.items())

    for reviewed in (None, exact, preview.dup_best):  # no list, only the ticked ones, and all three
        lib_copy = root.parent / "alike copy"
        shutil.copytree(root, lib_copy)
        moved = {str(lib_copy) + p[len(str(root)):]: str(lib_copy) + k[len(str(root)):] for p, k in (reviewed or {}).items()}
        org = pl.Organizer(options(lib_copy), reviewed_duplicates=moved if reviewed else None)
        report, errors = org.run()
        stay = {best} if reviewed is preview.dup_best else {best, survivor}
        left = {p.name for p in (lib_copy / "House" / "Deep House").iterdir()}
        assert not errors and left == {os.path.basename(p) for p in stay}, (left, report, errors)
        assert report["dups_review"] == len(stay) - 1
        shutil.rmtree(lib_copy)
    assert os.path.exists(first)


def approved_and_packed(root):
    """The user agrees to remove an MP3 because the WAV stays, and a pack in the same run brings that MP3 again."""
    house = root / "House" / "Deep House"
    best = mp3(house / "Lia - Mar (Extended Mix).mp3", 1, "Mar (Extended Mix)", "Lia", frames=80)
    worse = mp3(house / "Lia - Mar (Radio Edit).mp3", 2, "Mar (Radio Edit)", "Lia", frames=40)
    pack(root, "Novo.zip", mp3(root.parent / "again" / "07. Lia - Mar (Radio Edit).mp3", 2, "Mar (Radio Edit)", "Lia", track="7", frames=40))
    preview = pl.Organizer(options(root))
    preview.preview()
    assert preview.dup_best == {worse: best}
    report, errors = pl.Organizer(options(root), reviewed_duplicates=preview.dup_best).run(preview.snapshot)
    assert not errors and report["dups_trashed"] == 2 and not report["dups_review"], (report, errors)
    assert [str(p) for p in house.iterdir()] == [best]
    pl.undo_last(str(root))
    assert sorted(p.name for p in house.iterdir()) == ["Lia - Mar (Extended Mix).mp3", "Lia - Mar (Radio Edit).mp3"]


def unticked(root):
    """An identical copy the user left unticked stays, in the library or waiting in _entrada: it was on the list."""
    house = root / "House" / "Deep House"
    keep = mp3(house / "Eva - Cor (Extended Mix).mp3", 1, "Cor (Extended Mix)", "Eva")
    shutil.copy2(keep, house / "Eva - Cor (Extended Mix) (1).mp3")
    mp3(root / "_entrada" / "solto" / "Eva - Cor (Extended Mix).mp3", 1, "Cor (Extended Mix)", "Eva", track="3")
    preview = pl.Organizer(options(root))
    assert preview.preview()["dups_pending"] == 2
    report, errors = pl.Organizer(options(root), reviewed_duplicates={}).run(preview.snapshot)
    assert not errors and not report["dups_trashed"] and report["dups_review"] == 2 and len(list(house.iterdir())) == 3


def lossless(root, make):
    """WAV, AIFF and FLAC: a genre written by the app must not hide that a fresh copy from the pack is the same sound."""
    import numpy as np
    import soundfile as sf
    sound = np.random.default_rng(1).normal(0, .1, 8000)
    for ext, read in ((".wav", WAVE), (".aif", AIFF), (".flac", FLAC)):
        path = str(root / ext / "House" / "House" / ("Ana - Luz" + ext))
        os.makedirs(os.path.dirname(path))
        sf.write(path, sound, 8000, format={".aif": "AIFF"}.get(ext))
        other, short = (os.path.join(os.path.dirname(path), n + ext) for n in ("Ana - Luz (1)", "Ana - Luz (2)"))
        shutil.copy2(path, other)
        sf.write(short, np.append(sound[:-1], 0.5), 8000, format={".aif": "AIFF"}.get(ext))  # one sample is different
        write_genre(path, "House")
        write_genre(other, "Afro House")
        write_genre(short, "House")
        start, end = pl.audio_range(path)
        assert 0 < start < end <= os.path.getsize(path) and os.path.getsize(path) != os.path.getsize(other)
        org = pl.Organizer(options(root / ext))
        report, errors = org.run()
        left = sorted(os.listdir(os.path.dirname(path)))
        assert not errors and report["dups_trashed"] == 1 and len(left) == 2 and "Ana - Luz (2)" + ext in left, (ext, left, report)
        assert read(os.path.join(os.path.dirname(path), left[0])).info.length
        whole = Path(path if os.path.exists(path) else other).read_bytes()
        for cut in (0, 3, 11, 30, 60, len(whole) // 2):  # damaged files: no answer, never an error
            broken = root / ("broken" + ext)
            broken.write_bytes(whole[:cut])
            span = pl.audio_range(str(broken))
            assert span is None or ext == ".flac" and span[1] == cut, (ext, cut, span)


def numbered_and_sites(root, make):
    """A second download without tags ('Luz (1).wav'), and a site's name in the title of one of the two."""
    house = root / "House" / "House"
    keep = make(str(house / "Ana - Luz.wav"), 1)
    copy = shutil.copy2(keep, house / "Ana - Luz (1).wav")
    parts = [make(str(house / f"Ana - Parte ({n}).wav"), n) for n in (1, 2)]  # there is no 'Ana - Parte.wav': two tracks
    site = make(str(house / "Rui - Sol 1.wav"), 2, "Rui", "Sol (Extended Mix) heydj.pro")
    clean = make(str(house / "Rui - Sol 2.wav"), 2, "Rui", "Sol (Extended Mix)")
    other = make(str(house / "Rui - Lua.wav"), 2, "Rui", "HeyDJ")  # a title, not the site
    org = pl.Organizer(options(root, clean_sites=True, write_tags=True, dedupe=False))
    org.preview()
    pairs = pl.Organizer(options(root))
    pairs.preview()
    assert {frozenset(p) for p in pairs.dup_best.items()} == {frozenset((keep, str(copy))), frozenset((site, clean))}, pairs.dup_best
    assert all(os.path.isfile(p) for p in parts)
    org.run()
    assert read_info(site)["title"] == "Sol (Extended Mix)" and read_info(other)["title"] == "HeyDJ"


def spellings(root, make):
    """The same song with its artists written in another way is a possible duplicate, never removed without a yes."""
    house = root / "House" / "House"
    def track(n, seconds, artist, title):
        return make(str(house / f"{n}.wav"), seconds, artist, title, "House")
    same = [(track("a1", 4, "Chapter & Verse", "Hands Up"), track("a2", 4, "Chapter Verse", "Hands Up")),
            (track("b1", 5, "Vil, Cravo", "Links (Original Mix)"), track("b2", 5, "Vil", "Links")),
            (track("c1", 6, "Benjamin Fröhlich", "Teeth"), track("c2", 6, "Benjamin FrÃ¶hlich", "Teeth")),
            (track("d1", 7, "Hugel, Kurd Maverick", "PYHU (Put Your Hands Up)"),
             track("d2", 7, "Kurd Maverick, Hugel", "PYHU (Put Your Hands Up) Put Your Hands Up"))]
    track("e1", 8, "Ana", "Time"), track("e2", 8, "Rui", "Time")  # nobody in common
    track("f1", 8, "DJ Ana", "Unity"), track("f2", 8, "DJ Rui", "Unity")  # only 'DJ' in common
    track("g1", 8, "Ana Sol", "Pressure"), track("g2", 11, "Ana Lua", "Pressure")  # another length
    track("h1", 9, "Lia", "Mar (Rui Remix)"), track("h2", 9, "Lia, Eva", "Mar (Zé Remix)")  # another remix
    for off in ({}, {"merge_versions": False}):
        org = pl.Organizer(options(root, **off))
        org.preview()
        found = {frozenset(p) for p in org.dup_best.items()}
        assert found == {frozenset(p) for p in same}, (off, found)
    with open(same[0][1], "r+b") as f:  # one sample is different: another encoding of the song, so only a yes removes it
        f.seek(9000)
        f.write(b"\x01")
    report, errors = pl.Organizer(options(root)).run()
    assert not errors and report["dups_trashed"] == 3 and report["dups_review"] == 1, (report, errors)
    assert [sum(map(os.path.exists, pair)) for pair in same] == [2, 1, 1, 1]
    big = pl.join_spellings({f"artist{n} | intro": [(str(n), 60.0)] for n in range(20000)})
    assert len(big) == 20000


def remix_names(root, make):
    for name, genre in {
        "A - B (Someone Schranz Edit)": "Schranz", "A - B (X x Y Hard Techno Remix) [FREE DL]": "Hard Techno",
        "SPACEMAN SCHRANZ REMIX": "Schranz", "B_(Someone_Schranz_Edit)": "Schranz", "A - B (DnB Bootleg)": "Drum & Bass",
        "A - B (X Hard Techno Schranz Edit) MASTER": "Schranz", "A - B (Tech House Mix)": "Tech House",
        "A - B (Beach House Remix)": None, "A - B (House Mix)": None, "A - Dance Mix": None, "A - Techno (Original Mix)": None,
        "A - B (Peak Time Mix)": None, "A - B (Techno Boy Remix)": None, "Schranz Maffia - B": None, "(Edit)": None, "": None,
    }.items():
        assert genre_from_name(name + ".wav") == genre, (name, genre_from_name(name + ".wav"))
    schranz = "Ana - Luz (Rui Schranz Edit).wav"
    make(str(root / "_entrada" / "Best New Tech House" / schranz), 1)
    make(str(root / "_entrada" / "Best New Tech House" / "Ana - Mar.wav"), 1)
    make(str(root / "Sem Genero" / "Lia - Sol (Rui Hard Techno Remix).wav"), 1)
    make(str(root / "House" / "House" / "Eva - Cor (Rui Schranz Edit).wav"), 1)  # placed there: it stays
    tagged = make(str(root / "House" / "House" / "Eva - Rio (Rui Schranz Edit).wav"), 1, genre="House")
    opts = options(root, write_tags=True)
    preview = pl.Organizer(opts)
    preview.preview()
    moves = {os.path.basename(p): os.path.relpath(os.path.dirname(to), root) for kind, p, to in preview.plan if kind == "move"}
    hard = os.path.join("Techno", "Hard Techno")
    assert moves == {schranz: hard, "Ana - Mar.wav": os.path.join("House", "Tech House"), "Lia - Sol (Rui Hard Techno Remix).wav": hard}, moves
    report, errors = pl.Organizer(opts).run()
    genres = {p.name: raw_genre(str(p)) for p in root.rglob("*.wav")}
    assert not errors and genres == {schranz: "Schranz", "Ana - Mar.wav": "Tech House", "Lia - Sol (Rui Hard Techno Remix).wav": "Hard Techno",
                                     "Eva - Cor (Rui Schranz Edit).wav": "House", os.path.basename(tagged): "House"}, genres
    before = tree(root)
    pl.Organizer(opts).run()
    assert tree(root) == before

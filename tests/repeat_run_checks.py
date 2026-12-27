"""Organizing twice, what the Preview promises, and how often each file is read."""
import os
import shutil
from pathlib import Path
from unittest.mock import patch

from organizador import pipeline as pl
from organizador.regras import FAMILY_OF
from organizador.tags import clean_file_name, genre_from_folder, read_info
from large_library_checks import counting


def options(root, **changes):
    return pl.Options(**{**dict(root=str(root), online=False, bpm_folders=False, clean_sites=False, write_tags=False), **changes})


def tree(root):
    return sorted(os.path.normcase(os.path.relpath(os.path.join(d, f), root)) for d, _, fs in os.walk(root) for f in fs)


def check_repeat_runs(tmp, make):
    tmp = Path(tmp)
    genre_folders(tmp / "genre folders", make)
    names()
    freed_name(tmp / "freed name", make)
    readings(tmp / "readings", make)
    possible_duplicate(tmp / "possible duplicate", make)
    foreign_quarantine(tmp / "foreign quarantine", make)


def genre_folders(root, make):
    """An untagged track in a genre folder stays there: the app itself put it there because of the pack's name."""
    for genre in FAMILY_OF:
        assert genre_from_folder(os.path.join("x", genre, "a.mp3")) == genre
    assert genre_from_folder(os.path.join("x", "House of friends", "a.mp3")) is None
    assert genre_from_folder(os.path.join("x", "Outros", "a.mp3")) is None
    make(str(root / "_entrada" / "Best New House 1" / "Ana - Luz.wav"), 1)
    make(str(root / "Techno" / "Techno" / "Rui - Sol.wav"), 1)
    pl.Organizer(options(root)).run()
    placed = tree(root)
    assert placed == [os.path.normcase("House/House/Ana - Luz.wav"), os.path.normcase("Techno/Techno/Rui - Sol.wav")], placed
    assert not pl.Organizer(options(root)).preview()["to_move|Sem Genero"]
    pl.Organizer(options(root)).run()
    assert tree(root) == placed


def names():
    for name in ("01 (2).mp3", "05. (Intro).mp3", "07 [Live] (3).flac"):
        assert clean_file_name(name) is None, (name, clean_file_name(name))
    assert clean_file_name("05. Ana - Luz (2).mp3") == "Ana - Luz (2).mp3"
    assert clean_file_name("01. Intro.mp3") == "Intro.mp3"


def freed_name(root, make):
    """A name that an earlier move leaves empty is not a conflict."""
    make(str(root / "Sem Genero" / "faixa.wav"), 1, "Ana", "Luz", "House")
    make(str(root / "Techno antigo" / "faixa.wav"), 1, "Rui", "Sol", "")
    preview = pl.Organizer(options(root))
    counts = preview.preview()
    plan = {os.path.normcase(a): os.path.normcase(b) for kind, a, b in preview.plan if kind == "move"}
    assert not counts["name_conflicts"] and len(plan) == 2, (counts, plan)
    pl.Organizer(options(root)).run()
    assert tree(root) == sorted(os.path.relpath(p, os.path.normcase(root)) for p in plan.values())


def readings(root, make):
    keep = make(str(root / "House" / "House" / "Ana - Luz.wav"), 2, "Ana", "Luz", "House")
    copy = str(root / "_entrada" / "Ana - Luz.wav")
    os.makedirs(os.path.dirname(copy))
    shutil.copyfile(keep, copy)
    make(str(root / "House" / "House" / "Rui - Sol.wav"), 2, "Rui", "Sol", "House")
    make(str(root / "_entrada" / "Rui - Sol (Radio Edit).wav"), 1, "Rui", "Sol (Radio Edit)", "House")
    spam = make(str(root / "House" / "House" / "Lia - Mar.wav"), 2, "Lia", "Mar www.djsoundtop.com", "house")
    opts = options(root, write_tags=True, clean_sites=True)
    with counting() as seen:
        preview = pl.Organizer(opts)
        assert preview.preview()["dups_pending"] == 2
    assert set(seen.contents) == {"Ana - Luz.wav"}, seen.contents  # the other pair has different sizes
    with counting() as seen:
        report, errors = pl.Organizer(opts).run()
    assert not errors and report["dups_trashed"] == 1 and report["dups_review"] == 1
    for name in ("Rui - Sol.wav", "Rui - Sol (Radio Edit).wav"):
        assert seen.tags.count(name) == 1, (name, seen.tags)  # sorting, duplicates and tags share one reading
    info = read_info(spam)
    assert info["genre"] == "House" and "djsoundtop" not in info["title"]

    # A file changed by another program in the middle of a run is read again.
    org = pl.Organizer(opts)
    org._run_infos = {}
    assert org._info(spam)["title"] == "Mar"
    make(spam, 2, "Lia", "Outro nome", "House")
    assert org._info(spam)["title"] == "Outro nome"


def possible_duplicate(root, make):
    """A ticked pair whose sizes differ is never read in full, but both files must still be the ones reviewed."""
    keep = make(str(root / "House" / "House" / "Rui - Sol.wav"), 4, "Rui", "Sol", "House")
    other = make(str(root / "House" / "House" / "Rui - Sol (Radio Edit).wav"), 2, "Rui", "Sol (Radio Edit)", "House")
    opts = options(root)
    for changed in (keep, other, None):
        preview = pl.Organizer(opts)
        preview.preview()
        assert preview.dup_best == {other: keep}
        apply = pl.Organizer(opts, reviewed_duplicates=preview.dup_best)
        original = apply.find_duplicates
        def late(infos, **kwargs):
            found = original(infos, **kwargs)
            if changed:
                os.utime(changed, ns=(1, 10**18))  # after the list was checked, before the removal
            return found
        with patch.object(apply, "find_duplicates", late), counting() as seen:
            report, errors = apply.run(preview.snapshot, duplicates_only=True)
        assert not seen.contents and os.path.exists(keep)
        assert report["dups_trashed"] == (changed is None) and os.path.exists(other) == bool(changed), (changed, report, errors)


def foreign_quarantine(root, make):
    """A _quarentena folder made by the user stops the run with an explanation before anything moves."""
    make(str(root / "_entrada" / "Ana - Luz.wav"), 1, "Ana", "Luz", "House")
    mine = root / pl.QUARANTINE
    mine.mkdir()
    (mine / "minha.txt").write_text("x")
    before = tree(root)
    try:
        pl.Organizer(options(root)).run()
        raise AssertionError("used the user's folder")
    except ValueError as e:
        assert str(mine) in str(e)
    assert tree(root) == before

"""The app dies in the middle (power cut, Windows restart), and packs that 7-Zip opens."""
import io
import os
import re
import subprocess
import zipfile
from pathlib import Path
from unittest.mock import patch

from organizador import pipeline as pl
from organizador.online import _base_title
from organizador.tags import read_info, search_terms, snapshot


class Died(BaseException):
    """Stands for the process ending: nothing after it may write to the log or clean up."""


def options(root, **changes):
    return pl.Options(**{**dict(root=str(root), online=False, bpm_folders=False, clean_sites=False, write_tags=False), **changes})


def tree(root):
    return sorted(os.path.normcase(os.path.relpath(os.path.join(d, f), root)) for d, _, fs in os.walk(root) for f in fs
                  if pl.QUARANTINE not in d)


def die(org_call, name, when, match):
    """Runs org_call and ends it at the first os.<name> whose first path contains match, before or after doing it."""
    real, dead = getattr(os, name), []

    def deadly(src, *args, **kwargs):
        if dead or match not in str(src):
            if dead:
                raise Died()
            return real(src, *args, **kwargs)
        dead.append(1)
        if when == "after":
            real(src, *args, **kwargs)
        raise Died()

    def silent(self, *row):
        if not dead:
            write(self, *row)

    write = pl.Organizer._write_log
    with patch.object(os, name, deadly), patch.object(pl.Organizer, "_write_log", silent), \
            patch.object(pl, "_remove_temp", lambda p: None if dead else remove(p)), \
            patch.object(pl.shutil, "rmtree", lambda *a, **k: None if dead else rmtree(*a, **k)):
        try:
            org_call()
            raise AssertionError(f"never reached {name} {match}")
        except Died:
            pass


remove, rmtree = pl._remove_temp, pl.shutil.rmtree


def settings_in_use():
    """An antivirus with config.json open for a moment: wait for it. For longer: keep the old settings, never an error."""
    import threading
    from organizador import config
    assert config.save({"root": "D:/antes"}, {})
    for seconds, saved in ((.15, True), (5, False)):
        fh = open(config.PATH, "rb")
        timer = threading.Timer(seconds, fh.close)
        timer.start()
        try:
            assert config.save({"root": f"D:/{seconds}"}, {}) is saved and config.put("idioma", "pt") is saved
        finally:
            timer.cancel()
            fh.close()
        assert config.load()[0].root == "D:/0.15"
    assert config.save({"root": ""}, {})


def check_interrupted(tmp, make):
    tmp = Path(tmp)
    moves(tmp / "died moving", make)
    tags(tmp / "died editing", make)
    undoing(tmp / "died undoing", make)
    unpacking(tmp / "died unpacking", make)
    stuck_in_the_inbox(tmp / "protected genre", make)
    quarantine(tmp / "died before the mark", make)
    packs(tmp / "7z", make)
    guests(tmp, make)
    settings_in_use()


def undone(root):
    report, errors = pl.undo_last(str(root))
    assert not errors and not pl.list_runs(str(root)), (report, errors)


def moves(root, make):
    """The entry was logged and the move never happened: Undo still puts the others back and finishes."""
    for name in ("Ana - Luz.wav", "Rui - Sol.wav", "Zoe - Mar.wav"):
        make(str(root / "_entrada" / name), 1, name[:3], name[6:9], "House")
    before = tree(root)
    die(lambda: pl.Organizer(options(root)).run(), "rename", "before", "Rui - Sol")
    assert tree(root) != before
    undone(root)
    assert tree(root) == before
    # a finished run keeps the old answer: its last track is not there any more, and another took its old place
    pl.Organizer(options(root)).run()
    last = [r for r in pl._read_log_rows(log_of(root)) if r[0] == "mover"][-1]
    os.remove(last[2])
    make(last[1], 1, "Outra", "Faixa", "House")
    assert pl.undo_last(str(root))[1] and os.path.exists(last[1])


def log_of(root):
    folder = os.path.join(pl.data_dir_for(str(root)), "execucoes")
    return os.path.join(folder, pl.list_runs(str(root))[0][0] + ".csv")


def tags(root, make):
    track = make(str(root / "House" / "House" / "Ana - Luz.wav"), 1, "Ana", "Luz", "house")
    original = snapshot(track)
    opts = options(root, write_tags=True)
    for when in ("before", "after"):
        die(lambda: pl.Organizer(opts).run(), "replace", when, ".ck-")
        if when == "before":
            assert [p for p in tree(root) if ".ck-" in p]  # what the app was writing when it died
        undone(root)
        assert tree(root) == [os.path.normcase("House/House/Ana - Luz.wav")] and snapshot(track) == original
    # organizing again, instead of undoing, clears it too; a file that only looks similar stays
    die(lambda: pl.Organizer(opts).run(), "replace", "before", ".ck-")
    mine = make(str(root / "House" / "House" / "Ana - Luz.ck-edit.wav"), 2, "Ana", "Luz (Edit)", "House")
    pl.Organizer(opts).run()
    assert not [p for p in tree(root) if re.search(r"\.ck-\d", p)] and os.path.exists(mine)


def undoing(root, make):
    """Undo itself dies after putting a track back and before noting it."""
    for name, genre in (("Ana - Luz.wav", "House"), ("Rui - Sol.wav", "techno")):
        make(str(root / "_entrada" / name), 1, name[:3], name[6:9], genre)
    make(str(root / "_entrada" / "sem tags.wav"), 1)
    before = tree(root)
    for name, match in (("rename", "Ana - Luz"), ("replace", ".ck-undo-")):
        pl.Organizer(options(root, write_tags=True)).run()
        die(lambda: pl.undo_last(str(root)), name, "after", match)
        undone(root)
        assert tree(root) == before


def unpacking(root, make):
    box = root / "_entrada"
    make(str(box / "x.wav"), 1, "Ana", "Luz", "House")
    with zipfile.ZipFile(box / "Pack.zip", "w") as z:
        z.write(box / "x.wav", "Ana - Luz.wav")
    os.remove(box / "x.wav")
    before = tree(root)
    for when in ("before", "after"):
        die(lambda: pl.Organizer(options(root)).run(), "rename", when, pl.STAGING)
        assert tree(root) != before
        undone(root)
        assert tree(root) == before, tree(root)
    die(lambda: pl.Organizer(options(root)).run(), "rename", "before", pl.STAGING)
    half = root / "_entrada" / ("Pessoal" + pl.STAGING)
    half.mkdir()
    pl.Organizer(options(root)).run()
    assert [d.name for d in box.iterdir() if d.is_dir()] == [half.name]  # only the app's own folder is cleared


def stuck_in_the_inbox(root, make):
    """A track of a pack that could not leave the pack's folder, but had its tags cleaned there, is still the pack's."""
    make(str(root / "Techno" / "Techno" / "X - Y.wav"), 2, "X", "Y", "Techno")
    box = root / "_entrada"
    make(str(box / "x.wav"), 1, "Ana www.djsoundtop.com", "Luz", "Techno")
    with zipfile.ZipFile(box / "Pack.zip", "w") as z:
        z.write(box / "x.wav", "Ana - Luz.wav")
    os.remove(box / "x.wav")
    before = tree(root)
    pl.Organizer(options(root, clean_sites=True, write_tags=True, protected=[str(root / "Techno")])).run()
    assert read_info(str(box / "Pack" / "Ana - Luz.wav"))["artist"] == "Ana"
    undone(root)
    assert tree(root) == before, tree(root)


def quarantine(root, make):
    """An empty _quarentena has nothing of the user's in it: the app can use it."""
    make(str(root / "House" / "House" / "Ana - Luz.wav"), 1, "Ana", "Luz", "House")
    (root / pl.QUARANTINE).mkdir()
    org = pl.Organizer(options(root))
    org.run()
    assert org.trash(str(root / "House" / "House" / "Ana - Luz.wav"))
    org._close_log()
    undone(root)


def packs(root, make):
    root.mkdir()
    locked = io.BytesIO()
    with zipfile.ZipFile(locked, "w") as z:
        z.writestr("Ana - Luz.wav", b"x" * 50)
    raw = bytearray(locked.getvalue())
    raw[raw.find(b"PK\x01\x02") + 8] |= 1  # 'encrypted' in the pack's index
    box = root / "zip" / "_entrada"
    box.mkdir(parents=True)
    (box / "Pack.zip").write_bytes(raw)
    _, errors = pl.Organizer(options(root / "zip")).run()
    assert errors == ["Pack.zip: " + pl.t("err.archive_password")] and tree(root / "zip") == [os.path.normcase("_entrada/Pack.zip")]

    seven = pl._find_7zip()
    if not seven:
        print("7-Zip not installed: .7z packs not checked")
        return
    source = root / "source"
    make(str(source / "Track.wav"), 1, "Ana", "Luz", "House")
    make(str(source / "b.wav"), 2, "Rui", "Sol", "House")
    run = lambda *args: subprocess.run([seven, *map(str, args)], cwd=source, check=True, stdout=subprocess.DEVNULL)
    box = root / "names" / "_entrada"
    box.mkdir(parents=True)
    run("a", box / "Pack.7z", ".")
    run("rn", box / "Pack.7z", "b.wav", "track.WAV")  # made on a Mac or Linux
    report, errors = pl.Organizer(options(root / "names", delete_archives=True)).run()
    tracks = [read_info(os.path.join(root / "names", p))["title"] for p in tree(root / "names")]
    assert not errors and sorted(tracks) == ["Luz", "Sol"], (errors, tracks)
    for flags in (["-psegredo"], ["-psegredo", "-mhe=on"]):
        box = root / f"locked{len(flags)}" / "_entrada"
        box.mkdir(parents=True)
        run("a", *flags, box / "Pack.7z", ".")
        _, errors = pl.Organizer(options(box.parent)).run()
        assert errors == ["Pack.7z: " + pl.t("err.archive_password")], errors


def guests(tmp, make):
    """Guests outside brackets are not part of the title that is searched online."""
    for title in ("Lights feat. Ana Sol", "Lights ft Ana Sol (Extended Mix)", "Lights (featuring Ana Sol)", "Lights"):
        track = make(str(tmp / "guests" / "x.wav"), 1, "Rui", title, "House")
        assert search_terms(track) == ("Rui", "Lights"), (title, search_terms(track))
        assert _base_title(title) == "lights"
    for title in ("Defeat The Night", "Left Feature", "Soft Ftampa"):
        assert _base_title(title) == title.lower()
    assert _base_title("Lights feat. Ana (Rui Remix)") == "lights"

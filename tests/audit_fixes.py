"""Regression checks for the bugs found in the December 2026 audit: undo log, packs, settings, cancel and odd file names."""
import os
import threading
import time
import zipfile
from pathlib import Path
from unittest.mock import patch

from mutagen.id3 import TCON
from mutagen.wave import WAVE
from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import QApplication, QMessageBox

from organizador import config, gui, online, pipeline as pl, radar
from organizador.tags import search_terms


def options(root, **changes):
    return pl.Options(**{**dict(root=str(root), extract=False, dedupe=False, online=False, bpm_folders=False,
                                write_tags=False, clean_sites=False), **changes})


def check_audit_fixes(tmp, make):
    base = Path(tmp) / "audit-fixes"
    for check in (undo_log, packs, split_rar, cancelled_run, protected_target, odd_names):
        check(base / check.__name__, make)
    settings_and_radar(base / "settings")
    slow_thread_end(base / "slow end", make)
    assert [search_terms(make(str(base / "terms" / "t.wav"), 1, artist, "Lazy"))[0] for artist in (
        "X-Press 2", "Lil Nas X", "Ft. Lauderdale", "Fisher x Chris Lake", "A (feat. B)", "A ft. B", "A & B")
        ] == ["X-Press 2", "Lil Nas X", "Ft. Lauderdale", "Fisher", "A", "A", "A"]


def undo_log(root, make):
    # Python's splitlines() also breaks at these characters; the comma makes the CSV writer quote the path.
    for i, odd in enumerate(("\u2028", "\x85")):
        library = root / str(i)
        source = make(str(library / "loose" / f"A, b{odd}c.wav"), 1, "A", "T", "Techno")
        pl.Organizer(options(library)).run()
        assert not os.path.exists(source)
        rep, errors = pl.undo_last(str(library))
        assert not errors and os.path.exists(source), errors

    # A last row cut short never happened: it must not keep the run (and every older one) from being undone.
    source = make(str(root / "cut" / "loose" / "One.wav"), 1, "A", "One", "Techno")
    pl.Organizer(options(root / "cut")).run()
    runs = os.path.join(pl.data_dir_for(str(root / "cut")), "execucoes")
    with open(os.path.join(runs, pl._pending_logs(runs)[-1]), "a", encoding="utf-8", newline="") as log:
        log.write(f"mover,{root}\\cut\\loose\\Two.wav,{root}\\cut\\Tec")
    rep, errors = pl.undo_last(str(root / "cut"))
    assert not errors and os.path.exists(source) and not pl.list_runs(str(root / "cut")), errors


def packs(root, make):
    root.mkdir(parents=True)
    for name, size in (("A big.zip", 5000), ("B.zip", 10), ("C.zip", 10)):
        with zipfile.ZipFile(root / name, "w") as z:
            z.writestr("x.txt", b"x" * size)
    org = pl.Organizer(options(root))
    with patch.object(pl, "MAX_RUN_EXTRACTED", 1000):
        org.step_extract()
    assert org.report["archives_extracted"] == 2 and len(org.errors) == 1, org.errors

    with zipfile.ZipFile(root / "Clash.zip", "w") as z:  # both become 'Who_.wav' on Windows
        z.writestr("Who?.wav", b"first")
        z.writestr("Who_.wav", b"second")
    org = pl.Organizer(options(root))
    org.step_extract()
    if os.name == "nt":
        assert any("Clash.zip" in e for e in org.errors) and not (root / pl.INBOX / "Clash").exists()


def split_rar(root, make):
    root.mkdir(parents=True)
    parts = [root / f"Pack.part{n}.rar" for n in (1, 2, 3)]
    for part in (*parts, root / "Alone.part2.rar"):  # the first file of 'Alone' is missing: still reported
        part.write_bytes(b"Rar!")
    unpacked = []

    def unpack(self, seven, archive, out):
        unpacked.append(os.path.basename(archive))
        if "Alone" in archive:
            raise RuntimeError("missing volume")
        make(os.path.join(out, "Song.wav"), 1, "A", "Song", "House")

    with patch.object(pl.Organizer, "_un7z", unpack), patch.object(pl, "_find_7zip", return_value="7z"):
        org = pl.Organizer(options(root, extract=True, delete_archives=True))
        org.run()
        assert unpacked == ["Alone.part2.rar", "Pack.part1.rar"] and len(org.errors) == 1, (unpacked, org.errors)
        assert not any(part.exists() for part in parts)
        rep, errors = pl.undo_last(str(root))
        assert not errors and all(part.exists() for part in parts), errors
        assert [os.path.basename(p) for p in pl.Organizer(options(root)).pending_archives()] == ["Alone.part2.rar", "Pack.part1.rar"]


def cancelled_run(root, make):
    tracks = [make(str(root / "House" / "House" / f"{i}.wav"), 1 + i, "A", f"T{i}", "House") for i in range(3)]
    pl.Organizer(options(root)).run()  # a full run: from here on the app knows them all
    for path in tracks:
        media = WAVE(path)
        media.tags.setall("TCON", [TCON(encoding=3, text=["Trance; House"])])
        media.save()
    cancel = threading.Event()
    org = pl.Organizer(options(root, write_tags=True), cancel=cancel)
    edit = org._edit_tags

    def edit_then_cancel(path, **changes):
        try:
            return edit(path, **changes)
        finally:
            cancel.set()

    with patch.object(org, "_edit_tags", edit_then_cancel):
        try:
            org.run()
            raise AssertionError("expected Cancelled")
        except pl.Cancelled:
            pass
    after = pl.Organizer(options(root, only_new=True))
    moved = list(after.audio_files())
    assert len(moved) == 3 and not set(moved) & set(tracks)
    assert not [p for p in moved if after.is_new(p)], "a cancelled run made old tracks look new"
    arrived = make(str(root / "loose" / "New.wav"), 9, "B", "New", "House")
    assert after.is_new(arrived)


def protected_target(root, make):
    make(str(root / "x" / "Known.wav"), 1, "A", "K", "House")
    pl.Organizer(options(root)).run()
    new = make(str(root / "x" / "05. B - New.wav"), 3, "B", "New", "Techno")
    opts = options(root, clean_sites=True, protected=[str(root / "Techno")])
    org = pl.Organizer(opts)
    rep = org.preview()
    assert rep["protected_target"] == 1 and not rep["rename_ask"] and not org.plan
    asked = []
    pl.Organizer(opts, ask_rename=lambda items, kind: asked.append(items) or True).run()
    assert not asked and os.path.exists(new)
    # Once the folder is no longer protected the track is still new, so the question can be asked.
    assert pl.Organizer(options(root)).is_new(new)


def slow_thread_end(root, make):
    """Qt says "finished" while the thread is still closing. Dropping it at that moment aborted the whole app, now and then."""
    app = QApplication.instance() or QApplication([])
    ended = []

    class SlowEnd(QThread):
        def start(self):
            self.finished.connect(lambda: (time.sleep(.3), ended.append(True)), Qt.DirectConnection)  # in the thread itself
            super().start()

    make(str(root / "_entrada" / "Fresh.wav"), 1, "A", "Fresh", "Techno")
    with patch.object(gui, "QThread", SlowEnd):
        window = gui.Window()
        window.folder.setText(str(root))
        for _ in range(2):  # the second run needs the first one to be really over
            ended.clear()
            window.btn_preview.click()
            limit = time.time() + 20
            while window.thread is not None and time.time() < limit:
                app.processEvents()
                time.sleep(.005)
            assert window.thread is None and ended, "the window let go of a thread that was still running"
        window.close()


def odd_names(root, make):
    if os.name != "nt":
        return
    # Windows accepts half a surrogate pair in a name; no text file or web address does.
    make(str(root / "Sem Genero" / "Art\ud800 - Song.wav"), 1)
    org = pl.Organizer(options(root), {"lastfm_api_key": "k"})
    with patch.object(online.Cached, "fetch", return_value={}):
        org.step_online()
    assert pl.library_report(org, str(root / "report.csv"))["tracks"] == 1
    assert "ud800" not in gui.log_crash("ok") and gui.log_crash("bad\ud800")


def settings_and_radar(root):
    app = QApplication.instance() or QApplication([])
    (root / "Edits").mkdir(parents=True)
    protected = [str(root / "Edits")]
    assert config.save({"root": str(root), "protected": protected}, {"discogs_token": "abc"})
    window = gui.Window()
    read, calls = config._read, []

    def locked_once():
        calls.append(1)
        return None if len(calls) == 1 else read()

    musicbrainz = window.toggles["musicbrainz"]
    musicbrainz.setChecked(not musicbrainz.isChecked())
    with patch.object(config, "_read", locked_once):
        window.current()  # locked: nothing is written
        window.current()  # free again: only the change goes in
    opts, keys = config.load()
    assert opts.root == str(root) and opts.protected == protected and keys["discogs_token"] == "abc"
    assert opts.musicbrainz == musicbrainz.isChecked()

    # A cancelled run may have moved files too; a cancelled preview has not.
    for kind, refreshed in (("run", True), ("undo", True), ("preview", False)):
        window.worker = gui.Worker(kind, opts, keys, threading.Event())
        before = window.radar.generation
        window.on_failed("stopped", True)
        assert (window.radar.generation != before) == refreshed, kind
    window.worker = None

    window.shutdown_toggle.blockSignals(True)
    window.shutdown_toggle.setChecked(True)
    with patch.object(gui, "shutdown_pc", return_value=False) as shutdown, patch.object(QMessageBox, "warning"):
        window._maybe_shutdown("run", ("bad\ud800.wav",))
    assert shutdown.called
    window.close()
    app.processEvents()

    item = "<item><title>{}</title><link>{}</link></item>"
    rss = "<rss><channel>" + item.format("Good", "https://a.test/1") + item.format("Bad", "http://[oops") + "</channel></rss>"
    assert [a["title"] for a in radar.parse_feed(rss.encode(), "DJ Mag")] == ["Good"]

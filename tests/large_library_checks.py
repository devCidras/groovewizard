"""On a hard disk with 20,000 tracks, reading them all takes minutes. These checks count what each tool reads."""
import gc
import os
import shutil
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import shiboken6
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from organizador import biblioteca as lib, dj_ui, gui, pipeline as pl, radar, radar_ui
from organizador.i18n import t


@contextmanager
def counting():
    """Names of the files whose tags are read, and of those read in full."""
    seen, read, digest = SimpleNamespace(tags=[], contents=[]), pl.read_info, pl.Organizer._file_digest
    def tags(path):
        seen.tags.append(os.path.basename(path))
        return read(path)
    def contents(self, path, *args):
        seen.contents.append(os.path.basename(path))
        return digest(self, path, *args)
    with patch.object(pl, "read_info", side_effect=tags), patch.object(pl.Organizer, "_file_digest", contents):
        yield seen


def check_large_library(tmp, make):
    app = QApplication.instance() or QApplication([])
    root = Path(tmp) / "large library"
    kept = make(str(root / "House" / "Ana - Luz.wav"), 3, "Ana", "Luz", "House")
    copy = str(root / "_entrada" / "Ana - Luz.wav")
    os.makedirs(os.path.dirname(copy))
    shutil.copyfile(kept, copy)
    others = [make(str(root / "House" / f"B{i} - T.wav"), 1, f"B{i}", "T", "House") for i in range(6)]
    broken = root / "Broken.mp3"
    broken.write_bytes(b"not music")
    opts = pl.Options(root=str(root), dedupe=True)
    review = lambda **k: lib.catalogue(opts, k.pop("cancel", threading.Event()), duplicates=True, **k)

    steps = []
    with counting() as seen:
        tracks, pairs, details, snapshot = review(progress=lambda step, i, n, name="": steps.append((step, i, n)))
    assert len(seen.tags) == 9 and not seen.contents, "opening the review must not read whole files"
    assert pairs == {copy: kept} and details[copy].same_size(details[kept]) and not details[copy].identical(details[kept])
    assert steps[0] == ("review_read", 9, 9) and steps[-1] == ("review_compare", 2, 2)

    with counting() as seen:  # nothing changed: only the unreadable file is tried again
        again = review()
        lib.catalogue(opts, threading.Event(), background_index=True)
    assert set(seen.tags) == {"Broken.mp3"} and again[0] == tracks and again[1:] == (pairs, details, snapshot)

    with counting() as seen:
        lib.edit_metadata(opts, tracks[others[0]], "New", "Name", "Techno")
        seen.tags.clear()
        tracks = review()[0]
    assert sorted(seen.tags) == ["B0 - T.wav", "Broken.mp3"] and tracks[others[0]].artist == "New"

    lib.edit_metadata(opts, tracks[others[1]], "Second", "Name", "Techno")
    with counting() as seen:  # the Radar only asks for what changed, and must not forget the rest
        assert lib.catalogue(opts, threading.Event(), previous=tracks, background_index=True)[0][others[1]].artist == "Second"
        tracks = review()[0]
    assert seen.tags.count("B1 - T.wav") == 1 and set(seen.tags) == {"B1 - T.wav", "Broken.mp3"}, seen.tags

    with counting() as seen:  # the Preview never trusts an old reading, but leaves its own for the review
        pl.Organizer(opts).preview()
        assert len(seen.tags) == 9
        seen.tags.clear()
        review()
    assert set(seen.tags) == {"Broken.mp3"}

    readings = Path(pl.data_dir_for(str(root))) / pl.READINGS
    for bad in ("{", "[]", '{"version": 1, "items": [1]}', '{"version": 0, "items": {}}', '{"version": 1, "items": {"x": [1, 2, {}]}}'):
        readings.write_text(bad, encoding="utf-8")
        assert review()[0] == tracks, bad

    cancelled_reading(opts, review, readings)
    the_window(app, opts, review, copy, kept)
    the_radar(app, opts)


def cancelled_reading(opts, review, readings):
    """A cancelled reading stops soon and keeps what it had read."""
    folder = Path(opts.root) / "Many"
    folder.mkdir()
    for i in range(150):
        (folder / f"{i:03}.wav").write_bytes(Path(opts.root, "House", "B1 - T.wav").read_bytes())
    readings.unlink()
    stop, read = threading.Event(), pl.read_info
    def slow(path):
        time.sleep(.005)
        return read(path)
    def progress(step, i, n, name=""):
        stop.set()
    with patch.object(pl, "read_info", side_effect=slow):
        try:
            review(cancel=stop, progress=progress)
        except pl.Cancelled:
            pass
        else:
            raise AssertionError("ignored the cancel")
    kept = len(pl._read_json(str(readings), {})["items"])
    assert 50 <= kept < 158, kept
    with counting() as seen:
        review()
    assert len(seen.tags) == 159 - kept
    shutil.rmtree(folder)
    for where in ("audio_files", "library_snapshot", "find_duplicates", "_new_tracks"):  # and in every other stage
        stop = threading.Event()
        original = getattr(pl.Organizer, where)
        def first(self, *args, _call=original, _stop=stop, **kwargs):
            _stop.set()
            return _call(self, *args, **kwargs)
        with patch.object(pl.Organizer, where, first):
            try:
                review(cancel=stop)
            except pl.Cancelled:
                continue
        raise AssertionError(f"ignored the cancel in {where}")


def the_window(app, opts, review, copy, kept):
    texts, windows = [], []
    def job(cancel, progress):
        progress("review_read", 1200, 22541)
        while not cancel.is_set():
            time.sleep(.01)
        time.sleep(.1)
        raise pl.Cancelled()
    def look():
        w = app.activeModalWidget()
        if w is None or not texts and w.bar.maximum() != 22541 and time.monotonic() < limit:
            return  # a busy computer can take a while to show the first count
        windows.append(w.width())
        texts.append((w.text.text(), w.bar.value(), w.bar.maximum(), w.hint.isVisible(), w.button.isEnabled()))
        if len(texts) == 1:
            w.button.click()
            texts.append((w.text.text(), w.bar.value(), w.bar.maximum(), w.hint.isVisible(), w.button.isEnabled()))
    limit = time.monotonic() + 10
    timer = QTimer(interval=60)
    timer.timeout.connect(look)
    timer.start()
    assert dj_ui.perform(None, "Review", job) is None
    timer.stop()
    assert texts[0][0].endswith(("1 200 de 22 541", "1 200 of 22 541")) and texts[0][1:] == (1200, 22541, True, True), texts
    assert texts[1][0] == t("dj.cancelling") and texts[1][2] == 0 and not texts[1][4] and min(windows) >= 460, texts

    # Sending one copy to quarantine compares that pair and reads nothing else.
    dialog = dj_ui.ReviewDialog(opts, review())
    row = next(i for i, issue in enumerate(dialog.issues) if issue[1] == "dup")
    assert dialog.table.item(row, 0).text() == t("plan.same_size")
    dialog.table.setCurrentCell(row, 1)
    with counting() as seen, patch.object(dj_ui.PlanDialog, "exec", lambda self: dj_ui.QDialog.Accepted), \
            patch.object(QMessageBox, "question", return_value=QMessageBox.Yes), patch.object(QMessageBox, "information"):
        dialog.compare()
    assert not os.path.exists(copy) and os.path.exists(kept)
    assert set(seen.tags) == {"Broken.mp3"} and set(seen.contents) == {"Ana - Luz.wav"}, (seen.tags, seen.contents)
    assert not any(issue[1] == "dup" for issue in dialog.issues)
    dialog.close()
    dialog.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def the_radar(app, opts):
    """The Radar leaves the disk alone while another tool works, and carries on afterwards."""
    with patch.object(radar, "cached_news", return_value={}), patch.object(radar, "refresh_news", return_value=({}, [])):
        page = radar_ui.RadarPage(lambda: opts)
        jobs = []
        with patch.object(page, "background", side_effect=lambda fn, signal: jobs.append((fn, signal))):
            page.pause(True)
            page.refresh(True)
            assert [signal for _, signal in jobs] == [page.downloaded] or len(jobs) == 1
            page.pause(False)
            page.refresh(True)
            assert len(jobs) == 2 and page.indexing
            page.pause(True)  # another tool starts in the middle of the reading
            try:
                jobs[1][0]()
            except pl.Cancelled as e:
                page.index_ready(e)
            else:
                raise AssertionError("kept reading")
            assert not page.indexing and not page.index_error
            page.pause(False)
            page.refresh()
            assert len(jobs) == 3
            page.index_ready(jobs[2][0]())
            assert page.index and not page.index_error
        page.close()
    window = gui.Window()
    with patch.object(window.radar, "pause") as pause, patch.object(window, "_open_dj_tool") as tool:
        window.open_dj_tool("dj.review")
        assert tool.called and [c.args for c in pause.call_args_list] == [(True,), (False,)]
        window.busy(True)
        window.busy(False)
        assert [c.args for c in pause.call_args_list[2:]] == [(True,), (False,)]
    nothing_left_for_gc(app, opts, window)
    window.close()
    window.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)


def nothing_left_for_gc(app, opts, window):
    """Python may collect garbage in any thread; Qt crashes if that destroys one of its objects."""
    gc.collect()
    opened = []
    def use(dialog):
        opened.append(type(dialog).__name__)
        dialog.reload() if opened[-1] == "ReviewDialog" else None
        return dj_ui.QDialog.Rejected
    with patch.object(window, "current", return_value=(opts, {})), patch.object(dj_ui.ReviewDialog, "exec", use), \
            patch.object(dj_ui.TrackHistoryDialog, "exec", use):
        window._open_dj_tool("dj.review")
        window._open_dj_tool("dj.history")
    assert opened == ["ReviewDialog", "TrackHistoryDialog"]
    QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
    gc.set_debug(gc.DEBUG_SAVEALL)
    try:
        gc.collect()
    finally:
        gc.set_debug(0)
    left = [type(o).__name__ for o in gc.garbage
            if isinstance(o, QObject) and shiboken6.isValid(o) and shiboken6.ownedByPython(o)]
    gc.garbage.clear()
    assert not left, left

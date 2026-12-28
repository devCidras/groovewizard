"""Runs with nobody at the PC: a question that waits for ever, and Windows putting the PC to sleep."""
import ctypes
import os
import threading
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from organizador import gui, pipeline as pl


def check_unattended(tmp, make):
    nobody_answered(Path(tmp) / "nobody home", make)
    the_question(Path(tmp) / "the question")
    awake(Path(tmp) / "awake")


def nobody_answered(root, make):
    """No answer is not a No: the track stays new and the next run asks again."""
    make(str(root / "House" / "House" / "Ana - Luz.wav"), 1, "Ana", "Luz", "House")
    opts = pl.Options(root=str(root), online=False, dedupe=False, bpm_folders=False)
    pl.Organizer(opts).run()
    make(str(root / "Novas" / "05. Sol.wav"), 2, "Rui", "Sol", "House")
    asked = []

    def ask(answer):
        return lambda items, kind="new": asked.append(len(items)) or answer

    moved = root / "House" / "House" / "05. Sol.wav"
    pl.Organizer(opts, ask_rename=ask(None)).run()
    assert asked == [1] and moved.is_file()  # everything else goes on
    org = pl.Organizer(opts)
    assert [os.path.basename(p) for p in org.audio_files() if org.is_new(p)] == ["05. Sol.wav"]
    pl.Organizer(opts, ask_rename=ask(False)).run()
    assert asked == [1, 1] and moved.is_file()
    pl.Organizer(opts, ask_rename=ask(True)).run()
    assert asked == [1, 1] and moved.is_file()  # after a No, never again


def the_question(folder):
    app = QApplication.instance() or QApplication([])
    window = gui.Window()
    window.folder.setText(str(folder))
    window.cancel = threading.Event()
    answers = []
    worker = type("W", (), {"answer": lambda self, yes: answers.append(yes)})()
    items = [("C:/m/05. Sol.wav", "Rui - Sol.wav")]
    try:
        with patch.object(gui.QMessageBox, "question", return_value=gui.QMessageBox.Yes):
            window.shutdown_toggle.setChecked(True)
        with patch.object(gui, "ANSWER_SECONDS", 0):
            window.ask_rename(worker, items)  # really opens and closes by itself
        assert answers == [None] and not window.cancel.is_set()
        assert pl.t("rename.unanswered") in window.log.toPlainText()
        seen = []

        def at_the_pc(box):
            seen.append(box.informativeText())
            return gui.QMessageBox.Yes

        with patch.object(gui.QMessageBox, "exec", at_the_pc):
            window.ask_rename(worker, items)
            window.shutdown_toggle.setChecked(False)
            window.ask_rename(worker, items)
        assert answers == [None, True, True]
        assert seen[0] and not seen[1]  # with the PC staying on, the question waits as long as it takes
    finally:
        window.shutdown_toggle.setChecked(False)
        window.close()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        app.processEvents()


def awake(root):
    if not hasattr(ctypes, "windll"):
        return
    root.mkdir(parents=True)
    before = []

    def work():
        gui.Worker("purge", pl.Options(root=str(root)), {}, threading.Event()).run()
        before.append(ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(0x80000000)) & 0xFFFFFFFF)

    thread = threading.Thread(target=work)
    thread.start()
    thread.join(30)
    assert before == [0x80000001], before  # what the run had asked Windows for: keep the system on

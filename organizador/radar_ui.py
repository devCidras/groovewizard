"""Radar DJ tab: public headlines, with matching performed against local music tags."""
import os
import threading
import time
from datetime import datetime

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QButtonGroup, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QVBoxLayout, QWidget)

from . import biblioteca, config, radar
from .dj_ui import TracksDialog, button
from .i18n import t
from .noticias import Card, NewsCards, age
from .pipeline import Cancelled, too_broad


def chip(row, key, checked=False):
    b = QPushButton(t(key), objectName="chip", cursor=Qt.PointingHandCursor, checkable=True, checked=checked)
    row.addWidget(b)
    return b


class RadarPage(QWidget):
    downloaded = Signal(object)
    indexed = Signal(object)

    def __init__(self, get_opts, parent=None):
        super().__init__(parent)
        self.get_opts = get_opts
        self.cache = radar.cached_news()
        self.failed = []
        self.downloading = False
        self.indexing = False
        self.library_key = None
        self.generation = 0
        self.tracks, self.index = {}, {}
        self.last_attempt = self.last_index = 0
        self.index_error = ""
        self.paused = False
        self.stop_index = threading.Event()
        self.matches = []
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 2)
        layout.setSpacing(10)
        filters = QHBoxLayout()
        self.categories = {key: chip(filters, "dj.cat."+key, key == "all") for key in ("all", "music", "portugal", "tech")}
        group = QButtonGroup(self)  # one category at a time
        for b in self.categories.values():
            group.addButton(b)
        filters.addStretch()
        self.refresh_btn = button(filters, "dj.refresh", lambda: self.refresh(True))
        self.refresh_btn.setObjectName("chip")
        layout.addLayout(filters)
        follows = QHBoxLayout()
        self.mine = chip(follows, "dj.my_artists")
        self.follow_only = chip(follows, "dj.follow_only")
        self.follow = QLineEdit(config.get("radar_follow", ""), placeholderText=t("dj.follow"),
                                objectName="compact")
        follows.addWidget(self.follow, 3)
        self.city = QLineEdit(placeholderText=t("dj.city"), objectName="compact")
        follows.addWidget(self.city, 1)
        layout.addLayout(follows)
        self.news = NewsCards()
        layout.addWidget(self.news, 1)
        self.empty = QLabel(t("dj.no_news"), objectName="subtitle", alignment=Qt.AlignCenter)
        layout.addWidget(self.empty, 1)
        self.status = QLabel(wordWrap=True, objectName="hint", textFormat=Qt.PlainText)
        layout.addWidget(self.status)
        self.downloaded.connect(self.news_ready)
        self.indexed.connect(self.index_ready)
        self.news.opened.connect(self.open_article)
        self.news.tracks_wanted.connect(self.open_tracks)
        self.news.menu_wanted.connect(self.open_menu)
        for signal in (group.buttonClicked, self.city.textChanged, self.mine.toggled,
                       self.follow.textChanged, self.follow_only.toggled):
            signal.connect(self.render)
        self.follow.editingFinished.connect(lambda: config.put("radar_follow", self.follow.text()))
        self.timer = QTimer(self, interval=radar.INTERVAL * 1000)
        self.timer.timeout.connect(lambda: self.refresh(True))
        self.render()

    def showEvent(self, event):
        super().showEvent(event)
        if not self.timer.isActive():
            self.timer.start()
        QTimer.singleShot(0, self.refresh)

    def invalidate_library(self, *_):
        self.generation += 1
        self.library_key = None
        self.tracks, self.index = {}, {}
        self.last_index = 0
        self.stop_index.set()
        if self.isVisible():
            self.render()
            QTimer.singleShot(0, self.refresh)

    def pause(self, on):
        """Reading the library here at the same time makes every other tool wait for the disk."""
        self.paused = on
        if on:
            self.stop_index.set()
        elif self.isVisible():
            QTimer.singleShot(0, self.refresh)

    def background(self, callback, signal):
        def run():
            try:
                value = callback()
            except Exception as e:
                value = e
            try:
                signal.emit(value)
            except RuntimeError:
                pass  # closed window or a language change rebuilt this tab
        threading.Thread(target=run, daemon=True).start()

    def refresh(self, force=False):
        now = time.monotonic()
        if not self.downloading and (force or not self.last_attempt or now - self.last_attempt >= radar.INTERVAL - 2):
            self.downloading = True
            self.last_attempt = now
            if self.timer.isActive():
                self.timer.start()
            self.refresh_btn.setEnabled(False)
            self.background(radar.refresh_news, self.downloaded)
        opts = self.get_opts()
        key = (opts.root, tuple(opts.protected))
        if key != self.library_key:
            self.tracks, self.index = {}, {}
            self.library_key, self.last_index, self.index_error = key, 0, ""
        if (not self.indexing and not self.paused and os.path.isdir(opts.root) and not too_broad(opts.root)
                and (force or not self.last_index or now - self.last_index >= radar.INTERVAL - 2)):
            previous = self.tracks
            self.indexing = True
            self.last_index = now
            generation = self.generation
            stop = self.stop_index = threading.Event()
            def lookup():
                tracks = biblioteca.catalogue(opts, stop, previous=previous, background_index=True)[0]
                return key, generation, tracks, radar.artist_index(tracks.values())
            self.background(lookup, self.indexed)
        self.render()

    def news_ready(self, value):
        self.downloading = False
        self.refresh_btn.setEnabled(True)
        if isinstance(value, Exception):
            self.failed = [str(value)]
        else:
            self.cache, self.failed = value
        self.render()

    def index_ready(self, result):
        self.indexing = False
        if isinstance(result, Cancelled):
            self.last_index = 0
            if self.isVisible():
                self.refresh()
        elif isinstance(result, Exception):
            self.index_error = str(result)
        elif result[:2] == (self.library_key, self.generation):
            _, _, self.tracks, self.index = result
            self.index_error = ""
        else:
            self.last_index = 0
            self.refresh()
        self.render()

    def render(self, *_):
        current = self.news.currentRow()
        url = self.matches[current][0]["url"] if 0 <= current < len(self.matches) else ""
        by_url = {}
        for batch in self.cache.values():
            for a in batch["articles"]:
                by_url[a["url"]] = a
        follows = {radar.words(v) for v in self.follow.text().split(",") if v.strip()}
        category = next(key for key, b in self.categories.items() if b.isChecked())
        city = radar.words(self.city.text())
        self.city.setVisible(category == "portugal")
        lengths = {len(k.split()) for k in self.index}
        follow_lengths = {len(k.split()) for k in follows}
        common = radar.common_words(by_url.values()) if self.index else set()
        self.matches = []
        for a in sorted(by_url.values(), key=lambda v: v["date"], reverse=True):
            if category == "portugal":
                if not radar.in_portugal(a["text"], city):
                    continue
            elif category != "all" and category not in a["groups"]:
                continue
            names = radar.artists_in(a, self.index, lengths, common) if self.index else set()
            if self.mine.isChecked() and not names:
                continue
            if self.follow_only.isChecked() and not radar.mentions(a["text"], follows, follow_lengths):
                continue
            paths = sorted({p for name in names for p in self.index[name]})
            self.matches.append((a, paths))
        cards = []
        for a, paths in self.matches:
            artists = ", ".join(sorted({artist for p in paths
                                        for artist in (self.tracks[p].artists or (self.tracks[p].artist,))}))
            cards.append(Card(a["url"], a["title"], a.get("summary", ""), a["source"], age(a["date"]),
                              t("dj.in_library", artists=artists, n=len(paths)) if paths else ""))
        self.news.show_cards(cards, next((i for i, card in enumerate(cards) if card.url == url), 0 if cards else -1))
        self.news.setVisible(bool(cards))
        self.empty.setVisible(not cards)
        info = []
        if self.downloading:
            info.append(t("dj.fetching"))
        if self.cache:
            latest = max(v["updated"] for v in self.cache.values())
            info.append(t("dj.updated", date=datetime.fromtimestamp(latest).strftime("%d/%m %H:%M")))
        if self.failed:
            info.append(t("dj.feed_failed", sources=", ".join(self.failed)))
        if self.indexing:
            info.append(t("dj.indexing"))
        if self.index_error:
            info.append(self.index_error)
        self.status.setText(" · ".join(info))

    def open_menu(self, i, position):
        menu = QMenu(self)
        menu.addAction(t("dj.open_news"), lambda: self.open_article(i))
        menu.addAction(t("dj.my_tracks"), lambda: self.open_tracks(i)).setEnabled(bool(self.matches[i][1]))
        menu.exec(position)
        menu.deleteLater()

    def open_article(self, i):
        QDesktopServices.openUrl(QUrl(self.matches[i][0]["url"]))

    def open_tracks(self, i):
        opts = self.get_opts()
        if (opts.root, tuple(opts.protected)) != self.library_key:
            self.refresh(True)
            return
        dialog = TracksDialog(opts, biblioteca.with_measured_bpm(opts, [self.tracks[p] for p in self.matches[i][1]]), self)
        dialog.exec()
        dialog.deleteLater()

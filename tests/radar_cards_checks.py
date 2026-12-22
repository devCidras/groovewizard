"""The Radar's news cards, used with a real mouse and keyboard on an offscreen window."""
import time
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QWidget

from organizador import noticias, radar, radar_ui
from organizador.biblioteca import Track
from organizador.i18n import lang, set_lang


def check_radar_cards():
    language = lang()
    set_lang("en")
    try:
        summaries()
        ages()
        mouse_and_keyboard()
    finally:
        set_lang(language)


def summaries():
    for text, shown in (("Closing on December 31 Continue reading...", "Closing on December 31"),
                        ("Uma faixa […] O conteúdo Escolhas aparece primeiro em Rádio Oxigénio .", "Uma faixa…"),
                        ("Learn it. The post Beatmixing (Now) appeared first on Digital DJ Tips .", "Learn it."),
                        ("The post office rave appeared overnight", "The post office rave appeared overnight"), ("", "")):
        assert radar.teaser(text) == shown, text
    item = b"<item><title>%s</title><link>https://example.test/a</link><description>&lt;p&gt;Short&lt;/p&gt; story</description></item>"
    news = radar.parse_feed(b"<rss><channel>" + item % b"Set" + b"</channel></rss>", "DJ Mag")
    assert news[0]["summary"] == "Short story"
    old = {k: v for k, v in news[0].items() if k != "summary"}  # written by 1.10.7 and earlier
    batch = lambda a: {"DJ Mag": {"updated": 1000, "articles": [a]}}
    for article, kept in ((news[0], 1), (old, 1), (dict(old, summary=["not text"]), 0)):
        with patch.object(radar, "_read_json", return_value=batch(article)):
            assert len(radar.cached_news()["DJ Mag"]["articles"]) == kept, article


def ages():
    now = datetime(2026, 12, 22, 9, 30).timestamp()
    for back, shown in ((-500, "just now"), (30, "just now"), (300, "5 min ago"), (2 * 3600, "2 h ago"), (9 * 3600 + 1800, "9 h ago"),
                        (10 * 3600, "yesterday"), (30 * 3600, "yesterday"), (3 * 86400, "3 days ago"), (8 * 86400, "14/12/2026")):
        assert noticias.age(now - back, now) == shown, (back, noticias.age(now - back, now))
    assert noticias.age(now - 2 * 3600, datetime(2026, 12, 22, 9, 30).timestamp()) == "2 h ago"
    midnight = datetime(2026, 12, 22, 0, 30).timestamp()
    assert noticias.age(midnight - 3600, midnight) == "1 h ago"  # not "yesterday" for a story an hour old
    assert noticias.age(0) == ""


def mouse_and_keyboard():
    app = QApplication.instance() or QApplication([])
    track = Track("C:/Music/one.mp3", "Ana Solar", "One", "House", 124.0, 300.0, (1, 1), (), "Ana Solar", "One", "House", ("Ana Solar",))
    opts = SimpleNamespace(root="C:/no such music", protected=())
    titles = ["Ana Solar plays <b>live</b> " + "in a very long headline " * 9, "Second story", *(f"Story {i}" for i in range(2, 60))]
    articles = [dict(title=v, text=radar.words(v), url=f"https://example.test/{i}", source="DJ Mag", groups=["music"] if i % 2 else [],
                     date=int(time.time()) - i * 60, summary="<img src=x> " * 30) for i, v in enumerate(titles)]
    with patch.object(radar, "cached_news", return_value={}), patch.object(radar_ui.RadarPage, "refresh"):
        host = QWidget()  # Windows keeps a window inside the screen, so a small one would change the widths tested here
        page = radar_ui.RadarPage(lambda: opts, host)
        host.resize(1000, 600)
        page.library_key = opts.root, ()
        page.tracks, page.index = {track.path: track}, radar.artist_index([track])
        page.resize(1000, 600)
        host.show()
        app.processEvents()
        assert page.empty.isVisible() and not page.news.isVisible()
        page.news_ready(({"DJ Mag": {"updated": time.time(), "articles": articles}}, []))
        app.processEvents()
        news = page.news
        assert news.isVisible() and not page.empty.isVisible() and news.count() == 60
        opened, wanted, menus = [], [], []
        with patch.object(radar_ui.QDesktopServices, "openUrl", side_effect=lambda url: opened.append(url.toString())), \
                patch.object(page, "open_tracks", side_effect=wanted.append):
            news.tracks_wanted.disconnect()
            news.tracks_wanted.connect(lambda i: page.open_tracks(i))
            first, second = (news.model().index(i, 0) for i in (0, 1))
            click = lambda point: QTest.mouseClick(news.viewport(), Qt.LeftButton, Qt.NoModifier, point)
            click(news.card_rect(first).center())
            assert opened == ["https://example.test/0"] and not wanted
            click(news.note_rect(first).center())
            assert wanted == [0] and len(opened) == 1
            click(QPoint(news.card_rect(first).right() + noticias.GAP // 2, news.card_rect(first).center().y()))
            QTest.mouseClick(news.viewport(), Qt.RightButton, Qt.NoModifier, news.card_rect(second).center())
            assert len(opened) == 1 and wanted == [0], "the gap between cards and the right button open nothing"
            # A double click must not open the browser twice.
            QTest.mouseClick(news.viewport(), Qt.LeftButton, Qt.NoModifier, news.card_rect(second).center())
            QTest.mouseDClick(news.viewport(), Qt.LeftButton, Qt.NoModifier, news.card_rect(second).center())
            assert opened[1:] == ["https://example.test/1"], opened
            # Keyboard: the arrows move, Enter opens and the menu key offers both actions.
            news.setCurrentRow(0)
            news.setFocus()
            QTest.keyClick(news, Qt.Key_Right)
            assert news.currentRow() == 1
            QTest.keyClick(news, Qt.Key_Return)
            assert len(opened) == 3 and opened[-1] == "https://example.test/1"
            news.menu_wanted.disconnect()
            news.menu_wanted.connect(lambda row, place: menus.append(row))
            app.sendEvent(news.viewport(), QContextMenuEvent(QContextMenuEvent.Keyboard, QPoint(1, 1), QPoint(1, 1)))
            app.sendEvent(news.viewport(), QContextMenuEvent(QContextMenuEvent.Mouse, news.card_rect(first).center(), QPoint(1, 1)))
            assert menus == [1, 0]
            with patch.object(radar_ui, "QMenu") as menu:
                page.open_menu(1, None)
                actions = {call.args[0]: call.args[1] for call in menu.return_value.addAction.call_args_list}
                assert len(actions) == 2 and menu.return_value.addAction.return_value.setEnabled.call_args.args == (False,)
                list(actions.values())[0]()
                assert opened[-1] == "https://example.test/1" and len(opened) == 4

        # Text from the web stays text, for the tooltip and for a screen reader.
        assert "&lt;b&gt;" in news.item(0).toolTip() and "<b>" not in news.item(0).toolTip()
        spoken = news.item(0).data(Qt.AccessibleTextRole)
        assert "Ana Solar" in spoken and "DJ Mag" in spoken and "In your library (1)" in spoken

        # A refresh keeps the reader's place, and each window width gets as many whole columns as fit.
        news.setCurrentRow(1)
        news.verticalScrollBar().setValue(900)  # the selected story is out of sight
        page.news_ready(({"DJ Mag": {"updated": time.time(), "articles": articles}}, []))
        assert news.currentRow() == 1 and news.verticalScrollBar().value() == 900
        for width, columns in ((520, 1), (1000, 2), (1500, 3)):
            page.resize(width, 600)
            app.processEvents()
            assert page.width() == width
            news.scrollToTop()
            tops = [news.visualRect(news.model().index(i, 0)).top() for i in range(4)]
            assert tops.count(tops[0]) == columns, (width, tops)
            assert news.card_rect(news.model().index(columns - 1, 0)).right() <= news.viewport().width()
        assert not page.grab().isNull()
        page.categories["music"].click()
        assert news.count() == 30 and page.categories["music"].isChecked() and not page.categories["all"].isChecked()
        host.close()

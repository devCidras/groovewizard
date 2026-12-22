"""Genres without a paid key: MusicBrainz by default and often busy, Last.fm only for Pro accounts."""
import io
import json
import os
import urllib.error
from types import SimpleNamespace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from organizador import config, gui, online
from organizador import pipeline as pl
from organizador.i18n import t


def http(code, body=b""):
    return urllib.error.HTTPError("u", code, "", {}, io.BytesIO(body))


def found(name):
    return io.BytesIO(json.dumps({"artists": [{"name": name, "score": 100, "id": "x",
                                               "tags": [{"name": "tech house", "count": 2}]}]}).encode())


def answers(source, *replies):
    source.waits = []
    source.cancel = SimpleNamespace(wait=source.waits.append)  # no real waiting
    return patch.object(online.urllib.request, "urlopen", side_effect=list(replies))


def check_free_sources(root):
    os.makedirs(root)
    for check in (busy_server, lastfm_without_pro, default_and_saved_choice):
        check(root)


def busy_server(root):
    mb = online.MusicBrainz(root)
    with answers(mb, *[http(503)] * 6, found("A")) as query:
        assert mb.tags("A") == mb.tags("A") == [("tech house", 2)] and query.call_count == 7
        assert max(mb.waits) <= mb.interval and not mb.problem  # "try again in 1 second"
    # An artist that gets no answer is skipped and not remembered as "no genre"; the others are still looked up.
    with answers(mb, *[http(503)] * 18, found("D"), *[http(503)] * 27):
        assert mb.tags("B") == mb.tags("C") == [] and not mb.disabled and "2" in mb.problem
        assert mb.tags("D") and not mb.disabled
        assert mb.tags("E") == mb.tags("F") == [] and not mb.disabled
        assert mb.tags("G") == [] and mb.disabled  # three in a row: it is really down
        assert set(mb.cache) == {"a", "d"}
    offline = online.MusicBrainz(root)
    with answers(offline, *[OSError("no internet")] * 3) as query:
        assert offline.tags("A") == [] and offline.disabled and query.call_count == 3
    discogs = online.Discogs(root, "token")
    with answers(discogs, *[http(503)] * 3) as query:
        assert discogs.fetch("https://example.invalid", {}) is None and discogs.disabled and query.call_count == 3


def lastfm_without_pro(root):
    body = b'{"error":33,"message":"Pro needed"}'
    for reply in (lambda: io.BytesIO(body), lambda: http(400, body), lambda: http(403, body)):
        look = online.Lookup(root, lastfm_key="k")
        with answers(look.lf, reply()) as query:
            assert look.genre("A", "T") == look.genre("B", "T") == (None, None)
            assert query.call_count == 1 and look.lf.cache == {}  # asked once, and nothing remembered as "no genre"
        assert look.problems == ["Last.fm: " + t("err.lastfm_pro")]
        with patch.object(online.urllib.request, "urlopen", side_effect=[reply()]):
            assert online.check_key("lastfm", "k") == ("pro", "")
    for reply, result in ((http(403, b'{"error":10}'), "invalid"), (http(403), "invalid"), (http(500), "offline"),
                          (io.BytesIO(b'{"artist":{}}'), "ok")):
        with patch.object(online.urllib.request, "urlopen", side_effect=[reply]):
            assert online.check_key("lastfm", "k")[0] == result
    for code, result in ((401, "invalid"), (403, "invalid"), (404, "offline"), (503, "offline")):
        with patch.object(online.urllib.request, "urlopen", side_effect=[http(code, b'{"message":"x"}')]):
            assert online.check_key("discogs", "k")[0] == result


def default_and_saved_choice(root):
    assert pl.Options().musicbrainz and online.Lookup(root, musicbrainz=True).available
    app = QApplication.instance() or QApplication([])
    with patch.object(config, "_read", return_value={"opcoes": {"musicbrainz": False}}):
        assert config.load()[0].musicbrainz is False  # whoever has it off keeps it off
    window = gui.Window()
    for on in (True, False):
        window.toggles["musicbrainz"].setChecked(on)
        window._refresh_overview(0)
        assert ("MusicBrainz" in window.source_names.text()) == on
    window.close()
    app.processEvents()

"""Artists of the library in the news: a name counts when it is written as a name, not when a word looks like it."""
from organizador import radar


def article(title, body=""):
    return {"title": title, "body": body, "summary": body[:300]}


LIBRARY = {radar.words(name): {name} for name in (
    "And", "A", "First", "Off", "Front", "1991", "James", "James Hype", "York", "Orbison", "Prodigy", "The Prodigy", "Âme",
    "HAAi", "Fred again", "Fisher", "Four Tet", "Orbital", "After Hours", "Alok", "D'Angelo")}
LENGTHS = {len(name.split()) for name in LIBRARY}
NEWS = [
    (article("Man dies after leaving a club in New York", "He was first seen in front of the door and walked off after hours."), set()),
    (article("And Off We Go: First Look At A Festival In Front Of The Sea"), set()),
    (article("James Blake announces a tour"), set()),
    (article("Joy Orbison and Fred again.. release a track"), {"fred again"}),
    (article("Inside James Hype\u2019s Audacious World Record Attempt"), {"james hype"}),
    (article("The Prodigy headline the last night"), {"the prodigy"}),
    (article("Line-up announced", "With \u00c2me, HAAi, Four Tet, and Alok. The 1991 edition had 200 people."), {"ame", "haai", "four tet", "alok"}),
    (article("Watch Fisher play for ten hours", "You can watch the set here."), {"fisher"}),  # 'Watch' only opens the sentence
    (article("Orbital return with a new album"), {"orbital"}),
    (article("A posthumous track from D'Angelo"), {"d angelo"}),
]


def check_radar_names():
    common = radar.common_words([a for a, _ in NEWS])
    assert {"first", "and", "off", "front", "after", "hours"} <= common and "orbital" not in common
    for story, expected in NEWS:
        found = radar.artists_in(story, LIBRARY, LENGTHS, common)
        assert found == expected, (story["title"], found)
    old = {"title": "New single", "summary": "By Four Tet"}  # stored by a version that kept no full text
    assert radar.artists_in(old, LIBRARY, LENGTHS, common) == {"four tet"}
    assert radar.artists_in(article(""), LIBRARY, LENGTHS, common) == set()

    # An artist named only at the end of a long story is found, although the card shows 300 characters.
    text = "All about the night. " * 30 + "It ends with Four Tet."
    feed = f"<rss><channel><item><title>News</title><link>https://example.test/a</link><description>{text}</description></item></channel></rss>"
    story, = radar.parse_feed(feed.encode(), "DJ Mag")
    assert "Four Tet" not in story["summary"] and radar.artists_in(story, LIBRARY, LENGTHS, common) == {"four tet"}
    # 'Tech house' is music, not technology.
    groups = lambda title: radar.parse_feed(feed.replace("News", title).encode(), "DJ Mag")[0]["groups"]
    assert "tech" not in groups("The best tech house of the year") and "tech" in groups("New tech for DJs")

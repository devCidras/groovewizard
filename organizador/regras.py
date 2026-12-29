"""Genre rules: tag aliases, pack-name rules, online-tag rules and parent folders.

Folder names are the canonical genres (mostly Beatport's). Edit freely.
"""

NO_GENRE = "Sem Genero"
OTHER = "Outros"

# Folder genre -> source tags filed under it (compared after .title()).
_GROUPS = {
    "Drum & Bass": ["Drum And Bass", "Drum N Bass", "Dnb", "Jungle"],
    "Hard Groove": ["Hardgroove", "Techno-Hardgroove", "Techno - Hardgroove"],
    "Techno": ["#Deep #Industrial #Techno", "Electronica-Deep Techno", "Ambient Techno", "Acid", "Psy-Techno"],
    "Techno (Raw - Deep - Hypnotic)": ["Techno (Raw", "Raw", "Techno (Raw - Deep - Hypnotic) - Dub",
                                       "Techno ((Raw - Deep - Hypnotic)", "Dark Techno", "Deep - Hypnotic", "Hypnotic Techno"],
    "Techno (Peak Time - Driving)": ["Techno (Peak Time - Driving) - Peak Time", "Driving"],
    "Hard Techno": ["Hard Techno-Schranz", "Hardtechno", "Schranz", "Techno-Schranz", "Industrial", "Industrial Techno"],
    "Melodic House & Techno": ["Melodic House", "Melodic Techno", "Melodic House & Techno - Melodic House"],
    "House": ["Afro House", "Latin House", "Jackin House", "Jackin' House", "French House", "Disco",
              "Dark Disco", "Funky-Vocal-Disco-Club House", "Afro House - Afro Melodic", "Afro House - Afro - Latin",
              "Afro Melodic", "Amapiano"],
    "Tech House": ["Tech House - Latin Tech", "Groovy Minimal Tech House", "House Tech", "Latin Tech",
                   "Techno House", "Techno-House", "Электронная Музыка Техно-Хаус"],
    "Deep House": ["House Deep"],
    "Progressive House": ["House Progressive"],
    "Trance": ["Trance (Main Floor)", "Trance (Raw - Deep - Hypnotic)", "Psy-Trance", "Trance Modern"],
    "Electro": ["Electro (Classic - Detroit - Modern)"],
    "Indie Dance": ["Indie Dance - Dark Disco"],
    "Electronica - Downtempo": ["Electronica", "Downtempo", "Ambient - Experimental", "Psychill", "Chill"],
    "Breaks - Breakbeat - Uk Bass": ["Bass - Club"],
    "Bass House": ["Bass House Weirdo Cool"],
    "Minimal - Deep Tech": ["Minimal", "Deep Tech", "Minimal-Deep Tech", "Minimal House", "Minimal Techno",
                            "Minimal-Tech House", "Minimal - Deep Tech - Minimal House"],
    "Uk Garage": ["Uk Garage - Bassline", "Future Garage"],
    "Dance": ["Dance - Pop", "Dance-Pop", "Dance - Electro Pop", "Electro House"],
    # genres with too few tracks for their own folder
    OTHER: ["Pop", "Alternative Rock", "Klassiek", "Dub", "Hardstyle", "Pop Rock", "Tek", "Hard Dance - Hardcore - Neo Rave",
            "Dj Tools", "Dj Tools - Acapellas", "Hip-Hop-Rap", "Brazilian Funk", "Contemporary Christian", "Hard Rock", "Classical",
            "K-Pop", "Trap - Future Bass", "Funk - Soul", "Blues", "Halftime", "Pokémon"],
}
# tags that say nothing about the style: treated as "no genre" so the online lookup tries
GENERIC_CYRILLIC_GENRES = ("Электронная Музыка", "Танцевальная Музыка")
_GENERIC = ["Unknown", "Other", "Various", "Club", "Electronic", "Compilation Electronic", "Compilation Electronica",
            "Électronique", *GENERIC_CYRILLIC_GENRES]
ALIAS = {**{g: "" for g in _GENERIC}, **{s: g for g, subs in _GROUPS.items() for s in subs}}

# Source tags that are too broad or contradictory to identify a genre.
AMBIGUOUS_GENRE_TAGS = (
    "Afro Latin",
    "Dance House",
    "Dance Electronic",
    "EDM",
    "Electronic",
    "Electro Techno House",
    "Electro Techno House Dance",
    "Electro Techno House Rock Hard Rock",
    "Organic House Downtempo",
    "Tech",
    "Tribal",
)

# Preferred genre tags and the source labels they replace. Folder aliases also group distinct styles.
GENRE_TAG_SPELLINGS = {
    "Afro House": ("Afro House / Afro Melodic", "Afro House / Afro / Latin", "Afro Melodic"),
    "Ambient - Experimental": ("Ambient",),
    "Bass - Club": (),
    "Bass House": ("Bass House Weirdo Cool",),
    "Breaks - Breakbeat - UK Bass": ("Breaks", "Breakbeat", "Breakbeats", "Breaks / Breakbeat"),
    "Dance": ("Dance / Pop", "Dance & Pop", "Dance / Electro Pop"),
    "Deep House": ("House Deep",),
    "DJ Tools": ("DJ Tools / Acapellas",),
    "Drum & Bass": ("DnB", "D&B"),
    "Electro": ("Electro (Classic / Detroit / Modern)",),
    "Electro House": (),
    "Electronica - Downtempo": ("Electronica", "Downtempo", "Chill", "Chillout"),
    "French House": (),
    "Future House": (),
    "Hard Groove": ("Techno - Hardgroove",),
    "Hard Techno": ("Techno (Hard)",),
    "Hip-Hop": (),
    "House": ("House Music",),
    "Indie Dance": ("Indie Dance / Dark Disco",),
    "Jackin House": ("Jacking House",),
    "Latin House": (),
    "Melodic House & Techno": ("Melodic House", "Melodic Techno", "Melodic House & Techno / Melodic House",
                              "Melodic House & Techno / Melodic Techno", "Melodic House / Techno", "Melodic Techno / House",
                              "Melodic Techno & House"),
    "Minimal - Deep Tech": ("Minimal", "Deep Tech", "Minimal / Deep Tech / Deep Tech", "Minimal-Tech House"),
    "Minimal House": ("Minimal / Deep Tech / Minimal House",),
    "Nu Disco - Disco": ("Nu Disco", "Disco / Nu Disco"),
    "Progressive House": ("House Progressive", "Prog House"),
    "Psy-Trance": ("Psychedelic Trance",),
    "R&B": ("RnB",),
    "Schranz": ("Techno-Schranz", "Hard Techno-Schranz"),
    "Tech House": ("House Tech", "House Tech / Latin Tech", "Tech House / Latin Tech", "Latin Tech", "Groovy Minimal Tech House",
                   "Techno House", "House Techno", "Techno & House", "House & Techno", "Электронная Музыка Техно-Хаус"),
    "Techno": ("#Deep #Industrial #Techno",),
    "Techno (Peak Time - Driving)": ("Techno (Peak Time - Driving) - Peak Time", "Driving",
                                   "Techno (Peak Time / Driving) / Psy-Techno", "Techno (Peak Time / Driving, Hard)",
                                   "Techno (Peak Time / Driving / Hard)", "Techno (Peak Time)", "Peak Time", "Peak Time Techno",
                                   "Peak Time / Driving Techno", "Driving Techno"),
    "Techno (Raw - Deep - Hypnotic)": ("Techno ((Raw - Deep - Hypnotic)", "Techno (Raw / Deep / Hypnotic) / Dub",
                                    "Dark Techno", "Hypnotic Techno", "Raw", "Deep - Hypnotic", "Electronica/Deep Techno",
                                    "Raw Techno", "Deep Techno", "Techno (Deep)", "Techno (Raw / Deep / Hypnotic) / Broken",
                                    "Techno (Raw / Deep / Hypnotic) / Raw", "Techno (Raw / Deep / Hypnotic) / Deep / Hypnotic"),
    "Trap - Future Bass": (),
    "Trance": ("Trance Modern",),
    "Trance (Main Floor)": tuple(f"Trance (Main Floor) / {s} Trance" for s in ("Uplifting", "Progressive", "Tech", "Vocal", "Hard")),
    "Trance (Raw - Deep - Hypnotic)": ("Trance (Raw / Deep / Hypnotic) / Deep Trance",),
    "UK Garage": ("UK Garage / Bassline", "UKG"),
}

# Untagged files: genre from the pack/folder name they came from. Order matters: most specific first.
FOLDER_RULES = [
    (r"\btrance[\W_]+(?:raw[\W_]+deep|main[\W_]+floor)\b", "Trance"),
    (r"raw[\W_]+deep|techno_raw|\(r h\)|\(r_d_h\)", "Techno (Raw - Deep - Hypnotic)"),
    (r"melodic house|melodic h&t", "Melodic House & Techno"),
    (r"indie tech", "Indie Tech"),
    (r"\(p_d\)|peak time|driving techno", "Techno (Peak Time - Driving)"),
    (r"hard ?groove", "Hard Groove"),
    (r"hard techno", "Hard Techno"),
    (r"^techno house$|tech[ _]house", "Tech House"),  # versions up to 1.11.5 had a Techno House folder
    (r"minimal", "Minimal - Deep Tech"),
    (r"deep house", "Deep House"),
    (r"afro house|best new house|picks house", "House"),
    (r"progressive house", "Progressive House"),
    (r"dubstep", "Dubstep"),
    (r"drum ?(&|and|n) ?bass|\bdnb\b", "Drum & Bass"),
    (r"classics techno|best of techno", "Techno"),
    (r"organic house", "Organic House"),
    (r"indie dance", "Indie Dance"),
    (r"bass house", "Bass House"),
    (r"funky house", "Funky House"),
    (r"jackin'? house|latin house", "House"),
    (r"nu[ -]?disco", "Nu Disco - Disco"),
    (r"uk garage", "Uk Garage"),
    (r"psy[ -]?trance", "Trance"),
    (r"melodic techno", "Melodic House & Techno"),
    (r"(hypnotic|raw|deep) techno", "Techno (Raw - Deep - Hypnotic)"),
    (r"deep tech\b", "Minimal - Deep Tech"),
]

# Online tags (Discogs styles, MusicBrainz/Last.fm tags) -> folder. Substring match, order = priority on ties.
ONLINE_RULES = [
    ("hardgroove", "Hard Groove"), ("hard groove", "Hard Groove"),
    ("hard techno", "Hard Techno"), ("industrial techno", "Hard Techno"), ("schranz", "Hard Techno"),
    ("hypnotic", "Techno (Raw - Deep - Hypnotic)"), ("dub techno", "Techno (Raw - Deep - Hypnotic)"),
    ("deep techno", "Techno (Raw - Deep - Hypnotic)"), ("raw techno", "Techno (Raw - Deep - Hypnotic)"),
    ("peak time", "Techno (Peak Time - Driving)"), ("driving", "Techno (Peak Time - Driving)"),
    ("melodic techno", "Melodic House & Techno"), ("melodic house", "Melodic House & Techno"),
    ("techno house", "Tech House"), ("tech house", "Tech House"),
    ("minimal", "Minimal - Deep Tech"), ("microhouse", "Minimal - Deep Tech"),
    ("progressive house", "Progressive House"), ("trance", "Trance"),
    ("organic house", "Organic House"), ("indie dance", "Indie Dance"), ("nu disco", "Nu Disco - Disco"),
    ("indie tech", "Indie Tech"), ("breakbeat", "Breaks - Breakbeat - Uk Bass"), ("breaks", "Breaks - Breakbeat - Uk Bass"),
    ("drum and bass", "Drum & Bass"), ("drum & bass", "Drum & Bass"), ("drum n bass", "Drum & Bass"), ("jungle", "Drum & Bass"),
    ("downtempo", "Electronica - Downtempo"), ("ambient", "Electronica - Downtempo"),
    ("deep house", "Deep House"), ("bass house", "Bass House"),
    ("uk garage", "Uk Garage"), ("bassline", "Uk Garage"), ("dubstep", "Dubstep"), ("riddim", "Dubstep"),
    ("electro house", "Dance"), ("electro", "Electro"), ("acid house", "House"), ("acid", "Techno"), ("techno", "Techno"),
    ("house", "House"), ("disco", "House"), ("dance", "Dance"), ("edm", "Dance"),
]

# Parent folders, so the library root is not a wall of 30 folders. Genres not listed stay at the root.
FAMILIES = {
    "House": ["House", "Tech House", "Deep House", "Progressive House", "Organic House", "Funky House",
              "Bass House", "Nu Disco - Disco", "Minimal - Deep Tech"],
    "Techno": ["Techno", "Techno (Peak Time - Driving)", "Techno (Raw - Deep - Hypnotic)", "Hard Techno", "Hard Groove"],
    "Melodic & Indie": ["Melodic House & Techno", "Indie Dance", "Indie Tech"],
    "Bass & Breaks": ["Drum & Bass", "Dubstep", "Breaks - Breakbeat - Uk Bass", "Uk Garage"],
    "Dance & Mainstage": ["Dance", "Mainstage", "Electro", "Trance"],
}
FAMILY_OF = {g: fam for fam, subs in FAMILIES.items() for g in subs}

# NO_GENRE / OTHER above are internal ids. On disk they get a name in the language chosen on first use
# (fixed afterwards, so switching the UI language never renames folders).
BPM_LIMITS = [115, 122, 128, 135, 999]  # upper bound, exclusive
FOLDER_NAMES = {
    "pt": {NO_GENRE: "Sem Genero", OTHER: "Outros",
           "bpm": ["BPM menos de 115", "BPM 115-122", "BPM 122-128", "BPM 128-135", "BPM 135+"], "bpm_unknown": "BPM desconhecido"},
    "en": {NO_GENRE: "No Genre", OTHER: "Other",
           "bpm": ["BPM under 115", "BPM 115-122", "BPM 122-128", "BPM 128-135", "BPM 135+"], "bpm_unknown": "BPM unknown"},
}

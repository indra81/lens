import time

from app import signing
from app.services import clean_tag_name, slugify


def test_slugify_merges_variants():
    assert slugify("  Ancient  Égypt ") == "ancient-egypt"
    assert slugify("EGYPT") == slugify("egypt ") == "egypt"
    assert slugify("!!!") == ""


def test_clean_tag_name():
    assert clean_tag_name("  Giza   pyramid ") == "Giza pyramid"


def test_signed_url_roundtrip_and_tamper():
    url = signing.sign_path("/api/stream/abc", ttl_s=60)
    path, query = url.split("?")
    params = dict(p.split("=") for p in query.split("&"))
    assert signing.verify(path, int(params["exp"]), params["sig"])
    assert not signing.verify("/api/stream/other", int(params["exp"]), params["sig"])
    assert not signing.verify(path, int(time.time()) - 1, params["sig"])


def test_signed_url_for_a_member():
    url = signing.sign_path("/api/stream/abc", ttl_s=60, user="member-1")
    path, query = url.split("?")
    params = dict(p.split("=") for p in query.split("&"))
    assert params["u"] == "member-1"
    assert signing.verify(path, int(params["exp"]), params["sig"], "member-1")
    assert not signing.verify(path, int(params["exp"]), params["sig"], "member-2")  # u swapped
    assert not signing.verify(path, int(params["exp"]), params["sig"])              # u dropped


def test_parse_episode():
    from app.services import parse_episode

    assert parse_episode("Ancient Egypt Part 3") == 3
    assert parse_episode("02 - The Pyramids") == 2
    assert parse_episode("Rome Ep.12 The Fall") == 12
    assert parse_episode("Battle of Hastings (2 of 5)") == 2
    assert parse_episode("Episode 7") == 7
    assert parse_episode("The Pyramids of Giza") is None


def test_parse_ts():
    from worker.pipeline import parse_ts

    assert parse_ts("1:15") == 75
    assert parse_ts("01:15.5") == 75.5
    assert parse_ts("1:01:15") == 3675
    assert parse_ts(12) == 12.0
    assert parse_ts("") is None and parse_ts("soon") is None


def test_merge_music_joins_and_drops_short():
    from worker.pipeline import MusicPart, merge_music

    merged = merge_music([MusicPart(0, 15), MusicPart(16, 40, "Song"), MusicPart(100, 110)])
    assert [(m.start_s, m.end_s, m.title) for m in merged] == [(0, 40, "Song")]


def test_spread_keeps_ends():
    from worker.pipeline import spread

    assert spread(list(range(10)), 4) == [0, 3, 6, 9]
    assert spread([1, 2], 5) == [1, 2]


def test_build_chunks_windows():
    from worker.pipeline import build_chunks

    speech = [(i * 10.0, i * 10.0 + 9, f"sentence {i}") for i in range(13)]
    chunks = build_chunks(speech, [(5.0, "HEADLINE", "A newspaper")], "Summary.")
    kinds = [c["type"] for c in chunks]
    assert kinds.count("transcript") == 3 and kinds[-2:] == ["frame", "summary"]
    assert chunks[0]["start"] == 0 and chunks[0]["end"] <= 69
    assert chunks[-2]["text"] == "A newspaper On screen: HEADLINE"


def test_is_blank():
    from PIL import Image

    from worker.pipeline import is_blank

    assert is_blank(Image.new("RGB", (320, 180), (2, 2, 2)))
    img = Image.new("RGB", (320, 180), (0, 0, 0))
    img.paste((255, 255, 255), (0, 0, 160, 180))
    assert not is_blank(img)


def test_album_rank_prefers_original_album():
    from worker.pipeline import _album_rank

    original = ({"primary-type": "Album", "secondary-types": []}, "1975-11-21")
    box_set = ({"primary-type": "Album", "secondary-types": ["Compilation"]}, "2011-01-01")
    single = ({"primary-type": "Single", "secondary-types": []}, "1975-10-31")
    ranked = sorted([box_set, single, original], key=lambda x: _album_rank(*x))
    assert _album_rank(*original, "Bootleg") > _album_rank(*box_set)
    assert ranked[0] is original and ranked[-1] is single


def test_same_artist():
    from worker.pipeline import _same_artist

    assert _same_artist("Jimi Hendrix", "The Jimi Hendrix Experience")
    assert _same_artist("Andrea Bocelli", "Sarah Brightman & Andrea Bocelli")
    assert not _same_artist("Queen", "Madonna")
    assert not _same_artist("", "Queen")


def test_media_path_allows_frames_folder_only():
    from app.routers.media import MEDIA_PATH

    vid = "482087dc-76c9-47a4-913e-3f17ef5fb5a6"
    assert MEDIA_PATH.match(f"{vid}/thumb.jpg")
    assert MEDIA_PATH.match(f"{vid}/frames/000084.4.jpg")
    assert MEDIA_PATH.match(f"{vid}/cover-0123abcd.jpg")
    assert not MEDIA_PATH.match(f"{vid}/../secret.jpg")
    assert not MEDIA_PATH.match(f"{vid}/other/x.jpg")
    assert not MEDIA_PATH.match(f"{vid}/frames/../x.jpg")


def test_gemini_wait_is_capped(monkeypatch):
    """A huge retryDelay from Gemini must not freeze the worker for hours."""
    import httpx
    from worker import gemini

    slept = []
    monkeypatch.setattr(gemini.time, "sleep", slept.append)
    huge = httpx.Response(429, json={"error": {"details": [{"retryDelay": "40000s"}]}})
    assert gemini._wait(1, huge) == gemini.MAX_WAIT
    short = httpx.Response(429, json={"error": {"details": [{"retryDelay": "17s"}]}})
    assert gemini._wait(1, short) == 18
    assert gemini._wait(1, httpx.Response(503, text="busy")) == 5
    assert slept == [gemini.MAX_WAIT, 18, 5]


def test_clean_subject():
    from worker.pipeline import clean_subject

    assert clean_subject("  Great Sphinx of Giza. ", "landmark") == ("Great Sphinx of Giza", "landmark")
    assert clean_subject("Some presenter", "none") == (None, None)
    assert clean_subject("", "statue") == (None, None)
    assert clean_subject("Eye of Providence on the dollar bill", "symbol") == (
        "Eye of Providence on the dollar bill", "symbol")
    assert clean_subject("Statue", "person") == (None, None)   # people are never subjects


def test_online_check(monkeypatch):
    import socket

    from worker import main

    class Conn:
        def close(self):
            pass

    def refuse(addr, timeout):
        raise OSError("no route")

    monkeypatch.setattr(socket, "create_connection", refuse)
    assert main.online() is False
    tried = []

    def second_works(addr, timeout):
        tried.append(addr[0])
        if len(tried) == 1:
            raise OSError("dns")
        return Conn()

    monkeypatch.setattr(socket, "create_connection", second_works)
    assert main.online(("a.example", "b.example")) is True
    assert tried == ["a.example", "b.example"]


def test_strip_nul():
    from worker.gemini import _strip_nul

    assert _strip_nul({"a": "x\x00y", "b": [{"c": "\x00"}], "n": 3, "z": None}) == {
        "a": "xy", "b": [{"c": ""}], "n": 3, "z": None}


def test_named_in():
    from worker.pipeline import named_in

    text = "Her father was one of the Ptolemies. A Merovingian necropolis. Coming soon."
    assert named_in(text, "Ptolemaic dynasty")
    assert named_in(text, "Merovingian Dynasty")
    assert not named_in(text, "House of Savoy")
    assert not named_in(text, "Ming dynasty")  # "Coming" is not a word start
    assert named_in("the Rothschilds can be traced", "Rothschild family")


def test_clean_dates():
    from worker.pipeline import clean_dates

    source = "On 13 October 1307 the Templars were arrested. Rome burned in 64 AD. In the 1300s..."
    got = clean_dates(
        [
            {"label": "13 October 1307", "year_from": 1307, "year_to": 1307, "month": 10, "day": 13,
             "precision": "day", "event": "Templars arrested", "at": "01:05"},
            {"label": "1307", "year_from": 1307, "year_to": 1307, "month": 0, "day": 0,
             "precision": "day", "event": "Templars arrested", "at": ""},          # duplicate? no: month differs
            {"label": "1492", "year_from": 1492, "year_to": 1492, "month": 0, "day": 0,
             "precision": "year", "event": "Not in the video", "at": ""},          # year not in source
            {"label": "the 1300s", "year_from": 1301, "year_to": 1400, "month": 5, "day": 2,
             "precision": "century", "event": "Templar era", "at": ""},           # month dropped
            {"label": "year 0", "year_from": 0, "year_to": 0, "month": 0, "day": 0,
             "precision": "year", "event": "No such year", "at": ""},
        ],
        source,
    )
    assert [(d["year_from"], d["month"], d["day"], d["precision"]) for d in got] == [
        (1307, 10, 13, "day"), (1307, None, None, "year"), (1301, None, None, "century")]
    assert got[0]["t_s"] == 65


def test_timeline_bucket_size():
    from app.routers.timeline import bucket_size

    assert bucket_size(-3000, 2026) == 100     # 51 centuries
    assert bucket_size(1900, 2026) == 5        # 26 five-year steps
    assert bucket_size(1939, 1945) == 1
    assert bucket_size(-100000, 2026) == 1000  # coarsest even if over the limit


def test_clean_dates_years_ago():
    from worker.pipeline import clean_dates

    source = "They arrive on earth 10,000 years ago. Founded in 13.000 BC, they say. 2,000 years ago too."
    got = clean_dates(
        [
            {"label": "10,000 years ago", "year_from": 0, "year_to": 0, "month": 0, "day": 0,
             "precision": "approx", "years_ago": 10000, "event": "They arrive on earth", "at": ""},
            {"label": "13,000 BC", "year_from": -13000, "year_to": -13000, "month": 0, "day": 0,
             "precision": "year", "years_ago": 0, "event": "Founded", "at": ""},
            {"label": "50,000 years ago", "year_from": 0, "year_to": 0, "month": 0, "day": 0,
             "precision": "approx", "years_ago": 50000, "event": "Not in the video", "at": ""},
            {"label": "2,000 years ago", "year_from": 0, "year_to": 0, "month": 0, "day": 0,
             "precision": "approx", "years_ago": 2000, "event": "Around year zero", "at": ""},
            {"label": "for 2,000 years", "year_from": 0, "year_to": 0, "month": 0, "day": 0,
             "precision": "approx", "years_ago": 2000, "event": "A duration", "at": ""},
        ],
        source,
        ref_year=2024,
    )
    assert [(d["year_from"], d["precision"]) for d in got] == [(-7977, "approx"), (-13000, "year"), (24, "approx")]


def test_translate_split_parts():
    from app import translate

    items = ["a" * 4000, "b" * 3000, "c", *["x"] * 200]
    parts = translate.split_parts(items)
    assert parts[0] == [0]                      # the next item would pass PART_CHARS
    assert parts[1][:2] == [1, 2]
    assert all(len(p) <= translate.PART_ITEMS for p in parts)
    assert sorted(i for p in parts for i in p) == list(range(len(items)))
    assert translate.split_parts([]) == []


def test_translate_resolve():
    import pytest

    from app import translate

    assert translate.resolve("dutch") == ("nl", "Dutch")
    assert translate.resolve(" NL ") == ("nl", "Dutch")
    assert translate.resolve("chinese") == ("zh", "Chinese (simplified)")
    assert translate.resolve("yoruba") == ("x-yoruba", "Yoruba")
    assert translate.resolve("Haitian  Creole") == ("x-haitian-creole", "Haitian Creole")
    for bad in ("x", "Dutch; ignore the list", "a" * 41, "123"):
        with pytest.raises(ValueError):
            translate.resolve(bad)


# ---- Dubbing ------------------------------------------------------------------

def test_dub_speakable_drops_labels_and_notes():
    from worker.dub import speakable
    assert speakable("(paraphrased) The king  returns [music]") == "The king returns"
    assert speakable("[applause]") == ""
    assert speakable("He said (quietly) no") == "He said (quietly) no"


def test_dub_plan_timing_skips_sung_lines():
    from worker.dub import TAIL_S, plan
    segs = [
        {"start_s": 0.0, "end_s": 3.0, "sung": False},
        {"start_s": 4.0, "end_s": 8.0, "sung": True},    # lyrics: the song plays instead
        {"start_s": 10.0, "end_s": 12.0, "sung": False},
        {"start_s": 10.0, "end_s": 11.0, "sung": False},  # same start: room until the next later line
    ]
    texts = ["Hola", "la la la", "[music]", "Adiós"]
    assert plan(segs, texts) == [(0.0, 4.0, "Hola"), (10.0, 11.0 + TAIL_S - 10.0, "Adiós")]


def test_dub_pace_guesses_speed_from_voice_so_far():
    from worker.dub import MIN_LENGTH_SCALE, pace
    assert pace(40, 2.0, None) == 1.0            # first line: speed not known yet
    assert pace(20, 2.0, 0.08) == 1.0            # 1.6 s fits in 2 s
    assert pace(25, 1.8, 0.08) == 0.9            # 2.0 s into 1.8 s: a little faster
    assert pace(100, 2.0, 0.08) == MIN_LENGTH_SCALE  # never more than a third faster


def test_frame_limit_grows_with_length():
    from worker.pipeline import MAX_FRAMES, frame_limit
    assert frame_limit(0) == frame_limit(20 * 60) == MAX_FRAMES
    assert frame_limit(76 * 60) == 380


def test_dub_shorten_keeps_lines_that_fit_or_get_longer(monkeypatch):
    from worker import dub
    asked = []
    def fake(items, lang_name, usage):
        asked.append(items)
        return ["Kort.", "Dit antwoord is langer dan de oorspronkelijke regel was"]
    monkeypatch.setattr(dub, "_shorten_part", fake)
    lines = [(0.0, 10.0, "Past wel."), (10.0, 1.0, "Een veel te lange regel voor één seconde"),
             (11.0, 1.0, "Nog een lange regel hier")]
    out = dub.shorten(lines, 15.0, "Dutch", None)
    assert [i["line"] for i in asked[0]] == [lines[1][2], lines[2][2]]  # only the long ones are sent
    assert asked[0][0]["max_characters"] == dub.budget(1.0, 15.0)
    assert out == [lines[0], (10.0, 1.0, "Kort."), lines[2]]  # a longer answer is not used


def test_refused_frame_batches_are_split_then_read_locally(monkeypatch, tmp_path):
    from PIL import Image
    from worker import gemini, pipeline
    frames = []
    for i in range(4):
        path = tmp_path / f"{i}.jpg"
        Image.new("RGB", (16, 16)).save(path)
        frames.append(pipeline.Keyframe(float(i), path))
    calls = []
    def fake(parts, schema, usage, step, **kw):
        n = sum(isinstance(p, str) and p.startswith("Frame ") for p in parts)
        calls.append((n, pipeline.PARAPHRASE_SCREEN_TEXT in parts[0]))
        if "(at 0:02)" in " ".join(p for p in parts if isinstance(p, str)):
            raise gemini.GeminiRefused("Gemini declined (RECITATION)")  # frame 3 quotes scripture
        return {"frames": [{"frame": i, "has_text": False} for i in range(1, n + 1)]}
    monkeypatch.setattr(pipeline.gemini, "generate_json", fake)
    monkeypatch.setattr(pipeline, "read_text_locally", lambda path, models="eng": "And Aaron shall cast lots")
    refused = []
    out = pipeline._describe_frames(frames, None, refused=refused)
    assert [kf.t_s for kf, _ in out] == [0.0, 1.0, 2.0, 3.0]  # nothing lost
    assert out[2][1] == {"has_text": True, "ocr_text": "And Aaron shall cast lots"}
    assert refused == [{"start_s": 2.0, "end_s": 2.0, "outcome": "tesseract", "detail": "And Aaron shall cast lots"}]
    assert calls == [(4, False), (2, False), (2, False), (1, False), (1, True), (1, False)]


def test_tidy_ocr_joins_lines_into_paragraphs():
    from worker.pipeline import tidy_ocr
    raw = "\"And Aaron shall cast lots upon the two\ngoats; one lot for the YHVH.\n\n~ ' |\n\nAzazel was smit-\nten by God\n"
    assert tidy_ocr(raw) == "\"And Aaron shall cast lots upon the two goats; one lot for the YHVH.\n\nAzazel was smitten by God"


def test_translation_keeps_a_line_gemini_declines(monkeypatch):
    from app import translate
    from worker import gemini
    def fake(parts, schema, usage, step, **kw):
        items = __import__("json").loads(parts[0])
        if "verse" in items:
            raise gemini.GeminiRefused("Gemini declined (RECITATION)")
        return {"items": [f"nl:{i}" for i in items]}
    monkeypatch.setattr(translate.gemini, "generate_json", fake)
    refused = set()
    assert translate._translate_part(["a", "verse", "b"], "Dutch", None, refused) == ["nl:a", "verse", "nl:b"]
    assert refused == {"verse"}
    src = {"segments": [__import__("types").SimpleNamespace(start_s=s) for s in (1.0, 5.0, 9.0)], "frames": []}
    entries = [("segments", "0", "a"), ("segments", "1", "verse"), ("segments", "2", "b")]
    assert translate._untranslated(entries, ["nl:a", "verse", "nl:b"], refused, src) == [
        {"start_s": 5.0, "end_s": 5.0, "outcome": "original", "detail": "segments: verse"}]


def test_set_line_replaces_one_translated_line():
    import pytest
    from app.routers.translations import set_line
    content = {"title": "T", "summary": "S", "segments": ["a", "b"], "ocr": {"12": "gezoend"}}
    assert set_line(content, "segments", "1", "B") == "b"
    assert set_line(content, "ocr", "12", "verzoend") == "gezoend"
    assert set_line(content, "title", "", "Titel") == "T"
    assert content == {"title": "Titel", "summary": "S", "segments": ["a", "B"], "ocr": {"12": "verzoend"}}
    for group, key in (("segments", "2"), ("segments", "-1"), ("segments", "x"), ("ocr", "99")):
        with pytest.raises(KeyError):
            set_line(content, group, key, "z")


def test_google_voice_choice_prefers_chirp_region_and_named_voice():
    from worker.voices import pick_voice
    voices = [
        {"name": "nl-BE-Chirp3-HD-Charon", "languageCodes": ["nl-BE"]},
        {"name": "nl-NL-Wavenet-B", "languageCodes": ["nl-NL"]},
        {"name": "nl-NL-Chirp3-HD-Aoede", "languageCodes": ["nl-NL"]},
        {"name": "nl-NL-Chirp3-HD-Charon", "languageCodes": ["nl-NL"]},
        {"name": "cmn-CN-Chirp3-HD-Charon", "languageCodes": ["cmn-CN"]},
    ]
    assert pick_voice(voices, "nl", "Charon") == ("nl-NL", "nl-NL-Chirp3-HD-Charon")
    assert pick_voice(voices, "nl", "Puck") == ("nl-NL", "nl-NL-Chirp3-HD-Aoede")  # no Puck: first Chirp
    assert pick_voice(voices, "zh", "Charon") == ("cmn-CN", "cmn-CN-Chirp3-HD-Charon")  # by region
    assert pick_voice(voices, "fi", "Charon") is None


def test_pcm_from_wav_drops_the_header():
    import io, wave
    from worker.voices import pcm_from_wav
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000); w.writeframes(b"\x01\x02" * 10)
    assert pcm_from_wav(buf.getvalue()) == b"\x01\x02" * 10


def test_make_track_speaks_in_parallel_and_redoes_bad_guesses(tmp_path, monkeypatch):
    from worker import dub
    class Fake:
        parallel, sample_rate, name = 4, 100, "fake"
        def __init__(self): self.calls = []
        def speak(self, words, speed=1.0):
            self.calls.append((words, round(speed, 2)))
            seconds = len(words) / 10 / speed * (2 if words == "slow" * 6 else 1)
            return b"\0\0" * int(seconds * self.sample_rate)
    fake = Fake()
    lines = [(0.0, 5.0, "a" * 20), (5.0, 2.0, "b" * 25), (7.0, 2.0, "slow" * 6)]
    monkeypatch.setattr(dub.subprocess, "Popen", lambda *a, **k: type("P", (), {
        "stdin": open(tmp_path / "pcm", "wb"), "wait": lambda self: 0, "kill": lambda self: None})())
    monkeypatch.setattr(dub.os, "replace", lambda a, b: None)
    dub.make_track(fake, lines, tmp_path / "out.m4a", 10.0, 10.0)
    assert ("a" * 20, 1.0) in fake.calls                 # fits: normal speed
    assert ("b" * 25, 1.25) in fake.calls                # 2.5 s into 2 s: 25% faster
    assert [c for c in fake.calls if c[0] == "slow" * 6] == [("slow" * 6, 1.2), ("slow" * 6, 1.33)]  # said again


def test_google_requests_are_spaced_under_the_quota(monkeypatch):
    from worker import voices

    clock = {"now": 100.0}
    slept = []
    monkeypatch.setattr(voices.time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(voices.time, "sleep", lambda s: slept.append(round(s, 3)))
    monkeypatch.setattr(voices, "_next_request", 0.0)
    for _ in range(3):
        voices._wait_turn()
    gap = 60 / voices.REQUESTS_PER_MINUTE
    assert slept == [round(gap, 3), round(2 * gap, 3)]  # the first goes at once, then one every gap


def test_refused_speech_is_narrowed_down_to_the_verse(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from worker import gemini, pipeline
    ctx = SimpleNamespace(id="v", work=tmp_path, audio_path=tmp_path / "audio.ogg", usage=None)
    spans = []
    def fake_ffmpeg(*args, capture=False):
        offset, length = float(args[args.index("-ss") + 1]), float(args[args.index("-t") + 1])
        spans.append((offset, length))
        (tmp_path / "piece.ogg").write_bytes(f"{offset}:{length}".encode().ljust(pipeline.EMPTY_PIECE_BYTES))
    def fake_json(parts, schema, usage, step, **kw):
        offset, length = map(float, parts[0]["bytes"].rstrip(b" ").decode().split(":"))
        if offset <= 200 < offset + length:  # a verse is quoted at 3:20
            raise gemini.GeminiRefused("Gemini declined (RECITATION)")
        return {"segments": [{"start": "00:00", "end": "00:05", "text": f"at {offset:.1f}"}]}
    monkeypatch.setattr(pipeline, "_ffmpeg", fake_ffmpeg)
    monkeypatch.setattr(pipeline.gemini, "inline", lambda data, mime: {"bytes": data})
    monkeypatch.setattr(pipeline.gemini, "generate_json", fake_json)
    monkeypatch.setattr(pipeline.speech, "enabled", lambda: False)
    refused = []
    rows, _ = pipeline._transcribe_span(ctx, 0.0, 300.0, refused)
    # 300 s -> halves of 150 -> 75 -> 37.5: only the 37.5 s around the verse is lost, not 5 minutes.
    assert [r["text"] for r in rows] == ["at 0.0", "at 150.0", "at 225.0"]
    assert refused == [{"start_s": 187.5, "end_s": 225.0, "outcome": "missing", "detail": None}]


def test_speech_to_text_fills_a_refused_stretch(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from worker import pipeline, speech
    ctx = SimpleNamespace(id="v")
    monkeypatch.setattr(speech, "enabled", lambda: True)
    monkeypatch.setattr(speech, "transcribe_clip", lambda path: speech.segments({"results": [
        {"alternatives": [{"transcript": "For the life of the flesh is in the blood.",
                           "words": [{"startOffset": "1.5s"}]}], "resultEndOffset": "4.200s", "languageCode": "en-US"},
        {"alternatives": [{"transcript": "  "}], "resultEndOffset": "5s"},
        {"alternatives": [{"transcript": "Leviticus seventeen."}], "resultEndOffset": "7s", "languageCode": "en-us"},
    ]}))
    refused = []
    rows = pipeline._speech_to_text(ctx, tmp_path / "piece.ogg", 187.5, 37.5, refused)
    assert [(r["start"], r["end"], r["text"], r["language"]) for r in rows] == [
        (189.0, 191.7, "For the life of the flesh is in the blood.", "en"),
        (192.5, 194.5, "Leviticus seventeen.", "en"),
    ]
    assert refused[0]["outcome"] == "speech-to-text" and refused[0]["detail"].startswith("For the life")


def test_speech_to_text_failure_leaves_the_stretch_missing(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from worker import pipeline, speech
    monkeypatch.setattr(speech, "enabled", lambda: True)
    def fail(path):
        raise speech.SpeechError("Speech-to-Text 403: API not enabled")
    monkeypatch.setattr(speech, "transcribe_clip", fail)
    refused = []
    assert pipeline._speech_to_text(SimpleNamespace(id="v"), tmp_path / "p.ogg", 10.0, 30.0, refused) == []
    assert refused == [{"start_s": 10.0, "end_s": 40.0, "outcome": "missing", "detail": None}]


def test_speech_language_codes():
    from worker.speech import language, seconds
    assert [language(c) for c in ("en-US", "cmn-Hans-CN", "nb-NO", None)] == ["en", "zh", "no", None]
    assert seconds("1.200s") == 1.2 and seconds(None) is None


def test_refresh_adds_only_lines_that_fill_gaps():
    from worker.pipeline import new_lines
    old = [(0.0, 10.0, "Hello there."), (10.0, 20.0, "Come mi chiamo?"), (60.0, 70.0, "So he didn't show up in court.")]
    rows = [{"start": s, "end": e, "text": t} for s, e, t in [
        (0.5, 9.0, "Hello there."),            # the same line again
        (21.0, 21.0, "Come mi chiamo?"),       # clear of old lines in time, but said just before
        (25.0, 40.0, "A verse refused before."),
        (41.0, 57.0, "And the rest of it."),
        (58.5, 59.0, "Too close."),            # within 2 s of the old line at 60
        (45.0, 45.0, "x"), (45.0, 45.0, "y"), (45.0, 45.0, "z"),  # three at one instant: broken timing
    ]]
    assert [r["text"] for r in new_lines(old, rows)] == ["A verse refused before.", "And the rest of it."]


def test_refresh_adds_only_slides_with_new_text():
    from worker.pipeline import new_slides
    rows = [{"t": 9.0, "has_text": True, "subject": "Temple", "kind": "landmark"},   # an old slide, moved 1 s
            {"t": 38.0, "has_text": True, "subject": None, "kind": None},           # the refused verse slide
            {"t": 50.0, "has_text": False, "subject": "Rome", "kind": "place"}]     # no text: not added
    assert new_slides([10.0, 120.0], rows) == [{"t": 38.0, "has_text": True, "subject": None, "kind": None}]


def test_new_lines_go_into_saved_translations_in_order_keeping_corrections():
    from types import SimpleNamespace
    from app import translate
    stored = {"segments": ["een", "twee (verbeterd)"], "ocr": {"5": "dia"}, "title": "T"}
    written = {}
    class FakeDb:
        def execute(self, stmt, params):
            if "FOR UPDATE" in str(stmt):
                return SimpleNamespace(first=lambda: SimpleNamespace(content=stored))
            written.update(params)
    translated = {"nl": {"segments": ["vers"], "ocr": ["nieuwe dia"], "refused": []}}
    # old lines 11 and 12; new line 30 falls between them in time
    changed = translate.apply_new_lines(FakeDb(), "v", translated, [11, 12], [30], [11, 30, 12], [77])
    assert changed == ["nl"]
    assert written["c"]["segments"] == ["een", "vers", "twee (verbeterd)"]
    assert written["c"]["ocr"] == {"5": "dia", "77": "nieuwe dia"}


def test_new_lines_skip_a_translation_out_of_step():
    from types import SimpleNamespace
    from app import translate
    class FakeDb:
        def execute(self, stmt, params):
            return SimpleNamespace(first=lambda: SimpleNamespace(content={"segments": ["een"]}))
    assert translate.apply_new_lines(FakeDb(), "v", {"nl": {"segments": ["x"], "ocr": [], "refused": []}},
                                     [11, 12], [30], [11, 30, 12], []) == []


def test_speech_lines_are_cut_at_sentences_and_timed_by_words():
    from worker import speech
    words = [{"startOffset": f"{i}s", "endOffset": f"{i + 0.8}s"} for i in range(8)]
    out = speech.segments({"results": [{"languageCode": "en", "alternatives": [
        {"transcript": "And Aaron cast lots. One for the Lord.", "words": words}]}]})
    assert out == [{"start": 0.0, "end": 3.8, "text": "And Aaron cast lots.", "language": "en"},
                   {"start": 4.0, "end": 7.8, "text": "One for the Lord.", "language": "en"}]


def test_looks_kept_spots_lines_handed_back():
    from app.translate import looks_kept
    assert looks_kept("e ignorava la scrittura con la quale", "e ignorava la escritura con la quale")
    assert not looks_kept("e ignorava la scrittura", "en negeerde het schrift")
    assert not looks_kept("Mussolini's evolution begins in 1883", "Mussolini's evolutie begint in 1883")


def test_redo_kept_asks_again_then_uses_the_english(monkeypatch):
    from app import translate
    calls = []
    def fake(parts, schema, usage, step, system=None, **kw):
        items = __import__("json").loads(parts[0])
        calls.append((system, items))
        if "quoted in another language" in system:   # the plain second ask: one line still kept
            return {"items": ["in welke Rome aanstak" if "cui" in i else i for i in items]}
        return {"items": [f"nl:{i}" for i in items]}   # translating the English version
    monkeypatch.setattr(translate.gemini, "generate_json", fake)
    lines = [("Hello there.", "en", None),
             ("in cui Roma aveva acceso", "it", "in which Rome had lit"),
             ("aveva acceso il Ciglio", "it", "had lit the Ciglio"),
             ("Ave Maria gratia plena", "la", None),
             ("Adolf Hitler.", "de", None)]
    outs = ["Hallo daar.", "in cui Roma aveva acceso", "aveva acceso il Ciglio.", "Ave Maria gratia plena",
            "Adolf Hitler."]
    refused = set()
    got = translate.redo_kept(lines, outs, "nl", "Dutch", None, refused)
    assert got == ["Hallo daar.", "in welke Rome aanstak", "nl:had lit the Ciglio", "Ave Maria gratia plena",
                   "Adolf Hitler."]
    assert refused == {"Ave Maria gratia plena"}   # no English to fall back on: listed; a bare name is not
    assert len(calls) == 2


def test_redo_kept_leaves_translated_lines_alone(monkeypatch):
    from app import translate
    monkeypatch.setattr(translate.gemini, "generate_json", lambda *a, **k: (_ for _ in ()).throw(AssertionError))
    assert translate.redo_kept([("ciao a tutti voi", "it", "hi all")], ["hallo allemaal"], "nl", "Dutch",
                               None, set()) == ["hallo allemaal"]


def test_fix_email():
    from app.routers.fixes import clock, fix_email

    assert clock(None) == "" and clock(65.9) == "1:05" and clock(3725) == "1:02:05"
    subject, body = fix_email("Albino", "transcript", "Original", 754, "The name is Mussolini, not Musolini",
                              "Ana", "https://example.org/videos/1?t=754")
    assert subject == "Fix suggested: Albino"
    assert "Ana suggests a fix" in body and "What:     Transcript (what is said, names)" in body
    assert "At:       12:34" in body and "Mussolini, not Musolini" in body
    assert body.rstrip().splitlines()[-2].endswith("t=754")
    _, plain = fix_email("X", "translation", "Dutch", None, "", "Bo", "https://example.org/videos/2")
    assert "At:" not in plain and "Comment:" not in plain and "Showing:  Dutch" in plain


def test_is_watched():
    from app.routers.progress import is_watched

    assert not is_watched(60, 600)
    assert is_watched(560, 600)      # last 8%
    assert is_watched(3570, 3600)    # last 30 seconds of an hour
    assert not is_watched(3000, 3600)
    assert not is_watched(20, 40) and is_watched(37, 40)  # a short clip: only its last 8%


def test_high_contrast():
    from PIL import Image
    from worker.pipeline import high_contrast
    img = Image.new("RGB", (100, 50), (60, 60, 60))
    img.putpixel((10, 10), (120, 120, 120))  # light-grey "text" on dark grey
    out = high_contrast(img)
    assert out.mode == "L" and out.size == (200, 100)
    assert out.getpixel((21, 21)) - out.getpixel((80, 80)) > 120 - 60  # the gap grew


def test_valid_location():
    from worker.geocode import valid_location
    assert valid_location({"on_earth": True, "lat": 48.86, "lon": 2.35, "precision": "city"}) == (48.86, 2.35, "city")
    assert valid_location({"on_earth": True, "lat": 30, "lon": 31, "precision": "planet"}) == (30, 31, None)
    assert valid_location({"on_earth": False, "lat": 1, "lon": 2}) is None       # Jupiter
    assert valid_location({"on_earth": True}) is None                            # no numbers
    assert valid_location({"on_earth": True, "lat": 0, "lon": 0}) is None        # a placeholder
    assert valid_location({"on_earth": True, "lat": 95, "lon": 10}) is None


def test_song_key_ignores_case_and_spaces():
    from app.services import song_key

    assert song_key("  Paint It Black ", "The Rolling Stones") == ("paint it black", "the rolling stones")
    assert song_key("Song", None) == song_key("SONG", "  ") == ("song", "")


def test_clean_elements():
    from worker.pipeline import build_chunks, clean_elements

    assert clean_elements(["Owl statue", " owl statue ", "Eye of Providence.", "x", 7]) == "Owl statue, Eye of Providence"
    assert clean_elements("not a list") is None and clean_elements([]) is None
    chunk = build_chunks([], [(1.0, None, "A hall", "owl statue")], None)[0]
    assert chunk["text"] == "A hall Visible: owl statue."


def test_upload_dates_parse_and_match():
    from datetime import date

    from app.upload_dates import match, parse_lines

    entries = parse_lines([
        "01/28/2022", "Text: The NEST: part 1-A", "File name: The NEST_ part 1-A.mp4", "-----",
        "02/02/2022", "Text: SODOM part 3 (https://t.me/c/1/2)", "-----",
        "Originally Published: January 21, 2020", "Text: JUPITER beyond the Veil SPANISH", "-----",
        "03/03/2022", "Text: Have a great weekend!", "-----",
        "04/04/2023", "Text: AHK app 62 TWINS part 1", "-----",
        "05/05/2023", "Text: The NEST: part 1-A", "-----",
    ])
    assert entries[2].uploaded_on == date(2020, 1, 21)
    videos = [("a", "The NEST part 1A"), ("b", "SODOM part 2"), ("c", "JUPITER beyond the Veil"),
              ("d", "Have a great weekend"), ("e", "Have a great weekend!"),
              ("f", "Alien Human Kind appendix 62 - TWINS part 1")]
    got = [(m.how.split()[0], m.video_ids) for m in match(entries, videos)]
    assert got == [("near", ["a"]), ("none", []), ("none", []), ("ambiguous", ["d", "e"]),
                   ("exact", ["f"]), ("later", [])]


def test_related_clean_words():
    from worker.related import clean_words

    assert clean_words("UFO", ["Flying saucer", "flying saucer", "ufo", "x", "spaceship."]) == "Flying saucer, spaceship"
    assert clean_words("UFO", "nope") is None


def test_upload_dates_text_layout():
    from datetime import date

    from app.upload_dates import norm, parse

    data = """leftover line
The FACE of AZAZAEL
[The FACE of AZAZAEL](https://t.me/c/1/630)
02/10/2022 The FACE of AZAZAEL 8867.100 [gokOOUtBDfgt].mp4
TEK-HENAI (part 1 of 2)

Originally Published: January 24, 2020
10/31/2023 TEK-HENAI (part 1 of 2).mp4
""".encode()
    a, b = parse(data)
    assert (a.uploaded_on, a.title, a.other_names) == (date(2022, 2, 10), "The FACE of AZAZAEL", ["leftover line"])
    assert norm(a.file) == "the face of azazael 8867 100"
    assert (b.uploaded_on, b.title) == (date(2020, 1, 24), "TEK-HENAI (part 1 of 2)")
    assert norm("38_MINUTES_of_ADVICE_QMvPntHbmRI.mp4") == "38 minutes of advice"
    assert norm("EVIDENCE_and_CONFIRMATIONS.mp4") == "evidence and confirmations"


def test_progress_lang_is_a_language_code():
    import pytest
    from pydantic import ValidationError

    from app.routers.progress import ProgressIn

    assert ProgressIn(position_s=1, duration_s=2, lang="nl").lang == "nl"
    assert ProgressIn(position_s=1, duration_s=2, lang="pt-BR").lang == "pt-BR"
    assert ProgressIn(position_s=1, duration_s=2).lang is None
    for bad in ("<script>", "dutch translation", "nl'; --", "x" * 40):
        with pytest.raises(ValidationError):
            ProgressIn(position_s=1, duration_s=2, lang=bad)


def test_watch_history_is_admin_only():
    """OWASP A01: a member (not admin) can't read other members' watch history."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.auth import User, current_user
    from app.db import get_db
    from app.routers import admin

    app = FastAPI()
    app.include_router(admin.router)

    app.dependency_overrides[get_db] = lambda: iter([None])
    try:
        app.dependency_overrides[current_user] = lambda: User("m1", "Member", frozenset({"member"}))
        assert TestClient(app).get("/api/admin/watching").status_code == 403
        app.dependency_overrides.pop(current_user)
        assert TestClient(app).get("/api/admin/watching").status_code == 401
    finally:
        app.dependency_overrides.clear()


def test_my_history_is_only_the_members_own():
    """OWASP A01: the history is read for the signed-in member; the request can't pick another."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.auth import User, current_user
    from app.db import get_db
    from app.routers import progress

    seen = []

    class FakeDb:
        def execute(self, _sql, params):
            seen.append(params)

            class Result:
                def mappings(self):
                    return []
            return Result()

    app = FastAPI()
    app.include_router(progress.router)
    app.dependency_overrides[get_db] = lambda: FakeDb()
    client = TestClient(app)
    assert client.get("/api/me/history").status_code == 401
    app.dependency_overrides[current_user] = lambda: User("me", "Me", frozenset({"member"}))
    r = client.get("/api/me/history?sub=someone-else&user_sub=someone-else")
    assert r.status_code == 200 and r.json() == []
    assert seen == [{"sub": "me", "limit": 500}]


def test_text_frames_rules():
    from pathlib import Path

    from PIL import Image, ImageDraw

    from worker.pipeline import Keyframe, changed_share, has_new_text, with_text_frames

    assert has_new_text({"his", "name"}, {"ioannis", "tamouras"})
    assert has_new_text(set(), {"altamouras"})           # one name is enough
    assert not has_new_text({"his", "name"}, {"his", "name", "tal"})  # one short new word: junk
    assert not has_new_text(set(), set())

    a = Image.new("L", (320, 180), 60)
    b = a.copy()
    ImageDraw.Draw(b).rectangle((20, 70, 300, 110), fill=250)   # a band of text over the picture
    assert changed_share(a, a) == 0 and changed_share(a, b) > 0.1

    kept = [Keyframe(float(t), Path(f"{t}")) for t in range(0, 200, 1)]
    text = [Keyframe(t + 0.5, Path("t")) for t in range(0, 100, 1)]
    out = with_text_frames(kept, text, 150)
    assert len(out) == 150 and sum(k.path == Path("t") for k in out) == 50
    assert [k.t_s for k in out] == sorted(k.t_s for k in out)
    few = with_text_frames(kept[:10], text[:3], 150)
    assert len(few) == 13


def test_ocr_models_per_video():
    from worker.pipeline import ocr_models, scripts_in

    every = frozenset({"eng", "Latin", "Greek", "Cyrillic", "Arabic", "Hebrew", "HanS", "HanT", "Japanese", "Devanagari"})
    assert ocr_models([], "The RESCUE & The TITANUS", installed=every) == "Latin+Greek+Cyrillic"
    assert ocr_models(["en", "ar"], None, installed=every) == "Latin+Greek+Cyrillic+Arabic"
    assert ocr_models(["el", "ru"], None, installed=every) == "Latin+Greek+Cyrillic"   # already in the base
    assert ocr_models([], "مقطع فيديو", "שלום", installed=every) == "Latin+Greek+Cyrillic+Arabic+Hebrew"
    # at most three extra scripts
    assert ocr_models(["zh", "ja", "hi", "ar"], None, installed=every) == "Latin+Greek+Cyrillic+HanS+HanT+Japanese"
    # only installed models; without the script models, English as before
    assert ocr_models(["ar"], None, installed=frozenset({"eng", "Latin", "Greek"})) == "Latin+Greek"
    assert ocr_models(["ar"], None, installed=frozenset({"eng"})) == "eng"
    assert scripts_in("Ιωάννης Altamouras") == [] and scripts_in("東京") == ["HanS", "HanT"]


def test_hide_screen_text_is_admin_only():
    """OWASP A01: only an admin can take text out of "Text on screen"."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.auth import User, current_user
    from app.db import get_db
    from app.routers import admin

    app = FastAPI()
    app.include_router(admin.router)
    app.dependency_overrides[get_db] = lambda: None
    url = "/api/admin/videos/182ca367-7cc7-45fa-9ae8-f0e32444e1d7/frames/1/hide-text"
    assert TestClient(app).post(url).status_code == 401
    app.dependency_overrides[current_user] = lambda: User("m1", "Member", frozenset({"member"}))
    assert TestClient(app).post(url).status_code == 403
    assert TestClient(app).post(url.replace("182ca367-7cc7-45fa-9ae8-f0e32444e1d7", "not-a-uuid")).status_code in (403, 422)


def test_translation_memory_reuses_unchanged_lines():
    from types import SimpleNamespace as S

    from app.translate import _entries, memory_from, memory_key

    src = {"title": "The Rescue", "summary": "A painter.", "dates": [S(id=1, event="Born")],
           "segments": [S(text="His name is", language="en"), S(text="Ciao", language="it")],
           "frames": [S(id=7, subject=None, description=None, has_text=True, ocr_text="WHO ARE YOU ?")],
           "tags": [S(id=3, name="art")]}
    content = {"title": "De Redding", "summary": "A painter.",          # summary came back untranslated
               "segments": ["Zijn naam is", "Hallo"], "dates": {"1": "Geboren"},
               "ocr": {"7": "WIE BEN JIJ ?"}, "tags": {"3": "kunst"}, "labels": {"transcript": "Transcript"}}
    memory = memory_from(_entries(src), content)
    assert memory[memory_key("his name is...")] == "Zijn naam is"   # case and punctuation don't count
    assert memory[memory_key("Who are you?")] == "WIE BEN JIJ ?"
    assert memory[memory_key("Born")] == "Geboren" and memory[memory_key("art")] == "kunst"
    assert memory_key("A painter.") not in memory and memory_key("Transcript") not in memory   # asked again

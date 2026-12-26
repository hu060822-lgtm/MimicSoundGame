import numpy as np
import pytest

from dubgame import youtube
from dubgame.analyze import build_lines, cluster, similar, tidy
from dubgame.media import MediaError


def test_subtitle_wins_over_speech_and_takes_spoken_timing():
    subs = [{"start": 1.0, "end": 3.0, "text": "你好嗎"}]
    speech = [(1.3, 2.6), (5.0, 6.0)]
    heard = [{"start": 1.3, "end": 2.6, "text": "你好馬"}, {"start": 5.0, "end": 6.0, "text": "沒字幕的"}]
    out = build_lines(subs, speech, heard)
    assert [(l["text"], l["start"], l["end"]) for l in out] == [("你好嗎", 1.3, 2.6), ("沒字幕的", 5.0, 6.0)]


def test_cluster_auto_and_forced():
    a, b = np.array([1, 0.0]), np.array([0, 1.0])
    assert cluster([a, b, None, a]) == [0, 1, 1, 0]
    assert cluster([a, b, a], count=1) == [0, 0, 0]
    assert cluster([None, None]) == [0, 0]
    assert cluster([]) == []


def test_text_helpers():
    assert tidy("💻地球人！我要") == "地球人！我要"
    assert tidy("呃…微糖") == "呃…微糖"
    assert similar("好的，甜度冰塊？", "好的甜度冰塊") >= 0.9
    assert similar("你好", "再見") < 0.3


@pytest.mark.parametrize("url,want", [
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=1m5s", ("dQw4w9WgXcQ", 65)),
    ("https://youtu.be/dQw4w9WgXcQ?si=abc&t=42", ("dQw4w9WgXcQ", 42)),
    ("看這個 https://youtube.com/shorts/dQw4w9WgXcQ?feature=share", ("dQw4w9WgXcQ", 0)),
    ("m.youtube.com/watch?v=dQw4w9WgXcQ", ("dQw4w9WgXcQ", 0)),
])
def test_youtube_links(url, want):
    assert youtube.parse(url) == want


@pytest.mark.parametrize("url", ["https://evil.com/watch?v=dQw4w9WgXcQ", "http://127.0.0.1/", "hello", "https://youtube.com/@someone",
                                 "https://www.youtube.com/watch?v=--exec=xxxxx"])
def test_other_links_are_refused(url):
    with pytest.raises(MediaError):
        youtube.parse(url)


def test_voice_windows_join_without_gaps(tmp_path):
    """假模型把聲音原封不動當成人聲，拼回來就該跟原音一樣。"""
    from types import SimpleNamespace as N

    from dubgame import analyze, media
    pcm = np.random.default_rng(0).uniform(-.5, .5, (2, int(13.3 * media.SR))).astype("f4")
    fake = N(voice=lambda x: x)
    total = np.zeros_like(pcm)
    for a, b in analyze.voice_windows(pcm.shape[1]):
        total[:, a:b] += analyze.isolate_window(fake, pcm, (a, b), [(0, 99)])
    assert np.abs(total - pcm).max() < 1e-3


def test_fill_readings_finds_every_change_without_reading_all():
    from dubgame.analyze import fill_readings
    truth = list("aaaaaaaabbbbbbbb....cccccccccccc")
    asked = []

    def read(numbers):
        asked.extend(numbers)
        return [truth[n] for n in numbers]
    known, source = fill_readings(len(truth), read, lambda a, b, x, y: x == y)
    assert [known[s] for s in source] == truth
    assert len(asked) == len(set(asked)) < len(truth) * 0.6
    assert fill_readings(0, read, None) == ({}, [])


def test_separator_rebuilds_sound(monkeypatch):
    """模型原樣輸出時，低頻的聲音要原封不動回來。"""
    from dubgame import separate
    s = separate.Separator.__new__(separate.Separator)
    s.bins, s.n = 2048, 6144
    s.window = (0.5 - 0.5 * np.cos(2 * np.pi * np.arange(s.n) / s.n)).astype("f4")
    s.norm = np.zeros(separate.LENGTH + s.n, "f4")
    for i in range(separate.FRAMES):
        s.norm[i * separate.HOP:i * separate.HOP + s.n] += s.window ** 2
    s.norm = np.maximum(s.norm, 1e-6)
    s.run = lambda x: x
    t = np.arange(200000) / 44100
    x = np.stack([np.sin(2 * np.pi * 440 * t), np.sin(2 * np.pi * 900 * t)]).astype("f4") * 0.3
    assert np.abs(s.voice(x) - x)[:, 6000:-6000].max() < 1e-2


def test_overlapping_subtitles_from_two_people_stay_apart():
    from dubgame.analyze import track_rows
    a, b = ("有用嗎", 1.0, 0.92), ("閉嘴啦", 1.0, 0.81)
    lines = track_rows([[a], [a], [b, a], [b, a], [b], [b], [], []], 3, 0.12)
    assert [l["text"] for l in lines] == ["有用嗎", "閉嘴啦"]


def test_two_row_subtitle_is_one_line():
    from dubgame.analyze import track_rows
    a, b = ("今天天氣真好", 1.0, 0.81), ("我們去海邊", 1.0, 0.92)
    lines = track_rows([[], [a, b], [a, b], [a, b], []], 3, 0.12)
    assert [l["text"] for l in lines] == ["今天天氣真好 我們去海邊"]


def test_watermark_is_not_a_line():
    from dubgame.analyze import track_rows
    mark = ("某某頻道", 1.0, 0.95)
    assert track_rows([[mark]] * 60, 3, 0.1) == []


def test_shots_help_only_when_the_video_cuts():
    from dubgame.analyze import add_shots
    lines = [{"start": i, "end": i + 1} for i in range(4)]
    v = [np.eye(4)[i] for i in range(4)]
    one = np.array(add_shots(v, lines, []))
    assert np.allclose(one @ one.T, np.eye(4))
    two = np.array(add_shots(v, lines, [2]))
    assert (two @ two.T)[0, 1] > 0 and (two @ two.T)[1, 2] == 0


def test_scenery_is_dropped_but_off_centre_subtitles_stay():
    from dubgame.analyze import drop_scenery
    box = lambda text, x: (text, 1.0, x - 50, x + 50, 0, 20)
    sign, line = [box("鮮奶", 200), box("鮮奶", 330)], box("快死回去讀書", 300)
    got = drop_scenery({0: [sign[0]], 3: [sign[1], line], 6: [line], 9: []}, 960, 3)
    assert got == {0: [], 3: [line], 6: [line], 9: []}

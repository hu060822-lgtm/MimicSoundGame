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
    m = N(separator=N(process=lambda sample_rate, samples: N(stems=[N(data=samples)])))
    total = np.zeros_like(pcm)
    for a, b in analyze.voice_windows(pcm.shape[1]):
        total[:, a:b] += analyze.isolate_window(m, pcm, (a, b), [(0, 99)])
    assert np.abs(total - pcm).max() < 1e-3

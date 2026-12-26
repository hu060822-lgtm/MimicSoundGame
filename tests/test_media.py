import subprocess

import pytest

from dubgame import media

media.ensure_ffmpeg()


def make(path, *args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args, str(path)], check=True)
    return path


def test_trim_and_normalize(tmp_path):
    src = make(tmp_path / "a.mp4", "-f", "lavfi", "-i", "testsrc=s=640x360:d=5", "-f", "lavfi", "-i", "sine=d=5", "-pix_fmt", "yuv420p")
    assert media.pick_range(media.probe(src), 2, 2) == (2, 2)
    w, h, seconds = media.normalize(src, tmp_path / "b.mp4", 2, 2)
    assert (w, h) == (640, 360) and abs(seconds - 2) < 0.1
    assert media.read_audio(src, seconds, 2).shape == (2, int(seconds * media.SR))
    with pytest.raises(media.MediaError):
        media.pick_range(5, 30, 10)


def test_unusable_files_are_explained(tmp_path):
    junk = tmp_path / "x.mp4"
    junk.write_text("not a video")
    with pytest.raises(media.MediaError, match="讀不到"):
        media.probe(junk)
    silent = make(tmp_path / "s.mp4", "-f", "lavfi", "-i", "testsrc=s=320x240:d=1")
    with pytest.raises(media.MediaError, match="沒有聲音"):
        media.probe(silent)


def test_mix_skips_silent_takes(tmp_path):
    video = make(tmp_path / "v.mp4", "-f", "lavfi", "-i", "testsrc=s=320x240:d=2")
    bg = make(tmp_path / "bg.mp3", "-f", "lavfi", "-i", "sine=d=2")
    voice = make(tmp_path / "1.wav", "-f", "lavfi", "-i", "sine=f=900:d=2")
    quiet = make(tmp_path / "2.wav", "-f", "lavfi", "-i", "anullsrc=d=2")
    media.mix(bg, [voice, quiet], video, tmp_path / "o.mp3", tmp_path / "o.mp4")
    d = media.describe(tmp_path / "o.mp4")
    assert d["audio"] and abs(d["duration"] - 2) < 0.2

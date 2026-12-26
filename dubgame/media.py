"""所有 ffmpeg 相關的工作：檢查、轉檔、讀聲音與畫面、最後混音。"""
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import numpy as np

MAX_SECONDS = 90
SR = 44100


class MediaError(Exception):
    """訊息會直接顯示給玩家。"""


def _run(args, timeout=300):
    try:
        return subprocess.run(args, capture_output=True, check=True, timeout=timeout).stdout
    except subprocess.TimeoutExpired:
        raise MediaError("這段影片處理太久，換一段短一點的試試。")
    except subprocess.CalledProcessError as e:
        print(e.stderr.decode(errors="replace")[-1500:], flush=True)
        raise MediaError("讀不到這個檔案的內容，請換成 MP4 或 MOV 影片。")


# 只准讀本機檔案，避免上傳的播放清單去連外部網址
FF = ["ffmpeg", "-v", "error", "-y", "-protocol_whitelist", "file,pipe"]


def ensure_ffmpeg():
    """電腦沒裝 ffmpeg 就用 imageio-ffmpeg 套件裡附的那一份。"""
    if shutil.which("ffmpeg"):
        return
    import imageio_ffmpeg
    folder = Path(tempfile.gettempdir()) / "dubgame-bin"
    target = folder / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if not target.exists():
        folder.mkdir(exist_ok=True)
        shutil.copy(imageio_ffmpeg.get_ffmpeg_exe(), target)
        target.chmod(0o755)
    os.environ["PATH"] = str(folder) + os.pathsep + os.environ.get("PATH", "")


def describe(path):
    """從 ffmpeg 的說明文字讀出長度與內容，這樣就不必另外裝 ffprobe。"""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-protocol_whitelist", "file,pipe", "-i", str(path)],
                       capture_output=True, timeout=30)
    text = p.stderr.decode(errors="replace")
    t = re.search(r"Duration: (\d+):(\d+):([\d.]+)", text)
    size = re.search(r"Stream #.*Video:.*?[ ,](\d{2,5})x(\d{2,5})", text)
    return {"duration": int(t[1]) * 3600 + int(t[2]) * 60 + float(t[3]) if t else 0,
            "plays_anywhere": bool(re.search(r"Video: h264.*yuv420p", text)) and "rotation" not in text and not re.search(r"\[SAR (?!1:1)", text),
            "size": (int(size[1]), int(size[2])) if size else None, "audio": bool(re.search(r"Stream #.*Audio:", text))}


def probe(path):
    d = describe(path)
    if not d["size"] or not d["duration"]:
        raise MediaError("讀不到這個檔案的影片畫面，請換成 MP4 或 MOV 影片。")
    if not d["audio"]:
        raise MediaError("這段影片沒有聲音，抓不到台詞。")
    return d["duration"]


def pick_range(duration, start, length):
    """玩家想配的那一段，最長 MAX_SECONDS。"""
    if start >= duration - 1:
        raise MediaError(f"影片只有 {round(duration)} 秒，開始時間請設早一點。")
    return start, min(length or MAX_SECONDS, MAX_SECONDS, duration - start)


def output_size(size):
    """轉檔後的畫面大小，要跟 normalize 的 scale 算出一樣的比例。"""
    w, h = size
    k = min(1, (1280 if w > h else 720) / w)
    return round(w * k) // 2 * 2, round(h * k) // 2 * 2


def normalize(src, dst: Path, start=0.0, length=MAX_SECONDS):
    """轉成每支手機都能播的 H.264，不含聲音。"""
    d = describe(src)
    if d["plays_anywhere"] and start == 0 and length >= d["duration"] - 0.1 and max(d["size"]) <= 1920:
        try:  # 本來就到處能播，換個外殼就好，省下轉檔時間
            _run(FF + ["-i", str(src), "-map", "0:v:0", "-an", "-c", "copy", "-movflags", "+faststart", str(dst)])
            return *d["size"], round(describe(dst)["duration"], 2)
        except MediaError:
            pass
    vf = "scale='if(gt(iw,ih),min(1280,iw),min(720,iw))':-2,scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1,fps=30"
    _run(FF + ["-ss", str(start), "-i", str(src), "-map", "0:v:0", "-an", "-t", str(length), "-vf", vf, "-c:v", "libx264",
               "-preset", "superfast", "-crf", "24", "-pix_fmt", "yuv420p", "-g", "30", "-movflags", "+faststart", str(dst)])
    d = describe(dst)
    return *d["size"], round(d["duration"], 2)


def poster(video, dst, duration):
    _run(FF + ["-ss", str(duration * 0.25), "-i", str(video), "-frames:v", "1", "-vf", "scale=480:-2", "-q:v", "4", str(dst)])


def read_audio(src, seconds, start=0.0):
    """回傳 (2, n) 的 float32，長度剛好等於影片。"""
    # aresample=async 會補上聲音比畫面晚開始的空白
    raw = _run(FF + ["-ss", str(start), "-i", str(src), "-map", "0:a:0", "-t", str(seconds), "-af", "aresample=async=1:first_pts=0", "-ac", "2", "-ar", str(SR),
                     "-f", "f32le", "-"])
    pcm = np.frombuffer(raw, "<f4").reshape(-1, 2).T
    n = int(seconds * SR)
    out = np.zeros((2, n), "f4")
    out[:, :min(n, pcm.shape[1])] = pcm[:, :n]
    return out


def resample_mono_16k(pcm):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-ac", "1",
                          "-ar", "16000", "-f", "f32le", "-"], input=pcm.T.astype("<f4").tobytes(),
                         capture_output=True, check=True, timeout=120).stdout
    return np.frombuffer(raw, "<f4").copy()


def write_mp3(pcm, dst):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "f32le", "-ar", str(SR), "-ac", "2", "-i", "-", "-b:a", "160k",
                    str(dst)], input=pcm.T.astype("<f4").tobytes(), capture_output=True, check=True, timeout=120)


def swap_in(new, dst):
    """Windows 上檔案正被讀取時會換不掉，等一下再試。"""
    for wait in (0.2, 1, 3, None):
        try:
            return os.replace(new, dst)
        except PermissionError:
            if wait is None:
                raise
            time.sleep(wait)


def frames(video, fps, width, height, crop=None, start=0.0, length=MAX_SECONDS):
    """逐張產生 BGR 畫面。crop = (y0, y1) 為比例。"""
    vf = f"fps={fps},scale={width}:{height}"
    h = height
    if crop:
        y0, h = int(crop[0] * height), int((crop[1] - crop[0]) * height) // 2 * 2
        vf += f",crop={width}:{h}:0:{y0}"
    p = subprocess.Popen(FF + ["-ss", str(start), "-i", str(video), "-map", "0:v:0", "-t", str(length), "-vf", vf, "-f", "rawvideo", "-pix_fmt", "bgr24", "-"],
                         stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size, i = width * h * 3, 0
    try:
        while len(buf := p.stdout.read(size)) == size:
            yield i / fps, np.frombuffer(buf, "u1").reshape(h, width, 3)
            i += 1
    finally:
        p.kill()
        p.wait()


def _voice_gain(wav):
    """把太小聲的麥克風拉大，但不把一片安靜的底噪放大。"""
    raw = _run(["ffmpeg", "-v", "error", "-i", str(wav), "-ac", "1", "-f", "f32le", "-"], 60)
    x = np.frombuffer(raw, "<f4")
    if len(x) < 2400:
        return 0.0
    rms = np.sqrt(np.mean(x[:len(x) // 1200 * 1200].reshape(-1, 1200) ** 2, axis=1))
    loud = np.percentile(rms, 95)
    return 0.0 if loud < 0.002 else float(min(0.16 / loud, 12))


def mix(backing, takes, video, out_audio, out_video):
    """背景音 + 每個人的錄音 -> 首映用的 mp3 與可下載的 mp4。有人說話時背景會自動讓開。"""
    gains = [(t, g) for t in takes if (g := _voice_gain(t)) > 0]
    args = FF + ["-i", str(backing)]
    for t, _ in gains:
        args += ["-i", str(t)]
    if gains:
        g = "".join(f"[{i}:a]highpass=f=80,volume={v:.3f},alimiter=limit=0.8:level=disabled,"
                    f"aresample={SR},aformat=channel_layouts=stereo[v{i}];" for i, (_, v) in enumerate(gains, 1))
        g += "".join(f"[v{i}]" for i in range(1, len(gains) + 1))
        g += (f"amix=inputs={len(gains)}:normalize=0:duration=longest,asplit[voice][key];"
              "[0:a]volume=0.8[bg];[bg][key]sidechaincompress=threshold=0.04:ratio=4:attack=15:release=300[duck];"
              "[duck][voice]amix=inputs=2:normalize=0:duration=first,alimiter=limit=0.95:level=disabled[out]")
    else:
        g = "[0:a]anull[out]"
    _run(args + ["-filter_complex", g, "-map", "[out]", "-b:a", "160k", str(out_audio)], 120)
    _run(FF + ["-i", str(video), "-i", str(out_audio), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "aac",
               "-b:a", "160k", "-movflags", "+faststart", str(out_video)], 120)

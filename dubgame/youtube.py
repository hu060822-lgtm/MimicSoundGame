"""從 YouTube 連結取得影片。只接受 YouTube 網址，並由影片代碼重新組出網址，不會去抓別的主機。"""
import os
import re
import subprocess
import sys
from urllib.parse import parse_qs, urlparse

from .media import MediaError

HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
MAX_SOURCE_MINUTES = 20


def _seconds(value):
    if re.fullmatch(r"\d+", value):
        return int(value)
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", value)
    return sum(int(x or 0) * k for x, k in zip(m.groups(), (3600, 60, 1))) if m else 0


def parse(url):
    """回傳 (影片代碼, 連結裡指定的開始秒數)。"""
    found = re.search(r"https?://\S+", url)  # 手機分享常常夾帶標題文字
    u = urlparse(found.group() if found else "https://" + url.strip())
    q = parse_qs(u.query)
    vid = None
    if u.hostname in HOSTS:
        if u.hostname == "youtu.be":
            vid = u.path.strip("/").split("/")[0]
        elif m := re.match(r"/(?:shorts|embed|live|v)/([^/]+)", u.path):
            vid = m.group(1)
        else:
            vid = q.get("v", [None])[0]
    if not vid or not re.fullmatch(r"[\w-]{11}", vid):
        raise MediaError("這不是 YouTube 影片連結。請貼上影片或 Shorts 的網址。")
    return vid, _seconds(q.get("t", q.get("start", ["0"]))[0])


def fetch(vid, dst):
    """下載到 dst，回傳影片標題。"""
    args = [sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist", "--no-progress", "--socket-timeout", "20",
            "--match-filters", f"!is_live & duration<={MAX_SOURCE_MINUTES * 60}", "--max-filesize", "400M",
            "-f", "bv*[height<=720][vcodec^=avc1]+ba/bv*[height<=720]+ba/b[height<=720]/b", "--merge-output-format", "mkv",
            "--print", "title", "--no-simulate", "-o", str(dst), f"https://www.youtube.com/watch?v={vid}"]
    # yt-dlp 需要 deno 來解 YouTube 的播放網址，它裝在同一個 Python 環境裡
    env = {**os.environ, "PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", "")}
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=300, env=env)
    except subprocess.TimeoutExpired:
        raise MediaError("YouTube 下載太久，請改用上傳影片檔。")
    if p.returncode == 0 and dst.exists():
        return (p.stdout.strip().splitlines() or ["YouTube 影片"])[0]
    print(p.stderr[-1500:], flush=True)
    if p.returncode == 0:
        raise MediaError(f"這支影片是直播，或超過 {MAX_SOURCE_MINUTES} 分鐘，沒辦法匯入。")
    if "not a bot" in p.stderr or "HTTP Error 403" in p.stderr or "HTTP Error 429" in p.stderr:
        raise MediaError("YouTube 擋下了這台伺服器。請把影片存下來，改用上傳。")
    if "Private" in p.stderr or "unavailable" in p.stderr or "confirm your age" in p.stderr:
        raise MediaError("這支影片是私人、已下架或有年齡限制，沒辦法匯入。")
    if "Unable to connect" in p.stderr or "resolve" in p.stderr:
        raise MediaError("這台伺服器連不到 YouTube，請改用上傳影片檔。")
    raise MediaError("YouTube 下載失敗，請改用上傳影片檔。")

"""用 Cloudflare 的免費臨時通道，把這台電腦上的遊戲變成朋友也能開的 https 網址。

手機瀏覽器只允許 https 網頁使用麥克風，所以區網的 http://192.168.x.x 沒辦法錄音。
"""
import atexit
import platform
import re
import shutil
import subprocess
import tarfile
import threading
import urllib.request

from .models import MODEL_DIR

RELEASE = "https://github.com/cloudflare/cloudflared/releases/latest/download/"
PUBLIC_URL = re.compile(r"https://(?!api\.)[\w-]+\.trycloudflare\.com")


def asset(system, machine):
    arch = "arm64" if machine.lower() in ("arm64", "aarch64") else "amd64"
    return {"Windows": "cloudflared-windows-amd64.exe", "Darwin": f"cloudflared-darwin-{arch}.tgz"}.get(system, f"cloudflared-linux-{arch}")


def binary():
    if found := shutil.which("cloudflared"):
        return found
    path = MODEL_DIR / ("cloudflared.exe" if platform.system() == "Windows" else "cloudflared")
    if path.exists():
        return str(path)
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    print("下載 Cloudflare 通道程式 …", flush=True)
    name = asset(platform.system(), platform.machine())
    part = MODEL_DIR / "cloudflared.part"
    urllib.request.urlretrieve(RELEASE + name, part)
    if name.endswith(".tgz"):
        with tarfile.open(part) as t:
            t.extract("cloudflared", MODEL_DIR, filter="data")
        part.unlink()
    else:
        part.replace(path)
    path.chmod(0o755)
    return str(path)


def open_tunnel(port):
    try:
        exe = binary()
    except OSError as e:
        print("通道程式下載失敗，朋友暫時連不進來：", e, flush=True)
        return
    p = subprocess.Popen([exe, "tunnel", "--no-autoupdate", "--url", f"http://localhost:{port}"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace")
    atexit.register(p.terminate)

    def watch():
        last = ""
        for line in p.stderr:
            last = line.strip() or last
            if m := PUBLIC_URL.search(line):
                print(f"\n==== 把這個網址傳給朋友 ====\n{m.group()}\n===========================\n", flush=True)
        print("對外網址關閉了：", last, flush=True)
    threading.Thread(target=watch, daemon=True).start()

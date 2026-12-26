import os
import sys
import time

import pytest

from dubgame import share


@pytest.mark.parametrize("system,machine,want", [
    ("Windows", "AMD64", "cloudflared-windows-amd64.exe"), ("Darwin", "arm64", "cloudflared-darwin-arm64.tgz"),
    ("Linux", "x86_64", "cloudflared-linux-amd64")])
def test_asset(system, machine, want):
    assert share.asset(system, machine) == want


@pytest.mark.skipif(os.name == "nt", reason="假程式是 shell script")
def test_prints_public_url(tmp_path, monkeypatch, capfd):
    fake = tmp_path / "cloudflared"
    fake.write_text(f"#!{sys.executable}\nimport sys\nprint('api https://api.trycloudflare.com', file=sys.stderr)\n"
                    "print('INF |  https://red-cat-9.trycloudflare.com  |', file=sys.stderr)\n")
    fake.chmod(0o755)
    monkeypatch.setattr(share, "binary", lambda: str(fake))
    share.open_tunnel(1)
    time.sleep(1)
    out = capfd.readouterr().out
    assert "https://red-cat-9.trycloudflare.com" in out and "https://api." not in out

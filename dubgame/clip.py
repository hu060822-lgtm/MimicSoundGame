"""一段匯入的影片，以及玩家對台詞與角色的修改。"""
import secrets

from .analyze import COLORS, MAX_ROLES, assign_roles


class Clip:
    def __init__(self, owner, title, folder):
        self.id = secrets.token_hex(8)
        self.owner, self.title, self.folder = owner, title[:40], folder / self.id
        self.status, self.progress, self.ratio, self.error = "analyzing", "排隊中", 0, None
        self.duration, self.width, self.height, self.subtitles = 0, 0, 0, False
        self.roles, self.lines, self.voices = [], [], {}
        self.backing = 0.0  # 去人聲的進度，1 才能開錄

    def load(self, data):
        for k in ("duration", "width", "height", "subtitles", "roles"):
            setattr(self, k, data[k])
        self.lines = []
        for i, l in enumerate(data["lines"]):
            lid = f"l{i}"
            self.voices[lid] = l["voice"]
            self.lines.append({"id": lid, "role": l["role"], "start": l["start"], "end": l["end"], "text": l["text"]})
        if not self.lines:  # 沒抓到台詞也能玩：給一個角色自由發揮
            self.roles = [{"id": "r1", "name": "角色一", "color": COLORS[0]}]
        self.status = "ready"

    def public(self):
        out = {k: getattr(self, k) for k in ("id", "owner", "title", "status", "progress", "ratio", "error")}
        if self.status == "ready":
            out.update({k: getattr(self, k) for k in ("duration", "width", "height", "subtitles", "roles", "lines", "backing")})
        return out

    def recluster(self, count):
        lines = [dict(l, voice=self.voices.get(l["id"])) for l in self.lines]
        if not lines:
            return
        names = {r["id"]: r["name"] for r in self.roles}
        self.roles = assign_roles(lines, count)
        for r in self.roles:
            r["name"] = names.get(r["id"], r["name"])
        for l, new in zip(self.lines, lines):
            l["role"] = new["role"]

    def edit(self, roles, lines, title=None):
        """玩家送來的整份劇本，只留下合理的部分。"""
        clean_roles = []
        for r in list(roles)[:MAX_ROLES]:
            rid = str(r["id"])[:12]
            if rid not in [x["id"] for x in clean_roles]:
                clean_roles.append({"id": rid, "name": str(r["name"]).strip()[:10] or "無名角色", "color": COLORS[len(clean_roles)]})
        if not clean_roles:
            return
        ids = {r["id"] for r in clean_roles}
        clean = []
        for l in list(lines)[:200]:
            start = round(max(0.0, min(self.duration - 0.2, float(l["start"]))), 2)
            end = round(max(start + 0.2, min(self.duration, float(l["end"]))), 2)
            text = str(l["text"]).strip()[:80]
            if text:
                clean.append({"id": str(l["id"])[:12], "role": l["role"] if l["role"] in ids else clean_roles[0]["id"],
                              "start": start, "end": end, "text": text})
        self.roles, self.lines = clean_roles, sorted(clean, key=lambda l: l["start"])
        if title and str(title).strip():
            self.title = str(title).strip()[:40]

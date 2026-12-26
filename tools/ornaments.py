"""畫出黑暗歌德巴洛克的花飾 SVG：玫瑰窗、渦卷、莨苕葉、錦緞。執行 python tools/ornaments.py 會重寫 web/ornament/。"""
from math import cos, exp, pi, sin
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "web" / "ornament"
GOLD = """<defs>
<linearGradient id="g" x1="0" y1="0" x2=".6" y2="1"><stop offset="0" stop-color="#f3dfa0"/><stop offset=".3" stop-color="#c79d45"/><stop offset=".55" stop-color="#7d5218"/><stop offset=".75" stop-color="#d9b45c"/><stop offset="1" stop-color="#4f300d"/></linearGradient>
<linearGradient id="h" x1="0" y1="1" x2=".4" y2="0"><stop offset="0" stop-color="#5e3a10"/><stop offset=".5" stop-color="#b98c38"/><stop offset="1" stop-color="#f0d996"/></linearGradient></defs>"""
EDGE = 'stroke="#170a08" stroke-width="1.4" stroke-linejoin="round"'
f = lambda *n: " ".join(f"{x:.1f}" for x in n)


def path(d, fill="url(#g)", extra=EDGE):
    return f'<path d="{d}" fill="{fill}" {extra}/>'


def leaf(x, y, ang, size, bend=0.5, lobes=4):
    """莨苕葉：一片往旁邊捲的葉子，外緣有圓裂片，中間一道亮脈。"""
    def spine(t):
        a = ang + bend * t * 1.6
        return x + size * t * cos(a), y + size * t * sin(a), a
    def side(s):
        pts = []
        for i in range(lobes * 8 + 1):
            t = i / (lobes * 8)
            px, py, a = spine(t)
            w = size * 0.30 * sin(pi * min(1, t * 0.95 + 0.05)) ** 0.8 * (0.62 + 0.38 * abs(sin(pi * lobes * t)))
            w *= 1 - t ** 5
            pts.append((px - s * w * sin(a), py + s * w * cos(a)))
        return pts
    a, b = side(1), side(-1)[::-1]
    d = "M" + "L".join(f(*p) for p in a + b) + "Z"
    vein = "M" + "L".join(f(*spine(i / 12)[:2]) for i in range(1, 11))
    return path(d, "url(#h)") + f'<path d="{vein}" fill="none" stroke="#3a1f08" stroke-width="{max(.8, size * .025):.1f}" stroke-linecap="round" opacity=".7"/>'


def volute(x, y, ang, size, turn=1, turns=1.75, width=0.13, leaves=(0.02, 0.16, 0.3, 0.44)):
    """渦卷：由粗到細的莖往內捲，外側長葉子，末端一顆圓珠。"""
    n, pts, px, py, a = 90, [], x, y, ang
    for i in range(n + 1):
        t = i / n
        pts.append((px, py, a, size * width * (0.35 + 0.65 * sin(pi * min(1, t * 1.15 + 0.1)) ** 0.7) * (1 - 0.55 * t)))
        k = 0.02 + 5.2 * t ** 2.6
        step = size * 3.3 / n * exp(-1.9 * t * t)
        a += turn * k * turns * 2 * pi / n * 0.62
        px, py = px + step * cos(a), py + step * sin(a)
    out = ""
    for t in leaves:
        qx, qy, qa, w = pts[int(t * n)]
        out += leaf(qx - turn * -w * 0.2 * sin(qa), qy, qa - turn * 0.75, size * (0.5 - t * 0.55), -turn * 0.55)
    A = [(p[0] - p[3] / 2 * sin(p[2]), p[1] + p[3] / 2 * cos(p[2])) for p in pts]
    B = [(p[0] + p[3] / 2 * sin(p[2]), p[1] - p[3] / 2 * cos(p[2])) for p in pts][::-1]
    out += path("M" + "L".join(f(*p) for p in A + B) + "Z")
    out += '<path d="M' + "L".join(f(*p[:2]) for p in pts[4:]) + f'" fill="none" stroke="#fff6d0" stroke-width="{size * .025:.1f}" opacity=".65" stroke-linecap="round"/>'
    ex, ey = pts[-1][:2]
    return out + bead(ex, ey, size * 0.085)


def bead(x, y, r):
    return f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}" fill="url(#g)" {EDGE}/><circle cx="{x - r * .3:.1f}" cy="{y - r * .35:.1f}" r="{r * .3:.1f}" fill="#fffbe6"/>'


def shell(x, y, r, n=9):
    out = ""
    for i in sorted(range(n), key=lambda i: -abs(i - (n - 1) / 2)):
        a = -pi / 2 + (i - (n - 1) / 2) * 0.33
        l = r * (1 - 0.018 * (i - (n - 1) / 2) ** 2)
        tx, ty = x + l * cos(a), y + l * sin(a)
        w = r * 0.17
        out += path(f"M{f(x, y)}L{f(tx - w * sin(a) * -1, ty - w * cos(a))}A{f(w, w)} 0 0 0 {f(tx + w * sin(a) * -1, ty + w * cos(a))}Z", "url(#h)")
    return out + bead(x, y, r * 0.17)


def quatrefoil(x, y, r, fill="#6e1226"):
    """四葉紋，歌德窗花的基本單位。"""
    d = "".join(f"M{f(x + r * .62 * cos(a) + r * .62, y + r * .62 * sin(a))}a{f(r * .62, r * .62)} 0 1 0 {f(-r * 1.24, 0)}a{f(r * .62, r * .62)} 0 1 0 {f(r * 1.24, 0)}Z" for a in (0, pi / 2, pi, pi * 1.5))
    return f'<path d="{d}" fill="url(#g)" stroke="#170a08" stroke-width="{r * .3:.1f}"/><path d="{d}" fill="{fill}" transform="translate({x * .28:.2f} {y * .28:.2f}) scale(.72)"/>'


def gable(x, y):
    """尖拱山牆，頂端一支葉形尖飾。"""
    arch = lambda w, h, dy=0: f"M{f(x - w, y + dy)}C{f(x - w, y - h * .5, x - w * .35, y - h * .8, x, y - h)}C{f(x + w * .35, y - h * .8, x + w, y - h * .5, x + w, y + dy)}Z"
    crockets = "".join(leaf(x + s * w, y - h, -pi / 2 + s * .9, 19, -s * .8, 3) for w, h in ((36, 34), (25, 56), (12, 74)) for s in (1, -1))
    return (crockets + leaf(x, y - 78, -pi / 2, 30, 0, 3) + path(arch(42, 88)) + path(arch(31, 70, -5), "#1a0b16")
            + "".join(path(arch(9, 30, -6).replace("M", "M"), "#6e1226", f'{EDGE} transform="translate({dx} 0)"') for dx in (-12, 12)) + quatrefoil(x, y - 47, 12) + bead(x, y - 88, 4.5))


GLASS = ["#9c1029", "#1b3f8f", "#b8791a", "#4a1f78", "#7d1238", "#17556e"]


def shade(c, k):
    v = [int(c[i:i + 2], 16) for i in (1, 3, 5)]
    return "#" + "".join(f"{int(min(255, x * k)):02x}" for x in v)


def rose():
    """玫瑰窗。每塊玻璃再切成深淺不同的小片，看起來才像手工鑲嵌。"""
    C, out, rnd = 400, "", 11
    P = lambda r, a: (C + r * cos(a), C + r * sin(a))
    lead = lambda w: f'stroke="#0a0509" stroke-width="{w}" stroke-linejoin="round"'
    ring = lambda r, w: f'<circle cx="400" cy="400" r="{r}" fill="none" stroke="#0a0509" stroke-width="{w + 7}"/><circle cx="400" cy="400" r="{r}" fill="none" stroke="url(#g)" stroke-width="{w}"/>'
    def pane(r0, r1, a0, a1, color, cut, w=3):
        nonlocal rnd
        s = ""
        for i in range(cut):
            q0, q1 = r0 + (r1 - r0) * i / cut, r0 + (r1 - r0) * (i + 1) / cut
            for h in (0, 1):
                m = (a0 + a1) / 2
                b0, b1 = (a0, m) if h == 0 else (m, a1)
                rnd = rnd * 16807 % 2147483647
                k = 0.62 + (rnd % 100) / 100 * 0.75
                s += path(f"M{f(*P(q0, b0))}L{f(*P(q1, b0))}A{f(q1, q1)} 0 0 1 {f(*P(q1, b1))}L{f(*P(q0, b1))}A{f(q0, q0)} 0 0 0 {f(*P(q0, b0))}Z", shade(color, k), lead(w))
        return s
    out += '<circle cx="400" cy="400" r="392" fill="#0a0509"/>'
    for i in range(24):  # 外圈小圓窗之間的底色
        out += pane(300, 372, i * pi / 12, (i + 1) * pi / 12, GLASS[(i // 2 * 5 + 1) % 6], 2)
    for i in range(12):
        a = i * pi / 6
        out += pane(112, 300, a - pi / 12, a + pi / 12, GLASS[(i * 2 + 1) % 6], 4)
    for i in range(12):  # 尖拱花瓣
        a, col = i * pi / 6, GLASS[i % 6]
        tip, l, r, b = P(292, a), P(222, a - .19), P(222, a + .19), P(118, a)
        d = f"M{f(*b)}L{f(*l)}Q{f(*P(276, a - .16), *tip)}Q{f(*P(276, a + .16), *r)}Z"
        out += f'<clipPath id="p{i}"><path d="{d}"/></clipPath><g clip-path="url(#p{i})">{pane(110, 296, a - .24, a + .24, col, 6)}</g><path d="{d}" fill="none" stroke="#0a0509" stroke-width="13" stroke-linejoin="round"/><path d="{d}" fill="none" stroke="url(#g)" stroke-width="6" stroke-linejoin="round"/>'
        x, y = P(238, a)
        out += quatrefoil(x, y, 17, shade(GLASS[(i + 2) % 6], 1.5))
        x, y = P(336, a + pi / 12)
        out += f'<circle cx="{x:.1f}" cy="{y:.1f}" r="33" fill="{shade(GLASS[(i + 3) % 6], .8)}" stroke="#0a0509" stroke-width="12"/><circle cx="{x:.1f}" cy="{y:.1f}" r="33" fill="none" stroke="url(#g)" stroke-width="6"/>' + quatrefoil(x, y, 19, shade(GLASS[(i + 1) % 6], 1.4))
    for i in range(12):
        out += pane(44, 112, i * pi / 6, (i + 1) * pi / 6, GLASS[(i + 4) % 6], 2)
    out += ring(300, 9) + ring(112, 9) + ring(380, 16) + '<circle cx="400" cy="400" r="46" fill="#0a0509"/>' + quatrefoil(400, 400, 36, "#c4203c")
    glow = '<radialGradient id="l"><stop offset="0" stop-color="#ffe9b0" stop-opacity=".28"/><stop offset=".45" stop-color="#ffb35c" stop-opacity=".14"/><stop offset="1" stop-color="#0a0509" stop-opacity=".5"/></radialGradient>'
    return out + glow + '<circle cx="400" cy="400" r="372" fill="url(#l)"/>'


def svg(name, w, h, body, defs=GOLD):
    (OUT / name).write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}">{defs}{body}</svg>\n')


def mirror(body, w):
    return body + f'<g transform="translate({w} 0) scale(-1 1)">{body}</g>'


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    arm = volute(30, 24, 0.0, 62, 1) + leaf(26, 26, 0.12, 62, 0.25)
    svg("corner.svg", 200, 200, arm + f'<g transform="matrix(0 1 1 0 0 0)">{arm}</g>' + leaf(22, 22, pi / 4, 70, 0, 5) + quatrefoil(24, 24, 11))
    half = volute(170, 112, pi, 56, 1) + leaf(172, 108, pi + .5, 60, 0.35) + leaf(174, 104, pi + .95, 58, 0.3)
    svg("crest.svg", 360, 150, mirror(half, 360) + gable(180, 112) + leaf(180, 110, pi / 2, 38, 0, 3))
    half = volute(152, 26, pi, 36, 1, leaves=(0.05, 0.2)) + "".join(bead(x, 26, r) for x, r in ((44, 3.4), (30, 2.6), (18, 1.8)))
    svg("divider.svg", 320, 52, mirror(half, 320) + path("M160 4L172 26L160 48L148 26Z") + quatrefoil(160, 26, 6))
    svg("rose.svg", 800, 800, rose())
    # 錦緞：同色系的石榴紋，壓在酒紅底上
    def motif(cx, cy):
        m = "".join(leaf(cx, cy + 34, -pi / 2 + s * a, l, -s * b) for a, l, b in ((1.25, 50, .75), (0.8, 62, .6), (0.4, 72, .35)) for s in (1, -1))
        return m + leaf(cx, cy + 34, -pi / 2, 84, 0, 5) + "".join(leaf(cx, cy + 40, pi / 2 + s * .6, 34, s * .5, 3) for s in (1, -1))
    body = motif(60, 60) + "".join(motif(x, y) for x in (0, 120) for y in (-30, 150))
    body = body.replace("url(#h)", "#211020").replace("url(#g)", "#211020").replace('stroke="#170a08"', 'stroke="#190c18"').replace('stroke="#3a1f08"', 'stroke="#170a16"')
    svg("damask.svg", 120, 180, f'<rect width="120" height="180" fill="#150b15"/>{body}', "")


if __name__ == "__main__":
    main()

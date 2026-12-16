"""Arte do comunicado em imagem (2240 × 1386, o mesmo formato do modelo da Via3), com a identidade da OneWay IT.

O Outlook desmonta layouts em HTML (cantos, alturas, espaçamentos e fontes), então o e-mail leva esta arte como imagem:
fica idêntica em qualquer programa. Desenho em coordenadas do modelo (2000 × 1238) × 1,12, com superamostragem 2x.
Fonte Poppins (OFL) em static/fontes; ícone do WhatsApp desenhado a partir do traço oficial (Simple Icons, CC0)."""
import io
import math
import re
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

BASE = Path(__file__).resolve().parent.parent / "static"
LARG, ALT = 2240, 1386
K = 1.12 * 2                      # coordenada do modelo → pixel (com superamostragem 2x)

TINTA, APOIO, FRACA = (18, 33, 44), (74, 91, 104), (107, 124, 137)
AZUL, AZUL_CLARO, AZUL_BORDA = (0, 118, 206), (238, 245, 252), (185, 214, 242)
LINHA, CINZA_FUNDO = (227, 230, 234), (245, 247, 250)
LAR, LAR_CLARO, LAR_BORDA, LAR_TEXTO = (234, 88, 12), (253, 238, 230), (245, 190, 159), (194, 65, 12)
VERDE = (37, 211, 102)

WA_PATH = ("M17.472 14.382c-.297-.149-1.758-.867-2.03-.967-.273-.099-.471-.148-.67.15-.197.297-.767.966-.94 1.164-.173.199-.347.223-.644.075"
           "-.297-.15-1.255-.463-2.39-1.475-.883-.788-1.48-1.761-1.653-2.059-.173-.297-.018-.458.13-.606.134-.133.298-.347.446-.52.149-.174.198"
           "-.298.298-.497.099-.198.05-.371-.025-.52-.075-.149-.669-1.612-.916-2.207-.242-.579-.487-.5-.669-.51-.173-.008-.371-.01-.57-.01-.198 0"
           "-.52.074-.792.372-.272.297-1.04 1.016-1.04 2.479 0 1.462 1.065 2.875 1.213 3.074.149.198 2.096 3.2 5.077 4.487.709.306 1.262.489 1.694"
           ".625.712.227 1.36.195 1.871.118.571-.085 1.758-.719 2.006-1.413.248-.694.248-1.289.173-1.413-.074-.124-.272-.198-.57-.347m-5.421 7.403h"
           "-.004a9.87 9.87 0 01-5.031-1.378l-.361-.214-3.741.982.998-3.648-.235-.374a9.86 9.86 0 01-1.51-5.26c.001-5.45 4.436-9.884 9.888-9.884 "
           "2.64 0 5.122 1.03 6.988 2.898a9.825 9.825 0 012.893 6.994c-.003 5.45-4.437 9.884-9.885 9.884m8.413-18.297A11.815 11.815 0 0012.05 0"
           "C5.495 0 .16 5.335.157 11.892c0 2.096.547 4.142 1.588 5.945L.057 24l6.305-1.654a11.882 11.882 0 005.683 1.448h.005c6.554 0 11.89"
           "-5.335 11.893-11.893a11.821 11.821 0 00-3.48-8.413Z")


def s(v: float) -> int:
    return int(round(v * K))


@lru_cache(maxsize=None)
def fonte(peso: str, tam: float) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(BASE / "fontes" / f"Poppins-{peso}.ttf"), s(tam))


# ---------------------------------------------------------------- texto rico: [(texto, "n"|"b"|"azul"|"bazul")]
ESTILO = {"n": ("Regular", APOIO), "b": ("SemiBold", TINTA), "azul": ("Regular", AZUL), "bazul": ("SemiBold", AZUL),
          "t": ("Bold", TINTA), "tazul": ("Bold", AZUL)}


def _palavras(segs):
    for txt, est in segs:
        for i, p in enumerate(re.split(r"(\s+)", txt)):
            if p:
                yield p, est


def rico(d: ImageDraw.ImageDraw, x, y, segs, tam, larg, entre, base=None):
    """Escreve texto com trechos em negrito/azul, quebrando linha em `larg`. Devolve o y depois da última linha."""
    linhas, atual, w = [], [], 0.0
    for p, est in _palavras(segs):
        peso, _ = ESTILO[est]
        pw = d.textlength(p, font=fonte(peso, tam))
        if p.isspace():
            if atual:
                atual.append((p, est)); w += pw
            continue
        if atual and w + pw > s(larg):
            while atual and atual[-1][0].isspace():
                atual.pop()
            linhas.append(atual); atual, w = [], 0.0
        atual.append((p, est)); w += pw
    if atual:
        linhas.append(atual)
    cy = s(y)
    for ln in linhas:
        cx = s(x)
        for p, est in ln:
            peso, cor = ESTILO[est]
            d.text((cx, cy), p, font=fonte(peso, tam), fill=cor)
            cx += d.textlength(p, font=fonte(peso, tam))
        cy += s(entre)
    return cy / K


def caber(d, texto, peso, maximo, minimo, larg):
    t = maximo
    while t > minimo and d.textlength(texto, font=fonte(peso, t)) > s(larg):
        t -= 1
    return t


# ---------------------------------------------------------------- ícones vetoriais
def _caixa(d, x0, y0, lado, raio, cor):
    d.rounded_rectangle([s(x0), s(y0), s(x0 + lado), s(y0 + lado)], radius=s(raio), fill=cor)


def icone_calendario(d, x0, y0, lado=66):
    _caixa(d, x0, y0, lado, 15, TINTA)
    u = lado / 80; b = (255, 255, 255)

    def P(a, c):
        return s(x0 + a * u), s(y0 + c * u)
    d.rounded_rectangle([*P(22, 25), *P(58, 58)], radius=s(6 * u), outline=b, width=s(4 * u))
    d.line([*P(22, 35), *P(58, 35)], fill=b, width=s(4 * u))
    for xx in (31, 49):
        d.line([*P(xx, 19), *P(xx, 29)], fill=b, width=s(4 * u))
    for cx in (31, 40, 49):
        for cy in (44, 51):
            d.ellipse([*P(cx - 2.3, cy - 2.3), *P(cx + 2.3, cy + 2.3)], fill=b)


def icone_conversa(d, x0, y0, lado=66):
    _caixa(d, x0, y0, lado, 15, TINTA)
    u = lado / 80; b = (255, 255, 255)

    def P(a, c):
        return s(x0 + a * u), s(y0 + c * u)
    d.rounded_rectangle([*P(19, 22), *P(61, 52)], radius=s(10 * u), outline=b, width=s(4 * u))
    d.polygon([P(28, 50), P(28, 62), P(40, 50)], fill=b)
    d.polygon([P(31, 50), P(31, 56), P(37, 50)], fill=TINTA)
    for cx in (31, 40, 49):
        d.ellipse([*P(cx - 3, 34), *P(cx + 3, 40)], fill=b)


def _parse_path(dd):
    tk = re.findall(r"[A-Za-z]|-?(?:\d+\.\d*|\.\d+|\d+)", dd); i = 0; cmd = None
    x = y = sx = sy = 0.0; subs, cur = [], []

    def num():
        nonlocal i
        v = float(tk[i]); i += 1
        return v

    def flag():
        nonlocal i
        t = tk[i]
        if len(t) > 1 and t[0] in "01" and t[1] != ".":
            tk[i] = t[1:]
            return int(t[0])
        i += 1
        return int(float(t))

    def arco(x1, y1, rx, ry, fa, fs, x2, y2):
        dx, dy = (x1 - x2) / 2, (y1 - y2) / 2
        lam = dx * dx / (rx * rx) + dy * dy / (ry * ry)
        if lam > 1:
            rx *= math.sqrt(lam); ry *= math.sqrt(lam)
        n_ = rx * rx * ry * ry - rx * rx * dy * dy - ry * ry * dx * dx
        co = math.sqrt(max(0, n_ / (rx * rx * dy * dy + ry * ry * dx * dx))) * (-1 if fa == fs else 1)
        cxp, cyp = co * rx * dy / ry, -co * ry * dx / rx
        cx, cy = cxp + (x1 + x2) / 2, cyp + (y1 + y2) / 2
        t1 = math.atan2((dy - cyp) / ry, (dx - cxp) / rx)
        t2 = math.atan2((-dy - cyp) / ry, (-dx - cxp) / rx)
        dt = t2 - t1
        if not fs and dt > 0:
            dt -= 2 * math.pi
        if fs and dt < 0:
            dt += 2 * math.pi
        n = max(8, int(abs(dt) / (math.pi / 60)))
        return [(cx + rx * math.cos(t1 + dt * k / n), cy + ry * math.sin(t1 + dt * k / n)) for k in range(1, n + 1)]
    while i < len(tk):
        if tk[i].isalpha():
            cmd = tk[i]; i += 1
            if cmd in "Zz":
                x, y = sx, sy; cur.append((x, y))
                continue
        rel = cmd.islower(); C = cmd.upper()
        if C == "M":
            nx, ny = num(), num()
            if rel:
                nx += x; ny += y
            if cur:
                subs.append(cur)
            cur = [(nx, ny)]; x, y = sx, sy = nx, ny; cmd = "l" if rel else "L"
        elif C == "L":
            nx, ny = num(), num()
            if rel:
                nx += x; ny += y
            x, y = nx, ny; cur.append((x, y))
        elif C == "H":
            v = num(); x = x + v if rel else v; cur.append((x, y))
        elif C == "V":
            v = num(); y = y + v if rel else v; cur.append((x, y))
        elif C == "C":
            p = [num() for _ in range(6)]
            if rel:
                p = [p[k] + (x if k % 2 == 0 else y) for k in range(6)]
            x0_, y0_ = x, y
            for st in range(1, 25):
                t = st / 24; a = (1 - t) ** 3; b_ = 3 * (1 - t) ** 2 * t; c = 3 * (1 - t) * t * t; e = t ** 3
                cur.append((a * x0_ + b_ * p[0] + c * p[2] + e * p[4], a * y0_ + b_ * p[1] + c * p[3] + e * p[5]))
            x, y = p[4], p[5]
        elif C == "A":
            rx, ry, _rot = num(), num(), num(); fa = flag(); fs = flag(); nx, ny = num(), num()
            if rel:
                nx += x; ny += y
            cur += arco(x, y, abs(rx), abs(ry), fa, fs, nx, ny); x, y = nx, ny
    if cur:
        subs.append(cur)
    return subs


def icone_whatsapp(img, x0, y0, lado):
    """Traço oficial do WhatsApp, branco, regra par-ímpar."""
    N = s(lado); esc = N / 24
    mask = Image.new("1", (N, N), 0)
    for sp in _parse_path(WA_PATH):
        m = Image.new("1", (N, N), 0)
        ImageDraw.Draw(m).polygon([(a * esc, b * esc) for a, b in sp], fill=1)
        mask = ImageChops.logical_xor(mask, m)
    branco = Image.new("RGBA", (N, N), (255, 255, 255, 255)); branco.putalpha(mask.convert("L"))
    img.alpha_composite(branco, (s(x0), s(y0)))


def seta(d, cx, cy, r=31):
    d.ellipse([s(cx - r), s(cy - r), s(cx + r), s(cy + r)], fill=TINTA)
    d.line([s(cx - 13), s(cy), s(cx + 9), s(cy)], fill=(255, 255, 255), width=s(5))
    d.polygon([(s(cx + 15), s(cy)), (s(cx + 3), s(cy - 11)), (s(cx + 3), s(cy + 11))], fill=(255, 255, 255))


# ---------------------------------------------------------------- arte
def desenhar(dados: dict) -> bytes:
    """dados: titulo1, titulo2, paragrafo [segs], antes (rót, valor), depois (rót, valor), quando [(rót, destaque)], urgencia [[segs]]."""
    W, H = s(2000), s(1238)
    # fundo: degradê suave nos quatro cantos (azul-claro em cima, pêssego embaixo à esquerda), como no modelo
    fundo = Image.new("RGB", (2, 2)); fundo.putdata([(240, 243, 249), (228, 237, 251), (251, 242, 237), (236, 242, 250)])
    img = fundo.resize((W, H), Image.BILINEAR).convert("RGBA")
    # sombra e cartão branco
    sombra = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(sombra).rounded_rectangle([s(73), s(75), s(1927), s(1182)], radius=s(44), fill=(16, 40, 70, 34))
    img.alpha_composite(sombra.filter(ImageFilter.GaussianBlur(s(18))))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([s(73), s(65), s(1927), s(1172)], radius=s(44), fill=(255, 255, 255))

    # logo oficial
    logo = Image.open(BASE / "ow-logo.png").convert("RGBA")
    lh = s(150); lw = int(logo.width * lh / logo.height)
    img.alpha_composite(logo.resize((lw, lh), Image.LANCZOS), (s(140), s(88)))

    # etiqueta laranja
    et = "AVISO IMPORTANTE"
    tw = d.textlength(et, font=fonte("SemiBold", 25)) / K
    d.rounded_rectangle([s(152), s(258), s(152 + tw + 100), s(316)], radius=s(29), fill=LAR_CLARO, outline=LAR_BORDA, width=s(2.5))
    d.ellipse([s(176), s(278), s(194), s(296)], fill=LAR)
    d.text((s(210), s(287)), et, font=fonte("SemiBold", 25), fill=LAR_TEXTO, anchor="lm")

    # título em duas linhas (preto + azul), no maior tamanho que cabe
    t = min(caber(d, dados["titulo1"], "Bold", 84, 50, 990), caber(d, dados["titulo2"], "Bold", 84, 50, 990))
    y = 352 + (84 - t) * 0.5
    d.text((s(150), s(y)), dados["titulo1"], font=fonte("Bold", t), fill=TINTA)
    y += t * 1.18
    d.text((s(150), s(y)), dados["titulo2"], font=fonte("Bold", t), fill=AZUL)
    y += t * 1.28 + 14

    # parágrafo
    y = rico(d, 152, y + 6, dados["paragrafo"], 31, 990, 52) + 40

    # faixa: sem expediente → atendimento normal
    if dados.get("antes") and dados.get("depois"):
        b0 = y
        d.rounded_rectangle([s(152), s(b0), s(578), s(b0 + 145)], radius=s(24), fill=(255, 255, 255), outline=LINHA, width=s(3))
        d.text((s(179), s(b0 + 30)), dados["antes"][0].upper(), font=fonte("SemiBold", 21), fill=APOIO)
        tv = caber(d, dados["antes"][1], "Bold", 32, 20, 380)
        d.text((s(179), s(b0 + 74)), dados["antes"][1], font=fonte("Bold", tv), fill=TINTA)
        seta(d, 626, b0 + 72)
        d.rounded_rectangle([s(675), s(b0), s(1143), s(b0 + 145)], radius=s(24), fill=AZUL_CLARO, outline=AZUL_BORDA, width=s(4))
        d.text((s(702), s(b0 + 30)), dados["depois"][0].upper(), font=fonte("SemiBold", 21), fill=AZUL)
        tv = caber(d, dados["depois"][1], "Bold", 32, 20, 420)
        d.text((s(702), s(b0 + 74)), dados["depois"][1], font=fonte("Bold", tv), fill=AZUL)
        y = b0 + 145 + 34

    # dúvidas + botão do WhatsApp
    d.rounded_rectangle([s(152), s(y), s(1143), s(y + 92)], radius=s(22), fill=CINZA_FUNDO)
    d.text((s(185), s(y + 46)), "Dúvidas? Fale com a gente:", font=fonte("Regular", 31), fill=APOIO, anchor="lm")
    bx0, bx1 = 690, 1129
    d.rounded_rectangle([s(bx0), s(y + 12), s(bx1), s(y + 80)], radius=s(16), fill=VERDE)
    icone_whatsapp(img, bx0 + 26, y + 46 - 20, 40)
    d = ImageDraw.Draw(img)
    d.text((s(bx0 + 84), s(y + 46)), "Falar no WhatsApp", font=fonte("Bold", 31), fill=(255, 255, 255), anchor="lm")
    d.text((s(bx1 - 32), s(y + 44)), "›", font=fonte("Bold", 34), fill=(255, 255, 255), anchor="mm")

    # coluna da direita: Quando
    x0, x1 = 1215, 1848
    topo = 115
    if dados.get("quando"):
        fim = topo + 125 + 53 * len(dados["quando"]) + 20
        d.rounded_rectangle([s(x0), s(topo), s(x1), s(fim)], radius=s(30), fill=(255, 255, 255), outline=LINHA, width=s(3))
        icone_calendario(d, 1249, topo + 33)
        d.text((s(1334), s(topo + 66)), "Quando", font=fonte("Medium", 35), fill=TINTA, anchor="lm")
        yy = topo + 125
        for rot, dest in dados["quando"]:
            rico(d, 1249, yy, [(rot + ", ", "t"), (dest, "tazul")], 30, 590, 53)
            yy += 53
        topo = fim + 34

    # Em caso de urgência
    if dados.get("urgencia"):
        alturas = []
        meio = Image.new("RGBA", (10, 10)); dm = ImageDraw.Draw(meio)
        for segs in dados["urgencia"]:
            alturas.append(rico(dm, 0, 0, segs, 29, 480, 40) + 23)
        fim = topo + 125 + sum(alturas) + 22
        d.rounded_rectangle([s(x0), s(topo), s(x1), s(fim)], radius=s(30), fill=(255, 255, 255), outline=LINHA, width=s(3))
        icone_conversa(d, 1249, topo + 33)
        d.text((s(1334), s(topo + 66)), "Em caso de urgência", font=fonte("Medium", 35), fill=TINTA, anchor="lm")
        yy = topo + 128
        for n, (segs, h) in enumerate(zip(dados["urgencia"], alturas), start=1):
            d.ellipse([s(1248), s(yy - 2), s(1292), s(yy + 42)], fill=AZUL_CLARO)
            d.text((s(1270), s(yy + 20)), str(n), font=fonte("SemiBold", 22), fill=AZUL, anchor="mm")
            rico(d, 1320, yy, segs, 29, 480, 40)
            yy += h

    # rodapé
    d.line([s(73), s(1070), s(1927), s(1070)], fill=(233, 236, 240), width=s(3))
    d.text((s(152), s(1122)), "OneWay IT Tecnologia  •  Tecnologia que impulsiona seu negócio", font=fonte("Regular", 29), fill=APOIO, anchor="lm")

    saida = img.convert("RGB").resize((LARG, ALT), Image.LANCZOS)
    buf = io.BytesIO(); saida.save(buf, "PNG", optimize=True)
    return buf.getvalue()

"""Cálculos geodésicos do georreferenciamento rural – conforme o Manual Técnico para Georreferenciamento
de Imóveis Rurais (MTGIR) 2ª ed., INCRA (Portaria 2.502/2022), item 3.8:

  3.8.3  área: fórmula de Gauss sobre coordenadas cartesianas locais (SGL), origem na média da parcela, em hectares;
  3.8.4  distância horizontal: dh = √(ΔX² + ΔY² + ΔZ² − Δh²), X, Y, Z geocêntricas e h altitude elipsoidal;
  3.8.5  azimute: problema geodésico inverso segundo Puissant, em graus sexagesimais.

Elipsoide GRS80 (SIRGAS 2000). Nada é arredondado aqui: só na formatação.
"""
import math

A = 6378137.0
F = 1 / 298.257222101
E2 = F * (2 - F)


def geocentricas(lat, lon, h):
    la, lo = math.radians(lat), math.radians(lon)
    N = A / math.sqrt(1 - E2 * math.sin(la) ** 2)
    return ((N + h) * math.cos(la) * math.cos(lo), (N + h) * math.cos(la) * math.sin(lo), (N * (1 - E2) + h) * math.sin(la))


def distancia_horizontal(p, q):
    """p, q = (lat, lon, h) – MTGIR 3.8.4"""
    X1, Y1, Z1 = geocentricas(*p)
    X2, Y2, Z2 = geocentricas(*q)
    return math.sqrt((X1 - X2) ** 2 + (Y1 - Y2) ** 2 + (Z1 - Z2) ** 2 - (p[2] - q[2]) ** 2)


def azimute_puissant(p, q):
    """azimute geodésico de p para q (graus, 0–360) – problema inverso de Puissant (latitude média)"""
    f1, l1, f2, l2 = (math.radians(x) for x in (p[0], p[1], q[0], q[1]))
    df, dl = f2 - f1, l2 - l1
    fm = (f1 + f2) / 2
    w = math.sqrt(1 - E2 * math.sin(fm) ** 2)
    M, N = A * (1 - E2) / w ** 3, A / w
    x = dl * N * math.cos(fm)
    y = df * M * math.cos(dl / 2)
    gama = dl * math.sin(fm) / math.cos(df / 2) + dl ** 3 / 12 * (math.sin(fm) * math.cos(fm) ** 2)
    azm = math.atan2(x, y)                      # azimute no ponto médio
    return math.degrees(azm - gama / 2) % 360


def local_sgl(pts):
    """pts = [(lat, lon, h)] -> coordenadas e, n, u no SGL com origem na média geocêntrica (MTGIR 3.8.1)"""
    G = [geocentricas(*p) for p in pts]
    X0 = sum(g[0] for g in G) / len(G)
    Y0 = sum(g[1] for g in G) / len(G)
    Z0 = sum(g[2] for g in G) / len(G)
    p0 = math.sqrt(X0 ** 2 + Y0 ** 2)
    lo0 = math.atan2(Y0, X0)
    la0 = math.atan2(Z0, p0 * (1 - E2))
    for _ in range(10):                          # latitude geodésica da origem
        N0 = A / math.sqrt(1 - E2 * math.sin(la0) ** 2)
        h0 = p0 / math.cos(la0) - N0
        la0 = math.atan2(Z0, p0 * (1 - E2 * N0 / (N0 + h0)))
    sl, cl, sf, cf = math.sin(lo0), math.cos(lo0), math.sin(la0), math.cos(la0)
    out = []
    for X, Y, Z in G:
        dX, dY, dZ = X - X0, Y - Y0, Z - Z0
        out.append((-sl * dX + cl * dY, -sf * cl * dX - sf * sl * dY + cf * dZ, cf * cl * dX + cf * sl * dY + sf * dZ))
    return out


def area_sgl(pts):
    """área (m²) pela fórmula de Gauss no SGL – MTGIR 3.8.3"""
    L = local_sgl(pts)
    s = 0.0
    for i in range(len(L)):
        e1, n1, _ = L[i]
        e2, n2, _ = L[(i + 1) % len(L)]
        s += e1 * n2 - e2 * n1
    return abs(s) / 2

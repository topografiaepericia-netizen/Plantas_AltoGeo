"""MDT (malha triangular) e curvas de nível – Gerador de Plantas ALTO GEO.

Regras (memória do projeto):
- usa todos os pontos de campo, salvo exclusão autorizada; pontos repetidos na mesma posição entram uma vez;
- linhas de quebra só em feições reais confirmadas (nunca pontos "divisa" internos);
- curvas arredondadas (Catmull-Rom centrípeta) passando EXATAMENTE pelos vértices da curva linear do TIN,
  sem mudar posição nem cota; onde o arredondamento cruzaria outra curva, o trecho volta a ser reto;
- curvas restritas à região (terreno + via levantada), sem cruzamentos.
"""
import math

import numpy as np
from matplotlib.tri import LinearTriInterpolator, Triangulation
from shapely.geometry import LineString, Point, Polygon
from shapely.strtree import STRtree


class MDT:
    def __init__(self, pontos, excluir=(), tol=0.02):
        """tol: pontos a menos de tol metros de um ponto já aceito entram uma vez só (o primeiro)"""
        self.descartados = []
        aceitos = []
        for o in pontos:
            if o['n'] in excluir or o.get('Z') is None:
                continue
            dup = next((a for a in aceitos if abs(a['E'] - o['E']) < tol and abs(a['N'] - o['N']) < tol), None)
            if dup is not None:
                if abs(dup['Z'] - o['Z']) > 0.001 and dup['n'] != o['n']:
                    self.descartados.append((o['n'], dup['n'], o['Z'], dup['Z']))
                continue
            aceitos.append(o)
        self.pontos = aceitos
        self.xyz = np.array([[o['E'], o['N'], o['Z']] for o in self.pontos])
        self.tri = Triangulation(self.xyz[:, 0], self.xyz[:, 1])
        self.iz = LinearTriInterpolator(self.tri, self.xyz[:, 2])
        self.casco = Polygon(self.xyz[:, :2]).convex_hull if len(self.xyz) > 2 else None
        from shapely.geometry import MultiPoint
        self.casco = MultiPoint([tuple(p) for p in self.xyz[:, :2]]).convex_hull
        err = max(abs(float(self.iz(x, y)) - z) for x, y, z in self.xyz)
        assert err < 1e-6, 'TIN não reproduz as cotas dos pontos'

    def z(self, x, y):
        v = self.iz(x, y)
        return None if np.ma.is_masked(v) else float(v)

    def curvas(self, regiao, eq=0.5, mestra=2.5):
        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        z = self.xyz[:, 2]
        niveis = np.arange(math.ceil(z.min() / eq) * eq, z.max(), eq)
        cs = plt.tricontour(self.tri, z, levels=niveis)
        raw = []
        for lev, segs in zip(cs.levels, cs.allsegs):
            for sg in segs:
                if len(sg) >= 2:
                    raw.append((float(lev), [tuple(p) for p in sg], math.dist(sg[0], sg[-1]) < 1e-9))
        plt.close('all')
        wts = []
        for lev, sg, cl in raw:
            m = len(sg) - (1 if cl else 0)
            wts.append([1.0] * (m if cl else len(sg) - 1))
        for _ in range(15):
            pcs_all = [_catmull(sg, cl, wts[k]) for k, (lev, sg, cl) in enumerate(raw)]
            geoms, owner = [], []
            for k, pcs in enumerate(pcs_all):
                for i, pc in enumerate(pcs):
                    geoms.append(LineString(pc))
                    owner.append((k, i))
            tree = STRtree(geoms)
            bad = set()
            for gi, g in enumerate(geoms):
                for gj in tree.query(g):
                    if gj <= gi:
                        continue
                    (k1, i1), (k2, i2) = owner[gi], owner[gj]
                    if k1 == k2:
                        nseg = len(pcs_all[k1])
                        adj = abs(i1 - i2) == 1 or (raw[k1][2] and abs(i1 - i2) == nseg - 1)
                        if not adj and g.intersects(geoms[gj]):
                            bad |= {(k1, i1), (k2, i2)}
                    elif g.intersects(geoms[gj]):
                        bad |= {(k1, i1), (k2, i2)}
            if not bad:
                break
            for k, i in bad:
                wts[k][i] = max(0.0, wts[k][i] - 0.2)
        suaves = []
        for (lev, sg, cl), pcs in zip(raw, pcs_all):
            pts = [pcs[0][0]]
            for pc in pcs:
                pts += pc[1:]
            assert max(LineString(pts).distance(Point(p)) for p in sg) < 1e-6
            suaves.append((lev, pts))
        # garantia final: se ainda houver cruzamento, a curva volta ao traçado linear do TIN (sem arredondar)
        self.cruzamentos = 0
        for i in range(len(suaves)):
            for j in range(i + 1, len(suaves)):
                if suaves[i][0] != suaves[j][0] and LineString(suaves[i][1]).intersects(LineString(suaves[j][1])):
                    suaves[i] = (raw[i][0], raw[i][1])
                    suaves[j] = (raw[j][0], raw[j][1])
                    if LineString(suaves[i][1]).intersects(LineString(suaves[j][1])):
                        self.cruzamentos += 1
        out = []
        for lev, pts in suaves:
            g = LineString(pts).intersection(regiao)
            parts = [g] if g.geom_type == 'LineString' else [q for q in getattr(g, 'geoms', []) if q.geom_type == 'LineString']
            for q in parts:
                if q.length > 0.05:
                    out.append(dict(z=round(lev, 3), coords=list(q.coords),
                                    mestra=abs(lev / mestra - round(lev / mestra)) < 1e-6))
        return out


def _catmull(P, closed, wts, n=8):
    P = [tuple(p) for p in P]
    if closed and P[0] == P[-1]:
        P = P[:-1]
    segs = len(P) if closed else len(P) - 1
    if len(P) < 3:
        return [[P[i], P[(i + 1) % len(P)]] for i in range(segs)]
    ext = [P[-1]] + P + [P[0], P[1]] if closed else [P[0]] + P + [P[-1]]
    pieces = []
    for i in range(segs):
        p0, p1, p2, p3 = (np.array(ext[i + k]) for k in range(4))
        w = wts[i]
        t0 = 0.0
        t1 = t0 + max(np.linalg.norm(p1 - p0), 1e-9) ** 0.5
        t2 = t1 + max(np.linalg.norm(p2 - p1), 1e-9) ** 0.5
        t3 = t2 + max(np.linalg.norm(p3 - p2), 1e-9) ** 0.5
        pc = []
        for t in np.linspace(t1, t2, n + 1):
            A1 = (t1 - t) / (t1 - t0) * p0 + (t - t0) / (t1 - t0) * p1
            A2 = (t2 - t) / (t2 - t1) * p1 + (t - t1) / (t2 - t1) * p2
            A3 = (t3 - t) / (t3 - t2) * p2 + (t - t2) / (t3 - t2) * p3
            B1 = (t2 - t) / (t2 - t0) * A1 + (t - t0) / (t2 - t0) * A2
            B2 = (t3 - t) / (t3 - t1) * A2 + (t - t1) / (t3 - t1) * A3
            cr = (t2 - t) / (t2 - t1) * B1 + (t - t1) / (t2 - t1) * B2
            ln = p1 + (p2 - p1) * (t - t1) / (t2 - t1)
            pc.append(tuple(w * cr + (1 - w) * ln))
        pc[0] = tuple(p1)
        pc[-1] = tuple(p2)
        pieces.append(pc)
    return pieces

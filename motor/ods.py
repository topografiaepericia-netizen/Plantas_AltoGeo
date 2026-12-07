"""Leitura e escrita de células numa planilha ODS existente, preservando estilos, validações,
controles de formulário e proteção (edição direta do content.xml, sem LibreOffice)."""
import copy
import io
import re
import zipfile
from xml.etree import ElementTree as ET

NS = {
    'office': 'urn:oasis:names:tc:opendocument:xmlns:office:1.0',
    'table': 'urn:oasis:names:tc:opendocument:xmlns:table:1.0',
    'text': 'urn:oasis:names:tc:opendocument:xmlns:text:1.0',
}
T = '{%s}' % NS['table']
X = '{%s}' % NS['text']
O = '{%s}' % NS['office']


def _registrar_ns(xml_bytes):
    """mantém os prefixos originais do documento ao regravar"""
    for pfx, uri in re.findall(rb'xmlns:([A-Za-z0-9_\-]+)="([^"]+)"', xml_bytes[:20000]):
        ET.register_namespace(pfx.decode(), uri.decode())


def col_idx(ref):
    m = re.match(r'([A-Z]+)(\d+)$', ref)
    c = 0
    for ch in m.group(1):
        c = c * 26 + ord(ch) - 64
    return int(m.group(2)) - 1, c - 1          # (linha, coluna) base 0


class Planilha:
    def __init__(self, caminho):
        self.caminho = caminho
        with zipfile.ZipFile(caminho) as z:
            self.arquivos = {n: z.read(n) for n in z.namelist()}
            self.infos = {i.filename: i for i in z.infolist()}
        raw = self.arquivos['content.xml']
        _registrar_ns(raw)
        self.root = ET.fromstring(raw)

    # ---------------------------------------------------------------- navegação
    def aba(self, nome):
        for t in self.root.iter(T + 'table'):
            if t.get(T + 'name') == nome:
                return t
        raise KeyError(f'Aba não encontrada: {nome}')

    def abas(self):
        return [t.get(T + 'name') for t in self.root.iter(T + 'table')]

    @staticmethod
    def _linhas(tab):
        """filhos diretos que são linhas (incluindo dentro de table-header-rows / table-rows)"""
        out = []
        for ch in list(tab):
            if ch.tag == T + 'table-row':
                out.append((tab, ch))
            elif ch.tag in (T + 'table-header-rows', T + 'table-rows', T + 'table-row-group'):
                out += Planilha._linhas(ch)
        return out

    def _linha(self, tab, r):
        """devolve o elemento da linha r (base 0), dividindo repetições se preciso"""
        idx = 0
        for pai, row in self._linhas(tab):
            rep = int(row.get(T + 'number-rows-repeated', '1'))
            if idx + rep > r:
                if rep > 1:
                    pos = list(pai).index(row)
                    antes, depois = r - idx, idx + rep - r - 1
                    novos = []
                    if antes:
                        a = copy.deepcopy(row); a.set(T + 'number-rows-repeated', str(antes)); novos.append(a)
                    alvo = copy.deepcopy(row); alvo.attrib.pop(T + 'number-rows-repeated', None); novos.append(alvo)
                    if depois:
                        d = copy.deepcopy(row); d.set(T + 'number-rows-repeated', str(depois)); novos.append(d)
                    pai.remove(row)
                    for k, e in enumerate(novos):
                        pai.insert(pos + k, e)
                    return alvo
                return row
            idx += rep
        raise IndexError(f'Linha {r + 1} além do fim da aba')

    @staticmethod
    def _celula(row, c):
        idx = 0
        for cell in list(row):
            if cell.tag not in (T + 'table-cell', T + 'covered-table-cell'):
                continue
            rep = int(cell.get(T + 'number-columns-repeated', '1'))
            if idx + rep > c:
                if rep > 1:
                    pos = list(row).index(cell)
                    antes, depois = c - idx, idx + rep - c - 1
                    novos = []
                    if antes:
                        a = copy.deepcopy(cell); a.set(T + 'number-columns-repeated', str(antes)); novos.append(a)
                    alvo = copy.deepcopy(cell); alvo.attrib.pop(T + 'number-columns-repeated', None); novos.append(alvo)
                    if depois:
                        d = copy.deepcopy(cell); d.set(T + 'number-columns-repeated', str(depois)); novos.append(d)
                    row.remove(cell)
                    for k, e in enumerate(novos):
                        row.insert(pos + k, e)
                    return alvo
                return cell
            idx += rep
        raise IndexError(f'Coluna {c + 1} além do fim da linha')

    # ---------------------------------------------------------------- leitura / escrita
    def ler(self, aba, ref):
        r, c = col_idx(ref)
        tab = self.aba(aba)
        idx = 0
        for _, row in self._linhas(tab):
            rep = int(row.get(T + 'number-rows-repeated', '1'))
            if idx + rep > r:
                ci = 0
                for cell in row:
                    if cell.tag not in (T + 'table-cell', T + 'covered-table-cell'):
                        continue
                    crep = int(cell.get(T + 'number-columns-repeated', '1'))
                    if ci + crep > c:
                        return '\n'.join(''.join(p.itertext()) for p in cell.iter(X + 'p'))
                    ci += crep
                return ''
            idx += rep
        return ''

    def escrever(self, aba, ref, texto):
        """grava como TEXTO (equivale a 'colar especial – textos', como pede o manual do SIGEF)"""
        r, c = col_idx(ref)
        cell = self._celula(self._linha(self.aba(aba), r), c)
        for k in [k for k in cell.attrib if k.startswith(O) or k == T + 'formula']:
            del cell.attrib[k]
        for ch in list(cell):
            cell.remove(ch)
        cell.set(O + 'value-type', 'string')
        cell.set('{urn:org:documentfoundation:names:experimental:calc:xmlns:calcext:1.0}value-type', 'string')
        p = ET.SubElement(cell, X + 'p')
        p.text = str(texto)

    def salvar(self, destino):
        self.arquivos['content.xml'] = ET.tostring(self.root, xml_declaration=True, encoding='UTF-8')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, 'w') as z:
            # 'mimetype' primeiro e sem compressão (exigência do formato ODF)
            z.writestr(zipfile.ZipInfo('mimetype'), self.arquivos['mimetype'], compress_type=zipfile.ZIP_STORED)
            for n, dados in self.arquivos.items():
                if n == 'mimetype':
                    continue
                z.writestr(n, dados, compress_type=zipfile.ZIP_DEFLATED)
        open(destino, 'wb').write(buf.getvalue())

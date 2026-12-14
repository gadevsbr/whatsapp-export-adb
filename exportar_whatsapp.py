#!/usr/bin/env python3
"""
Exporta conversas do WhatsApp (comum ou Business) via ADB, automatizando a
tela do próprio aparelho — sem root e sem enviar nenhuma mensagem.

Fluxo por conversa:
  lista de conversas -> abre a conversa -> menu -> Mais -> Exportar conversa
  -> Sem mídia (ou com mídia) -> compartilhar para Arquivos/Drive -> Salvar
  -> adb pull do arquivo de /sdcard/Download -> volta para a lista.

O WhatsApp não exporta por período, então o export traz o histórico inteiro
e este script filtra localmente pelo intervalo pedido (padrão:
05/05/2026 a hoje) e gera um relatório de candidatas a "reserva fechada
sem voucher".

Uso rápido:
  python exportar_whatsapp.py --diagnostico      # só olha a tela, não exporta
  python exportar_whatsapp.py --limite 1         # testa com 1 conversa
  python exportar_whatsapp.py --incluir-arquivadas
  python exportar_whatsapp.py --somente-analisar # reanalisa o que já baixou
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import shlex
import shutil
import subprocess
import sys
import time
import unicodedata
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

# --------------------------------------------------------------------------
# Utilidades de texto / data
# --------------------------------------------------------------------------

def norm(s: str) -> str:
    """minúsculas, sem acento, espaços colapsados — para comparar rótulos."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", s.lower()).strip()


def parse_data_br(s: str) -> date:
    return datetime.strptime(s.strip(), "%d/%m/%Y").date()


def sanitizar_nome(s: str, limite: int = 60) -> str:
    s = re.sub(r'[\\/:*?"<>|\n\r\t]+', "_", s or "conversa").strip(" .")
    return (s[:limite].strip() or "conversa")


# --------------------------------------------------------------------------
# ADB
# --------------------------------------------------------------------------

class ErroADB(RuntimeError):
    pass


def resolver_adb(especificado: str | None = None,
                 pasta_script: Path | None = None) -> str:
    """Acha o adb: --adb explícito > pasta do projeto > PATH.

    No Windows o adb.exe precisa das DLLs AdbWinApi.dll e AdbWinUsbApi.dll
    na mesma pasta; o baixar_adb.bat deixa os três em platform-tools/.
    """
    if especificado:
        return especificado
    pasta = pasta_script or Path(__file__).resolve().parent
    for candidato in (pasta / "platform-tools" / "adb.exe",
                      pasta / "adb.exe",
                      pasta / "platform-tools" / "adb",
                      pasta / "adb"):
        if candidato.is_file():
            return str(candidato)
    return shutil.which("adb") or "adb"


class ADB:
    def __init__(self, adb_path: str = "adb", serial: str | None = None):
        self.base = [adb_path]
        if serial:
            self.base += ["-s", serial]

    def run(self, *args: str, timeout: int = 60, binario: bool = False):
        try:
            r = subprocess.run(
                self.base + list(args),
                capture_output=True,
                timeout=timeout,
            )
        except FileNotFoundError:
            raise ErroADB(
                "adb não encontrado. No Windows, rode baixar_adb.bat na "
                "pasta do projeto (baixa o adb oficial com as DLLs para "
                "platform-tools\\). Ou instale o Android Platform Tools e "
                "deixe o adb no PATH."
            )
        except subprocess.TimeoutExpired:
            raise ErroADB(f"adb demorou demais: {' '.join(args)}")
        if binario:
            return r
        saida = r.stdout.decode("utf-8", "replace")
        if r.returncode != 0:
            erro = r.stderr.decode("utf-8", "replace").strip()
            raise ErroADB(f"adb {' '.join(args)} falhou: {erro or saida.strip()}")
        return saida

    def shell(self, comando: str, timeout: int = 60) -> str:
        return self.run("shell", comando, timeout=timeout)

    def verificar_dispositivo(self) -> str:
        saida = self.run("devices")
        linhas = [l for l in saida.splitlines()[1:] if l.strip()]
        prontos = [l.split()[0] for l in linhas if l.rstrip().endswith("\tdevice")]
        nao_autorizados = [l for l in linhas if "unauthorized" in l]
        if nao_autorizados:
            raise ErroADB(
                "Celular conectado mas não autorizado. Desbloqueie a tela e "
                "aceite o aviso 'Permitir depuração USB'."
            )
        if not prontos:
            raise ErroADB(
                "Nenhum celular via ADB. Confira o cabo, a depuração USB "
                "ativada e rode 'adb devices'."
            )
        if len(prontos) > 1 and "-s" not in self.base:
            raise ErroADB(
                f"Mais de um aparelho conectado ({', '.join(prontos)}). "
                "Escolha um com --serial."
            )
        return prontos[0]

    # -- entrada -----------------------------------------------------------
    def tap(self, x: int, y: int, pausa: float = 0.9):
        self.shell(f"input tap {int(x)} {int(y)}")
        time.sleep(pausa)

    def swipe(self, x1: int, y1: int, x2: int, y2: int, dur_ms: int = 550, pausa: float = 1.0):
        self.shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {dur_ms}")
        time.sleep(pausa)

    def voltar(self, pausa: float = 0.9):
        self.shell("input keyevent 4")  # BACK
        time.sleep(pausa)

    def tamanho_tela(self) -> tuple[int, int]:
        m = re.search(r"(\d+)x(\d+)", self.shell("wm size"))
        if m:
            return int(m.group(1)), int(m.group(2))
        return 1080, 2400

    # -- hierarquia de tela -------------------------------------------------
    def dump_xml(self) -> str:
        self.shell("uiautomator dump /sdcard/wa_dump.xml >/dev/null 2>&1", timeout=30)
        r = self.run("exec-out", "cat", "/sdcard/wa_dump.xml", binario=True, timeout=30)
        texto = r.stdout.decode("utf-8", "replace")
        inicio = texto.find("<?xml")
        if inicio < 0:
            inicio = texto.find("<hierarchy")
        if inicio < 0:
            raise ErroADB("Não consegui ler a tela (uiautomator dump vazio). "
                          "A tela está desbloqueada?")
        return texto[inicio:]

    def screenshot(self, destino: Path):
        r = self.run("exec-out", "screencap", "-p", binario=True, timeout=30)
        destino.write_bytes(r.stdout)


# --------------------------------------------------------------------------
# Nós da tela
# --------------------------------------------------------------------------

_BOUNDS = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")


@dataclass
class No:
    attrib: dict
    filhos: list["No"] = field(default_factory=list)

    @property
    def texto(self) -> str:
        return (self.attrib.get("text") or "").strip()

    @property
    def desc(self) -> str:
        return (self.attrib.get("content-desc") or "").strip()

    @property
    def rid(self) -> str:
        return (self.attrib.get("resource-id") or "").split("/")[-1]

    @property
    def clicavel(self) -> bool:
        return self.attrib.get("clickable") == "true"

    @property
    def bounds(self) -> tuple[int, int, int, int]:
        m = _BOUNDS.match(self.attrib.get("bounds") or "")
        if not m:
            return (0, 0, 0, 0)
        return tuple(int(v) for v in m.groups())  # type: ignore[return-value]

    @property
    def centro(self) -> tuple[int, int]:
        l, t, r, b = self.bounds
        return (l + r) // 2, (t + b) // 2

    def todos(self):
        yield self
        for f in self.filhos:
            yield from f.todos()


def parse_tela(xml_texto: str) -> No:
    raiz_xml = ET.fromstring(xml_texto)

    def converter(el) -> No:
        no = No(attrib=dict(el.attrib))
        no.filhos = [converter(f) for f in el]
        return no

    return converter(raiz_xml)


def achar_rotulo(raiz: No, rotulos: list[str], exato: bool = False,
                 y_min: int = 0, y_max: int = 10**9) -> No | None:
    """Acha nó cujo texto ou content-desc casa com algum rótulo (sem acento)."""
    alvos = [norm(r) for r in rotulos]
    candidatos = []
    for no in raiz.todos():
        for valor in (no.texto, no.desc):
            if not valor:
                continue
            v = norm(valor)
            casa = v in alvos if exato else any(a in v for a in alvos)
            if casa and y_min <= no.centro[1] <= y_max:
                candidatos.append(no)
                break
    if not candidatos:
        return None
    # prefere o menor nó (o item do menu, não o contêiner)
    candidatos.sort(key=lambda n: (n.bounds[2] - n.bounds[0]) * (n.bounds[3] - n.bounds[1]))
    return candidatos[0]


def esperar_rotulo(adb: ADB, rotulos: list[str], timeout: float = 12,
                   exato: bool = False) -> tuple[No, No] | tuple[None, No]:
    fim = time.time() + timeout
    raiz = parse_tela(adb.dump_xml())
    while True:
        no = achar_rotulo(raiz, rotulos, exato=exato)
        if no is not None:
            return no, raiz
        if time.time() >= fim:
            return None, raiz
        time.sleep(0.7)
        raiz = parse_tela(adb.dump_xml())


# --------------------------------------------------------------------------
# Lista de conversas
# --------------------------------------------------------------------------

TITULOS_EXCLUIR = {
    "pesquisar", "search", "meta ai", "conversas", "chats", "atualizacoes",
    "updates", "ligacoes", "calls", "comunidades", "communities",
    "ferramentas comerciais", "business tools",
}
TITULOS_ARQUIVADAS = {"arquivadas", "archived"}
_RE_DATA_ROTULO = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$")
_DIAS_SEMANA = {
    "segunda-feira": 0, "terca-feira": 1, "quarta-feira": 2,
    "quinta-feira": 3, "sexta-feira": 4, "sabado": 5, "domingo": 6,
    "monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3,
    "friday": 4, "saturday": 5, "sunday": 6,
}


def data_do_rotulo(rotulo: str, hoje: date) -> date | None:
    """Converte o rótulo de data da lista (Hoje/Ontem/31/12/2026/segunda...)."""
    v = norm(rotulo)
    if v in ("hoje", "today"):
        return hoje
    if v in ("ontem", "yesterday"):
        return hoje - timedelta(days=1)
    m = _RE_DATA_ROTULO.match(v)
    if m:
        d, mes, ano = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if ano < 100:
            ano += 2000
        try:
            return date(ano, mes, d)
        except ValueError:
            return None
    if v in _DIAS_SEMANA:
        delta = (hoje.weekday() - _DIAS_SEMANA[v]) % 7
        return hoje - timedelta(days=delta if delta else 7)
    if re.match(r"^\d{1,2}:\d{2}$", v):  # hora = hoje
        return hoje
    return None


@dataclass
class LinhaConversa:
    titulo: str
    trecho: str
    rotulo_data: str
    bounds: tuple[int, int, int, int]
    arquivadas: bool = False

    @property
    def chave(self) -> str:
        base = f"{norm(self.titulo)}|{norm(self.trecho)}|{norm(self.rotulo_data)}"
        return hashlib.sha1(base.encode()).hexdigest()[:12]


def detectar_linhas(raiz: No, largura: int, altura: int) -> list[LinhaConversa]:
    linhas: list[LinhaConversa] = []
    for no in raiz.todos():
        l, t, r, b = no.bounds
        w, h = r - l, b - t
        if w <= 0 or h <= 0:
            continue
        rid = no.rid
        conhecida = (
            "contact_row" in rid or "conversations_row" in rid
            or rid in ("chat_list_row", "conversation_row")
        )
        generica = (
            no.clicavel and w > 0.82 * largura
            and 0.055 * altura < h < 0.22 * altura
            and t > 0.10 * altura and b < 0.92 * altura
        )
        if not (conhecida or generica):
            continue
        textos = [n for n in no.todos() if n is not no and n.texto]
        if not textos:
            continue
        # título: nó com rid de nome, senão o texto mais alto à esquerda
        titulo_no = next(
            (n for n in textos if "contact_name" in n.rid
             or "conversation_name" in n.rid or n.rid.endswith("_title")),
            None,
        )
        if titulo_no is None:
            esquerda = [n for n in textos if n.bounds[0] < 0.65 * largura]
            if not esquerda:
                continue
            titulo_no = min(esquerda, key=lambda n: (n.bounds[1], n.bounds[0]))
        titulo = titulo_no.texto
        if norm(titulo) in TITULOS_EXCLUIR:
            continue
        # rótulo de data: texto no canto superior direito
        rotulo = ""
        for n in textos:
            if n.bounds[0] > 0.68 * largura and n.bounds[1] < t + 0.45 * h:
                if data_do_rotulo(n.texto, date.today()) is not None:
                    rotulo = n.texto
                    break
        # trecho: texto mais longo abaixo do título
        abaixo = [n.texto for n in textos
                  if n is not titulo_no and n.bounds[1] >= titulo_no.bounds[1]
                  and norm(n.texto) != norm(rotulo)]
        trecho = max(abaixo, key=len) if abaixo else ""
        linhas.append(LinhaConversa(
            titulo=titulo, trecho=trecho, rotulo_data=rotulo,
            bounds=(l, t, r, b),
            arquivadas=norm(titulo) in TITULOS_ARQUIVADAS,
        ))
    # remove duplicatas aninhadas (mesmo título, topo quase igual)
    linhas.sort(key=lambda x: x.bounds[1])
    unicas: list[LinhaConversa] = []
    for linha in linhas:
        if any(norm(u.titulo) == norm(linha.titulo)
               and abs(u.bounds[1] - linha.bounds[1]) < 12 for u in unicas):
            continue
        unicas.append(linha)
    return unicas


def eh_lista_conversas(raiz: No, largura: int, altura: int) -> bool:
    if any("contact_row" in n.rid or "conversations_row" in n.rid
           for n in raiz.todos()):
        return True
    tem_conversas = achar_rotulo(raiz, ["Conversas", "Chats"], exato=True)
    tem_outra_aba = achar_rotulo(
        raiz, ["Atualizações", "Ligações", "Updates", "Calls"], exato=True)
    return bool(tem_conversas and tem_outra_aba)


# --------------------------------------------------------------------------
# Exportação de uma conversa
# --------------------------------------------------------------------------

ROTULOS = {
    "mais_opcoes": ["Mais opções", "More options"],
    "mais": ["Mais", "More"],
    "exportar": ["Exportar conversa", "Export chat"],
    "sem_midia": ["Sem mídia", "Without media"],
    "com_midia": ["Incluir mídia", "Include media"],
    "salvar": ["Salvar", "Save"],
}
DESTINOS = {
    "arquivos": ["Salvar em Arquivos", "Arquivos", "Save to Files", "Files"],
    "drive": ["Salvar no Drive", "Drive", "Save to Drive"],
}
PREFIXOS_EXPORT = ("Conversa do WhatsApp", "WhatsApp Chat")


class Exportador:
    def __init__(self, adb: ADB, args, saida: Path, estado: dict):
        self.adb = adb
        self.args = args
        self.saida = saida
        self.estado = estado
        self.largura, self.altura = adb.tamanho_tela()
        self.pacote = ""

    # -- arquivos no aparelho ----------------------------------------------
    def listar_download(self) -> set[str]:
        saida = self.adb.shell("ls -1 /sdcard/Download 2>/dev/null || true")
        return {l.strip() for l in saida.splitlines() if l.strip()}

    def mover_exports_antigos(self):
        self.adb.shell("mkdir -p /sdcard/Download/whatsapp-export-processados")
        for nome in self.listar_download():
            if nome.startswith(PREFIXOS_EXPORT):
                origem = shlex.quote(f"/sdcard/Download/{nome}")
                self.adb.shell(
                    f"mv {origem} /sdcard/Download/whatsapp-export-processados/ "
                    "2>/dev/null || true")

    # -- navegação -----------------------------------------------------------
    def abrir_whatsapp(self):
        pacotes = self.adb.shell("pm list packages")
        instalados = [p for p in ("com.whatsapp.w4b", "com.whatsapp")
                      if f"package:{p}" in pacotes]
        if not instalados:
            raise ErroADB("WhatsApp não encontrado no aparelho.")
        if self.args.pacote != "auto":
            if self.args.pacote not in instalados:
                raise ErroADB(f"Pacote {self.args.pacote} não instalado.")
            self.pacote = self.args.pacote
        elif len(instalados) == 2 and sys.stdin.isatty():
            escolha = input(
                "Dois WhatsApps instalados. [1] Business  [2] Comum: ").strip()
            self.pacote = "com.whatsapp" if escolha == "2" else "com.whatsapp.w4b"
        else:
            self.pacote = instalados[0]
        print(f"Usando {self.pacote}")
        self.adb.shell("input keyevent 224")  # acorda a tela
        self.adb.shell("wm dismiss-keyguard 2>/dev/null || true")
        self.adb.shell(
            f"monkey -p {self.pacote} -c android.intent.category.LAUNCHER 1 "
            ">/dev/null 2>&1")
        time.sleep(3)
        raiz = parse_tela(self.adb.dump_xml())
        if achar_rotulo(raiz, ["desbloqueie", "unlock", "impressão digital",
                               "fingerprint", "PIN"]):
            input("Desbloqueie o WhatsApp/celular e aperte Enter aqui... ")
            time.sleep(1.5)

    def voltar_para_lista(self):
        for _ in range(5):
            raiz = parse_tela(self.adb.dump_xml())
            if eh_lista_conversas(raiz, self.largura, self.altura):
                return
            self.adb.voltar()
        # último recurso: relança o app
        self.adb.shell(
            f"monkey -p {self.pacote} -c android.intent.category.LAUNCHER 1 "
            ">/dev/null 2>&1")
        time.sleep(2.5)

    def diagnostico(self, nome: str):
        pasta = self.saida / "diagnosticos"
        pasta.mkdir(parents=True, exist_ok=True)
        carimbo = datetime.now().strftime("%H%M%S")
        try:
            (pasta / f"{nome}-{carimbo}.xml").write_text(
                self.adb.dump_xml(), encoding="utf-8")
            self.adb.screenshot(pasta / f"{nome}-{carimbo}.png")
        except Exception:
            pass

    # -- uma conversa ---------------------------------------------------------
    def exportar_conversa(self, linha: LinhaConversa) -> Path:
        adb = self.adb
        self.mover_exports_antigos()
        antes = self.listar_download()

        l, t, r, b = linha.bounds
        adb.tap(int(l + 0.55 * (r - l)), (t + b) // 2, pausa=1.6)

        # confirma que entrou numa conversa (campo de mensagem ou menu)
        no_menu, raiz = esperar_rotulo(adb, ROTULOS["mais_opcoes"], timeout=8)
        if no_menu is None and achar_rotulo(raiz, ["Mensagem", "Message"]) is None:
            raise ErroADB("não abriu a conversa (tela inesperada)")
        if no_menu is not None:
            adb.tap(*no_menu.centro, pausa=1.1)
        else:
            adb.tap(int(0.96 * self.largura), int(0.07 * self.altura), pausa=1.1)

        # menu -> Exportar conversa (direto ou via "Mais")
        no_exportar, raiz = esperar_rotulo(adb, ROTULOS["exportar"], timeout=5)
        if no_exportar is None:
            no_mais = achar_rotulo(raiz, ROTULOS["mais"], exato=True)
            if no_mais is not None:
                adb.tap(*no_mais.centro, pausa=1.1)
                no_exportar, raiz = esperar_rotulo(
                    adb, ROTULOS["exportar"], timeout=6)
        if no_exportar is None:
            # caminho alternativo: perfil da conversa (toca no nome no topo)
            adb.voltar()
            adb.tap(int(0.40 * self.largura), int(0.07 * self.altura), pausa=1.4)
            for _ in range(5):
                no_exportar, _ = esperar_rotulo(adb, ROTULOS["exportar"], timeout=3)
                if no_exportar is not None:
                    break
                adb.swipe(self.largura // 2, int(0.78 * self.altura),
                          self.largura // 2, int(0.35 * self.altura))
        if no_exportar is None:
            raise ErroADB("não achei 'Exportar conversa' "
                          "(grupo pode bloquear exportação)")
        adb.tap(*no_exportar.centro, pausa=1.4)

        # Sem mídia / Incluir mídia
        rotulo_midia = ROTULOS["com_midia" if self.args.midia == "com" else "sem_midia"]
        no_midia, _ = esperar_rotulo(adb, rotulo_midia, timeout=8)
        if no_midia is not None:
            adb.tap(*no_midia.centro, pausa=1.8)

        # folha de compartilhamento -> destino
        no_destino = None
        for tentativa in range(3):
            no_destino, _ = esperar_rotulo(
                adb, DESTINOS[self.args.destino], timeout=6)
            if no_destino is not None:
                break
            adb.swipe(self.largura // 2, int(0.85 * self.altura),
                      self.largura // 2, int(0.45 * self.altura))
        if no_destino is None:
            raise ErroADB(f"destino '{self.args.destino}' não apareceu na "
                          "folha de compartilhamento")
        adb.tap(*no_destino.centro, pausa=2.0)

        # seletor de arquivos -> Salvar (não mude a pasta: fica em Download)
        no_salvar, _ = esperar_rotulo(adb, ROTULOS["salvar"], timeout=8, exato=True)
        if no_salvar is not None:
            adb.tap(*no_salvar.centro, pausa=1.5)
            # possível diálogo de substituir
            no_sub, _ = esperar_rotulo(
                adb, ["Substituir", "Replace"], timeout=3, exato=True)
            if no_sub is not None:
                adb.tap(*no_sub.centro, pausa=1.2)

        # espera o arquivo novo aparecer em Download e puxa
        fim = time.time() + 30
        novos: list[str] = []
        while time.time() < fim:
            novos = [n for n in self.listar_download() - antes
                     if n.lower().endswith((".txt", ".zip"))]
            if novos:
                break
            time.sleep(1.0)
        if not novos:
            raise ErroADB("exportação não gerou arquivo em Download")

        pasta_originais = self.saida / "originais"
        pasta_originais.mkdir(parents=True, exist_ok=True)
        destino_local = None
        for nome in sorted(novos):
            ext = Path(nome).suffix.lower()
            destino_local = pasta_originais / (
                f"{sanitizar_nome(linha.titulo)}__{linha.chave}{ext}")
            self.adb.run("pull", f"/sdcard/Download/{nome}",
                         str(destino_local), timeout=180)
            self.adb.shell(
                f"mv {shlex.quote('/sdcard/Download/' + nome)} "
                "/sdcard/Download/whatsapp-export-processados/ 2>/dev/null || true")
        assert destino_local is not None
        return destino_local

    # -- varredura da lista ---------------------------------------------------
    def varrer_lista(self, contexto: str, limite_restante: int) -> int:
        """Processa a lista visível rolando até o fim. Retorna quantas exportou."""
        processadas = self.estado.setdefault("processadas", {})
        exportadas = 0
        falhas_seguidas = 0
        assinaturas_vistas: list[tuple] = []
        rolou = False

        while exportadas < limite_restante:
            raiz = parse_tela(self.adb.dump_xml())
            linhas = [l for l in detectar_linhas(raiz, self.largura, self.altura)
                      if not l.arquivadas]
            if not linhas:
                print(f"[{contexto}] nenhuma conversa detectada na tela.")
                self.diagnostico(f"sem-linhas-{contexto}")
                break

            candidatas = []
            todas_antigas = True
            for linha in linhas:
                data_rotulo = data_do_rotulo(linha.rotulo_data, date.today())
                antiga = data_rotulo is not None and data_rotulo < self.args.inicio
                if not antiga:
                    todas_antigas = False
                if linha.chave in processadas:
                    continue
                if antiga:
                    processadas[linha.chave] = {
                        "titulo": linha.titulo, "status": "pulada_antiga",
                        "rotulo_data": linha.rotulo_data}
                    self.salvar_estado()
                    continue
                candidatas.append(linha)

            if not candidatas:
                if todas_antigas and rolou:
                    print(f"[{contexto}] chegou em conversas anteriores a "
                          f"{self.args.inicio:%d/%m/%Y}; parando.")
                    break
                assinatura = tuple(norm(l.titulo) for l in linhas)
                if assinatura in assinaturas_vistas[-2:]:
                    print(f"[{contexto}] fim da lista.")
                    break
                assinaturas_vistas.append(assinatura)
                self.adb.swipe(self.largura // 2, int(0.78 * self.altura),
                               self.largura // 2, int(0.32 * self.altura))
                rolou = True
                continue

            linha = candidatas[0]
            print(f"[{contexto}] exportando: {linha.titulo} "
                  f"({linha.rotulo_data or 'sem data'})")
            try:
                arquivo = self.exportar_conversa(linha)
                processadas[linha.chave] = {
                    "titulo": linha.titulo, "status": "ok",
                    "arquivo": arquivo.name,
                    "quando": datetime.now().isoformat(timespec="seconds")}
                exportadas += 1
                falhas_seguidas = 0
                print(f"  ok -> {arquivo.name}")
            except Exception as e:  # registra e segue; não trava a varredura
                processadas[linha.chave] = {
                    "titulo": linha.titulo, "status": "erro", "erro": str(e)}
                falhas_seguidas += 1
                print(f"  ERRO: {e}")
                self.diagnostico(f"erro-{sanitizar_nome(linha.titulo, 30)}")
            finally:
                self.salvar_estado()
                self.voltar_para_lista()
            if falhas_seguidas >= 3:
                print("3 falhas seguidas — parando para você olhar os "
                      "diagnósticos antes de continuar.")
                break
        return exportadas

    def salvar_estado(self):
        (self.saida / "estado.json").write_text(
            json.dumps(self.estado, ensure_ascii=False, indent=2),
            encoding="utf-8")

    def executar(self):
        self.adb.verificar_dispositivo()
        self.abrir_whatsapp()
        self.adb.shell("svc power stayon usb 2>/dev/null || true")
        try:
            limite = self.args.limite or 10**9
            total = 0
            if self.args.incluir_arquivadas:
                raiz = parse_tela(self.adb.dump_xml())
                arquivadas = [l for l in detectar_linhas(
                    raiz, self.largura, self.altura) if l.arquivadas]
                if arquivadas:
                    l, t, r, b = arquivadas[0].bounds
                    self.adb.tap((l + r) // 2, (t + b) // 2, pausa=1.6)
                    total += self.varrer_lista("arquivadas", limite - total)
                    self.voltar_para_lista()
                else:
                    print("Nenhuma linha 'Arquivadas' visível no topo da lista.")
            if total < limite:
                total += self.varrer_lista("principal", limite - total)
            print(f"\nExportadas nesta rodada: {total}")
        finally:
            self.adb.shell("svc power stayon false 2>/dev/null || true")


# --------------------------------------------------------------------------
# Leitura / filtro / análise dos exports
# --------------------------------------------------------------------------

_RE_MSG = [
    re.compile(r"^\[(\d{1,2}/\d{1,2}/\d{2,4}),?\s+"
               r"(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp][Mm])?)\]\s*(.*)$"),
    re.compile(r"^(\d{1,2}/\d{1,2}/\d{2,4}),?\s+"
               r"(\d{1,2}:\d{2}(?::\d{2})?(?:\s*[AaPp][Mm])?)\s*-\s*(.*)$"),
]


@dataclass
class Mensagem:
    quando: datetime
    remetente: str
    texto: str


def _parse_quando(data_s: str, hora_s: str) -> datetime | None:
    d, mes, ano = (int(p) for p in data_s.split("/"))
    if ano < 100:
        ano += 2000
    if mes > 12 and d <= 12:  # export em formato mm/dd
        d, mes = mes, d
    hora_s = hora_s.strip().upper()
    pm = hora_s.endswith("PM")
    am = hora_s.endswith("AM")
    hora_s = re.sub(r"\s*[AP]M$", "", hora_s)
    partes = [int(p) for p in hora_s.split(":")]
    hora, minuto = partes[0], partes[1]
    segundo = partes[2] if len(partes) > 2 else 0
    if pm and hora < 12:
        hora += 12
    if am and hora == 12:
        hora = 0
    try:
        return datetime(ano, mes, d, hora, minuto, segundo)
    except ValueError:
        return None


def parse_export(texto: str) -> list[Mensagem]:
    mensagens: list[Mensagem] = []
    for linha in texto.splitlines():
        m = None
        for regex in _RE_MSG:
            m = regex.match(linha)
            if m:
                break
        if m:
            quando = _parse_quando(m.group(1), m.group(2))
            resto = m.group(3)
            if quando is None:
                continue
            if ": " in resto and len(resto.split(": ", 1)[0]) <= 80:
                remetente, corpo = resto.split(": ", 1)
            else:
                remetente, corpo = "(sistema)", resto
            mensagens.append(Mensagem(quando, remetente.strip(), corpo))
        elif mensagens:
            mensagens[-1].texto += "\n" + linha
    return mensagens


def ler_export(caminho: Path) -> list[Mensagem]:
    if caminho.suffix.lower() == ".zip":
        with zipfile.ZipFile(caminho) as z:
            nomes = [n for n in z.namelist() if n.lower().endswith(".txt")]
            if not nomes:
                return []
            # o _chat.txt / maior txt é a conversa
            nome = max(nomes, key=lambda n: z.getinfo(n).file_size)
            texto = z.read(nome).decode("utf-8", "replace")
    else:
        texto = caminho.read_text(encoding="utf-8", errors="replace")
    return parse_export(texto)


# sinais para a triagem de reservas -----------------------------------------

_RE = {
    "reserva": re.compile(r"\breserva|reservar|reservado\b"),
    "datas_fim_ano": re.compile(
        r"\b(2[4-9]|3[01])/(12)\b|\b0[1-5]/01\b|reveillon|fim de ano|"
        r"ano novo|natal"),
    "hospedagem": re.compile(
        r"check.?in|check.?out|diaria|hospede|quarto|suite|pernoite|"
        r"entrada|saida"),
    "valor": re.compile(r"r\$\s*[\d.,]+|\b\d{3,}(?:[.,]\d{2})?\b"),
    "fechamento": re.compile(
        r"comprovante|pix|pagamento|paguei|transferi|depositei|sinal|"
        r"50\s*%|reserva confirmada|confirmada a reserva|confirmado|"
        r"fechado|garantida"),
    "voucher": re.compile(r"voucher|confirmacao da reserva|"
                          r"comprovante de reserva"),
    "anexo": re.compile(
        r"midia oculta|arquivo de midia oculto|arquivo anexado|\.pdf\b|"
        r"imagem ocult|video ocult|documento ocult"),
}


def classificar(mensagens: list[Mensagem]) -> dict:
    """Triagem heurística: fechou? teve voucher depois? é fim de ano?"""
    textos = [norm(m.texto) for m in mensagens]
    junto = "\n".join(textos)
    sinais = {nome: len(rx.findall(junto)) for nome, rx in _RE.items()}

    idx_fechamento = None
    for i, t in enumerate(textos):
        # fechamento forte: pagamento/comprovante OU confirmação explícita
        if re.search(r"comprovante|paguei|transferi|depositei|"
                     r"reserva confirmada|confirmada a reserva", t) or (
                _RE["fechamento"].search(t) and _RE["reserva"].search(junto)):
            idx_fechamento = i
    voucher_depois = False
    anexo_depois = False
    if idx_fechamento is not None:
        depois = textos[idx_fechamento:]
        voucher_depois = any(_RE["voucher"].search(t) for t in depois)
        anexo_depois = any(_RE["anexo"].search(t) for t in depois)

    if idx_fechamento is not None and voucher_depois:
        categoria = "fechada_com_voucher"
    elif idx_fechamento is not None and anexo_depois:
        categoria = "duvida_anexo_apos_fechamento"
    elif idx_fechamento is not None:
        categoria = "candidata_sem_voucher"
    elif (sinais["reserva"] >= 1
          or (sinais["hospedagem"] >= 1 and sinais["valor"] >= 1)):
        categoria = "negociacao_sem_fechamento_claro"
    else:
        categoria = "sem_sinal_de_reserva"

    evidencia = ""
    if idx_fechamento is not None:
        m = mensagens[idx_fechamento]
        evidencia = (f"{m.quando:%d/%m/%Y %H:%M} {m.remetente}: "
                     f"{m.texto.strip()[:220]}")
    return {
        "categoria": categoria,
        "fim_de_ano": bool(sinais["datas_fim_ano"]),
        "sinais": sinais,
        "evidencia_fechamento": evidencia,
        "ultima_mensagem": (f"{mensagens[-1].quando:%d/%m/%Y %H:%M}"
                            if mensagens else ""),
        "total_mensagens_periodo": len(mensagens),
    }


def filtrar_e_analisar(saida: Path, inicio: date, fim: date) -> dict:
    originais = sorted((saida / "originais").glob("*"))
    originais = [p for p in originais if p.suffix.lower() in (".txt", ".zip")]
    pasta_filtradas = saida / "filtradas"
    pasta_filtradas.mkdir(parents=True, exist_ok=True)

    relatorio = []
    linhas_csv = []
    for caminho in originais:
        todas = ler_export(caminho)
        periodo = [m for m in todas if inicio <= m.quando.date() <= fim]
        nome_conversa = re.sub(r"__[0-9a-f]{12}$", "", caminho.stem)
        if periodo:
            destino = pasta_filtradas / f"{caminho.stem}.txt"
            with destino.open("w", encoding="utf-8") as f:
                for m in periodo:
                    f.write(f"{m.quando:%d/%m/%Y %H:%M} - "
                            f"{m.remetente}: {m.texto}\n")
            for m in periodo:
                linhas_csv.append([nome_conversa, f"{m.quando:%d/%m/%Y}",
                                   f"{m.quando:%H:%M}", m.remetente, m.texto])
        info = classificar(periodo)
        info.update({"conversa": nome_conversa, "arquivo": caminho.name,
                     "total_mensagens_export": len(todas)})
        relatorio.append(info)

    with (saida / "todas_mensagens_periodo.csv").open(
            "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["conversa", "data", "hora", "remetente", "mensagem"])
        w.writerows(linhas_csv)

    ordem = {"candidata_sem_voucher": 0, "duvida_anexo_apos_fechamento": 1,
             "negociacao_sem_fechamento_claro": 2, "fechada_com_voucher": 3,
             "sem_sinal_de_reserva": 4}
    relatorio.sort(key=lambda r: (ordem[r["categoria"]],
                                  not r["fim_de_ano"], r["conversa"].lower()))
    (saida / "relatorio.json").write_text(
        json.dumps(relatorio, ensure_ascii=False, indent=2), encoding="utf-8")

    titulos = {
        "candidata_sem_voucher": "⚠️ Candidatas: fechou e NÃO achei voucher depois",
        "duvida_anexo_apos_fechamento": "❓ Dúvida: fechou e há anexo depois (pode ser o voucher)",
        "negociacao_sem_fechamento_claro": "Negociação sem fechamento claro",
        "fechada_com_voucher": "Fechadas com voucher (ok)",
        "sem_sinal_de_reserva": "Sem sinal de reserva",
    }
    with (saida / "relatorio_candidatas.md").open("w", encoding="utf-8") as f:
        f.write(f"# Triagem de reservas sem voucher\n\n"
                f"Conversas de {inicio:%d/%m/%Y} a {fim:%d/%m/%Y} · "
                f"{len(relatorio)} conversas exportadas\n\n"
                "> Triagem automática por palavras-chave: confira as "
                "candidatas na conversa filtrada antes de concluir.\n")
        for categoria, titulo in titulos.items():
            itens = [r for r in relatorio if r["categoria"] == categoria]
            f.write(f"\n## {titulo} ({len(itens)})\n")
            for r in itens:
                marca = " · 🎆 fim de ano" if r["fim_de_ano"] else ""
                f.write(f"\n- **{r['conversa']}**{marca} — "
                        f"{r['total_mensagens_periodo']} msgs no período, "
                        f"última em {r['ultima_mensagem'] or '-'}\n")
                if r["evidencia_fechamento"]:
                    f.write(f"  - fechamento: {r['evidencia_fechamento']}\n")
                if r["total_mensagens_periodo"]:
                    f.write(f"  - arquivo: `filtradas/{Path(r['arquivo']).stem}.txt`\n")

    resumo = {cat: sum(1 for r in relatorio if r["categoria"] == cat)
              for cat in titulos}
    print("\nTriagem:")
    for cat, n in resumo.items():
        print(f"  {titulos[cat]}: {n}")
    print(f"\nRelatório: {saida / 'relatorio_candidatas.md'}")
    return resumo


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--inicio", type=parse_data_br, default=date(2026, 5, 5),
                   help="início do período das conversas (dd/mm/aaaa)")
    p.add_argument("--fim", type=parse_data_br, default=date.today(),
                   help="fim do período (dd/mm/aaaa, padrão: hoje)")
    p.add_argument("--saida", type=Path, default=Path("exportacao-whatsapp"))
    p.add_argument("--pacote", default="auto",
                   choices=["auto", "com.whatsapp", "com.whatsapp.w4b"])
    p.add_argument("--midia", default="sem", choices=["sem", "com"],
                   help="'sem' gera .txt leve; 'com' gera .zip com anexos")
    p.add_argument("--destino", default="arquivos",
                   choices=list(DESTINOS),
                   help="para onde compartilhar o export no aparelho")
    p.add_argument("--limite", type=int, default=0,
                   help="máximo de conversas nesta rodada (0 = todas)")
    p.add_argument("--incluir-arquivadas", action="store_true")
    p.add_argument("--diagnostico", action="store_true",
                   help="só lê a tela atual e lista as conversas detectadas")
    p.add_argument("--somente-analisar", action="store_true",
                   help="não usa ADB; filtra/analisa o que já está em originais/")
    p.add_argument("--reiniciar", action="store_true",
                   help="ignora o estado anterior e reexporta tudo")
    p.add_argument("--adb", default=None,
                   help="caminho do adb (padrão: platform-tools/ na pasta "
                        "do projeto, senão o do PATH)")
    p.add_argument("--serial", default=None)
    args = p.parse_args(argv)

    if args.inicio > args.fim:
        p.error("--inicio depois de --fim")
    args.saida.mkdir(parents=True, exist_ok=True)

    if args.somente_analisar:
        filtrar_e_analisar(args.saida, args.inicio, args.fim)
        return 0

    adb = ADB(resolver_adb(args.adb), args.serial)
    estado_path = args.saida / "estado.json"
    estado = {}
    if estado_path.exists() and not args.reiniciar:
        estado = json.loads(estado_path.read_text(encoding="utf-8"))
    exportador = Exportador(adb, args, args.saida, estado)

    try:
        if args.diagnostico:
            adb.verificar_dispositivo()
            exportador.abrir_whatsapp()
            time.sleep(1)
            raiz = parse_tela(adb.dump_xml())
            linhas = detectar_linhas(raiz, exportador.largura, exportador.altura)
            print(f"{len(linhas)} linhas detectadas na tela:")
            for l in linhas:
                print(f"  - {l.titulo!r} | data={l.rotulo_data!r} | "
                      f"trecho={l.trecho[:60]!r}")
            exportador.diagnostico("diagnostico-inicial")
            print(f"XML e screenshot em {args.saida / 'diagnosticos'}")
            return 0
        exportador.executar()
    except ErroADB as e:
        print(f"\nErro: {e}", file=sys.stderr)
        return 1

    filtrar_e_analisar(args.saida, args.inicio, args.fim)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

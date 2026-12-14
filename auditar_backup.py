"""Auditoria de reservas sem voucher a partir do backup do WhatsApp.

Descriptografa o msgstore.db.crypt15 (backup criptografado de ponta a
ponta) com a chave de 64 caracteres, le o banco SQLite inteiro e gera
o relatorio de conversas em que houve fechamento de reserva sem
voucher depois, no periodo pedido. Sem root e sem automatizar a tela.

Uso no CMD (Windows):
  py auditar_backup.py
  py auditar_backup.py --backup C:\\Users\\voce\\Downloads\\msgstore.db.crypt15
  py auditar_backup.py --inicio 05/05/2026 --fim 14/12/2026

A chave e digitada sem aparecer na tela e nunca e salva em arquivo,
log ou linha de comando. O banco descriptografado so fica no disco
com --manter-db.
"""
from __future__ import annotations

import argparse
import csv
import getpass
import json
import sqlite3
import sys
import zlib
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from exportar_whatsapp import Mensagem, classificar, parse_data_br, sanitizar_nome

# message_type / media_wa_type do WhatsApp (valores conhecidos)
TIPOS_ANEXO = {
    1: "imagem oculta", 2: "audio oculto", 3: "video oculto",
    9: "documento oculto", 13: "video oculto", 20: "figurinha",
    26: "documento oculto",
}


def descriptografar(backup: Path, chave_hex: str | None,
                    chave_arquivo: Path | None) -> bytes:
    """crypt15 -> bytes do SQLite, em memoria, via wa-crypt-tools."""
    try:
        from wa_crypt_tools.lib.db.dbfactory import DatabaseFactory
        from wa_crypt_tools.lib.key.keyfactory import KeyFactory
    except ImportError:
        raise SystemExit(
            "Falta a biblioteca wa-crypt-tools. Rode:\n"
            "  py -m pip install -r requirements.txt\n"
            "ou use o instalar_e_auditar.bat, que instala tudo.")
    if chave_arquivo is not None:
        chave = KeyFactory.from_file(chave_arquivo)
    else:
        chave = KeyFactory.from_hex((chave_hex or "").strip().replace(" ", ""))
    with backup.open("rb") as f:
        db = DatabaseFactory.from_file(f)
        f.seek(0)
        bruto = db.decrypt(chave, f.read())
    try:
        dados = zlib.decompress(bytes(bruto))
    except zlib.error:
        dados = bytes(bruto)
    if not dados.startswith(b"SQLite format 3"):
        raise SystemExit(
            "Descriptografei, mas o resultado nao e um banco SQLite. "
            "Quase sempre e a chave que nao corresponde a este backup: "
            "confira os 64 caracteres e se o backup foi gerado depois "
            "de ativar a criptografia de ponta a ponta.")
    return dados


def _tabelas(con: sqlite3.Connection) -> set[str]:
    return {r[0] for r in con.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}


def _colunas(con: sqlite3.Connection, tabela: str) -> set[str]:
    return {r[1] for r in con.execute(f"PRAGMA table_info({tabela})")}


def _texto_mensagem(texto: str | None, tipo: int | None,
                    nome_arquivo: str | None) -> str:
    partes = []
    if tipo in TIPOS_ANEXO:
        rotulo = TIPOS_ANEXO[tipo]
        if nome_arquivo:
            partes.append(f"[{rotulo}: {nome_arquivo}]")
        else:
            partes.append(f"[{rotulo}]")
    if texto:
        partes.append(texto)
    return " ".join(partes).strip()


def ler_conversas(caminho_db: Path) -> dict[str, list[Mensagem]]:
    """Le o msgstore.db (schema novo 'message' ou antigo 'messages')."""
    con = sqlite3.connect(f"file:{caminho_db}?mode=ro", uri=True)
    conversas: dict[str, list[Mensagem]] = defaultdict(list)
    tabelas = _tabelas(con)
    try:
        if "message" in tabelas and "chat" in tabelas:
            cols = _colunas(con, "message")
            col_texto = "text_data" if "text_data" in cols else "NULL"
            col_tipo = "message_type" if "message_type" in cols else "NULL"
            # nome do arquivo anexo, quando a tabela de midia existe
            join_midia, col_arquivo = "", "NULL"
            if "message_media" in tabelas:
                mcols = _colunas(con, "message_media")
                for cand in ("media_name", "file_path"):
                    if cand in mcols:
                        col_arquivo = f"mm.{cand}"
                        join_midia = ("LEFT JOIN message_media mm "
                                      "ON mm.message_row_id = m._id")
                        break
            sql = f"""
                SELECT COALESCE(NULLIF(c.subject, ''), j.raw_string, '?'),
                       m.from_me, m.timestamp, {col_texto}, {col_tipo},
                       {col_arquivo}
                FROM message m
                JOIN chat c ON c._id = m.chat_row_id
                LEFT JOIN jid j ON j._id = c.jid_row_id
                {join_midia}
                WHERE m.timestamp > 0
                ORDER BY m.timestamp"""
            for nome, from_me, ts, texto, tipo, arquivo in con.execute(sql):
                corpo = _texto_mensagem(texto, tipo, arquivo)
                if not corpo:
                    continue
                conversas[str(nome)].append(Mensagem(
                    datetime.fromtimestamp(ts / 1000),
                    "Eu" if from_me else str(nome), corpo))
        elif "messages" in tabelas:
            cols = _colunas(con, "messages")
            col_nome = "media_name" if "media_name" in cols else "NULL"
            col_legenda = "media_caption" if "media_caption" in cols else "NULL"
            sql = f"""
                SELECT key_remote_jid, key_from_me, timestamp, data,
                       media_wa_type, {col_nome}, {col_legenda}
                FROM messages WHERE timestamp > 0 ORDER BY timestamp"""
            for jid, from_me, ts, texto, tipo, arquivo, legenda in con.execute(sql):
                corpo = _texto_mensagem(texto or legenda, tipo, arquivo)
                if not corpo:
                    continue
                conversas[str(jid)].append(Mensagem(
                    datetime.fromtimestamp(ts / 1000),
                    "Eu" if from_me else str(jid), corpo))
        else:
            raise SystemExit(
                "Nao reconheci o schema deste banco (sem tabela 'message' "
                "nem 'messages'). Ele e mesmo o msgstore.db do WhatsApp?")
    finally:
        con.close()
    return dict(conversas)


def gerar_relatorio(conversas: dict[str, list[Mensagem]], saida: Path,
                    inicio: date, fim: date) -> list[dict]:
    pasta_filtradas = saida / "filtradas"
    pasta_filtradas.mkdir(parents=True, exist_ok=True)
    relatorio, linhas_csv = [], []
    for nome, todas in conversas.items():
        periodo = [m for m in todas if inicio <= m.quando.date() <= fim]
        if periodo:
            destino = pasta_filtradas / f"{sanitizar_nome(nome)}.txt"
            with destino.open("w", encoding="utf-8") as f:
                for m in periodo:
                    f.write(f"{m.quando:%d/%m/%Y %H:%M} - "
                            f"{m.remetente}: {m.texto}\n")
            for m in periodo:
                linhas_csv.append([nome, f"{m.quando:%d/%m/%Y}",
                                   f"{m.quando:%H:%M}", m.remetente, m.texto])
        info = classificar(periodo)
        info.update({"conversa": nome,
                     "total_mensagens_banco": len(todas)})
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
    linhas = [f"# Auditoria de reservas sem voucher — {inicio:%d/%m/%Y} a {fim:%d/%m/%Y}",
              "",
              "Fonte: backup criptografado do WhatsApp (msgstore.db.crypt15), "
              "descriptografado localmente. Triagem por palavras-chave: "
              "confira cada candidata na conversa em `filtradas/`.", ""]
    for categoria, titulo in titulos.items():
        itens = [r for r in relatorio if r["categoria"] == categoria]
        linhas += [f"## {titulo} ({len(itens)})", ""]
        for r in itens:
            marca = " 🎆 fim de ano" if r["fim_de_ano"] else ""
            linhas.append(f"- **{r['conversa']}**{marca} — "
                          f"{r['total_mensagens_periodo']} msgs no período, "
                          f"última em {r['ultima_mensagem'] or '-'}")
            if r["evidencia_fechamento"]:
                linhas.append(f"  - fechamento: {r['evidencia_fechamento']}")
        linhas.append("")
    (saida / "relatorio_candidatas.md").write_text(
        "\n".join(linhas), encoding="utf-8")
    return relatorio


def achar_backup(especificado: str | None) -> Path:
    if especificado:
        p = Path(especificado)
        if not p.exists():
            raise SystemExit(f"Backup nao encontrado: {p}")
        return p
    candidatos: list[Path] = []
    for pasta in (Path.cwd(), Path.home() / "Downloads",
                  Path.home() / "Desktop"):
        if pasta.exists():
            candidatos += list(pasta.glob("msgstore*.crypt1[45]"))
    if not candidatos:
        raise SystemExit(
            "Nao achei msgstore.db.crypt15 nesta pasta, em Downloads nem "
            "na Area de Trabalho. Copie o backup do celular "
            "(Android\\media\\com.whatsapp\\WhatsApp\\Databases) para ca "
            "ou passe --backup CAMINHO.")
    return max(candidatos, key=lambda p: p.stat().st_mtime)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Audita reservas sem voucher no backup do WhatsApp")
    ap.add_argument("--backup", help="caminho do msgstore.db.crypt15 "
                    "(padrao: procura na pasta, Downloads e Area de Trabalho)")
    ap.add_argument("--db", help="msgstore.db ja descriptografado (pula a chave)")
    ap.add_argument("--chave-arquivo",
                    help="arquivo encrypted_backup.key, se tiver um")
    ap.add_argument("--inicio", default="05/05/2026")
    ap.add_argument("--fim", default="14/12/2026")
    ap.add_argument("--saida", default="auditoria-backup")
    ap.add_argument("--manter-db", action="store_true",
                    help="guarda o msgstore.db descriptografado na saida "
                         "(contem todas as conversas; padrao: apaga)")
    args = ap.parse_args(argv)
    inicio, fim = parse_data_br(args.inicio), parse_data_br(args.fim)
    saida = Path(args.saida)
    saida.mkdir(parents=True, exist_ok=True)

    if args.db:
        caminho_db = Path(args.db)
        temporario = False
    else:
        backup = achar_backup(args.backup)
        print(f"Backup: {backup}")
        chave_hex = None
        if not args.chave_arquivo:
            chave_hex = getpass.getpass(
                "Chave de 64 caracteres do backup (nao aparece na tela): ")
            limpa = chave_hex.strip().replace(" ", "")
            if len(limpa) != 64:
                raise SystemExit(
                    f"A chave tem {len(limpa)} caracteres, o esperado e 64. "
                    "E a chave do backup criptografado de ponta a ponta, "
                    "nao a senha.")
        print("Descriptografando...")
        dados = descriptografar(
            backup, chave_hex,
            Path(args.chave_arquivo) if args.chave_arquivo else None)
        caminho_db = saida / "msgstore.db"
        caminho_db.write_bytes(dados)
        temporario = not args.manter_db

    try:
        conversas = ler_conversas(caminho_db)
    finally:
        if temporario:
            caminho_db.unlink(missing_ok=True)
    total = sum(len(v) for v in conversas.values())
    print(f"{len(conversas)} conversas, {total} mensagens no banco.")
    relatorio = gerar_relatorio(conversas, saida, inicio, fim)
    candidatas = [r for r in relatorio
                   if r["categoria"] == "candidata_sem_voucher"]
    duvidas = [r for r in relatorio
               if r["categoria"] == "duvida_anexo_apos_fechamento"]
    print(f"Candidatas sem voucher: {len(candidatas)} | "
          f"duvidas com anexo: {len(duvidas)}")
    for r in candidatas:
        marca = " [fim de ano]" if r["fim_de_ano"] else ""
        print(f"  - {r['conversa']}{marca}")
    print(f"Relatorio: {saida / 'relatorio_candidatas.md'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

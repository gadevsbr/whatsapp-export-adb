import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from auditar_backup import gerar_relatorio, ler_conversas  # noqa: E402


def ts(d):
    return int(datetime(*d).timestamp() * 1000)


class TestSchemaNovo(unittest.TestCase):
    def test_le_e_classifica(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "msgstore.db"
            con = sqlite3.connect(db)
            con.executescript("""
                CREATE TABLE jid (_id INTEGER PRIMARY KEY, raw_string TEXT);
                CREATE TABLE chat (_id INTEGER PRIMARY KEY, jid_row_id INTEGER, subject TEXT);
                CREATE TABLE message (_id INTEGER PRIMARY KEY, chat_row_id INTEGER,
                    from_me INTEGER, timestamp INTEGER, message_type INTEGER, text_data TEXT);
                CREATE TABLE message_media (message_row_id INTEGER, media_name TEXT);
                INSERT INTO jid VALUES (1, '5573999990001@s.whatsapp.net');
                INSERT INTO jid VALUES (2, '5573999990002@s.whatsapp.net');
                INSERT INTO chat VALUES (1, 1, '');
                INSERT INTO chat VALUES (2, 2, '');
            """)
            msgs = [
                (1, 1, 0, ts((2026, 11, 2, 10, 0)), 0, "Quero reservar pro reveillon, check-in 28/12, diaria quanto?"),
                (2, 1, 1, ts((2026, 11, 2, 10, 5)), 0, "Sai R$ 1.800 o periodo, sinal de 50% no pix"),
                (3, 1, 0, ts((2026, 11, 2, 11, 0)), 0, "Paguei, segue o comprovante"),
                (4, 1, 0, ts((2026, 11, 2, 11, 1)), 1, None),
                (5, 2, 0, ts((2026, 10, 1, 9, 0)), 0, "Reserva confirmada pra 10/10, paguei o sinal"),
                (6, 2, 1, ts((2026, 10, 1, 9, 30)), 9, None),
            ]
            con.executemany("INSERT INTO message VALUES (?,?,?,?,?,?)", msgs)
            con.execute("INSERT INTO message_media VALUES (6, 'voucher-reserva.pdf')")
            con.commit(); con.close()

            conversas = ler_conversas(db)
            self.assertEqual(len(conversas), 2)
            saida = Path(td) / "saida"
            rel = gerar_relatorio(conversas, saida, date(2026, 5, 5), date(2026, 12, 14))
            por_nome = {r["conversa"]: r for r in rel}
            c1 = por_nome["5573999990001@s.whatsapp.net"]
            # fechou, anexo (imagem do comprovante) depois -> duvida, fim de ano
            self.assertEqual(c1["categoria"], "duvida_anexo_apos_fechamento")
            self.assertTrue(c1["fim_de_ano"])
            c2 = por_nome["5573999990002@s.whatsapp.net"]
            self.assertEqual(c2["categoria"], "fechada_com_voucher")
            self.assertTrue((saida / "relatorio_candidatas.md").exists())


class TestSchemaAntigo(unittest.TestCase):
    def test_le_e_classifica(self):
        with tempfile.TemporaryDirectory() as td:
            db = Path(td) / "msgstore.db"
            con = sqlite3.connect(db)
            con.executescript("""
                CREATE TABLE messages (key_remote_jid TEXT, key_from_me INTEGER,
                    timestamp INTEGER, data TEXT, media_wa_type INTEGER,
                    media_name TEXT, media_caption TEXT);
            """)
            con.executemany("INSERT INTO messages VALUES (?,?,?,?,?,?,?)", [
                ("5573888880001@s.whatsapp.net", 0, ts((2026, 12, 1, 8, 0)),
                 "Fechei a reserva de natal, transferi o sinal", 0, None, None),
            ])
            con.commit(); con.close()
            conversas = ler_conversas(db)
            rel = gerar_relatorio(conversas, Path(td) / "s",
                                  date(2026, 5, 5), date(2026, 12, 14))
            self.assertEqual(rel[0]["categoria"], "candidata_sem_voucher")
            self.assertTrue(rel[0]["fim_de_ano"])


if __name__ == "__main__":
    unittest.main()

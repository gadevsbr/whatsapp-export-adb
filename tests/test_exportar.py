import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from exportar_whatsapp import (  # noqa: E402
    classificar, data_do_rotulo, detectar_linhas, parse_export, parse_tela,
    resolver_adb,
)

SEM_VOUCHER = """05/05/2026 09:12 - Cliente: oi, tem vaga pro réveillon? 28/12 a 02/01, casal
05/05/2026 09:20 - Hotel: tem sim, suíte casal R$ 2.400 o pacote
06/05/2026 10:01 - Cliente: fechei então, mando 50% de sinal
06/05/2026 10:05 - Cliente: comprovante do pix
segunda linha da mesma mensagem
06/05/2026 10:06 - Hotel: recebido, obrigado!
"""

COM_VOUCHER = SEM_VOUCHER + (
    "06/05/2026 11:00 - Hotel: segue seu voucher de reserva\n"
    "06/05/2026 11:00 - Hotel: voucher.pdf (arquivo anexado)\n"
)

DUVIDA_ANEXO = SEM_VOUCHER + (
    "06/05/2026 11:00 - Hotel: <Arquivo de mídia oculto>\n"
)

SO_COTACAO = """10/06/2026 14:00 - Cliente: quanto fica a diária em julho?
10/06/2026 14:05 - Hotel: R$ 350 a diária do quarto duplo
"""


class TestParse(unittest.TestCase):
    def test_multilinha_e_remetente(self):
        msgs = parse_export(SEM_VOUCHER)
        self.assertEqual(len(msgs), 5)
        self.assertIn("segunda linha", msgs[3].texto)
        self.assertEqual(msgs[0].remetente, "Cliente")
        self.assertEqual(msgs[0].quando.date(), date(2026, 5, 5))

    def test_formato_colchetes(self):
        msgs = parse_export("[14/12/2026 19:30:11] Maria: oi\n")
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0].remetente, "Maria")


class TestClassificar(unittest.TestCase):
    def test_candidata_sem_voucher(self):
        info = classificar(parse_export(SEM_VOUCHER))
        self.assertEqual(info["categoria"], "candidata_sem_voucher")
        self.assertTrue(info["fim_de_ano"])

    def test_com_voucher(self):
        info = classificar(parse_export(COM_VOUCHER))
        self.assertEqual(info["categoria"], "fechada_com_voucher")

    def test_duvida_anexo(self):
        info = classificar(parse_export(DUVIDA_ANEXO))
        self.assertEqual(info["categoria"], "duvida_anexo_apos_fechamento")

    def test_so_cotacao(self):
        info = classificar(parse_export(SO_COTACAO))
        self.assertEqual(info["categoria"], "negociacao_sem_fechamento_claro")


class TestRotulosELista(unittest.TestCase):
    def test_data_do_rotulo(self):
        hoje = date(2026, 12, 14)  # segunda
        self.assertEqual(data_do_rotulo("Hoje", hoje), hoje)
        self.assertEqual(data_do_rotulo("Ontem", hoje), date(2026, 12, 13))
        self.assertEqual(data_do_rotulo("05/05/2026", hoje), date(2026, 5, 5))
        self.assertEqual(data_do_rotulo("19:30", hoje), hoje)

    def test_detectar_linhas(self):
        xml = """<?xml version="1.0" encoding="UTF-8"?>
        <hierarchy rotation="0">
          <node text="" resource-id="" class="android.widget.FrameLayout"
                bounds="[0,0][1080,2400]" clickable="false">
            <node text="" resource-id="com.whatsapp.w4b:id/contact_row_container"
                  class="android.view.ViewGroup" bounds="[0,300][1080,480]"
                  clickable="true">
              <node text="Maria Silva"
                    resource-id="com.whatsapp.w4b:id/conversations_row_contact_name"
                    bounds="[160,330][700,390]" clickable="false"/>
              <node text="12/12/2026" resource-id=""
                    bounds="[860,330][1040,380]" clickable="false"/>
              <node text="segue o comprovante"
                    resource-id="com.whatsapp.w4b:id/conversations_row_message_text"
                    bounds="[160,400][900,450]" clickable="false"/>
            </node>
            <node text="" resource-id="com.whatsapp.w4b:id/contact_row_container"
                  class="android.view.ViewGroup" bounds="[0,480][1080,660]"
                  clickable="true">
              <node text="Arquivadas"
                    resource-id="com.whatsapp.w4b:id/conversations_row_contact_name"
                    bounds="[160,540][700,600]" clickable="false"/>
            </node>
          </node>
        </hierarchy>"""
        linhas = detectar_linhas(parse_tela(xml), 1080, 2400)
        self.assertEqual(len(linhas), 2)
        self.assertEqual(linhas[0].titulo, "Maria Silva")
        self.assertEqual(linhas[0].rotulo_data, "12/12/2026")
        self.assertTrue(linhas[1].arquivadas)


class TestResolverAdb(unittest.TestCase):
    def test_acha_na_pasta_do_projeto(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp)
            (pasta / "platform-tools").mkdir()
            (pasta / "platform-tools" / "adb.exe").write_bytes(b"MZ")
            self.assertEqual(
                resolver_adb(None, pasta),
                str(pasta / "platform-tools" / "adb.exe"))

    def test_explicito_vence(self):
        self.assertEqual(resolver_adb("C:/x/adb.exe", Path("/tmp")),
                         "C:/x/adb.exe")


if __name__ == "__main__":
    unittest.main()

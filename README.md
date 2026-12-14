# Exportar conversas do WhatsApp via ADB + triagem de voucher

Automatiza a tela do WhatsApp no próprio celular (sem root, sem enviar
mensagem nenhuma): abre conversa por conversa, usa **Exportar conversa**,
salva em Arquivos/Downloads, puxa os arquivos pro PC, filtra pelo período
**05/05/2026 a 14/12/2026** e gera um relatório das conversas em que houve
fechamento de reserva mas nenhum voucher apareceu depois.

## Jeito mais fácil no Windows: o .exe

`whatsapp-export-adb.exe` é um arquivo só com tudo embutido (Python
portátil + script + adb com as DLLs): não precisa instalar Python nem
ADB. Dois cliques, ele extrai pra `%LOCALAPPDATA%\whatsapp-export-adb`
na primeira vez e abre um menu — diagnóstico, testar 1 conversa ou rodar
tudo (05/05/2026 a 14/12/2026, incluindo arquivadas). O relatório sai em
`exportacao-whatsapp\` do lado do .exe. Como o exe não é assinado, o
SmartScreen pode avisar: **Mais informações → Executar assim mesmo**.
Aceitando argumentos, ele repassa pro script
(ex.: `whatsapp-export-adb.exe --limite 5`).

Pra reconstruir o exe no Windows: baixe o [Zig](https://ziglang.org/download/)
(zip pra Windows), extraia, deixe o `zig.exe` no PATH e rode no CMD
`py build_exe.py`. Ele baixa o Python embutível e o platform-tools
oficiais e monta o pacote.

## Ou pelo script, com um clique: `instalar_e_rodar.bat`

Dois cliques nele e ele baixa e instala tudo que falta — Python 3.12
do python.org (só pro seu usuário, sem admin) se não tiver,
`requirements.txt` via pip e o ADB oficial — confere o aparelho
conectado e abre o menu (diagnóstico / testar 1 / rodar tudo).
O passo a passo manual abaixo é o mesmo caminho, desmontado.

## Antes de rodar (pelo script, na mão)

1. ADB no PC: rode `baixar_adb.bat` na pasta do projeto. Ele baixa o
   platform-tools oficial do Google e deixa `adb.exe` + `AdbWinApi.dll` +
   `AdbWinUsbApi.dll` em `platform-tools\` — o script acha sozinho, sem
   instalar nada nem mexer no PATH. (Só o `adb.exe` sozinho não roda: as
   duas DLLs são obrigatórias.)
2. No celular: **Configurações → Sobre o telefone → toque 7× em "Número da
   versão"** para liberar Opções do desenvolvedor; depois
   **Opções do desenvolvedor → Depuração USB** ligada.
3. Conecte o cabo, desbloqueie a tela e aceite **"Permitir depuração USB"**.
   Confira no CMD com `platform-tools\adb.exe devices` (tem que aparecer
   `device`, não `unauthorized`).
4. Deixe o WhatsApp em **português** (os rótulos em inglês também são
   reconhecidos), celular carregando e tela desbloqueada durante a rodada.
   Se alguma conversa tiver **tranca de conversa** (biometria), ela vai
   falhar e ficar registrada como erro — destranque antes se quiser incluí-la.
5. Python 3.10+ no PC (python.org, marcando "Add python.exe to PATH").
   Sem biblioteca externa: `py -m pip install -r requirements.txt`
   não instala nada, e é assim mesmo.

## Rodar no CMD (nessa ordem)

```cmd
cd %USERPROFILE%\Downloads\whatsapp-export-adb
baixar_adb.bat
platform-tools\adb.exe devices

rem 1) Só olha a tela e lista o que detectou — não exporta nada
py exportar_whatsapp.py --diagnostico

rem 2) Testa o fluxo inteiro com UMA conversa
py exportar_whatsapp.py --limite 1

rem 3) Rodada completa, incluindo arquivadas
py exportar_whatsapp.py --inicio 05/05/2026 --fim 14/12/2026 --incluir-arquivadas
```

Opções úteis:

- `--pacote com.whatsapp.w4b` (Business) ou `com.whatsapp` (comum);
  sem isso, se os dois estiverem instalados ele pergunta.
- `--midia com` exporta `.zip` com anexos (bem mais lento e pesado;
  o padrão `sem` gera `.txt` e já basta pra triagem).
- `--destino drive` compartilha para o Google Drive em vez de Arquivos.
- `--somente-analisar` refaz filtro + relatório do que já foi baixado,
  sem tocar no celular.
- `--reiniciar` ignora o progresso salvo e reexporta tudo.

Se parar no meio (cabo, bateria, erro), rode o mesmo comando de novo:
ele retoma de onde parou usando `estado.json`. Três falhas seguidas
param a rodada pra você olhar antes de continuar.

## O que sai (pasta `exportacao-whatsapp/`)

- `relatorio_candidatas.md` — **comece por aqui**: candidatas a reserva
  fechada sem voucher (🎆 = sinal de fim de ano), dúvidas em que há um
  anexo depois do fechamento que pode ser o voucher, negociações sem
  fechamento claro e as que estão ok.
- `filtradas/` — uma conversa por arquivo, só mensagens do período.
- `todas_mensagens_periodo.csv` — tudo numa planilha.
- `originais/` — exports completos, sem filtro (o WhatsApp não exporta
  por período; o corte é feito localmente).
- `estado.json` — progresso/erros por conversa.
- `diagnosticos/` — XML + screenshot quando algo falha. **Contém nomes e
  trechos de conversa**: revise antes de mandar pra alguém.

## Limites honestos

- A triagem é por palavras-chave (reserva, sinal, Pix, comprovante,
  voucher, datas de dezembro/janeiro...). Ela aponta candidatas; a
  confirmação é você lendo a conversa filtrada. Anexo sem a palavra
  "voucher" cai em "dúvida", não em "sem voucher".
- Grupo em que o admin bloqueou exportação, conversa trancada e
  mensagens temporárias já apagadas não exportam — ficam como erro.
- Conversas cuja última mensagem é anterior a 05/05/2026 são puladas
  (a lista é ordenada por recência; a varredura para quando só restam
  conversas antigas).
- Exports antigos que já estavam em `Download` são movidos para
  `Download/whatsapp-export-processados/` no celular, para não confundir
  com os novos. Nada é apagado.
- O script nunca envia, apaga, arquiva ou altera conversa: só abre,
  exporta para Arquivos/Drive e volta.

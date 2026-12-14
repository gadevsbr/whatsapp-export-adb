/*
 * Launcher do whatsapp-export-adb.exe
 *
 * O payload (Python portátil + script + adb.exe/DLLs) vai anexado ao final
 * do próprio .exe como um ZIP sem compressão (método STORED). Na primeira
 * execução ele extrai para %LOCALAPPDATA%\whatsapp-export-adb\app e roda o
 * script; nas seguintes, reaproveita a extração.
 */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <shlobj.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wchar.h>
#include <io.h>
#include <fcntl.h>

static void pausar(void) {
    wprintf(L"\nAperte Enter para fechar...");
    fflush(stdout);
    getchar();
}

static int erro(const wchar_t *msg) {
    wprintf(L"\nERRO: %ls\n", msg);
    pausar();
    return 1;
}

/* ---------- utilidades de caminho ---------- */

static void juntar(wchar_t *dest, size_t cap, const wchar_t *a, const wchar_t *b) {
    _snwprintf(dest, cap, L"%ls\\%ls", a, b);
    dest[cap - 1] = L'\0';
}

static void criar_pastas(const wchar_t *caminho_arquivo) {
    wchar_t tmp[MAX_PATH * 2];
    wcsncpy(tmp, caminho_arquivo, sizeof(tmp) / sizeof(wchar_t) - 1);
    tmp[sizeof(tmp) / sizeof(wchar_t) - 1] = L'\0';
    for (wchar_t *p = tmp + 3; *p; p++) {
        if (*p == L'\\') {
            *p = L'\0';
            CreateDirectoryW(tmp, NULL);
            *p = L'\\';
        }
    }
}

static int arquivo_existe(const wchar_t *caminho) {
    DWORD attr = GetFileAttributesW(caminho);
    return attr != INVALID_FILE_ATTRIBUTES && !(attr & FILE_ATTRIBUTE_DIRECTORY);
}

/* ---------- leitura do payload ZIP anexado ---------- */

static unsigned ler_u16(const unsigned char *p) {
    return p[0] | (p[1] << 8);
}
static unsigned ler_u32(const unsigned char *p) {
    return p[0] | (p[1] << 8) | (p[2] << 16) | ((unsigned)p[3] << 24);
}

static int extrair_payload(const wchar_t *exe, const wchar_t *destino) {
    HANDLE h = CreateFileW(exe, GENERIC_READ, FILE_SHARE_READ, NULL,
                           OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (h == INVALID_HANDLE_VALUE) return 0;
    LARGE_INTEGER tamanho;
    GetFileSizeEx(h, &tamanho);
    unsigned char *buf = malloc((size_t)tamanho.QuadPart);
    DWORD lidos = 0;
    BOOL ok = buf && ReadFile(h, buf, (DWORD)tamanho.QuadPart, &lidos, NULL);
    CloseHandle(h);
    if (!ok || lidos != (DWORD)tamanho.QuadPart) { free(buf); return 0; }

    /* acha o End Of Central Directory (assinatura PK\x05\x06) */
    long long eocd = -1;
    long long inicio_busca = tamanho.QuadPart - 22;
    long long limite = tamanho.QuadPart > 65557 ? tamanho.QuadPart - 65557 : 0;
    for (long long i = inicio_busca; i >= limite; i--) {
        if (ler_u32(buf + i) == 0x06054b50 &&
            i + 22 + ler_u16(buf + i + 20) == tamanho.QuadPart) {
            eocd = i;
            break;
        }
    }
    if (eocd < 0) { free(buf); return 0; }

    unsigned total = ler_u16(buf + eocd + 10);
    unsigned cd_tamanho = ler_u32(buf + eocd + 12);
    unsigned cd_offset = ler_u32(buf + eocd + 16);
    long long zip_inicio = eocd - cd_tamanho - cd_offset;
    if (zip_inicio < 0) { free(buf); return 0; }

    long long pos = zip_inicio + cd_offset;
    int extraidos = 0;
    for (unsigned n = 0; n < total; n++) {
        if (pos + 46 > tamanho.QuadPart || ler_u32(buf + pos) != 0x02014b50) break;
        unsigned metodo = ler_u16(buf + pos + 10);
        unsigned comp = ler_u32(buf + pos + 20);
        unsigned nome_len = ler_u16(buf + pos + 28);
        unsigned extra_len = ler_u16(buf + pos + 30);
        unsigned comentario_len = ler_u16(buf + pos + 32);
        unsigned local_offset = ler_u32(buf + pos + 42);
        char nome[512];
        if (nome_len >= sizeof(nome)) break;
        memcpy(nome, buf + pos + 46, nome_len);
        nome[nome_len] = '\0';
        pos += 46 + nome_len + extra_len + comentario_len;

        if (metodo != 0) continue;              /* só STORED */
        if (strstr(nome, "..")) continue;       /* sem path traversal */
        if (nome_len && nome[nome_len - 1] == '/') continue;

        long long local = zip_inicio + local_offset;
        if (local + 30 > tamanho.QuadPart || ler_u32(buf + local) != 0x04034b50) continue;
        unsigned lnome = ler_u16(buf + local + 26);
        unsigned lextra = ler_u16(buf + local + 28);
        long long dados = local + 30 + lnome + lextra;
        if (dados + comp > tamanho.QuadPart) continue;

        wchar_t nome_w[512], destino_arquivo[MAX_PATH * 2];
        MultiByteToWideChar(CP_UTF8, 0, nome, -1, nome_w, 512);
        for (wchar_t *p = nome_w; *p; p++) if (*p == L'/') *p = L'\\';
        juntar(destino_arquivo, MAX_PATH * 2, destino, nome_w);
        criar_pastas(destino_arquivo);

        HANDLE out = CreateFileW(destino_arquivo, GENERIC_WRITE, 0, NULL,
                                 CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);
        if (out == INVALID_HANDLE_VALUE) continue;
        DWORD escritos = 0;
        WriteFile(out, buf + dados, comp, &escritos, NULL);
        CloseHandle(out);
        if (escritos == comp) extraidos++;
    }
    free(buf);
    return extraidos > 0;
}

/* ---------- execução ---------- */

static void anexar_arg(wchar_t *cmd, size_t cap, const wchar_t *arg) {
    size_t atual = wcslen(cmd);
    _snwprintf(cmd + atual, cap - atual, L" \"%ls\"", arg);
    cmd[cap - 1] = L'\0';
}

int wmain(int argc, wchar_t **argv) {
    SetConsoleOutputCP(CP_UTF8);
    _setmode(_fileno(stdout), _O_U16TEXT);
    SetConsoleTitleW(L"whatsapp-export-adb");
    CoInitializeEx(NULL, COINIT_APARTMENTTHREADED);

    wchar_t exe[MAX_PATH * 2], exe_dir[MAX_PATH * 2];
    GetModuleFileNameW(NULL, exe, MAX_PATH * 2);
    wcsncpy(exe_dir, exe, MAX_PATH * 2 - 1);
    wchar_t *barra = wcsrchr(exe_dir, L'\\');
    if (barra) *barra = L'\0';

    PWSTR local_appdata = NULL;
    if (FAILED(SHGetKnownFolderPath(&FOLDERID_LocalAppData, 0, NULL, &local_appdata)))
        return erro(L"não achei a pasta LocalAppData.");
    wchar_t base[MAX_PATH * 2], app[MAX_PATH * 2];
    juntar(base, MAX_PATH * 2, local_appdata, L"whatsapp-export-adb");
    juntar(app, MAX_PATH * 2, base, L"app");
    CoTaskMemFree(local_appdata);

    wchar_t python[MAX_PATH * 2], script[MAX_PATH * 2], adb[MAX_PATH * 2],
            marcador[MAX_PATH * 2];
    juntar(python, MAX_PATH * 2, app, L"python\\python.exe");
    juntar(script, MAX_PATH * 2, app, L"app\\exportar_whatsapp.py");
    juntar(adb, MAX_PATH * 2, app, L"platform-tools\\adb.exe");
    juntar(marcador, MAX_PATH * 2, app, L"extraido.txt");

    /* marcador guarda o tamanho do exe: exe novo => extrai de novo */
    WIN32_FILE_ATTRIBUTE_DATA dados_exe;
    GetFileAttributesExW(exe, GetFileExInfoStandard, &dados_exe);
    unsigned long long tamanho_exe =
        ((unsigned long long)dados_exe.nFileSizeHigh << 32) | dados_exe.nFileSizeLow;
    int precisa_extrair = 1;
    if (arquivo_existe(python) && arquivo_existe(marcador)) {
        FILE *f = _wfopen(marcador, L"r");
        unsigned long long gravado = 0;
        if (f) { if (fscanf(f, "%llu", &gravado) == 1 && gravado == tamanho_exe)
                     precisa_extrair = 0; fclose(f); }
    }
    if (precisa_extrair) {
        wprintf(L"Preparando (primeira vez): extraindo Python, script e ADB...\n");
        criar_pastas(marcador);
        if (!extrair_payload(exe, app))
            return erro(L"não consegui extrair os arquivos embutidos do exe.");
        FILE *f = _wfopen(marcador, L"w");
        if (f) { fprintf(f, "%llu", tamanho_exe); fclose(f); }
    }

    wchar_t saida[MAX_PATH * 2];
    juntar(saida, MAX_PATH * 2, exe_dir, L"exportacao-whatsapp");

    wchar_t cmd[8192];
    _snwprintf(cmd, 8192, L"\"%ls\" \"%ls\"", python, script);
    anexar_arg(cmd, 8192, L"--adb");    anexar_arg(cmd, 8192, adb);
    anexar_arg(cmd, 8192, L"--inicio"); anexar_arg(cmd, 8192, L"05/05/2026");
    anexar_arg(cmd, 8192, L"--fim");    anexar_arg(cmd, 8192, L"14/12/2026");
    anexar_arg(cmd, 8192, L"--saida");  anexar_arg(cmd, 8192, saida);

    int modo_menu = argc <= 1;
    if (modo_menu) {
        wprintf(L"\nwhatsapp-export-adb\n");
        wprintf(L"Exporta as conversas de 05/05/2026 a 14/12/2026 e gera o\n");
        wprintf(L"relatório de reservas fechadas sem voucher.\n\n");
        wprintf(L"Antes: celular conectado no cabo, depuração USB ligada e\n");
        wprintf(L"tela desbloqueada (aceite \"Permitir depuração USB\").\n\n");
        wprintf(L"  [1] Diagnóstico (só olha a tela, não exporta)\n");
        wprintf(L"  [2] Testar com 1 conversa\n");
        wprintf(L"  [3] RODAR TUDO (todas as conversas + arquivadas)\n");
        wprintf(L"  [0] Sair\n\nEscolha: ");
        fflush(stdout);
        int escolha = getchar();
        int c; while ((c = getchar()) != '\n' && c != EOF) { }
        if (escolha == '1') anexar_arg(cmd, 8192, L"--diagnostico");
        else if (escolha == '2') { anexar_arg(cmd, 8192, L"--limite");
                                   anexar_arg(cmd, 8192, L"1"); }
        else if (escolha == '3') anexar_arg(cmd, 8192, L"--incluir-arquivadas");
        else return 0;
        wprintf(L"\n");
    } else {
        for (int i = 1; i < argc; i++) anexar_arg(cmd, 8192, argv[i]);
    }

    STARTUPINFOW si = { sizeof(si) };
    PROCESS_INFORMATION pi = { 0 };
    if (!CreateProcessW(NULL, cmd, NULL, NULL, TRUE, 0, NULL, exe_dir, &si, &pi))
        return erro(L"não consegui iniciar o Python embutido.");
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD codigo = 1;
    GetExitCodeProcess(pi.hProcess, &codigo);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);

    if (modo_menu) {
        if (codigo == 0) {
            /* abre a pasta do relatório, se ela foi criada */
            DWORD attr = GetFileAttributesW(saida);
            if (attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY))
                ShellExecuteW(NULL, L"open", saida, NULL, NULL, SW_SHOWNORMAL);
        }
        pausar();
    }
    return (int)codigo;
}

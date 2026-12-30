/* This entry point must run on Windows without the VC++ Redistributable. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include "requirements.h"

static WCHAR engine[32768], command[32768], systemFile[MAX_PATH];
static STARTUPINFOW startup;
static PROCESS_INFORMATION processInfo;

static BOOL compatible(LPCWSTR name) {
    DWORD count = GetSystemDirectoryW(systemFile, MAX_PATH);
    if (!count || count + lstrlenW(name) + 2 > MAX_PATH) return FALSE;
    lstrcatW(systemFile, L"\\");
    lstrcatW(systemFile, name);
    DWORD size = GetFileVersionInfoSizeW(systemFile, NULL);
    if (!size) return FALSE;
    void *info = LocalAlloc(LMEM_FIXED, size);
    if (!info) return FALSE;
    VS_FIXEDFILEINFO *version = NULL;
    UINT len = 0;
    BOOL ok = GetFileVersionInfoW(systemFile, 0, size, info)
        && VerQueryValueW(info, L"\\", (void **)&version, &len)
        && len >= sizeof(*version)
        && version->dwFileVersionMS >= REQUIRED_VERSION;
    LocalFree(info);
    return ok;
}

static BOOL hasRuntime(void) {
    for (unsigned i = 0; i < ARRAYSIZE(requiredDlls); i++)
        if (!compatible(requiredDlls[i])) return FALSE;
    return TRUE;
}

static DWORD launch(void) {
    static const WCHAR suffix[] = L"\\_internal\\VinsEngine.exe";
    DWORD length = GetModuleFileNameW(NULL, engine, ARRAYSIZE(engine));
    if (!length || length >= ARRAYSIZE(engine)) return ERROR_BAD_PATHNAME;
    while (length && engine[length - 1] != L'\\') length--;
    if (!length || length + ARRAYSIZE(suffix) > ARRAYSIZE(engine)) return ERROR_BAD_PATHNAME;
    lstrcpyW(engine + length - 1, suffix);
    lstrcpynW(command, GetCommandLineW(), ARRAYSIZE(command));
    startup.cb = sizeof(startup);
    if (!CreateProcessW(engine, command, NULL, NULL, FALSE, 0, NULL, NULL, &startup, &processInfo)) {
        DWORD error = GetLastError();
        MessageBoxW(NULL, L"VinsEngine.exe could not start. Extract the entire ZIP or reinstall VINS Audio.",
                    L"VINS Audio", MB_OK | MB_ICONERROR);
        return error;
    }
    CloseHandle(processInfo.hThread);
    WaitForSingleObject(processInfo.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(processInfo.hProcess, &code);
    CloseHandle(processInfo.hProcess);
    return code;
}

void WINAPI start(void) {
    int argc = 0;
    LPWSTR *argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    BOOL check = argc > 1 && !lstrcmpW(argv[1], L"--check-runtime");
    BOOL quiet = argc > 1 && !lstrcmpW(argv[1], L"--self-test");
    LocalFree(argv);
    if (!hasRuntime()) {
        if (!check && !quiet) {
            LPCWSTR text = PRIMARYLANGID(GetUserDefaultUILanguage()) == LANG_RUSSIAN
                ? L"Установите или обновите Microsoft Visual C++ Redistributable x64 "
                  MIN_VERSION_TEXT L" или новее и снова запустите VINS Audio.\n\n" DOWNLOAD_URL
                : L"Install or update Microsoft Visual C++ Redistributable x64 "
                  MIN_VERSION_TEXT L" or later, then restart VINS Audio.\n\n" DOWNLOAD_URL;
            MessageBoxW(NULL, text, L"VINS Audio", MB_OK | MB_ICONWARNING);
        }
        ExitProcess(ERROR_MOD_NOT_FOUND);
    }
    ExitProcess(check ? 0 : launch());
}

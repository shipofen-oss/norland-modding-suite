#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winver.h>

#include <algorithm>
#include <cstdio>
#include <cstring>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>

#include "../include/norland_sdk.h"

namespace {

HMODULE g_real_version = nullptr;
HMODULE g_self_module = nullptr;
HMODULE g_game_module = nullptr;
uintptr_t g_game_base = 0;
size_t g_game_image_size = 0;
std::wstring g_game_dir;
std::wstring g_plugins_dir;
bool g_enable_plugins = true;
bool g_log_vfs = false;
std::once_flag g_plugins_once;
FILE* g_log_file = nullptr;
std::mutex g_log_mutex;

SRWLOCK g_vfs_lock = SRWLOCK_INIT;
std::unordered_map<std::wstring, std::wstring> g_vfs_map;

// Original KERNEL32 file API pointers
using PFN_CreateFileW = HANDLE(WINAPI*)(LPCWSTR, DWORD, DWORD, LPSECURITY_ATTRIBUTES, DWORD, DWORD, HANDLE);
using PFN_GetFileAttributesW = DWORD(WINAPI*)(LPCWSTR);
using PFN_GetFileAttributesExW = BOOL(WINAPI*)(LPCWSTR, GET_FILEEX_INFO_LEVELS, LPVOID);

PFN_CreateFileW g_orig_CreateFileW = nullptr;
PFN_GetFileAttributesW g_orig_GetFileAttributesW = nullptr;
PFN_GetFileAttributesExW g_orig_GetFileAttributesExW = nullptr;

// Real version.dll function pointers
FARPROC p_GetFileVersionInfoA = nullptr;
FARPROC p_GetFileVersionInfoByHandle = nullptr;
FARPROC p_GetFileVersionInfoExA = nullptr;
FARPROC p_GetFileVersionInfoExW = nullptr;
FARPROC p_GetFileVersionInfoSizeA = nullptr;
FARPROC p_GetFileVersionInfoSizeExA = nullptr;
FARPROC p_GetFileVersionInfoSizeExW = nullptr;
FARPROC p_GetFileVersionInfoSizeW = nullptr;
FARPROC p_GetFileVersionInfoW = nullptr;
FARPROC p_VerFindFileA = nullptr;
FARPROC p_VerFindFileW = nullptr;
FARPROC p_VerInstallFileA = nullptr;
FARPROC p_VerInstallFileW = nullptr;
FARPROC p_VerLanguageNameA = nullptr;
FARPROC p_VerLanguageNameW = nullptr;
FARPROC p_VerQueryValueA = nullptr;
FARPROC p_VerQueryValueW = nullptr;

void EnsureRealVersionLoaded() {
    if (g_real_version) return;
    wchar_t sys_dir[MAX_PATH]{};
    GetSystemDirectoryW(sys_dir, MAX_PATH);
    std::wstring path = std::wstring(sys_dir) + L"\\version.dll";
    g_real_version = LoadLibraryW(path.c_str());
    if (!g_real_version) return;

    p_GetFileVersionInfoA = GetProcAddress(g_real_version, "GetFileVersionInfoA");
    p_GetFileVersionInfoByHandle = GetProcAddress(g_real_version, "GetFileVersionInfoByHandle");
    p_GetFileVersionInfoExA = GetProcAddress(g_real_version, "GetFileVersionInfoExA");
    p_GetFileVersionInfoExW = GetProcAddress(g_real_version, "GetFileVersionInfoExW");
    p_GetFileVersionInfoSizeA = GetProcAddress(g_real_version, "GetFileVersionInfoSizeA");
    p_GetFileVersionInfoSizeExA = GetProcAddress(g_real_version, "GetFileVersionInfoSizeExA");
    p_GetFileVersionInfoSizeExW = GetProcAddress(g_real_version, "GetFileVersionInfoSizeExW");
    p_GetFileVersionInfoSizeW = GetProcAddress(g_real_version, "GetFileVersionInfoSizeW");
    p_GetFileVersionInfoW = GetProcAddress(g_real_version, "GetFileVersionInfoW");
    p_VerFindFileA = GetProcAddress(g_real_version, "VerFindFileA");
    p_VerFindFileW = GetProcAddress(g_real_version, "VerFindFileW");
    p_VerInstallFileA = GetProcAddress(g_real_version, "VerInstallFileA");
    p_VerInstallFileW = GetProcAddress(g_real_version, "VerInstallFileW");
    p_VerLanguageNameA = GetProcAddress(g_real_version, "VerLanguageNameA");
    p_VerLanguageNameW = GetProcAddress(g_real_version, "VerLanguageNameW");
    p_VerQueryValueA = GetProcAddress(g_real_version, "VerQueryValueA");
    p_VerQueryValueW = GetProcAddress(g_real_version, "VerQueryValueW");
}

void __cdecl ApiLog(const char* mod_id, const char* msg) {
    std::lock_guard<std::mutex> lock(g_log_mutex);
    if (g_log_file) {
        std::fprintf(g_log_file, "[%s] %s\n", mod_id ? mod_id : "loader", msg ? msg : "");
        std::fflush(g_log_file);
    }
}

std::wstring NormalizeSlashesLower(std::wstring s) {
    for (auto& ch : s) {
        if (ch == L'/') ch = L'\\';
        else if (ch >= L'A' && ch <= L'Z') ch = static_cast<wchar_t>(ch - L'A' + L'a');
    }
    // Strip leading ".\"
    while (s.size() >= 2 && s[0] == L'.' && s[1] == L'\\') {
        s.erase(0, 2);
    }
    // Collapse double backslashes (skip UNC prefix if ever present)
    std::wstring out;
    out.reserve(s.size());
    for (size_t i = 0; i < s.size(); ++i) {
        if (s[i] == L'\\' && !out.empty() && out.back() == L'\\') continue;
        out.push_back(s[i]);
    }
    return out;
}

bool TryResolveVfsPath(LPCWSTR input_path, std::wstring& out_target) {
    if (!input_path || !input_path[0]) return false;

    wchar_t full_buf[MAX_PATH * 2]{};
    DWORD n = GetFullPathNameW(input_path, MAX_PATH * 2, full_buf, nullptr);
    std::wstring norm = (n > 0 && n < MAX_PATH * 2)
        ? NormalizeSlashesLower(full_buf)
        : NormalizeSlashesLower(input_path);

    std::wstring game_prefix = NormalizeSlashesLower(g_game_dir);
    if (!game_prefix.empty() && game_prefix.back() != L'\\') game_prefix.push_back(L'\\');

    std::wstring rel;
    if (norm.rfind(game_prefix, 0) == 0) {
        rel = norm.substr(game_prefix.size());
    } else {
        rel = NormalizeSlashesLower(input_path);
    }

    AcquireSRWLockShared(&g_vfs_lock);
    auto it = g_vfs_map.find(rel);
    bool found = (it != g_vfs_map.end());
    if (found) out_target = it->second;
    ReleaseSRWLockShared(&g_vfs_lock);
    return found;
}

void LoadNativePlugins(const std::wstring& plugins_dir);

void EnsureNativePluginsLoaded() {
    if (!g_enable_plugins) return;
    std::call_once(g_plugins_once, []() {
        LoadNativePlugins(g_plugins_dir);
    });
}

HANDLE WINAPI Detour_CreateFileW(
    LPCWSTR lpFileName,
    DWORD dwDesiredAccess,
    DWORD dwShareMode,
    LPSECURITY_ATTRIBUTES lpSecurityAttributes,
    DWORD dwCreationDisposition,
    DWORD dwFlagsAndAttributes,
    HANDLE hTemplateFile) {
    EnsureNativePluginsLoaded();
    // Only redirect read opens so saves/logs write normally
    if ((dwDesiredAccess & GENERIC_WRITE) == 0 &&
        (dwCreationDisposition == OPEN_EXISTING || dwCreationDisposition == OPEN_ALWAYS)) {
        std::wstring vfs_target;
        if (TryResolveVfsPath(lpFileName, vfs_target)) {
            if (g_log_vfs) {
                char msg[512]{};
                std::snprintf(msg, sizeof(msg), "Redirected CreateFileW: %ls -> %ls", lpFileName, vfs_target.c_str());
                ApiLog("vfs", msg);
            }
            return g_orig_CreateFileW(
                vfs_target.c_str(),
                dwDesiredAccess,
                dwShareMode,
                lpSecurityAttributes,
                dwCreationDisposition,
                dwFlagsAndAttributes,
                hTemplateFile);
        }
    }
    return g_orig_CreateFileW(
        lpFileName,
        dwDesiredAccess,
        dwShareMode,
        lpSecurityAttributes,
        dwCreationDisposition,
        dwFlagsAndAttributes,
        hTemplateFile);
}

DWORD WINAPI Detour_GetFileAttributesW(LPCWSTR lpFileName) {
    std::wstring vfs_target;
    if (TryResolveVfsPath(lpFileName, vfs_target)) {
        return g_orig_GetFileAttributesW(vfs_target.c_str());
    }
    return g_orig_GetFileAttributesW(lpFileName);
}

BOOL WINAPI Detour_GetFileAttributesExW(
    LPCWSTR lpFileName,
    GET_FILEEX_INFO_LEVELS fInfoLevelId,
    LPVOID lpFileInformation) {
    std::wstring vfs_target;
    if (TryResolveVfsPath(lpFileName, vfs_target)) {
        return g_orig_GetFileAttributesExW(vfs_target.c_str(), fInfoLevelId, lpFileInformation);
    }
    return g_orig_GetFileAttributesExW(lpFileName, fInfoLevelId, lpFileInformation);
}

bool __cdecl ApiHookIAT(const char* dll_name, const char* func_name, void* detour, void** out_orig) {
    if (!g_game_base || !dll_name || !func_name || !detour) return false;
    auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(g_game_base);
    if (dos->e_magic != IMAGE_DOS_SIGNATURE) return false;
    auto* nt = reinterpret_cast<IMAGE_NT_HEADERS64*>(g_game_base + dos->e_lfanew);
    if (nt->Signature != IMAGE_NT_SIGNATURE) return false;

    auto& dir = nt->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT];
    if (!dir.VirtualAddress) return false;

    auto* desc = reinterpret_cast<IMAGE_IMPORT_DESCRIPTOR*>(g_game_base + dir.VirtualAddress);
    for (; desc->Name; ++desc) {
        const char* mod_name = reinterpret_cast<const char*>(g_game_base + desc->Name);
        if (_stricmp(mod_name, dll_name) != 0) continue;

        auto* orig_thunk = reinterpret_cast<IMAGE_THUNK_DATA64*>(
            g_game_base + (desc->OriginalFirstThunk ? desc->OriginalFirstThunk : desc->FirstThunk));
        auto* iat_thunk = reinterpret_cast<IMAGE_THUNK_DATA64*>(g_game_base + desc->FirstThunk);

        for (; orig_thunk->u1.AddressOfData; ++orig_thunk, ++iat_thunk) {
            if (IMAGE_SNAP_BY_ORDINAL64(orig_thunk->u1.Ordinal)) continue;
            auto* imp = reinterpret_cast<IMAGE_IMPORT_BY_NAME*>(g_game_base + orig_thunk->u1.AddressOfData);
            if (std::strcmp(imp->Name, func_name) == 0) {
                DWORD old_prot = 0;
                if (!VirtualProtect(&iat_thunk->u1.Function, sizeof(void*), PAGE_READWRITE, &old_prot)) {
                    return false;
                }
                if (out_orig) {
                    *out_orig = reinterpret_cast<void*>(iat_thunk->u1.Function);
                }
                iat_thunk->u1.Function = reinterpret_cast<ULONGLONG>(detour);
                VirtualProtect(&iat_thunk->u1.Function, sizeof(void*), old_prot, &old_prot);
                return true;
            }
        }
    }
    return false;
}

bool __cdecl ApiPatchBytes(uintptr_t addr, const void* data, size_t len) {
    if (!addr || !data || len == 0) return false;
    DWORD old_prot = 0;
    if (!VirtualProtect(reinterpret_cast<void*>(addr), len, PAGE_EXECUTE_READWRITE, &old_prot)) {
        return false;
    }
    std::memcpy(reinterpret_cast<void*>(addr), data, len);
    FlushInstructionCache(GetCurrentProcess(), reinterpret_cast<void*>(addr), len);
    VirtualProtect(reinterpret_cast<void*>(addr), len, old_prot, &old_prot);
    return true;
}

uintptr_t __cdecl ApiFindPattern(const char* pattern_ida) {
    if (!g_game_base || !g_game_image_size || !pattern_ida) return 0;
    std::vector<int> bytes;
    const char* p = pattern_ida;
    while (*p) {
        while (*p == ' ') ++p;
        if (!*p) break;
        if (*p == '?') {
            bytes.push_back(-1);
            ++p;
            if (*p == '?') ++p;
        } else {
            char buf[3]{p[0], p[1], 0};
            bytes.push_back(static_cast<int>(std::strtoul(buf, nullptr, 16)));
            p += (p[1] ? 2 : 1);
        }
    }
    if (bytes.empty() || g_game_image_size < bytes.size()) return 0;

    const auto* scan = reinterpret_cast<const uint8_t*>(g_game_base);
    size_t limit = g_game_image_size - bytes.size();
    for (size_t i = 0; i <= limit; ++i) {
        bool ok = true;
        for (size_t j = 0; j < bytes.size(); ++j) {
            if (bytes[j] != -1 && scan[i + j] != static_cast<uint8_t>(bytes[j])) {
                ok = false;
                break;
            }
        }
        if (ok) return g_game_base + i;
    }
    return 0;
}

uintptr_t __cdecl ApiFindString(const char* text, bool exact) {
    if (!g_game_base || !text || !text[0]) return 0;
    auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(g_game_base);
    auto* nt = reinterpret_cast<IMAGE_NT_HEADERS64*>(g_game_base + dos->e_lfanew);
    auto* sec = IMAGE_FIRST_SECTION(nt);
    size_t tlen = std::strlen(text);

    for (WORD s = 0; s < nt->FileHeader.NumberOfSections; ++s) {
        if ((sec[s].Characteristics & IMAGE_SCN_MEM_READ) == 0) continue;
        const char* base = reinterpret_cast<const char*>(g_game_base + sec[s].VirtualAddress);
        size_t sz = sec[s].Misc.VirtualSize;
        if (sz < tlen + (exact ? 1 : 0)) continue;
        for (size_t i = 0; i <= sz - tlen; ++i) {
            if (std::memcmp(base + i, text, tlen) == 0) {
                if (!exact) return reinterpret_cast<uintptr_t>(base + i);
                bool start_ok = (i == 0 || base[i - 1] == '\0');
                bool end_ok = (i + tlen < sz && base[i + tlen] == '\0');
                if (start_ok && end_ok) return reinterpret_cast<uintptr_t>(base + i);
            }
        }
    }
    return 0;
}

size_t __cdecl ApiFindLeaRefs(uintptr_t target_addr, uintptr_t* out_addrs, size_t max_count) {
    if (!g_game_base || !target_addr || !out_addrs || max_count == 0) return 0;
    auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(g_game_base);
    auto* nt = reinterpret_cast<IMAGE_NT_HEADERS64*>(g_game_base + dos->e_lfanew);
    auto* sec = IMAGE_FIRST_SECTION(nt);
    size_t found = 0;

    for (WORD s = 0; s < nt->FileHeader.NumberOfSections; ++s) {
        if ((sec[s].Characteristics & IMAGE_SCN_MEM_EXECUTE) == 0) continue;
        const uint8_t* code = reinterpret_cast<const uint8_t*>(g_game_base + sec[s].VirtualAddress);
        size_t sz = sec[s].Misc.VirtualSize;
        if (sz < 7) continue;
        for (size_t i = 0; i <= sz - 7; ++i) {
            // x64 LEA reg, [rip + disp32]: REX (0x48 or 0x4C) + 0x8D + ModRM (00 xxx 101)
            uint8_t rex = code[i];
            if ((rex == 0x48 || rex == 0x4C) && code[i + 1] == 0x8D && ((code[i + 2] & 0xC7) == 0x05)) {
                int32_t disp = *reinterpret_cast<const int32_t*>(code + i + 3);
                uintptr_t insn_addr = reinterpret_cast<uintptr_t>(code + i);
                if (insn_addr + 7 + disp == target_addr) {
                    out_addrs[found++] = insn_addr;
                    if (found >= max_count) return found;
                }
            }
        }
    }
    return found;
}

void __cdecl ApiRegisterVfsRedirect(const wchar_t* rel_game_path, const wchar_t* target_abs_path) {
    if (!rel_game_path || !target_abs_path) return;
    std::wstring key = NormalizeSlashesLower(rel_game_path);
    AcquireSRWLockExclusive(&g_vfs_lock);
    g_vfs_map[key] = target_abs_path;
    ReleaseSRWLockExclusive(&g_vfs_lock);
}

NorlandHostAPI g_host_api{};

void ScanVfsDirectoryRecursive(const std::wstring& root, const std::wstring& rel_prefix) {
    std::wstring pattern = root + (rel_prefix.empty() ? L"\\*" : L"\\" + rel_prefix + L"\\*");
    WIN32_FIND_DATAW fd{};
    HANDLE h = FindFirstFileW(pattern.c_str(), &fd);
    if (h == INVALID_HANDLE_VALUE) return;
    do {
        if (std::wcscmp(fd.cFileName, L".") == 0 || std::wcscmp(fd.cFileName, L"..") == 0) continue;
        std::wstring rel = rel_prefix.empty() ? fd.cFileName : (rel_prefix + L"\\" + fd.cFileName);
        if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
            ScanVfsDirectoryRecursive(root, rel);
        } else {
            std::wstring full = root + L"\\" + rel;
            ApiRegisterVfsRedirect(rel.c_str(), full.c_str());
        }
    } while (FindNextFileW(h, &fd));
    FindClose(h);
}

void LoadNativePlugins(const std::wstring& plugins_dir) {
    std::wstring pattern = plugins_dir + L"\\*.dll";
    WIN32_FIND_DATAW fd{};
    HANDLE h = FindFirstFileW(pattern.c_str(), &fd);
    if (h == INVALID_HANDLE_VALUE) return;
    do {
        if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) continue;
        std::wstring dll_path = plugins_dir + L"\\" + fd.cFileName;
        HMODULE mod = LoadLibraryW(dll_path.c_str());
        if (!mod) {
            ApiLog("loader", "Failed to LoadLibrary native plugin DLL.");
            continue;
        }
        auto init_fn = reinterpret_cast<PFN_NorlandMod_Init>(GetProcAddress(mod, "NorlandMod_Init"));
        if (init_fn) {
            bool ok = init_fn(&g_host_api);
            char msg[512]{};
            std::snprintf(msg, sizeof(msg), "Loaded native plugin %ls -> NorlandMod_Init=%s",
                          fd.cFileName, ok ? "true" : "false");
            ApiLog("loader", msg);
        } else {
            ApiLog("loader", "Loaded native DLL without NorlandMod_Init export.");
        }
    } while (FindNextFileW(h, &fd));
    FindClose(h);
}

void InitializeModLoader() {
    EnsureRealVersionLoaded();

    g_game_module = GetModuleHandleW(nullptr);
    g_game_base = reinterpret_cast<uintptr_t>(g_game_module);
    if (g_game_base) {
        auto* dos = reinterpret_cast<IMAGE_DOS_HEADER*>(g_game_base);
        auto* nt = reinterpret_cast<IMAGE_NT_HEADERS64*>(g_game_base + dos->e_lfanew);
        g_game_image_size = nt->OptionalHeader.SizeOfImage;
    }

    wchar_t exe_path[MAX_PATH]{};
    GetModuleFileNameW(nullptr, exe_path, MAX_PATH);
    std::wstring full_exe(exe_path);
    size_t slash = full_exe.find_last_of(L"\\/");
    g_game_dir = (slash != std::wstring::npos) ? full_exe.substr(0, slash) : L".";

    std::wstring ini_path = g_game_dir + L"\\norland_modloader.ini";
    UINT enable_console = GetPrivateProfileIntW(L"ModLoader", L"enable_console", 0, ini_path.c_str());
    UINT enable_vfs = GetPrivateProfileIntW(L"ModLoader", L"enable_vfs", 1, ini_path.c_str());
    UINT enable_plugins = GetPrivateProfileIntW(L"ModLoader", L"enable_native_plugins", 1, ini_path.c_str());
    g_log_vfs = (GetPrivateProfileIntW(L"ModLoader", L"log_vfs", 0, ini_path.c_str()) != 0);

    if (enable_console) {
        AllocConsole();
        FILE* dummy = nullptr;
        freopen_s(&dummy, "CONOUT$", "w", stdout);
    }

    std::wstring log_path = g_game_dir + L"\\norland_native_loader.log";
    _wfopen_s(&g_log_file, log_path.c_str(), L"w");

    g_host_api.abi_version = NORLAND_SDK_ABI_VERSION;
    g_host_api.game_module = g_game_module;
    g_host_api.game_base = g_game_base;
    g_host_api.game_image_size = g_game_image_size;
    g_host_api.game_dir = g_game_dir.c_str();
    g_host_api.Log = ApiLog;
    g_host_api.FindPattern = ApiFindPattern;
    g_host_api.FindString = ApiFindString;
    g_host_api.FindLeaRefs = ApiFindLeaRefs;
    g_host_api.HookIAT = ApiHookIAT;
    g_host_api.PatchBytes = ApiPatchBytes;
    g_host_api.RegisterVfsRedirect = ApiRegisterVfsRedirect;

    ApiLog("loader", "Norland Native Proxy (version.dll) initialized.");

    if (enable_vfs) {
        wchar_t vfs_rel[MAX_PATH]{};
        GetPrivateProfileStringW(L"ModLoader", L"vfs_dir", L"mods_vfs", vfs_rel, MAX_PATH, ini_path.c_str());
        std::wstring vfs_dir = g_game_dir + L"\\" + vfs_rel;
        ScanVfsDirectoryRecursive(vfs_dir, L"");
    }

    g_enable_plugins = (enable_plugins != 0);
    if (g_enable_plugins) {
        wchar_t plugins_rel[MAX_PATH]{};
        GetPrivateProfileStringW(L"ModLoader", L"plugins_dir", L"mods_native", plugins_rel, MAX_PATH, ini_path.c_str());
        g_plugins_dir = g_game_dir + L"\\" + plugins_rel;
    }

    if (enable_vfs || g_enable_plugins) {
        bool h1 = ApiHookIAT("KERNEL32.dll", "CreateFileW", reinterpret_cast<void*>(Detour_CreateFileW),
                             reinterpret_cast<void**>(&g_orig_CreateFileW));
        bool h2 = false, h3 = false;
        if (enable_vfs) {
            h2 = ApiHookIAT("KERNEL32.dll", "GetFileAttributesW", reinterpret_cast<void*>(Detour_GetFileAttributesW),
                            reinterpret_cast<void**>(&g_orig_GetFileAttributesW));
            h3 = ApiHookIAT("KERNEL32.dll", "GetFileAttributesExW", reinterpret_cast<void*>(Detour_GetFileAttributesExW),
                            reinterpret_cast<void**>(&g_orig_GetFileAttributesExW));
        }

        char buf[256]{};
        std::snprintf(buf, sizeof(buf), "IAT hooks installed (CreateFileW=%d, GetFileAttributesW=%d, GetFileAttributesExW=%d, vfs_entries=%zu)",
                      h1 ? 1 : 0, h2 ? 1 : 0, h3 ? 1 : 0, g_vfs_map.size());
        ApiLog("loader", buf);
    }
}

}  // namespace

// Forwarded VERSION.dll exports
extern "C" {

BOOL WINAPI Proxy_GetFileVersionInfoA(LPCSTR a, DWORD b, DWORD c, LPVOID d) {
    EnsureRealVersionLoaded();
    using Fn = BOOL(WINAPI*)(LPCSTR, DWORD, DWORD, LPVOID);
    return p_GetFileVersionInfoA ? reinterpret_cast<Fn>(p_GetFileVersionInfoA)(a, b, c, d) : FALSE;
}
BOOL WINAPI Proxy_GetFileVersionInfoByHandle(int a, HANDLE b, PVOID* c, PDWORD d) {
    EnsureRealVersionLoaded();
    using Fn = BOOL(WINAPI*)(int, HANDLE, PVOID*, PDWORD);
    return p_GetFileVersionInfoByHandle ? reinterpret_cast<Fn>(p_GetFileVersionInfoByHandle)(a, b, c, d) : FALSE;
}
BOOL WINAPI Proxy_GetFileVersionInfoExA(DWORD a, LPCSTR b, DWORD c, DWORD d, LPVOID e) {
    EnsureRealVersionLoaded();
    using Fn = BOOL(WINAPI*)(DWORD, LPCSTR, DWORD, DWORD, LPVOID);
    return p_GetFileVersionInfoExA ? reinterpret_cast<Fn>(p_GetFileVersionInfoExA)(a, b, c, d, e) : FALSE;
}
BOOL WINAPI Proxy_GetFileVersionInfoExW(DWORD a, LPCWSTR b, DWORD c, DWORD d, LPVOID e) {
    EnsureRealVersionLoaded();
    using Fn = BOOL(WINAPI*)(DWORD, LPCWSTR, DWORD, DWORD, LPVOID);
    return p_GetFileVersionInfoExW ? reinterpret_cast<Fn>(p_GetFileVersionInfoExW)(a, b, c, d, e) : FALSE;
}
DWORD WINAPI Proxy_GetFileVersionInfoSizeA(LPCSTR a, LPDWORD b) {
    EnsureRealVersionLoaded();
    using Fn = DWORD(WINAPI*)(LPCSTR, LPDWORD);
    return p_GetFileVersionInfoSizeA ? reinterpret_cast<Fn>(p_GetFileVersionInfoSizeA)(a, b) : 0;
}
DWORD WINAPI Proxy_GetFileVersionInfoSizeExA(DWORD a, LPCSTR b, LPDWORD c) {
    EnsureRealVersionLoaded();
    using Fn = DWORD(WINAPI*)(DWORD, LPCSTR, LPDWORD);
    return p_GetFileVersionInfoSizeExA ? reinterpret_cast<Fn>(p_GetFileVersionInfoSizeExA)(a, b, c) : 0;
}
DWORD WINAPI Proxy_GetFileVersionInfoSizeExW(DWORD a, LPCWSTR b, LPDWORD c) {
    EnsureRealVersionLoaded();
    using Fn = DWORD(WINAPI*)(DWORD, LPCWSTR, LPDWORD);
    return p_GetFileVersionInfoSizeExW ? reinterpret_cast<Fn>(p_GetFileVersionInfoSizeExW)(a, b, c) : 0;
}
DWORD WINAPI Proxy_GetFileVersionInfoSizeW(LPCWSTR a, LPDWORD b) {
    EnsureRealVersionLoaded();
    using Fn = DWORD(WINAPI*)(LPCWSTR, LPDWORD);
    return p_GetFileVersionInfoSizeW ? reinterpret_cast<Fn>(p_GetFileVersionInfoSizeW)(a, b) : 0;
}
BOOL WINAPI Proxy_GetFileVersionInfoW(LPCWSTR a, DWORD b, DWORD c, LPVOID d) {
    EnsureRealVersionLoaded();
    using Fn = BOOL(WINAPI*)(LPCWSTR, DWORD, DWORD, LPVOID);
    return p_GetFileVersionInfoW ? reinterpret_cast<Fn>(p_GetFileVersionInfoW)(a, b, c, d) : FALSE;
}
DWORD WINAPI Proxy_VerFindFileA(DWORD a, LPCSTR b, LPCSTR c, LPCSTR d, LPSTR e, PUINT f, LPSTR g, PUINT h) {
    EnsureRealVersionLoaded();
    using Fn = DWORD(WINAPI*)(DWORD, LPCSTR, LPCSTR, LPCSTR, LPSTR, PUINT, LPSTR, PUINT);
    return p_VerFindFileA ? reinterpret_cast<Fn>(p_VerFindFileA)(a, b, c, d, e, f, g, h) : 0;
}
DWORD WINAPI Proxy_VerFindFileW(DWORD a, LPCWSTR b, LPCWSTR c, LPCWSTR d, LPWSTR e, PUINT f, LPWSTR g, PUINT h) {
    EnsureRealVersionLoaded();
    using Fn = DWORD(WINAPI*)(DWORD, LPCWSTR, LPCWSTR, LPCWSTR, LPWSTR, PUINT, LPWSTR, PUINT);
    return p_VerFindFileW ? reinterpret_cast<Fn>(p_VerFindFileW)(a, b, c, d, e, f, g, h) : 0;
}
DWORD WINAPI Proxy_VerInstallFileA(DWORD a, LPCSTR b, LPCSTR c, LPCSTR d, LPCSTR e, LPCSTR f, LPSTR g, PUINT h) {
    EnsureRealVersionLoaded();
    using Fn = DWORD(WINAPI*)(DWORD, LPCSTR, LPCSTR, LPCSTR, LPCSTR, LPCSTR, LPSTR, PUINT);
    return p_VerInstallFileA ? reinterpret_cast<Fn>(p_VerInstallFileA)(a, b, c, d, e, f, g, h) : 0;
}
DWORD WINAPI Proxy_VerInstallFileW(DWORD a, LPCWSTR b, LPCWSTR c, LPCWSTR d, LPCWSTR e, LPCWSTR f, LPWSTR g, PUINT h) {
    EnsureRealVersionLoaded();
    using Fn = DWORD(WINAPI*)(DWORD, LPCWSTR, LPCWSTR, LPCWSTR, LPCWSTR, LPCWSTR, LPWSTR, PUINT);
    return p_VerInstallFileW ? reinterpret_cast<Fn>(p_VerInstallFileW)(a, b, c, d, e, f, g, h) : 0;
}
DWORD WINAPI Proxy_VerLanguageNameA(DWORD a, LPSTR b, DWORD c) {
    EnsureRealVersionLoaded();
    using Fn = DWORD(WINAPI*)(DWORD, LPSTR, DWORD);
    return p_VerLanguageNameA ? reinterpret_cast<Fn>(p_VerLanguageNameA)(a, b, c) : 0;
}
DWORD WINAPI Proxy_VerLanguageNameW(DWORD a, LPWSTR b, DWORD c) {
    EnsureRealVersionLoaded();
    using Fn = DWORD(WINAPI*)(DWORD, LPWSTR, DWORD);
    return p_VerLanguageNameW ? reinterpret_cast<Fn>(p_VerLanguageNameW)(a, b, c) : 0;
}
BOOL WINAPI Proxy_VerQueryValueA(LPCVOID a, LPCSTR b, LPVOID* c, PUINT d) {
    EnsureRealVersionLoaded();
    using Fn = BOOL(WINAPI*)(LPCVOID, LPCSTR, LPVOID*, PUINT);
    return p_VerQueryValueA ? reinterpret_cast<Fn>(p_VerQueryValueA)(a, b, c, d) : FALSE;
}
BOOL WINAPI Proxy_VerQueryValueW(LPCVOID a, LPCWSTR b, LPVOID* c, PUINT d) {
    EnsureRealVersionLoaded();
    using Fn = BOOL(WINAPI*)(LPCVOID, LPCWSTR, LPVOID*, PUINT);
    return p_VerQueryValueW ? reinterpret_cast<Fn>(p_VerQueryValueW)(a, b, c, d) : FALSE;
}

BOOL APIENTRY DllMain(HMODULE hModule, DWORD ul_reason_for_call, LPVOID) {
    if (ul_reason_for_call == DLL_PROCESS_ATTACH) {
        g_self_module = hModule;
        DisableThreadLibraryCalls(hModule);
        InitializeModLoader();
    } else if (ul_reason_for_call == DLL_PROCESS_DETACH) {
        if (g_log_file) {
            std::fclose(g_log_file);
            g_log_file = nullptr;
        }
        if (g_real_version) {
            FreeLibrary(g_real_version);
            g_real_version = nullptr;
        }
    }
    return TRUE;
}

}  // extern "C"

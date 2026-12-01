#pragma once

#include <windows.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define NORLAND_SDK_ABI_VERSION 1

typedef struct NorlandHostAPI {
    uint32_t abi_version;
    HMODULE game_module;
    uintptr_t game_base;
    size_t game_image_size;
    const wchar_t* game_dir;

    void(__cdecl* Log)(const char* mod_id, const char* message);

    /* IDA-style pattern, e.g. "48 89 5C 24 ? 57 48 83 EC 20" */
    uintptr_t(__cdecl* FindPattern)(const char* pattern_ida);

    /* Find ASCII/UTF-8 string (e.g. "gml_Script_...") inside readable sections */
    uintptr_t(__cdecl* FindString)(const char* text, bool exact);

    /* Find x64 RIP-relative LEA instructions in code sections referencing target_addr */
    size_t(__cdecl* FindLeaRefs)(uintptr_t target_addr, uintptr_t* out_addrs, size_t max_count);

    /* Hook an imported function in the main executable's IAT */
    bool(__cdecl* HookIAT)(const char* dll_name, const char* func_name, void* detour_func, void** out_original);

    /* Patch bytes in memory safely using VirtualProtect */
    bool(__cdecl* PatchBytes)(uintptr_t addr, const void* data, size_t len);

    /* Register a runtime Virtual File System redirect (relative to game_dir -> absolute path) */
    void(__cdecl* RegisterVfsRedirect)(const wchar_t* rel_game_path, const wchar_t* target_abs_path);
} NorlandHostAPI;

/* Every native C/C++ mod DLL must export:
 *   extern "C" __declspec(dllexport) bool NorlandMod_Init(const NorlandHostAPI* host);
 */
typedef bool(__cdecl* PFN_NorlandMod_Init)(const NorlandHostAPI* host);

#ifdef __cplusplus
}
#endif

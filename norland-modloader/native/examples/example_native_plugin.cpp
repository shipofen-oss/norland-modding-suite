#include "../include/norland_sdk.h"

#include <cstdio>
#include <string>

static volatile int g_magic_value = 42;

extern "C" __declspec(dllexport) bool __cdecl NorlandMod_Init(const NorlandHostAPI* host) {
    if (!host || host->abi_version != NORLAND_SDK_ABI_VERSION) {
        return false;
    }

    host->Log("example_native", "Initializing example native C++ plugin...");

    // 1. Locate a YYC script string in host binary
    uintptr_t str_addr = host->FindString("gml_Script_NorlandTestMarker", true);
    if (str_addr) {
        uintptr_t refs[8]{};
        size_t ref_count = host->FindLeaRefs(str_addr, refs, 8);
        char buf[256]{};
        std::snprintf(buf, sizeof(buf),
                      "Found gml_Script_NorlandTestMarker at 0x%llX (LEA refs=%zu)",
                      static_cast<unsigned long long>(str_addr), ref_count);
        host->Log("example_native", buf);
    }

    // 2. Register a dynamic VFS redirect from C++ code
    std::wstring dyn_target = std::wstring(host->game_dir) + L"\\dynamic_mod.txt";
    host->RegisterVfsRedirect(L"dynamic.txt", dyn_target.c_str());
    host->Log("example_native", "Registered dynamic VFS redirect: dynamic.txt -> dynamic_mod.txt");

    (void)g_magic_value;
    return true;
}

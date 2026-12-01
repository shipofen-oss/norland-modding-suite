#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winver.h>

#include <cstdio>
#include <cstring>
#include <string>

// Referenced via LEA so FindString + FindLeaRefs can locate it
__declspec(noinline) const char* GetMarker() {
    return "gml_Script_NorlandTestMarker";
}

static std::string ReadWholeFileW(const wchar_t* path) {
    HANDLE h = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (h == INVALID_HANDLE_VALUE) return "";
    char buf[512]{};
    DWORD rd = 0;
    ReadFile(h, buf, sizeof(buf) - 1, &rd, nullptr);
    CloseHandle(h);
    return std::string(buf, rd);
}

int main() {
    // Force import of VERSION.dll so Windows loads local version.dll proxy
    DWORD dummy = 0;
    DWORD ver_sz = GetFileVersionInfoSizeW(L"C:\\Windows\\System32\\kernel32.dll", &dummy);
    if (ver_sz == 0) {
        std::printf("FAIL: GetFileVersionInfoSizeW forwarding returned 0\n");
        return 1;
    }

    const char* marker = GetMarker();
    if (!marker) return 2;

    std::string s1 = ReadWholeFileW(L"sample.txt");
    if (s1 != "MODDED_VFS_SAMPLE") {
        std::printf("FAIL: expected MODDED_VFS_SAMPLE, got '%s'\n", s1.c_str());
        return 3;
    }

    std::string s2 = ReadWholeFileW(L"dynamic.txt");
    if (s2 != "DYNAMIC_NATIVE_PLUGIN_OK") {
        std::printf("FAIL: expected DYNAMIC_NATIVE_PLUGIN_OK, got '%s'\n", s2.c_str());
        return 4;
    }

    std::printf("PASS: version.dll forwarding (ver_sz=%lu), VFS redirect, and native plugin SDK verified!\n",
                static_cast<unsigned long>(ver_sz));
    return 0;
}

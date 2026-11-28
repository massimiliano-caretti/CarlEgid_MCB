---
name: lang-cfamily
description: C / C++ projects (CMake, compilers, sanitizers, gdb / lldb, clang-tidy, clang-format)
triggers: \bcmake|makefile|\bmake\b|\bgcc\b|\bg\+\+|\bclang|\bmsvc\b|segfault|segmentation|core dump|memory leak|leak|\bub\b|undefined behavio|sanitizer|asan|ubsan|valgrind|\bgdb\b|\blldb\b|clang-tidy|clang-format|cppcheck|header|linker|undefined reference|\bstd::|template|pointer|puntator|malloc|compile_commands|conan|vcpkg|ctest|gtest|googletest|catch2
---
Procedure for C / C++ work:
1. Build out of tree: `cmake -S . -B build -DCMAKE_BUILD_TYPE=Debug -DCMAKE_EXPORT_COMPILE_COMMANDS=ON`, then
   `cmake --build build -j`; tests with `ctest --test-dir build --output-on-failure`. Never commit the build folder.
2. Warnings are errors-in-waiting: -Wall -Wextra -Wpedantic (MSVC /W4); fix new warnings in the code you touch.
3. Verify with programs: lang_check action=build (compiler syntax check), action=lint (clang-tidy with
   compile_commands.json, else Cppcheck), action=format_check (clang-format with the project's .clang-format).
4. Memory and undefined behaviour: rebuild with `-fsanitize=address,undefined -fno-omit-frame-pointer -g` and run the
   failing case; leaks with LeakSanitizer or valgrind (Linux). Read the first sanitizer report, not the last.
5. Debugging: gdb (Linux) / lldb (macOS, Windows LLVM): `bt` for the crash stack, breakpoints on the failing function;
   core dumps only when the user enables them.
6. C++: RAII and smart pointers (unique_ptr first), no naked new / delete, const-correctness, the project's standard
   (C++17 / 20) and no newer features; C: check every allocation and return value, bounded string functions.
7. Linker errors ("undefined reference"): a missing source in the target, a missing target_link_libraries, or C / C++
   name mangling (extern "C").
8. Dependencies: vcpkg / Conan / the OS package manager, only with the user's OK. Asked to search online: solution_search
   (cppreference, Stack Overflow, GitHub issues); verify with the tests, cite the source.

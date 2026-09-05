#include <gv/core/crash_protocol.h>
#include <gv/core/minidump.h>

#include <Windows.h>
#include <DbgHelp.h>
#include <TlHelp32.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <cstdio>
#include <cwchar>
#include <filesystem>
#include <iomanip>
#include <iterator>
#include <limits>
#include <nlohmann/json.hpp>
#include <sstream>
#include <string>
#include <string_view>

namespace {

using gv::core::crash::SharedState;

std::uintptr_t number (const wchar_t* value)
{
   if (!value || !*value) return 0;
   wchar_t* end = nullptr;
   const auto parsed = std::wcstoull (value, &end, 0);
   return end != value && *end == L'\0' ? static_cast<std::uintptr_t> (parsed) : 0;
}

std::string bounded_string (const char* value, std::size_t capacity)
{
   const auto end = std::find (value, value + capacity, '\0');
   return std::string { value, end };
}

std::string utf8 (std::wstring_view value)
{
   if (value.empty ()) return {};
   const int bytes =
      ::WideCharToMultiByte (CP_UTF8, WC_ERR_INVALID_CHARS, value.data (),
                             static_cast<int> (value.size ()), nullptr, 0, nullptr, nullptr);
   if (bytes <= 0) return {};
   std::string result (static_cast<std::size_t> (bytes), '\0');
   if (::WideCharToMultiByte (CP_UTF8, WC_ERR_INVALID_CHARS, value.data (),
                              static_cast<int> (value.size ()), result.data (), bytes, nullptr,
                              nullptr) != bytes)
      return {};
   return result;
}

std::string hex (std::uint64_t value, std::size_t width)
{
   std::ostringstream output;
   output << "0x" << std::uppercase << std::hex << std::setfill ('0') << std::setw (width) << value;
   return output.str ();
}

std::string exception_name (DWORD code)
{
   switch (code) {
      case EXCEPTION_ACCESS_VIOLATION:
         return "access_violation";
      case EXCEPTION_ARRAY_BOUNDS_EXCEEDED:
         return "array_bounds_exceeded";
      case EXCEPTION_BREAKPOINT:
         return "breakpoint";
      case EXCEPTION_DATATYPE_MISALIGNMENT:
         return "datatype_misalignment";
      case EXCEPTION_FLT_DIVIDE_BY_ZERO:
         return "float_divide_by_zero";
      case EXCEPTION_ILLEGAL_INSTRUCTION:
         return "illegal_instruction";
      case EXCEPTION_IN_PAGE_ERROR:
         return "in_page_error";
      case EXCEPTION_INT_DIVIDE_BY_ZERO:
         return "integer_divide_by_zero";
      case EXCEPTION_STACK_OVERFLOW:
         return "stack_overflow";
      case static_cast<DWORD> (0xC0000602):
         return "fail_fast";
      case static_cast<DWORD> (0xC0000374):
         return "heap_corruption";
      default:
         return code == 0 ? "none" : "unknown";
   }
}

struct ModuleLocation {
   std::string name;
   std::uint64_t offset = 0;
};

ModuleLocation module_at (DWORD process_id, std::uint64_t address)
{
   if (address == 0) return {};
   const HANDLE snapshot =
      ::CreateToolhelp32Snapshot (TH32CS_SNAPMODULE | TH32CS_SNAPMODULE32, process_id);
   if (snapshot == INVALID_HANDLE_VALUE) return {};

   MODULEENTRY32W module { .dwSize = sizeof (MODULEENTRY32W) };
   ModuleLocation result;
   if (::Module32FirstW (snapshot, &module)) {
      do {
         const auto start = reinterpret_cast<std::uintptr_t> (module.modBaseAddr);
         const auto end = start + module.modBaseSize;
         if (address >= start && address < end) {
            result.name = utf8 (module.szModule);
            result.offset = address - start;
            break;
         }
      } while (::Module32NextW (snapshot, &module));
   }
   ::CloseHandle (snapshot);
   return result;
}

std::string timestamp (SYSTEMTIME time)
{
   char value[32] {};
   std::snprintf (value, sizeof (value), "%04u-%02u-%02uT%02u:%02u:%02u.%03uZ", time.wYear,
                  time.wMonth, time.wDay, time.wHour, time.wMinute, time.wSecond,
                  time.wMilliseconds);
   return value;
}

std::wstring report_id (SYSTEMTIME time, const SharedState& state)
{
   wchar_t value[96] {};
   std::swprintf (value, std::size (value), L"crash-%04u%02u%02u-%02u%02u%02u-%03u-%lu-%lu",
                  time.wYear, time.wMonth, time.wDay, time.wHour, time.wMinute, time.wSecond,
                  time.wMilliseconds, state.process_id, state.thread_id);
   return value;
}

bool write_json_atomic (const std::filesystem::path& path, const nlohmann::json& value)
{
   const auto temporary = path.wstring () + L".tmp";
   const HANDLE file = ::CreateFileW (temporary.c_str (), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS,
                                      FILE_ATTRIBUTE_NORMAL, nullptr);
   if (file == INVALID_HANDLE_VALUE) return false;

   const std::string body = value.dump (2) + "\n";
   DWORD written = 0;
   const bool ok =
      body.size () <= std::numeric_limits<DWORD>::max () &&
      ::WriteFile (file, body.data (), static_cast<DWORD> (body.size ()), &written, nullptr) &&
      written == body.size () && ::FlushFileBuffers (file);
   ::CloseHandle (file);
   if (!ok || !::MoveFileExW (temporary.c_str (), path.c_str (),
                              MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
      ::DeleteFileW (temporary.c_str ());
      return false;
   }
   return true;
}

void capture (HANDLE process, const SharedState& state)
{
   SYSTEMTIME now {};
   ::GetSystemTime (&now);
   const auto id = report_id (now, state);
   const std::filesystem::path directory { state.dump_directory };
   std::error_code directory_error;
   std::filesystem::create_directories (directory, directory_error);

   const auto dump = directory / (id + L".dmp");
   const auto temporary = directory / (id + L".dmp.tmp");
   std::string dump_status = "open_failed";
   std::string dump_error_detail;
   DWORD dump_error = directory_error ? ERROR_PATH_NOT_FOUND : ERROR_SUCCESS;
   std::uintmax_t dump_bytes = 0;

   if (!directory_error) {
      const HANDLE file = ::CreateFileW (temporary.c_str (), GENERIC_READ | GENERIC_WRITE, 0,
                                         nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
      if (file != INVALID_HANDLE_VALUE) {
         MINIDUMP_EXCEPTION_INFORMATION exception {};
         exception.ThreadId = state.thread_id;
         exception.ExceptionPointers = reinterpret_cast<EXCEPTION_POINTERS*> (
            static_cast<std::uintptr_t> (state.exception_pointers));
         exception.ClientPointers = TRUE;
         auto* exception_ptr = state.exception_pointers != 0 ? &exception : nullptr;

         const BOOL wrote = ::MiniDumpWriteDump (
            process, state.process_id, file,
            static_cast<MINIDUMP_TYPE> (MiniDumpWithThreadInfo |
                                        MiniDumpWithIndirectlyReferencedMemory |
                                        MiniDumpWithUnloadedModules),
            exception_ptr, nullptr, nullptr);
         dump_error = wrote ? ERROR_SUCCESS : ::GetLastError ();
         const bool flushed = wrote && ::FlushFileBuffers (file);
         if (!flushed && dump_error == ERROR_SUCCESS) dump_error = ::GetLastError ();
         ::CloseHandle (file);

         if (flushed) {
            const auto checked =
               gv::core::validate_minidump (temporary, state.exception_pointers != 0);
            dump_bytes = checked.bytes;
            if (checked.valid &&
                ::MoveFileExW (temporary.c_str (), dump.c_str (),
                               MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH)) {
               dump_status = "valid";
            } else {
               dump_status = checked.valid ? "finalize_failed" : "invalid";
               dump_error_detail = checked.error;
               if (checked.valid) dump_error = ::GetLastError ();
               ::DeleteFileW (temporary.c_str ());
            }
         } else {
            dump_status = "write_failed";
            ::DeleteFileW (temporary.c_str ());
         }
      } else {
         dump_error = ::GetLastError ();
      }
   }

   const auto module = module_at (state.process_id, state.exception_address);
   nlohmann::json manifest {
      { "schema", 1 },
      { "crash_id", utf8 (id) },
      { "created_at", timestamp (now) },
      { "session_id", bounded_string (state.session_id, std::size (state.session_id)) },
      { "version", bounded_string (state.version, std::size (state.version)) },
      { "build_id", bounded_string (state.build_id, std::size (state.build_id)) },
      { "reason", gv::core::crash::reason_name (state.reason) },
      { "detail", bounded_string (state.detail, std::size (state.detail)) },
      { "process_id", state.process_id },
      { "thread_id", state.thread_id },
      { "exception_code", hex (state.exception_code, 8) },
      { "exception_name", exception_name (state.exception_code) },
      { "exception_address", hex (state.exception_address, sizeof (void*) * 2) },
      { "fault_module", module.name },
      { "module_offset", hex (module.offset, sizeof (void*) * 2) },
      { "dump_status", dump_status },
      { "dump_bytes", dump_bytes },
      { "dump_error", dump_error },
      { "dump_error_detail", dump_error_detail },
      { "collection_enabled_at_crash", state.collection_enabled != FALSE },
   };
   manifest["dump_file"] = dump_status == "valid" ? dump.filename ().string () : "";
   (void)write_json_atomic (directory / (id + L".json"), manifest);
}

}

int wmain (int argc, wchar_t** argv)
{
   if (argc != 7 || std::wstring_view { argv[1] } != L"--grimvault-crash-helper") return 2;

   const DWORD parent_id = static_cast<DWORD> (number (argv[2]));
   const auto mapping = reinterpret_cast<HANDLE> (number (argv[3]));
   const auto request = reinterpret_cast<HANDLE> (number (argv[4]));
   const auto complete = reinterpret_cast<HANDLE> (number (argv[5]));
   const auto stop = reinterpret_cast<HANDLE> (number (argv[6]));
   if (parent_id == 0 || !mapping || !request || !complete || !stop) return 2;

   auto* state = static_cast<SharedState*> (
      ::MapViewOfFile (mapping, FILE_MAP_READ, 0, 0, sizeof (SharedState)));
   if (!state || state->magic != gv::core::crash::protocol_magic ||
       state->schema != gv::core::crash::protocol_schema || state->process_id != parent_id) {
      if (state) ::UnmapViewOfFile (state);
      return 3;
   }

   const HANDLE process =
      ::OpenProcess (PROCESS_QUERY_INFORMATION | PROCESS_VM_READ | SYNCHRONIZE, FALSE, parent_id);
   if (!process) {
      ::UnmapViewOfFile (state);
      return 4;
   }

   const std::array<HANDLE, 3> waits { request, stop, process };
   const DWORD signaled =
      ::WaitForMultipleObjects (static_cast<DWORD> (waits.size ()), waits.data (), FALSE, INFINITE);
   if (signaled == WAIT_OBJECT_0) {
      capture (process, *state);
      ::SetEvent (complete);
   }

   ::CloseHandle (process);
   ::UnmapViewOfFile (state);
   return 0;
}

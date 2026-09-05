#include <gv/core/crash_handler.h>

#include <gv/core/crash_protocol.h>
#include <gv/core/logger.h>

#include <Windows.h>

#include <algorithm>
#include <array>
#include <csignal>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <limits>
#include <nlohmann/json.hpp>
#include <stdlib.h>
#include <string>
#include <vector>

namespace gv::core {

namespace {

using crash::Reason;
using crash::SharedState;

std::filesystem::path g_marker;
HANDLE g_mapping = nullptr;
HANDLE g_request = nullptr;
HANDLE g_complete = nullptr;
HANDLE g_stop = nullptr;
HANDLE g_helper_process = nullptr;
SharedState* g_state = nullptr;

std::string utc_now ()
{
   SYSTEMTIME time {};
   ::GetSystemTime (&time);
   char value[32] {};
   std::snprintf (value, sizeof (value), "%04u-%02u-%02uT%02u:%02u:%02u.%03uZ", time.wYear,
                  time.wMonth, time.wDay, time.wHour, time.wMinute, time.wSecond,
                  time.wMilliseconds);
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

nlohmann::json read_json (const std::filesystem::path& path)
{
   std::ifstream input { path, std::ios::binary };
   if (!input) return {};
   auto value = nlohmann::json::parse (input, nullptr, false);
   return value.is_object () ? std::move (value) : nlohmann::json {};
}

std::string json_text (const nlohmann::json& value, std::string_view key,
                       std::string_view fallback = {})
{
   const auto found = value.find (key);
   return found != value.end () && found->is_string () ? found->get<std::string> ()
                                                       : std::string { fallback };
}

void report_previous_run (const std::filesystem::path& directory)
{
   std::error_code marker_error;
   if (!std::filesystem::is_regular_file (g_marker, marker_error)) return;
   const auto previous = read_json (g_marker);
   if (previous.empty ()) {
      Logger::error (
         "previous_run: abnormal_exit session=unknown version=unknown build=unknown "
         "reason=invalid_run_marker dump=missing");
      return;
   }

   const auto session = json_text (previous, "session_id", "unknown");
   const auto version = json_text (previous, "version", "unknown");
   const auto build_id = json_text (previous, "build_id", "unknown");
   nlohmann::json report;
   std::error_code error;
   for (std::filesystem::directory_iterator files { directory, error }, end; !error && files != end;
        files.increment (error)) {
      if (!files->is_regular_file (error) || error) break;
      const auto name = files->path ().filename ().string ();
      if (!name.starts_with ("crash-") || !name.ends_with (".json")) continue;
      auto candidate = read_json (files->path ());
      if (json_text (candidate, "session_id") != session) continue;
      if (report.empty () ||
          json_text (candidate, "created_at") > json_text (report, "created_at")) {
         report = std::move (candidate);
      }
   }

   if (report.empty ()) {
      Logger::error (
         "previous_run: abnormal_exit session={} version={} build={} reason=unknown dump=missing",
         session, version, build_id);
      return;
   }

   Logger::error (
      "previous_run: abnormal_exit session={} version={} build={} crash_id={} reason={} detail={} "
      "exception={} code={} module={} offset={} address={} dump={} file={}",
      session, version, json_text (report, "build_id", build_id),
      json_text (report, "crash_id", "unknown"), json_text (report, "reason", "unknown"),
      json_text (report, "detail"), json_text (report, "exception_name", "unknown"),
      json_text (report, "exception_code", "0x00000000"),
      json_text (report, "fault_module", "unknown"),
      json_text (report, "module_offset", "0x0000000000000000"),
      json_text (report, "exception_address", "0x0000000000000000"),
      json_text (report, "dump_status", "missing"), json_text (report, "dump_file"));
}

std::filesystem::path executable_directory ()
{
   std::wstring value (MAX_PATH, L'\0');
   for (;;) {
      const DWORD size =
         ::GetModuleFileNameW (nullptr, value.data (), static_cast<DWORD> (value.size ()));
      if (size == 0) return {};
      if (size < value.size () - 1) {
         value.resize (size);
         return std::filesystem::path { value }.parent_path ();
      }
      value.resize (value.size () * 2);
   }
}

template <typename Character, std::size_t Size>
void copy_bounded (Character (&destination)[Size], std::basic_string_view<Character> source)
{
   const auto length = std::min (source.size (), Size - 1);
   std::copy_n (source.data (), length, destination);
   destination[length] = Character {};
}

void close_handle (HANDLE& value)
{
   if (value) ::CloseHandle (value);
   value = nullptr;
}

void close_ipc ()
{
   if (g_state) ::UnmapViewOfFile (g_state);
   g_state = nullptr;
   close_handle (g_mapping);
   close_handle (g_request);
   close_handle (g_complete);
   close_handle (g_stop);
   close_handle (g_helper_process);
}

bool launch_helper (const std::filesystem::path& directory, std::string_view version,
                    std::string_view build_id, std::string_view session_id)
{
   const auto helper = executable_directory () / "grimvault_crash_handler.exe";
   if (!std::filesystem::is_regular_file (helper)) return false;

   SECURITY_ATTRIBUTES inherited { .nLength = sizeof (SECURITY_ATTRIBUTES),
                                   .lpSecurityDescriptor = nullptr,
                                   .bInheritHandle = TRUE };
   g_mapping = ::CreateFileMappingW (INVALID_HANDLE_VALUE, &inherited, PAGE_READWRITE, 0,
                                     sizeof (SharedState), nullptr);
   g_request = ::CreateEventW (&inherited, TRUE, FALSE, nullptr);
   g_complete = ::CreateEventW (&inherited, TRUE, FALSE, nullptr);
   g_stop = ::CreateEventW (&inherited, TRUE, FALSE, nullptr);
   if (!g_mapping || !g_request || !g_complete || !g_stop) {
      close_ipc ();
      return false;
   }

   g_state = static_cast<SharedState*> (
      ::MapViewOfFile (g_mapping, FILE_MAP_ALL_ACCESS, 0, 0, sizeof (SharedState)));
   if (!g_state) {
      close_ipc ();
      return false;
   }
   std::memset (g_state, 0, sizeof (SharedState));
   g_state->magic = crash::protocol_magic;
   g_state->schema = crash::protocol_schema;
   g_state->process_id = ::GetCurrentProcessId ();
   copy_bounded (g_state->version, version);
   copy_bounded (g_state->build_id, build_id);
   copy_bounded (g_state->session_id, session_id);
   const auto directory_value = directory.wstring ();
   copy_bounded (g_state->dump_directory, std::wstring_view { directory_value });

   std::array<HANDLE, 4> handles { g_mapping, g_request, g_complete, g_stop };
   SIZE_T attributes_size = 0;
   (void)::InitializeProcThreadAttributeList (nullptr, 1, 0, &attributes_size);
   if (attributes_size == 0) {
      close_ipc ();
      return false;
   }
   std::vector<std::byte> attributes_storage (attributes_size);
   auto* attributes = reinterpret_cast<PPROC_THREAD_ATTRIBUTE_LIST> (attributes_storage.data ());
   const bool attributes_ready =
      ::InitializeProcThreadAttributeList (attributes, 1, 0, &attributes_size) != FALSE;
   if (!attributes_ready ||
       !::UpdateProcThreadAttribute (attributes, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
                                     handles.data (), sizeof (handles), nullptr, nullptr)) {
      if (attributes_ready) ::DeleteProcThreadAttributeList (attributes);
      close_ipc ();
      return false;
   }

   const auto handle_value = [] (HANDLE handle) {
      return std::to_wstring (reinterpret_cast<std::uintptr_t> (handle));
   };
   std::wstring command = L"\"" + helper.wstring () + L"\" --grimvault-crash-helper " +
                          std::to_wstring (g_state->process_id) + L" " + handle_value (g_mapping) +
                          L" " + handle_value (g_request) + L" " + handle_value (g_complete) +
                          L" " + handle_value (g_stop);
   STARTUPINFOEXW startup {};
   startup.StartupInfo.cb = sizeof (startup);
   startup.lpAttributeList = attributes;
   PROCESS_INFORMATION process {};
   const BOOL launched =
      ::CreateProcessW (helper.c_str (), command.data (), nullptr, nullptr, TRUE,
                        EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW, nullptr,
                        helper.parent_path ().c_str (), &startup.StartupInfo, &process);
   ::DeleteProcThreadAttributeList (attributes);
   if (!launched) {
      close_ipc ();
      return false;
   }

   ::CloseHandle (process.hThread);
   g_helper_process = process.hProcess;
   for (const auto handle : handles) {
      (void)::SetHandleInformation (handle, HANDLE_FLAG_INHERIT, 0);
   }
   return true;
}

void copy_detail (std::string_view detail) noexcept
{
   if (!g_state) return;
   const auto length = std::min (detail.size (), std::size (g_state->detail) - 1);
   std::memcpy (g_state->detail, detail.data (), length);
   g_state->detail[length] = '\0';
}

void request_dump (Reason reason, EXCEPTION_POINTERS* pointers, std::string_view detail) noexcept
{
   if (!g_state || !g_request || !g_complete ||
       ::InterlockedCompareExchange (&g_state->handling, TRUE, FALSE) != FALSE)
      return;

   g_state->reason = reason;
   g_state->thread_id = ::GetCurrentThreadId ();
   g_state->exception_pointers = reinterpret_cast<std::uintptr_t> (pointers);
   g_state->exception_code =
      pointers && pointers->ExceptionRecord ? pointers->ExceptionRecord->ExceptionCode : 0;
   g_state->exception_address =
      pointers && pointers->ExceptionRecord
         ? reinterpret_cast<std::uintptr_t> (pointers->ExceptionRecord->ExceptionAddress)
         : 0;
   copy_detail (detail);
   ::MemoryBarrier ();
   ::ResetEvent (g_complete);
   if (::SetEvent (g_request)) (void)::WaitForSingleObject (g_complete, 15'000);
}

LONG WINAPI seh_filter (EXCEPTION_POINTERS* pointers)
{
   request_dump (Reason::seh, pointers, {});
   return EXCEPTION_EXECUTE_HANDLER;
}

[[noreturn]] void terminate_handler ()
{
   try {
      if (auto exception = std::current_exception ()) std::rethrow_exception (exception);
   } catch (const std::exception& error) {
      request_dump (Reason::terminate, nullptr, error.what ());
      ::TerminateProcess (::GetCurrentProcess (), 3);
      std::abort ();
   } catch (...) {
      request_dump (Reason::terminate, nullptr, "uncaught non-standard exception");
      ::TerminateProcess (::GetCurrentProcess (), 3);
      std::abort ();
   }
   request_dump (Reason::terminate, nullptr, "no active exception");
   ::TerminateProcess (::GetCurrentProcess (), 3);
   std::abort ();
}

void invalid_parameter_handler (const wchar_t*, const wchar_t*, const wchar_t*, unsigned, uintptr_t)
{
   request_dump (Reason::invalid_parameter, nullptr, "CRT invalid parameter");
   ::TerminateProcess (::GetCurrentProcess (), 3);
}

void purecall_handler ()
{
   request_dump (Reason::pure_virtual, nullptr, "pure virtual function call");
   ::TerminateProcess (::GetCurrentProcess (), 3);
}

void abort_handler (int)
{
   request_dump (Reason::abort_signal, nullptr, "SIGABRT");
   ::TerminateProcess (::GetCurrentProcess (), 3);
}

}

void CrashHandler::install (const std::filesystem::path& log_dir, std::string_view version,
                            std::string_view build_id, std::string_view session_id)
{
   const auto directory = log_dir / "crashes";
   std::error_code error;
   std::filesystem::create_directories (directory, error);
   g_marker = directory / "active-run.json";
   report_previous_run (directory);

   if (!write_json_atomic (g_marker, {
                                        { "schema", 1 },
                                        { "session_id", session_id },
                                        { "version", version },
                                        { "build_id", build_id },
                                        { "started_at", utc_now () },
                                     })) {
      Logger::error ("crash_handler: cannot write active-run marker");
   }

   const bool helper = launch_helper (directory, version, build_id, session_id);
   ::SetUnhandledExceptionFilter (&seh_filter);
   std::set_terminate (&terminate_handler);
   _set_invalid_parameter_handler (&invalid_parameter_handler);
   _set_purecall_handler (&purecall_handler);
   std::signal (SIGABRT, &abort_handler);

   Logger::info ("crash_handler: installed directory={} helper={}", directory.string (),
                 helper ? "ready" : "unavailable");
}

void CrashHandler::set_collection_enabled (bool enabled) noexcept
{
   if (g_state) ::InterlockedExchange (&g_state->collection_enabled, enabled ? TRUE : FALSE);
}

void CrashHandler::mark_clean_exit () noexcept
{
   if (!g_marker.empty ()) {
      std::error_code error;
      std::filesystem::remove (g_marker, error);
   }
   if (g_stop) ::SetEvent (g_stop);
   if (g_helper_process) (void)::WaitForSingleObject (g_helper_process, 2'000);
   close_ipc ();
   g_marker.clear ();
}

}

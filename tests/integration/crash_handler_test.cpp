#include <gv/core/minidump.h>

#include <Windows.h>
#include <gtest/gtest.h>
#include <nlohmann/json.hpp>

#include <filesystem>
#include <fstream>
#include <iterator>
#include <string>

namespace {

class TemporaryDirectory
{
  public:
   TemporaryDirectory ()
       : path_ (std::filesystem::temp_directory_path () /
                ("grimvault-crash-handler-test-" + std::to_string (::GetCurrentProcessId ()) + "-" +
                 std::to_string (::GetTickCount64 ())))
   {
      std::filesystem::create_directories (path_);
   }

   ~TemporaryDirectory () { std::filesystem::remove_all (path_); }

   const std::filesystem::path& path () const { return path_; }

  private:
   std::filesystem::path path_;
};

TEST (CrashHandler, OutOfProcessHelperWritesValidatedDumpAndManifest)
{
   TemporaryDirectory output;
   const std::filesystem::path probe { GRIMVAULT_CRASH_PROBE_PATH };
   ASSERT_TRUE (std::filesystem::is_regular_file (probe));

   std::wstring command = L"\"" + probe.wstring () + L"\" \"" + output.path ().wstring () + L"\"";
   STARTUPINFOW startup { .cb = sizeof (STARTUPINFOW) };
   PROCESS_INFORMATION process {};
   ASSERT_TRUE (::CreateProcessW (probe.c_str (), command.data (), nullptr, nullptr, FALSE,
                                  CREATE_NO_WINDOW, nullptr, probe.parent_path ().c_str (),
                                  &startup, &process));
   ::CloseHandle (process.hThread);
   ASSERT_EQ (::WaitForSingleObject (process.hProcess, 20'000), WAIT_OBJECT_0);
   DWORD exit_code = 0;
   ASSERT_TRUE (::GetExitCodeProcess (process.hProcess, &exit_code));
   ::CloseHandle (process.hProcess);
   EXPECT_EQ (exit_code, 3u);

   const auto crash_dir = output.path () / "crashes";
   std::filesystem::path manifest_path;
   for (const auto& entry : std::filesystem::directory_iterator { crash_dir }) {
      if (entry.path ().extension () == ".json" &&
          entry.path ().filename ().string ().starts_with ("crash-")) {
         ASSERT_TRUE (manifest_path.empty ()) << "expected one crash manifest";
         manifest_path = entry.path ();
      }
   }
   ASSERT_FALSE (manifest_path.empty ());

   std::ifstream input { manifest_path, std::ios::binary };
   ASSERT_TRUE (input.good ());
   const auto manifest = nlohmann::json::parse (input);
   EXPECT_EQ (manifest.at ("reason"), "abort_signal");
   EXPECT_EQ (manifest.at ("dump_status"), "valid");
   EXPECT_TRUE (manifest.at ("collection_enabled_at_crash").get<bool> ());
   const auto dump_path = crash_dir / manifest.at ("dump_file").get<std::string> ();
   const auto validated = gv::core::validate_minidump (dump_path, false);
   EXPECT_TRUE (validated.valid) << validated.error;
   EXPECT_GT (validated.bytes, 0u);

   command += L" --clean";
   process = {};
   ASSERT_TRUE (::CreateProcessW (probe.c_str (), command.data (), nullptr, nullptr, FALSE,
                                  CREATE_NO_WINDOW, nullptr, probe.parent_path ().c_str (),
                                  &startup, &process));
   ::CloseHandle (process.hThread);
   ASSERT_EQ (::WaitForSingleObject (process.hProcess, 20'000), WAIT_OBJECT_0);
   ASSERT_TRUE (::GetExitCodeProcess (process.hProcess, &exit_code));
   ::CloseHandle (process.hProcess);
   EXPECT_EQ (exit_code, 0u);

   std::string log;
   for (const auto& entry : std::filesystem::directory_iterator { output.path () }) {
      if (entry.path ().extension () == ".txt") {
         std::ifstream file { entry.path (), std::ios::binary };
         log.append (std::istreambuf_iterator<char> { file }, {});
      }
   }
   EXPECT_NE (log.find ("previous_run: abnormal_exit"), std::string::npos);
   EXPECT_NE (log.find ("reason=abort_signal"), std::string::npos);
   EXPECT_NE (log.find ("dump=valid"), std::string::npos);
   EXPECT_FALSE (std::filesystem::exists (crash_dir / "active-run.json"));
}

}

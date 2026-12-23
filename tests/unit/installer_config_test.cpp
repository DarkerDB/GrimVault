#include <gv/core/single_instance.h>

#include <gtest/gtest.h>

#ifdef _WIN32
#include <Windows.h>
#endif

#include <chrono>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>

namespace {

// Reads an entire text file into a string; returns empty if unreadable.
//
// Example:
//   read_text ("C:/Temp/version.txt") -> "2.1.2\n"
//   read_text ("C:/Temp/missing.txt") -> ""
std::string read_text (const std::filesystem::path& path)
{
   std::ifstream file { path };
   if (!file) {
      return {};
   }

   std::ostringstream buffer;
   buffer << file.rdbuf ();
   return buffer.str ();
}

// Extracts the quoted string value from `set(<var_name> "...")` in a generated
// CPackConfig.cmake file while preserving escape pairs verbatim.
//
// Example:
//   extract_cpack_set_block ("set(FOO \"a\\nb\")\n", "FOO") -> "a\\nb"
//   extract_cpack_set_block ("set(BAR \"x\")\n", "FOO") -> ""
std::string extract_cpack_set_block (const std::string& content, const std::string& var_name)
{
   const std::string needle = "set(" + var_name + " \"";
   const auto start = content.find (needle);

   if (start == std::string::npos) {
      return {};
   }

   const auto body_start = start + needle.size ();
   std::string result;

   for (std::size_t i = body_start; i < content.size (); ++i) {
      if (content [i] == '\\' && i + 1 < content.size ()) {
         result.push_back (content [i]);
         result.push_back (content [i + 1]);
         ++i;
         continue;
      }

      if (content [i] == '"') {
         break;
      }

      result.push_back (content [i]);
   }

   return result;
}

// Returns the inclusive substring [start_marker .. end_marker] inside `text`,
// or empty when either marker is missing.
//
// Example:
//   extract_block ("a\nFunction .onInit\n  x\nFunctionEnd\nb",
//      "Function .onInit\n", "FunctionEnd")
//   // -> "Function .onInit\n  x\nFunctionEnd"
std::string extract_block (
   const std::string& text,
   const std::string& start_marker,
   const std::string& end_marker
)
{
   const auto start = text.find (start_marker);
   if (start == std::string::npos) {
      return {};
   }

   const auto end = text.find (end_marker, start);
   if (end == std::string::npos) {
      return {};
   }

   return text.substr (start, end - start + end_marker.size ());
}

}  // namespace

TEST (InstallerConfig, NsisTemplateWaitsForMutexAndLockedBinaries)
{
   const auto build_dir = std::filesystem::path { GRIMVAULT_TEST_BUILD_DIR };
   const auto tpl_path = build_dir / "cpack-templates" / "NSIS.template.in";
   const std::string tpl = read_text (tpl_path);

   ASSERT_FALSE (tpl.empty ()) << "Missing generated NSIS template: " << tpl_path.string ();

   EXPECT_NE (tpl.find ("RequestExecutionLevel user"), std::string::npos);
   EXPECT_EQ (tpl.find ("RequestExecutionLevel admin"), std::string::npos);

   // Single backslash in the NT mutex name — never a double backslash.
   const std::string expected_mutex_call =
      R"nsis(OpenMutexW(i 0x00100000, i 0, w "Global\GrimVault.SingleInstance.v1") p .r0 ?e)nsis";
   EXPECT_NE (tpl.find (expected_mutex_call), std::string::npos);
   EXPECT_EQ (tpl.find (R"nsis(Global\\GrimVault.SingleInstance.v1)nsis"), std::string::npos);

   // Checks DirectML.dll, onnxruntime.dll, and grimvault.exe for exclusive write access.
   EXPECT_NE (tpl.find (R"($R0\DirectML.dll)"), std::string::npos);
   EXPECT_NE (tpl.find (R"($R0\onnxruntime.dll)"), std::string::npos);
   EXPECT_NE (tpl.find (R"($R0\grimvault.exe)"), std::string::npos);
   EXPECT_NE (tpl.find ("CreateFileW"), std::string::npos);

   // Per-user install must stay in $LOCALAPPDATA\Programs\GrimVault, never $DOCUMENTS.
   EXPECT_EQ (tpl.find ("$DOCUMENTS"), std::string::npos);
   EXPECT_EQ (tpl.find ("UserInfo::GetAccountType"), std::string::npos);

   // Deferred previous-uninstaller state vars must be declared.
   EXPECT_NE (tpl.find ("Var GRIMVAULT_PREV_UNINSTALLER"), std::string::npos);
   EXPECT_NE (tpl.find ("Var GRIMVAULT_PREV_INSTALLDIR"), std::string::npos);

   // .onInit discovers HKCU/HKLM UninstallString and saves it, but must NOT
   // invoke ExecWait before $INSTDIR is finalized and both paths are checked.
   const std::string on_init = extract_block (tpl, "Function .onInit\n", "FunctionEnd");
   ASSERT_FALSE (on_init.empty ());
   EXPECT_NE (on_init.find ("ReadRegStr $0 HKCU"), std::string::npos);
   EXPECT_NE (on_init.find ("StrCpy $GRIMVAULT_PREV_UNINSTALLER \"$0\""), std::string::npos);
   EXPECT_NE (on_init.find ("StrCpy $GRIMVAULT_PREV_INSTALLDIR \"$3\""), std::string::npos);
   EXPECT_EQ (on_init.find ("ExecWait"), std::string::npos);

   // GrimVaultRunPreinstall must wait on BOTH $GRIMVAULT_PREV_INSTALLDIR and
   // $INSTDIR BEFORE running ExecWait on the previous uninstaller, then
   // clean up Uninstall.exe and restore SetOutPath "$INSTDIR".
   const std::string preinst = extract_block (
      tpl, "Function GrimVaultRunPreinstall\n", "FunctionEnd");
   ASSERT_FALSE (preinst.empty ());
   const auto wait_pos = preinst.find ("Call GrimVaultWaitForClose");
   const auto exec_pos = preinst.find (
      "ExecWait '\"$GRIMVAULT_PREV_UNINSTALLER\" /S _?=$GRIMVAULT_PREV_INSTALLDIR' $2");
   const auto delete_pos = preinst.find ("Delete \"$GRIMVAULT_PREV_UNINSTALLER\"");
   const auto rmdir_pos = preinst.find ("RMDir \"$GRIMVAULT_PREV_INSTALLDIR\"");
   const auto setout_pos = preinst.find ("SetOutPath \"$INSTDIR\"");

   EXPECT_NE (preinst.find ("Push \"$GRIMVAULT_PREV_INSTALLDIR\""), std::string::npos);
   EXPECT_NE (preinst.find ("Push \"$INSTDIR\""), std::string::npos);
   ASSERT_NE (wait_pos, std::string::npos);
   ASSERT_NE (exec_pos, std::string::npos);
   ASSERT_NE (delete_pos, std::string::npos);
   ASSERT_NE (rmdir_pos, std::string::npos);
   ASSERT_NE (setout_pos, std::string::npos);
   EXPECT_LT (wait_pos, exec_pos);
   EXPECT_LT (exec_pos, delete_pos);
   EXPECT_LT (delete_pos, rmdir_pos);
   EXPECT_LT (rmdir_pos, setout_pos);

   EXPECT_NE (tpl.find ("!insertmacro GrimVaultCheckDirLocked \"un.\""), std::string::npos);
   EXPECT_NE (tpl.find ("!insertmacro GrimVaultWaitForClose \"un.\""), std::string::npos);
}

TEST (InstallerConfig, CPackConfigHasNoDoubleEscapedNsisPaths)
{
   const auto build_dir = std::filesystem::path { GRIMVAULT_TEST_BUILD_DIR };
   const auto cfg_path = build_dir / "CPackConfig.cmake";
   const std::string cfg = read_text (cfg_path);

   ASSERT_FALSE (cfg.empty ()) << "Missing CPackConfig.cmake: " << cfg_path.string ();

   const std::string preinstall = extract_cpack_set_block (
      cfg,
      "CPACK_NSIS_EXTRA_PREINSTALL_COMMANDS"
   );
   const std::string install = extract_cpack_set_block (
      cfg,
      "CPACK_NSIS_EXTRA_INSTALL_COMMANDS"
   );
   const std::string uninstall = extract_cpack_set_block (
      cfg,
      "CPACK_NSIS_EXTRA_UNINSTALL_COMMANDS"
   );

   EXPECT_NE (preinstall.find ("Call GrimVaultRunPreinstall"), std::string::npos);
   EXPECT_NE (uninstall.find ("Call un.GrimVaultWaitForClose"), std::string::npos);

   // With CPACK_VERBATIM_VARIABLES ON, four consecutive backslashes in
   // CPackConfig.cmake evaluate to two literal backslashes in project.nsi.
   EXPECT_EQ (preinstall.find ("\\\\\\\\"), std::string::npos);
   EXPECT_EQ (install.find ("\\\\\\\\"), std::string::npos);
   EXPECT_EQ (uninstall.find ("\\\\\\\\"), std::string::npos);
}

#ifdef _WIN32
TEST (InstallerConfig, SingleInstanceMutexMatchesNsisOpenMutexContract)
{
   const auto stamp = std::chrono::steady_clock::now ().time_since_epoch ().count ();
   const std::string suffix = "GrimVault.InstallerContract." + std::to_string (stamp);

   auto guard = gv::core::SingleInstanceGuard::acquire (suffix);
   ASSERT_NE (guard, nullptr);

   const std::wstring single_slash = L"Global\\" + std::wstring (suffix.begin (), suffix.end ());
   const std::wstring double_slash = L"Global\\\\" + std::wstring (suffix.begin (), suffix.end ());

   HANDLE bad = ::OpenMutexW (SYNCHRONIZE, FALSE, double_slash.c_str ());
   const DWORD bad_err = ::GetLastError ();
   EXPECT_EQ (bad, nullptr);
   EXPECT_EQ (bad_err, static_cast<DWORD> (ERROR_INVALID_NAME));

   HANDLE good = ::OpenMutexW (SYNCHRONIZE, FALSE, single_slash.c_str ());
   ASSERT_NE (good, nullptr);
   ::CloseHandle (good);

   guard.reset ();

   HANDLE after_release = ::OpenMutexW (SYNCHRONIZE, FALSE, single_slash.c_str ());
   EXPECT_EQ (after_release, nullptr);
}
#endif

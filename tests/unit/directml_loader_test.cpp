#include <gv/vision/directml_loader.h>

#include <gtest/gtest.h>

#ifdef _WIN32
#include <Windows.h>
#endif

#include <chrono>
#include <filesystem>
#include <fstream>
#include <string>

namespace {

// Creates a uniquely named empty directory under the system temp folder.
//
// Example:
//   make_temp_dir ("missing")
//   // -> "C:/Temp/gv-directml-test-missing-123456789" (created on disk)
std::filesystem::path make_temp_dir (const std::string& suffix)
{
   const auto stamp = std::chrono::steady_clock::now ().time_since_epoch ().count ();
   const auto dir = std::filesystem::temp_directory_path ()
      / ("gv-directml-test-" + suffix + "-" + std::to_string (stamp));
   std::filesystem::create_directories (dir);
   return dir;
}

struct ScopedDir
{
   std::filesystem::path path;

   ~ScopedDir ()
   {
      std::error_code ec;
      std::filesystem::remove_all (path, ec);
   }
};

}  // namespace

TEST (DirectMlLoader, LoadsBundledDirectMlFromExecutableDirectory)
{
   const auto result = gv::vision::ensure_bundled_directml ();
   ASSERT_TRUE (result.has_value ()) << result.error ().message;
   EXPECT_EQ (result->filename (), "DirectML.dll");
   EXPECT_TRUE (std::filesystem::exists (*result));
}

TEST (DirectMlLoader, FailsCleanlyWhenDirectoryLacksDirectMl)
{
   ScopedDir temp { make_temp_dir ("missing") };

   const auto result = gv::vision::probe_bundled_directml (temp.path);
   ASSERT_FALSE (result.has_value ());
   EXPECT_NE (result.error ().message.find ("not found"), std::string::npos);
}

TEST (DirectMlLoader, RejectsCorruptDirectMlWithoutCrashing)
{
   ScopedDir temp { make_temp_dir ("corrupt") };
   const auto bad_dll = temp.path / "DirectML.dll";

   {
      std::ofstream out { bad_dll, std::ios::binary };
      out << "not a valid PE binary";
   }

   const auto result = gv::vision::probe_bundled_directml (temp.path);
   ASSERT_FALSE (result.has_value ());
   EXPECT_NE (result.error ().message.find ("DirectML.dll"), std::string::npos);
}

TEST (DirectMlLoader, RejectsNonAmd64PeHeader)
{
   ScopedDir temp { make_temp_dir ("arch") };
   const auto bad_dll = temp.path / "DirectML.dll";

   {
      std::ofstream out { bad_dll, std::ios::binary };
      std::string bytes (128, '\0');
      bytes [0] = 'M';
      bytes [1] = 'Z';
      bytes [60] = 64;
      bytes [64] = 'P';
      bytes [65] = 'E';
      bytes [68] = static_cast<char> (0x4c);
      bytes [69] = static_cast<char> (0x01);  // IMAGE_FILE_MACHINE_I386
      out.write (bytes.data (), static_cast<std::streamsize> (bytes.size ()));
   }

   const auto result = gv::vision::probe_bundled_directml (temp.path);
   ASSERT_FALSE (result.has_value ());
   EXPECT_NE (result.error ().message.find ("architecture"), std::string::npos);
}

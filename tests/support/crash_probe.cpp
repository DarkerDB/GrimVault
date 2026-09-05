#include <gv/core/crash_handler.h>
#include <gv/core/logger.h>

#include <cstdlib>
#include <filesystem>

int wmain (int argc, wchar_t** argv)
{
   if (argc != 2 && argc != 3) return 2;

   const std::filesystem::path log_dir { argv[1] };
   gv::core::Logger::init (log_dir);
   gv::core::CrashHandler::install (log_dir, "test-version", "test-build", "test-session");
   if (argc == 3 && std::wstring_view { argv[2] } == L"--clean") {
      gv::core::CrashHandler::mark_clean_exit ();
      gv::core::Logger::shutdown ();
      return 0;
   }
   gv::core::CrashHandler::set_collection_enabled (true);
   std::abort ();
}

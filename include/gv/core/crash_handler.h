#pragma once

#include <filesystem>
#include <string_view>

namespace gv::core {

// Runs the dump writer out of process so heap corruption and loader-lock
// failures in GrimVault cannot poison the reporter. A marker records the
// active run, allowing the next launch to distinguish a clean exit from an
// unexplained process death even when Windows could not produce a dump.
class CrashHandler
{
  public:
   static void install (const std::filesystem::path& log_dir, std::string_view version,
                        std::string_view build_id, std::string_view session_id);
   static void set_collection_enabled (bool enabled) noexcept;
   static void mark_clean_exit () noexcept;
};

}  // namespace gv::core

#include <gv/collection/crash_artifact.h>

#include <gv/api/darkerdb_client.h>
#include <gv/collection/collector.h>
#include <gv/core/logger.h>
#include <gv/core/minidump.h>

#include <algorithm>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <functional>
#include <nlohmann/json.hpp>
#include <string>
#include <utility>
#include <vector>

namespace gv::collection {

namespace {

constexpr std::uintmax_t max_dump_bytes = 32ull * 1024ull * 1024ull;
constexpr std::size_t max_crashes_per_pass = 5;
constexpr auto local_retention = std::chrono::hours { 24 * 30 };

nlohmann::json read_manifest (const std::filesystem::path& path)
{
   std::ifstream input { path, std::ios::binary };
   if (!input) return {};
   auto value = nlohmann::json::parse (input, nullptr, false);
   return value.is_object () ? std::move (value) : nlohmann::json {};
}

bool crash_manifest (const std::filesystem::path& path)
{
   const auto name = path.filename ().string ();
   return name.starts_with ("crash-") && name.ends_with (".json");
}

std::string text (const nlohmann::json& value, std::string_view key)
{
   const auto found = value.find (key);
   return found != value.end () && found->is_string () ? found->get<std::string> () : "";
}

}

void prune_crash_artifacts (const std::filesystem::path& directory)
{
   std::error_code error;
   const auto cutoff = std::filesystem::file_time_type::clock::now () - local_retention;
   for (std::filesystem::directory_iterator files { directory, error }, end; !error && files != end;
        files.increment (error)) {
      if (!files->is_regular_file (error) || error) break;
      const auto name = files->path ().filename ().string ();
      if (!name.starts_with ("crash-")) continue;
      const auto modified = files->last_write_time (error);
      if (error) {
         error.clear ();
         continue;
      }
      if (modified < cutoff) std::filesystem::remove (files->path (), error);
      error.clear ();
   }
}

std::size_t submit_pending_crashes (Collector& collector, const std::filesystem::path& directory,
                                    std::string_view install_id, std::string_view environment)
{
   if (!collector.enabled ()) return 0;

   std::vector<std::filesystem::path> manifests;
   std::error_code error;
   for (std::filesystem::directory_iterator files { directory, error }, end; !error && files != end;
        files.increment (error)) {
      if (!files->is_regular_file (error) || error) break;
      if (crash_manifest (files->path ())) manifests.push_back (files->path ());
   }
   std::sort (manifests.begin (), manifests.end (), std::greater {});

   std::size_t submitted = 0;
   for (const auto& manifest_path : manifests) {
      if (submitted >= max_crashes_per_pass) break;
      const auto manifest = read_manifest (manifest_path);
      try {
         if (manifest.empty () || manifest.value ("schema", 0) != 1 ||
             !manifest.value ("collection_enabled_at_crash", false) ||
             text (manifest, "dump_status") != "valid")
            continue;

         const auto dump_name = text (manifest, "dump_file");
         const std::filesystem::path relative { dump_name };
         if (dump_name.empty () || relative.is_absolute () || relative.filename () != relative) {
            core::Logger::warn ("collection: crash manifest {} has an unsafe dump filename",
                                manifest_path.filename ().string ());
            continue;
         }
         const auto dump_path = directory / relative;
         const auto checked = core::validate_minidump (dump_path, false);
         if (!checked.valid || checked.bytes > max_dump_bytes) {
            core::Logger::warn ("collection: crash dump {} rejected: {} bytes={}", dump_name,
                                checked.error.empty () ? "size limit" : checked.error,
                                checked.bytes);
            continue;
         }

         nlohmann::json metadata {
            { "schema", 1 },
            { "partition", "crashes" },
            { "install_id", install_id },
            { "environment", environment },
            { "crash_id", text (manifest, "crash_id") },
            { "created_at", text (manifest, "created_at") },
            { "session_id", text (manifest, "session_id") },
            { "version", text (manifest, "version") },
            { "build_id", text (manifest, "build_id") },
            { "reason", text (manifest, "reason") },
            { "detail", text (manifest, "detail") },
            { "exception_code", text (manifest, "exception_code") },
            { "exception_name", text (manifest, "exception_name") },
            { "exception_address", text (manifest, "exception_address") },
            { "fault_module", text (manifest, "fault_module") },
            { "module_offset", text (manifest, "module_offset") },
            { "thread_id", manifest.value ("thread_id", 0u) },
            { "dump_bytes", checked.bytes },
         };
         if (collector.submit ({
                .channel = "crash",
                .content_type = "application/octet-stream",
                .file = dump_path,
                .receipt = manifest_path,
                .metadata = std::move (metadata),
             })) {
            ++submitted;
         }
      } catch (const nlohmann::json::exception&) {
         core::Logger::warn ("collection: crash manifest {} is invalid",
                             manifest_path.filename ().string ());
      }
   }
   return submitted;
}

void mark_crash_delivered (const api::CollectionSample& sample)
{
   if (sample.channel != "crash" || sample.receipt.empty ()) return;
   auto delivered = sample.receipt;
   delivered += ".uploaded";
   std::error_code error;
   std::filesystem::remove (delivered, error);
   error.clear ();
   std::filesystem::rename (sample.receipt, delivered, error);
   if (error) {
      core::Logger::warn ("collection: crash receipt update failed: {}", error.message ());
   }
}

}

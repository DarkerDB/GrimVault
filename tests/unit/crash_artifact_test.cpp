#include <gv/collection/collector.h>
#include <gv/collection/crash_artifact.h>
#include <gv/core/minidump.h>

#include <Windows.h>
#include <DbgHelp.h>
#include <gtest/gtest.h>
#include <nlohmann/json.hpp>

#include <array>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <future>

namespace {

std::filesystem::path temporary_directory ()
{
   return std::filesystem::temp_directory_path () /
          ("grimvault-crash-artifact-" +
           std::to_string (std::chrono::steady_clock::now ().time_since_epoch ().count ()));
}

void write_minidump (const std::filesystem::path& path, bool complete)
{
   constexpr std::size_t stream_count = 3;
   constexpr std::size_t payload_size = 4;
   MINIDUMP_HEADER header {};
   header.Signature = MINIDUMP_SIGNATURE;
   header.Version = MINIDUMP_VERSION;
   header.NumberOfStreams = stream_count;
   header.StreamDirectoryRva = sizeof (MINIDUMP_HEADER);

   std::array<MINIDUMP_DIRECTORY, stream_count> directory {};
   const std::array<MINIDUMP_STREAM_TYPE, stream_count> types {
      ThreadListStream,
      ModuleListStream,
      SystemInfoStream,
   };
   for (std::size_t index = 0; index < directory.size (); ++index) {
      directory[index].StreamType = types[index];
      directory[index].Location.DataSize = payload_size;
      directory[index].Location.Rva =
         static_cast<RVA> (sizeof (header) + sizeof (directory) + index * payload_size);
   }

   std::ofstream output { path, std::ios::binary };
   output.write (reinterpret_cast<const char*> (&header), sizeof (header));
   if (!complete) return;
   output.write (reinterpret_cast<const char*> (directory.data ()), sizeof (directory));
   const std::array<char, stream_count * payload_size> payload { 1 };
   output.write (payload.data (), payload.size ());
}

void write_manifest (const std::filesystem::path& path, std::string_view dump, bool consent)
{
   std::ofstream { path } << nlohmann::json {
      { "schema", 1 },
      { "crash_id", "crash-test" },
      { "created_at", "2026-09-04T01:02:03.004Z" },
      { "session_id", "session-test" },
      { "version", "2.2.0" },
      { "build_id", "0123456789abcdef" },
      { "reason", "seh_exception" },
      { "detail", "" },
      { "thread_id", 42 },
      { "exception_code", "0xC0000005" },
      { "exception_name", "access_violation" },
      { "exception_address", "0x0000000000001234" },
      { "fault_module", "grimvault.exe" },
      { "module_offset", "0x0000000000000234" },
      { "dump_status", "valid" },
      { "dump_file", dump },
      { "collection_enabled_at_crash", consent },
   };
}

}

TEST (Minidump, RejectsHeaderOnlyFiles)
{
   const auto directory = temporary_directory ();
   std::filesystem::create_directories (directory);
   const auto path = directory / "header-only.dmp";
   write_minidump (path, false);

   const auto checked = gv::core::validate_minidump (path);
   EXPECT_FALSE (checked.valid);
   EXPECT_EQ (checked.error, "invalid stream directory");
   std::filesystem::remove_all (directory);
}

TEST (CrashArtifact, StreamsConsentedValidatedDumpAndMarksReceipt)
{
   const auto directory = temporary_directory ();
   std::filesystem::create_directories (directory);
   const auto dump = directory / "crash-test.dmp";
   const auto manifest = directory / "crash-test.json";
   write_minidump (dump, true);
   write_manifest (manifest, dump.filename ().string (), true);

   std::promise<gv::api::CollectionSample> sent;
   auto sample_ready = sent.get_future ();
   std::promise<void> delivered;
   auto receipt_ready = delivered.get_future ();
   gv::collection::Collector collector { [&sent] (const gv::api::CollectionSample& sample)
                                            -> gv::core::Result<gv::api::CollectionResult> {
      sent.set_value (sample);
      return gv::api::CollectionResult { .accepted = true };
   } };
   collector.on_uploaded ([&delivered] (const gv::api::CollectionSample& sample) {
      gv::collection::mark_crash_delivered (sample);
      delivered.set_value ();
   });
   collector.set_enabled (true);

   EXPECT_EQ (gv::collection::submit_pending_crashes (collector, directory, "install", "dev"), 1);
   ASSERT_EQ (sample_ready.wait_for (std::chrono::seconds { 5 }), std::future_status::ready);
   const auto sample = sample_ready.get ();
   EXPECT_EQ (sample.channel, "crash");
   EXPECT_EQ (sample.content_type, "application/octet-stream");
   EXPECT_TRUE (sample.body.empty ());
   EXPECT_EQ (sample.file, dump);
   EXPECT_EQ (sample.metadata["exception_name"], "access_violation");
   EXPECT_EQ (sample.metadata["install_id"], "install");
   ASSERT_EQ (receipt_ready.wait_for (std::chrono::seconds { 5 }), std::future_status::ready);
   EXPECT_TRUE (std::filesystem::exists (manifest.string () + ".uploaded"));

   collector.stop ();
   std::filesystem::remove_all (directory);
}

TEST (CrashArtifact, DoesNotSubmitDumpCapturedWithoutConsent)
{
   const auto directory = temporary_directory ();
   std::filesystem::create_directories (directory);
   const auto dump = directory / "crash-no-consent.dmp";
   write_minidump (dump, true);
   write_manifest (directory / "crash-no-consent.json", dump.filename ().string (), false);

   gv::collection::Collector collector {
      [] (const gv::api::CollectionSample&) -> gv::core::Result<gv::api::CollectionResult> {
         return gv::api::CollectionResult { .accepted = true };
      }
   };
   collector.set_enabled (true);
   EXPECT_EQ (gv::collection::submit_pending_crashes (collector, directory, "install", "dev"), 0);
   collector.stop ();
   std::filesystem::remove_all (directory);
}

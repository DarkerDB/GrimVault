#include <gv/core/minidump.h>

#include <Windows.h>
#include <DbgHelp.h>

#include <array>
#include <fstream>
#include <limits>
#include <string>
#include <vector>

namespace gv::core {

MinidumpValidation validate_minidump (const std::filesystem::path& path,
                                      bool require_exception_stream)
{
   std::error_code error;
   const auto bytes = std::filesystem::file_size (path, error);
   if (error || bytes < sizeof (MINIDUMP_HEADER)) {
      return { .bytes = error ? 0 : bytes, .error = "missing or truncated header" };
   }
   if (bytes > static_cast<std::uintmax_t> (std::numeric_limits<std::streamoff>::max ())) {
      return { .bytes = bytes, .error = "file is too large" };
   }

   std::ifstream input { path, std::ios::binary };
   MINIDUMP_HEADER header {};
   if (!input.read (reinterpret_cast<char*> (&header), sizeof (header)) ||
       header.Signature != MINIDUMP_SIGNATURE || header.NumberOfStreams == 0 ||
       header.NumberOfStreams > 1024) {
      return { .bytes = bytes, .error = "invalid minidump header" };
   }

   const auto directory_bytes =
      static_cast<std::uintmax_t> (header.NumberOfStreams) * sizeof (MINIDUMP_DIRECTORY);
   const auto directory_start = static_cast<std::uintmax_t> (header.StreamDirectoryRva);
   if (directory_start < sizeof (MINIDUMP_HEADER) || directory_start > bytes ||
       directory_bytes > bytes - directory_start) {
      return { .bytes = bytes, .error = "invalid stream directory" };
   }

   input.seekg (static_cast<std::streamoff> (directory_start));
   std::vector<MINIDUMP_DIRECTORY> directory (header.NumberOfStreams);
   if (!input.read (reinterpret_cast<char*> (directory.data ()),
                    static_cast<std::streamsize> (directory_bytes))) {
      return { .bytes = bytes, .error = "truncated stream directory" };
   }

   bool has_threads = false;
   bool has_modules = false;
   bool has_system = false;
   bool has_exception = false;
   for (const auto& stream : directory) {
      const auto start = static_cast<std::uintmax_t> (stream.Location.Rva);
      const auto length = static_cast<std::uintmax_t> (stream.Location.DataSize);
      if (stream.StreamType == UnusedStream && start == 0 && length == 0) continue;
      if (start == 0 || length == 0 || start > bytes || length > bytes - start) {
         return { .bytes = bytes,
                  .error = "invalid stream payload type=" +
                           std::to_string (static_cast<unsigned> (stream.StreamType)) };
      }
      has_threads = has_threads || stream.StreamType == ThreadListStream;
      has_modules = has_modules || stream.StreamType == ModuleListStream;
      has_system = has_system || stream.StreamType == SystemInfoStream;
      has_exception = has_exception || stream.StreamType == ExceptionStream;
   }

   if (!has_threads || !has_modules || !has_system ||
       (require_exception_stream && !has_exception)) {
      return { .bytes = bytes, .error = "required streams are missing" };
   }

   return { .valid = true, .bytes = bytes };
}

}

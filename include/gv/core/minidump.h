#pragma once

#include <cstdint>
#include <filesystem>
#include <string>

namespace gv::core {

struct MinidumpValidation {
   bool valid = false;
   std::uintmax_t bytes = 0;
   std::string error;
};

MinidumpValidation validate_minidump (const std::filesystem::path& path,
                                      bool require_exception_stream = false);

}

#pragma once

#include <gv/core/result.h>

#include <filesystem>

namespace gv::vision {

// Ensures the bundled DirectML.dll beside the executable (or in `directory`)
// is a valid x64 PE exporting DMLCreateDevice1 and loads it using explicit
// DLL-directory search flags before ONNX Runtime delay-loads DirectML.dll.
//
// Preventing ONNX Runtime's delay-load helper from searching System32 or
// raising an unhandled SEH exception (0xC06D007E / 0xC06D007F) guarantees
// GrimVault either uses the bundled DirectML redistributable or cleanly falls
// back to CPU.
core::Result<std::filesystem::path> ensure_bundled_directml (
   const std::filesystem::path& directory = {}
);

// Probes `directory/DirectML.dll` without leaving it pinned when this call
// loaded it, for tests and diagnostics against temporary directories.
core::Result<std::filesystem::path> probe_bundled_directml (
   const std::filesystem::path& directory
);

}  // namespace gv::vision

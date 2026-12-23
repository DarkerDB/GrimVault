#pragma once

#include <gv/core/result.h>

#include <filesystem>

namespace Ort {
struct SessionOptions;
}  // namespace Ort

namespace gv::vision {

// Ensures the bundled DirectML.dll beside the executable (or in `directory`)
// is a valid x64 PE exporting DMLCreateDevice1 and loads it using explicit
// DLL-directory search flags before ONNX Runtime delay-loads DirectML.dll.
//
// Preventing ONNX Runtime's delay-load helper from searching System32 or
// raising an unhandled SEH exception (0xC06D007E / 0xC06D007F) guarantees
// GrimVault either uses the bundled DirectML redistributable or cleanly falls
// back to CPU.
//
// Example:
//   ensure_bundled_directml ()
//   // -> Ok("C:/Users/runneradmin/AppData/Local/Programs/GrimVault/DirectML.dll")
//   // -> Err(Ocr, "directml: bundled DirectML.dll not found at ...")
core::Result<std::filesystem::path> ensure_bundled_directml (
   const std::filesystem::path& directory = {}
);

// Probes `directory/DirectML.dll` without leaving it pinned when this call
// loaded it, for tests and diagnostics against temporary directories.
//
// Example:
//   probe_bundled_directml ("C:/Temp/gv-directml-test-corrupt")
//   // -> Err(Ocr, "directml: truncated DirectML.dll at C:/Temp/gv-directml-test-corrupt/DirectML.dll")
core::Result<std::filesystem::path> probe_bundled_directml (
   const std::filesystem::path& directory
);

// Preflights the bundled DirectML.dll, disables memory patterns, sets
// sequential execution, and appends the high-performance GPU DirectML
// execution provider to `options`. Throws Ort::Exception if DirectML is
// unavailable so model loaders fall back to CPU uniformly.
//
// Example:
//   Ort::SessionOptions options;
//   enable_directml (options);
//   // Mutates `options` with DisableMemPattern, ORT_SEQUENTIAL, and DML2 EP,
//   // or throws Ort::Exception("directml: bundled DirectML.dll not found at ...").
void enable_directml (Ort::SessionOptions& options);

}  // namespace gv::vision

#include <gv/vision/directml_loader.h>

#include <gv/core/logger.h>

#include <dml_provider_factory.h>
#include <onnxruntime_cxx_api.h>

#ifdef _WIN32
#include <Windows.h>
#endif

#include <array>
#include <cstdint>
#include <fstream>
#include <mutex>
#include <string>

namespace gv::vision {

namespace {

#ifdef _WIN32

struct ModuleHandle
{
   HMODULE handle = nullptr;
   bool    owned  = false;

   ModuleHandle () = default;
   ModuleHandle (HMODULE h, bool take_ownership) noexcept
      : handle (h)
      , owned (take_ownership)
   {
   }

   ~ModuleHandle ()
   {
      if (owned && handle != nullptr) {
         ::FreeLibrary (handle);
      }
   }

   ModuleHandle (const ModuleHandle&) = delete;
   ModuleHandle& operator= (const ModuleHandle&) = delete;

   HMODULE release () noexcept
   {
      owned = false;
      return handle;
   }
};

// Reads a little-endian uint16_t from two bytes.
//
// Example:
//   read_u16_le ({ 0x64, 0x86 }) -> 0x8664 (IMAGE_FILE_MACHINE_AMD64)
std::uint16_t read_u16_le (const std::uint8_t* data) noexcept
{
   return static_cast<std::uint16_t> (
      static_cast<std::uint16_t> (data [0])
      | (static_cast<std::uint16_t> (data [1]) << 8U)
   );
}

// Reads a little-endian uint32_t from four bytes.
//
// Example:
//   read_u32_le ({ 0x40, 0x00, 0x00, 0x00 }) -> 64 (PE header offset)
std::uint32_t read_u32_le (const std::uint8_t* data) noexcept
{
   return static_cast<std::uint32_t> (data [0])
      | (static_cast<std::uint32_t> (data [1]) << 8U)
      | (static_cast<std::uint32_t> (data [2]) << 16U)
      | (static_cast<std::uint32_t> (data [3]) << 24U);
}

// Returns the directory containing the current process executable.
//
// Example:
//   executable_directory ()
//   // -> Ok("C:/Users/runneradmin/AppData/Local/Programs/GrimVault")
core::Result<std::filesystem::path> executable_directory ()
{
   std::wstring buffer (MAX_PATH, L'\0');

   for (;;) {
      const DWORD length = ::GetModuleFileNameW (
         nullptr,
         buffer.data (),
         static_cast<DWORD> (buffer.size ())
      );

      if (length == 0) {
         return core::fail (core::Error::make (
            core::ErrorKind::Ocr,
            "directml: GetModuleFileNameW failed (err={})",
            ::GetLastError ()
         ));
      }

      if (length < buffer.size () - 1) {
         buffer.resize (length);
         break;
      }

      buffer.resize (buffer.size () * 2);
   }

   return std::filesystem::path { buffer }.parent_path ();
}

// Verifies the DOS MZ header, PE\0\0 signature, and AMD64 machine field on
// disk before calling LoadLibraryExW.
//
// Example:
//   validate_pe_x64 ("C:/Temp/x86-directml/DirectML.dll")
//   // -> Err(Ocr, "directml: unexpected architecture 0x014c in C:/Temp/x86-directml/DirectML.dll")
core::Result<void> validate_pe_x64 (const std::filesystem::path& dll_path)
{
   std::ifstream file { dll_path, std::ios::binary };

   if (!file) {
      return core::fail (core::Error::make (
         core::ErrorKind::Ocr,
         "directml: cannot open {}",
         dll_path.string ()
      ));
   }

   std::array<std::uint8_t, 64> dos_header {};
   file.read (
      reinterpret_cast<char*> (dos_header.data ()),
      static_cast<std::streamsize> (dos_header.size ())
   );

   if (file.gcount () != static_cast<std::streamsize> (dos_header.size ())) {
      return core::fail (core::Error::make (
         core::ErrorKind::Ocr,
         "directml: truncated DirectML.dll at {}",
         dll_path.string ()
      ));
   }

   if (dos_header [0] != 'M' || dos_header [1] != 'Z') {
      return core::fail (core::Error::make (
         core::ErrorKind::Ocr,
         "directml: invalid PE header in {}",
         dll_path.string ()
      ));
   }

   const std::uint32_t pe_offset = read_u32_le (dos_header.data () + 60);
   file.seekg (static_cast<std::streamoff> (pe_offset), std::ios::beg);

   std::array<std::uint8_t, 6> pe_header {};
   file.read (
      reinterpret_cast<char*> (pe_header.data ()),
      static_cast<std::streamsize> (pe_header.size ())
   );

   if (file.gcount () != static_cast<std::streamsize> (pe_header.size ())) {
      return core::fail (core::Error::make (
         core::ErrorKind::Ocr,
         "directml: truncated PE signature in {}",
         dll_path.string ()
      ));
   }

   const bool valid_sig = pe_header [0] == 'P'
      && pe_header [1] == 'E'
      && pe_header [2] == 0
      && pe_header [3] == 0;

   if (!valid_sig) {
      return core::fail (core::Error::make (
         core::ErrorKind::Ocr,
         "directml: corrupt PE signature in {}",
         dll_path.string ()
      ));
   }

   constexpr std::uint16_t k_machine_amd64 = 0x8664;
   const std::uint16_t machine = read_u16_le (pe_header.data () + 4);

   if (machine != k_machine_amd64) {
      return core::fail (core::Error::make (
         core::ErrorKind::Ocr,
         "directml: unexpected architecture 0x{:04x} in {}",
         machine,
         dll_path.string ()
      ));
   }

   return {};
}

// Loads `directory/DirectML.dll` after x64 PE validation and verifies both the
// named and ordinal-2 DMLCreateDevice1 exports. Keeps the module pinned in the
// process when `pin_module` is true; frees it on return when false.
//
// Example:
//   load_from_directory ("C:/Temp/empty", false)
//   // -> Err(Ocr, "directml: bundled DirectML.dll not found at C:/Temp/empty/DirectML.dll")
core::Result<std::filesystem::path> load_from_directory (
   const std::filesystem::path& directory,
   bool                         pin_module
)
{
   std::error_code ec;
   const auto dll_path = directory / L"DirectML.dll";
   const bool is_file = std::filesystem::is_regular_file (dll_path, ec);

   if (ec || !is_file) {
      return core::fail (core::Error::make (
         core::ErrorKind::Ocr,
         "directml: bundled DirectML.dll not found at {}",
         dll_path.string ()
      ));
   }

   auto pe_ok = validate_pe_x64 (dll_path);

   if (!pe_ok.has_value ()) {
      return core::fail (pe_ok.error ());
   }

   const HMODULE loaded = ::LoadLibraryExW (
      dll_path.c_str (),
      nullptr,
      LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_DEFAULT_DIRS
   );

   if (loaded == nullptr) {
      const DWORD err = ::GetLastError ();
      return core::fail (core::Error::make (
         core::ErrorKind::Ocr,
         "directml: failed to load {} (win32 error {})",
         dll_path.string (),
         err
      ));
   }

   ModuleHandle module { loaded, true };
   const auto create_by_name = ::GetProcAddress (module.handle, "DMLCreateDevice1");
   const auto create_by_ordinal = ::GetProcAddress (module.handle, MAKEINTRESOURCEA (2));

   if (create_by_name == nullptr || create_by_ordinal == nullptr) {
      return core::fail (core::Error::make (
         core::ErrorKind::Ocr,
         "directml: {} does not export DMLCreateDevice1",
         dll_path.string ()
      ));
   }

   if (pin_module) {
      module.release ();
   }

   return dll_path;
}

#endif  // _WIN32

}  // namespace

core::Result<std::filesystem::path> ensure_bundled_directml (
   const std::filesystem::path& directory
)
{
#ifdef _WIN32
   if (!directory.empty ()) {
      return load_from_directory (directory, true);
   }

   static std::once_flag once;
   static core::Result<std::filesystem::path> cached = core::fail (core::Error::make (
      core::ErrorKind::Ocr,
      "directml: uninitialized"
   ));

   std::call_once (once, [] {
      auto dir = executable_directory ();

      if (!dir.has_value ()) {
         cached = core::fail (dir.error ());
         return;
      }

      cached = load_from_directory (*dir, true);

      if (cached.has_value ()) {
         core::Logger::info ("directml: loaded bundled {}", cached->string ());
      } else {
         core::Logger::warn ("{}", cached.error ().message);
      }
   });

   return cached;
#else
   (void)directory;
   return core::fail (core::Error::make (
      core::ErrorKind::Ocr,
      "directml: unsupported platform"
   ));
#endif
}

core::Result<std::filesystem::path> probe_bundled_directml (
   const std::filesystem::path& directory
)
{
#ifdef _WIN32
   return load_from_directory (directory, false);
#else
   (void)directory;
   return core::fail (core::Error::make (
      core::ErrorKind::Ocr,
      "directml: unsupported platform"
   ));
#endif
}

void enable_directml (Ort::SessionOptions& options)
{
   auto directml_ready = ensure_bundled_directml ();

   if (!directml_ready.has_value ()) {
      throw Ort::Exception (directml_ready.error ().message, ORT_FAIL);
   }

   options.DisableMemPattern ();
   options.SetExecutionMode (ExecutionMode::ORT_SEQUENTIAL);
   const OrtDmlApi* api = nullptr;
   Ort::ThrowOnError (Ort::GetApi ().GetExecutionProviderApi (
      "DML", ORT_API_VERSION, reinterpret_cast<const void**> (&api)));
   OrtDmlDeviceOptions device {
      .Preference = OrtDmlPerformancePreference::HighPerformance,
      .Filter = OrtDmlDeviceFilter::Gpu,
   };
   Ort::ThrowOnError (api->SessionOptionsAppendExecutionProvider_DML2 (options, &device));
}

}  // namespace gv::vision

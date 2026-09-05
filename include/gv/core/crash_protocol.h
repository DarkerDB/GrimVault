#pragma once

#include <Windows.h>

#include <cstdint>

namespace gv::core::crash {

inline constexpr std::uint32_t protocol_magic = 0x48535647;
inline constexpr std::uint32_t protocol_schema = 1;

enum class Reason : std::uint32_t {
   seh = 1,
   terminate = 2,
   invalid_parameter = 3,
   pure_virtual = 4,
   abort_signal = 5,
};

struct SharedState {
   std::uint32_t magic = protocol_magic;
   std::uint32_t schema = protocol_schema;
   DWORD process_id = 0;
   DWORD thread_id = 0;
   Reason reason = Reason::seh;
   DWORD exception_code = 0;
   std::uint64_t exception_address = 0;
   std::uint64_t exception_pointers = 0;
   volatile LONG collection_enabled = FALSE;
   volatile LONG handling = FALSE;
   char version[64] {};
   char build_id[64] {};
   char session_id[64] {};
   char detail[512] {};
   wchar_t dump_directory[1024] {};
};

inline const char* reason_name (Reason reason)
{
   switch (reason) {
      case Reason::seh:
         return "seh_exception";
      case Reason::terminate:
         return "std_terminate";
      case Reason::invalid_parameter:
         return "invalid_parameter";
      case Reason::pure_virtual:
         return "pure_virtual_call";
      case Reason::abort_signal:
         return "abort_signal";
   }
   return "unknown";
}

}

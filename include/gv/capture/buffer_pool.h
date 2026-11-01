#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>

namespace gv::capture {

// Owned by one capture thread. Consumers retain shared buffers independently.
// At most four free/in-flight buffers are retained, even across resize storms.
class BufferPool
{
  public:
   // Reuse only exclusively owned storage. Holding acquire(4) while calling it
   // again returns different storage; releasing the first permits reuse.
   std::shared_ptr<std::uint8_t[]> acquire (std::size_t bytes)
   {
      Entry* available = nullptr;
      for (auto& entry : entries_) {
         if (entry.data && entry.data.use_count () != 1) {
            continue;
         }
         if (entry.data && entry.bytes == bytes) {
            return entry.data;
         }
         available = &entry;
      }
      auto data = std::shared_ptr<std::uint8_t[]> { new std::uint8_t[bytes] };
      if (available) {
         *available = { data, bytes };
      }
      return data;
   }

  private:
   struct Entry {
      std::shared_ptr<std::uint8_t[]> data;
      std::size_t bytes = 0;
   };
   std::array<Entry, 4> entries_;
};

}

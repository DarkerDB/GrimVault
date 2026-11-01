#pragma once

#include <chrono>
#include <cstdint>

namespace gv::ui {

// Captured frame -> queued UI work -> first non-transparent native paint.
struct PresentationTrace {
   std::uint64_t generation = 0;
   std::chrono::steady_clock::time_point captured_at;
   std::chrono::steady_clock::time_point queued_at;
};

}

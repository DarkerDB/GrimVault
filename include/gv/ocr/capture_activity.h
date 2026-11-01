#pragma once

#include <gv/capture/frame.h>

#include <chrono>

namespace gv::ocr {

// Cursor polling is cheap; full GPU readback remains at 3 fps while idle.
// Motion re-arms the normal rate immediately, with 500 ms to acquire a tooltip.
class CaptureActivity
{
  public:
   using Clock = std::chrono::steady_clock;

   bool observe (capture::CursorPos cursor, Clock::time_point now)
   {
      const bool changed =
         cursor.valid && (!previous_.valid || cursor.x != previous_.x || cursor.y != previous_.y);
      previous_ = cursor;
      if (changed) {
         moved_at_ = now;
      }
      return changed;
   }

   bool idle (Clock::time_point now, bool tracking, bool forced) const noexcept
   {
      return !tracking && !forced && now - moved_at_ >= std::chrono::milliseconds { 500 };
   }

  private:
   capture::CursorPos previous_;
   Clock::time_point moved_at_;
};

}

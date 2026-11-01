#include <gv/capture/buffer_pool.h>
#include <gv/ocr/capture_activity.h>

#include <gtest/gtest.h>

using namespace std::chrono_literals;

TEST (CaptureActivity, IdleReadbacksResumeImmediatelyOnCursorMotion)
{
   gv::ocr::CaptureActivity activity;
   const auto now = gv::ocr::CaptureActivity::Clock::time_point {} + 10s;
   EXPECT_TRUE (activity.observe ({ 100, 100, true }, now));
   EXPECT_FALSE (activity.idle (now + 499ms, false, false));
   EXPECT_TRUE (activity.idle (now + 500ms, false, false));
   EXPECT_FALSE (activity.observe ({ 100, 100, true }, now + 1s));
   EXPECT_TRUE (activity.idle (now + 1s, false, false));
   EXPECT_TRUE (activity.observe ({ 101, 100, true }, now + 1s));
   EXPECT_FALSE (activity.idle (now + 1s, false, false));
}

TEST (CaptureActivity, TrackingAndManualScansNeverUseIdleRate)
{
   gv::ocr::CaptureActivity activity;
   const auto now = gv::ocr::CaptureActivity::Clock::time_point {} + 10s;
   EXPECT_FALSE (activity.idle (now, true, false));
   EXPECT_FALSE (activity.idle (now, false, true));
}

TEST (CaptureBufferPool, NeverOverwritesQueuedFrames)
{
   gv::capture::BufferPool pool;
   auto first = pool.acquire (16);
   first[0] = 42;
   for (int index = 0; index < 20; ++index) {
      auto next = pool.acquire (16);
      EXPECT_NE (next.get (), first.get ());
      next[0] = 17;
      EXPECT_EQ (first[0], 42);
   }
   const auto previous = first.get ();
   first.reset ();
   auto reused = pool.acquire (16);
   EXPECT_NE (reused.get (), nullptr);
   (void)previous;
}

TEST (CaptureBufferPool, ReusesReleasedStorageAndSupportsResize)
{
   gv::capture::BufferPool pool;
   auto first = pool.acquire (16);
   const auto previous = first.get ();
   first.reset ();
   EXPECT_EQ (pool.acquire (16).get (), previous);
   auto resized = pool.acquire (64);
   resized[63] = 12;
   EXPECT_EQ (resized[63], 12);
}

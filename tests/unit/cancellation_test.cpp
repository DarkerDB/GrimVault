#include <gv/core/cancellation.h>

#include <gtest/gtest.h>

#include <future>

using namespace std::chrono_literals;

TEST (Cancellation, OldRetryCannotAdoptNewTicket)
{
   gv::core::Cancellation source;
   const auto obsolete = source.ticket ();
   source.cancel ();
   EXPECT_TRUE (source.cancelled (obsolete));
   EXPECT_FALSE (source.wait (obsolete, 5s));
   EXPECT_TRUE (source.wait (source.ticket (), 0ms));
}

TEST (Cancellation, InterruptsRetryBackoff)
{
   gv::core::Cancellation source;
   const auto ticket = source.ticket ();
   std::promise<void> started;
   auto waiting = std::async (std::launch::async, [&] {
      started.set_value ();
      return source.wait (ticket, 5s);
   });
   started.get_future ().wait ();
   source.cancel ();
   EXPECT_EQ (waiting.wait_for (500ms), std::future_status::ready);
   EXPECT_FALSE (waiting.get ());
}

TEST (Cancellation, IndependentLanesDoNotCancelEachOther)
{
   gv::core::Cancellation analysis;
   gv::core::Cancellation background;
   const auto ticket = analysis.ticket ();
   background.cancel ();
   EXPECT_TRUE (analysis.wait (ticket, 0ms));
}

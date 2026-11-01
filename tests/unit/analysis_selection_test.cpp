#include <gv/app/analysis_selection.h>
#include <gv/core/deferred_work.h>

#include <gtest/gtest.h>

#include <future>

TEST (AnalysisSelection, WidgetChangesInvalidateHeldItemRequests)
{
   gv::app::AnalysisSelection selection;
   EXPECT_TRUE (selection.set ({ "market_value" }));
   const auto request = selection.snapshot ();
   EXPECT_TRUE (selection.set ({ "market_value", "quests" }));
   EXPECT_FALSE (selection.current (request.revision));
   const auto refreshed = selection.snapshot ();
   EXPECT_EQ (refreshed.widgets.size (), 2u);
   EXPECT_TRUE (selection.current (refreshed.revision));
}

TEST (AnalysisSelection, IdenticalDashboardPollsDoNotCancelRequests)
{
   gv::app::AnalysisSelection selection;
   selection.set ({ "quests", "market_value" });
   const auto request = selection.snapshot ();
   EXPECT_FALSE (selection.set ({ "market_value", "quests", "quests" }));
   EXPECT_TRUE (selection.current (request.revision));
}

TEST (DeferredWork, SlowOptionalWorkHasBoundedBacklog)
{
   gv::core::DeferredWork work { 1 };
   std::promise<void> started;
   std::promise<void> release;
   auto released = release.get_future ();
   EXPECT_TRUE (work.submit ([&] {
      started.set_value ();
      released.wait ();
   }));
   started.get_future ().wait ();
   EXPECT_TRUE (work.submit ([] {}));
   EXPECT_FALSE (work.submit ([] {}));
   release.set_value ();
   work.stop ();
   EXPECT_FALSE (work.submit ([] {}));
}

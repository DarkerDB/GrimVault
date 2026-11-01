#include <gv/app/analysis_stages.h>
#include <gv/api/darkerdb_client.h>
#include <gtest/gtest.h>

TEST (AnalysisStages, PricingPrecedesOptionalWidgetsExactlyOnce)
{
   const std::vector<std::string> selected { "market_value",     "similar_sales", "upgrade_paths",
                                             "best_drop_source", "trade_chat",    "quests",
                                             "recipes" };
   std::vector<std::vector<std::string>> requests;
   std::vector<bool> phases;
   gv::app::run_analysis_stages (selected, [&] (const auto& widgets, bool enrichment) {
      requests.push_back (widgets);
      phases.push_back (enrichment);
      return true;
   });
   ASSERT_EQ (requests.size (), 2u);
   EXPECT_EQ (requests[0], (std::vector<std::string> { "market_value", "similar_sales" }));
   EXPECT_EQ (requests[1], selected);
   EXPECT_EQ (phases, (std::vector<bool> { false, true }));
}

TEST (AnalysisStages, FailedOrStalePricingNeverStartsEnrichment)
{
   int requests = 0;
   gv::app::run_analysis_stages ({ "market_value", "quests" }, [&] (const auto&, bool) {
      ++requests;
      return false;
   });
   EXPECT_EQ (requests, 1);
}

TEST (AnalysisStages, PricingOnlyNeedsOneRequest)
{
   int requests = 0;
   gv::app::run_analysis_stages ({ "market_value", "roll_quality" },
                                 [&] (const auto&, bool enrichment) {
                                    EXPECT_FALSE (enrichment);
                                    ++requests;
                                    return true;
                                 });
   EXPECT_EQ (requests, 1);
}

TEST (AnalysisStages, OptionalOnlyDoesNotAccidentallyRequestEveryWidgetFirst)
{
   EXPECT_EQ (gv::app::pricing_widgets ({ "quests", "upgrade_paths" }),
              (std::vector<std::string> { "market_value" }));
   EXPECT_EQ (gv::app::pricing_widgets ({}), (std::vector<std::string> { "market_value" }));
}

TEST (AnalysisStages, FailedEnrichmentDoesNotRetryOrRepublishPricing)
{
   int pricing = 0;
   int optional = 0;
   gv::app::run_analysis_stages ({ "market_value", "quests" }, [&] (const auto&, bool enrichment) {
      if (enrichment) {
         ++optional;
         return false;
      }
      ++pricing;
      return true;
   });
   EXPECT_EQ (pricing, 1);
   EXPECT_EQ (optional, 1);
}

TEST (AnalysisStages, CancelledTicketCannotStartALateRequest)
{
   gv::api::DDBClient client { {}, nullptr };
   const auto old = client.analysis_ticket ();
   client.cancel_analysis ();
   const auto result =
      client.analyze_tooltip ("Spellbook", "en", 1.0f, "dxgi", {}, { "market_value" }, "epic",
                              std::chrono::seconds { 10 }, old);
   ASSERT_FALSE (result.has_value ());
   EXPECT_EQ (result.error ().message, "darkerdb: request cancelled");
   EXPECT_NE (client.analysis_ticket (), old);
}

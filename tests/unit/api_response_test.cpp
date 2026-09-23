#include <gtest/gtest.h>
#include <gv/api/darkerdb_client.h>

TEST (ApiResponse, RejectsLookupTypeMismatch)
{
   const auto result = gv::api::parse_lookup_response (R"({"body":{"request_id":[]}})");

   EXPECT_FALSE (result.has_value ());
}

TEST (ApiResponse, RejectsAnalysisTypeMismatch)
{
   const auto result = gv::api::parse_analysis_response (R"({"body":{"match":{"item_id":[]}}})");

   EXPECT_FALSE (result.has_value ());
}

TEST (ApiResponse, RejectsPingTypeMismatch)
{
   const auto result = gv::api::parse_ping_response (R"({"body":{"ok":"yes"}})");

   EXPECT_FALSE (result.has_value ());
}

TEST (ApiResponse, ParsesRecursiveGemSearch)
{
   const auto result = gv::api::parse_analysis_response (R"({
      "body": {
         "match": {"item_id": "example_5001"},
         "gem_optimization": {
            "assumption": "maximum_enchanted_roll",
            "search": {
               "strategy": "recursive_beam",
               "max_depth": 3,
               "beam_width": 8,
               "evaluated_states": 47
            },
            "plans": [{
               "sockets": 1,
               "projected_value": 1100,
               "value_uplift": 400,
               "socket_fee": 20,
               "net_uplift": 380,
               "incremental_value_uplift": 400,
               "incremental_socket_fee": 20,
               "incremental_net_uplift": 380,
               "confidence": "medium",
               "sample_size": 64
            }]
         }
      }
   })");

   ASSERT_TRUE (result.has_value ());
   EXPECT_EQ (result->gem_optimization.search.strategy, "recursive_beam");
   EXPECT_EQ (result->gem_optimization.search.max_depth, 3);
   EXPECT_EQ (result->gem_optimization.search.beam_width, 8);
   EXPECT_EQ (result->gem_optimization.search.evaluated_states, 47);
   ASSERT_EQ (result->gem_optimization.plans.size (), 1);
   EXPECT_EQ (result->gem_optimization.plans[0].incremental_value_uplift, 400);
   EXPECT_EQ (result->gem_optimization.plans[0].incremental_socket_fee, 20);
   EXPECT_EQ (result->gem_optimization.plans[0].incremental_net_uplift, 380);
}

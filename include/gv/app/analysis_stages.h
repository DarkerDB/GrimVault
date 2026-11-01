#pragma once

#include <algorithm>
#include <string>
#include <vector>

namespace gv::app {

// Keep pricing and cheap context in the first response. Example:
// [market_value, upgrade_paths] -> [market_value]. An optional-only selection
// still sends market_value, since the API treats an empty hint as all widgets.
inline std::vector<std::string> pricing_widgets (const std::vector<std::string>& selected)
{
   std::vector<std::string> result;
   for (const auto& widget : selected) {
      const bool slow = widget == "upgrade_paths" || widget == "best_drop_source" ||
                        widget == "trade_chat" || widget == "quests" || widget == "recipes";
      if (!slow) {
         result.push_back (widget);
      }
   }
   if (result.empty ()) {
      result.push_back ("market_value");
   }
   return result;
}

// Execute at most two requests, with no timer or automatic retry. For
// [market_value, quests], publish pricing first and then the selected widgets.
// Returning false from the first request (failure or stale hover) stops here.
template <typename Run>
void run_analysis_stages (const std::vector<std::string>& selected, Run run)
{
   const auto pricing = pricing_widgets (selected);
   const bool enrich = pricing != selected;
   if (!run (pricing, false)) {
      return;
   }
   if (enrich) {
      run (selected, true);
   }
}

}

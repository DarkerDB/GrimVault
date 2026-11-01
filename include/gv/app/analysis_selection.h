#pragma once

#include <algorithm>
#include <cstdint>
#include <mutex>
#include <string>
#include <vector>

namespace gv::app {

// Immutable request snapshots prevent a settings change from accepting an
// obsolete response. Reordering [quests, market_value] keeps the same revision.
class AnalysisSelection
{
  public:
   struct Snapshot {
      std::vector<std::string> widgets;
      std::uint64_t revision = 0;
   };

   Snapshot snapshot () const
   {
      std::lock_guard guard { lock_ };
      return value_;
   }

   bool current (std::uint64_t revision) const
   {
      std::lock_guard guard { lock_ };
      return value_.revision == revision;
   }

   // Normalize order and duplicates. Returns true only when the enabled set
   // changes, so repeated dashboard polls never cancel a valid item request.
   bool set (std::vector<std::string> widgets)
   {
      std::sort (widgets.begin (), widgets.end ());
      widgets.erase (std::unique (widgets.begin (), widgets.end ()), widgets.end ());
      std::lock_guard guard { lock_ };
      if (value_.widgets == widgets) {
         return false;
      }
      value_.widgets = std::move (widgets);
      ++value_.revision;
      return true;
   }

  private:
   mutable std::mutex lock_;
   Snapshot value_;
};

}

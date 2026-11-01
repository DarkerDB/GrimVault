#pragma once

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <mutex>

namespace gv::core {

// One ticket covers an entire operation, including retries and lane waits.
// Example: ticket 0 stays cancelled after cancel(), while ticket 1 may run.
class Cancellation
{
  public:
   using Ticket = std::uint64_t;

   Ticket ticket () const noexcept { return epoch_.load (); }
   const std::atomic<Ticket>& epoch () const noexcept { return epoch_; }
   bool cancelled (Ticket value) const noexcept { return ticket () != value; }

   // Wake every waiter and invalidate existing tickets, without stopping new work.
   void cancel () noexcept
   {
      {
         std::lock_guard guard { lock_ };
         epoch_.fetch_add (1);
      }
      ready_.notify_all ();
   }

   // Returns false if cancelled before or during the delay. A fresh zero-delay
   // ticket returns true; a cancelled ticket returns false even with zero delay.
   bool wait (Ticket value, std::chrono::milliseconds delay)
   {
      std::unique_lock guard { lock_ };
      return !ready_.wait_for (guard, delay, [this, value] { return cancelled (value); });
   }

  private:
   std::atomic<Ticket> epoch_ { 0 };
   std::mutex lock_;
   std::condition_variable ready_;
};

}

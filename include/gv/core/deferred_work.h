#pragma once

#include <gv/core/logger.h>

#include <condition_variable>
#include <deque>
#include <functional>
#include <mutex>
#include <thread>

namespace gv::core {

// Bounded, optional work. Destruction drops queued tasks and joins the active
// task, so borrowed dependencies must outlive this object.
class DeferredWork
{
  public:
   explicit DeferredWork (std::size_t capacity = 8)
       : capacity_ (capacity), worker_ ([this] { run (); })
   {
   }
   ~DeferredWork () { stop (); }

   // Returns false when full or stopped. With capacity 1 and a busy worker,
   // one queued task is accepted and the next is dropped without blocking.
   bool submit (std::function<void ()> task)
   {
      std::lock_guard guard { lock_ };
      if (stopping_ || queue_.size () >= capacity_) {
         return false;
      }
      queue_.push_back (std::move (task));
      ready_.notify_one ();
      return true;
   }

   // Stop accepting work, discard pending tasks, and wait for the active task.
   void stop ()
   {
      {
         std::lock_guard guard { lock_ };
         stopping_ = true;
         queue_.clear ();
      }
      ready_.notify_all ();
      if (worker_.joinable ()) {
         worker_.join ();
      }
   }

  private:
   void run ()
   {
      for (;;) {
         std::function<void ()> task;
         {
            std::unique_lock guard { lock_ };
            ready_.wait (guard, [this] { return stopping_ || !queue_.empty (); });
            if (stopping_) {
               return;
            }
            task = std::move (queue_.front ());
            queue_.pop_front ();
         }
         try {
            task ();
         } catch (const std::exception& error) {
            Logger::warn ("deferred work failed: {}", error.what ());
         }
      }
   }

   std::size_t capacity_;
   std::mutex lock_;
   std::condition_variable ready_;
   std::deque<std::function<void ()>> queue_;
   bool stopping_ = false;
   std::thread worker_;
};

}

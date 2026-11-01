#include <winsock2.h>
#include <ws2tcpip.h>
#include <gv/core/http.h>
#include <gtest/gtest.h>

#include <array>
#include <atomic>
#include <chrono>
#include <future>
#include <thread>

#pragma comment(lib, "Ws2_32.lib")

namespace {

// Leave request one unanswered and serve request two with HTTP 200, body OK.
class SilentPeer
{
  public:
   SilentPeer ()
   {
      WSADATA data {};
      WSAStartup (MAKEWORD (2, 2), &data);
      listener = socket (AF_INET, SOCK_STREAM, IPPROTO_TCP);
      sockaddr_in address {};
      address.sin_family = AF_INET;
      address.sin_addr.s_addr = htonl (INADDR_LOOPBACK);
      bind (listener, reinterpret_cast<sockaddr*> (&address), sizeof (address));
      int size = sizeof (address);
      getsockname (listener, reinterpret_cast<sockaddr*> (&address), &size);
      port = ntohs (address.sin_port);
      listen (listener, 2);
      thread = std::thread { [this] { serve (); } };
   }

   ~SilentPeer ()
   {
      stop = true;
      thread.join ();
      closesocket (listener);
      WSACleanup ();
   }

   // Return the ephemeral loopback listener URL, e.g. http://127.0.0.1:42000/.
   std::string url () const { return "http://127.0.0.1:" + std::to_string (port) + "/"; }

   std::promise<void> received;

  private:
   // Keep the silent socket open while accepting and answering the next.
   void serve ()
   {
      std::vector<SOCKET> clients;
      while (!stop) {
         fd_set reads;
         FD_ZERO (&reads);
         FD_SET (listener, &reads);
         timeval timeout { 0, 20000 };
         if (select (0, &reads, nullptr, nullptr, &timeout) <= 0) {
            continue;
         }
         const SOCKET client = accept (listener, nullptr, nullptr);
         if (client == INVALID_SOCKET) {
            continue;
         }
         clients.push_back (client);
         DWORD receive_timeout = 1000;
         setsockopt (client, SOL_SOCKET, SO_RCVTIMEO,
                     reinterpret_cast<const char*> (&receive_timeout), sizeof (receive_timeout));
         std::array<char, 4096> request {};
         if (recv (client, request.data (), static_cast<int> (request.size ()), 0) <= 0) {
            continue;
         }
         if (clients.size () == 1) {
            received.set_value ();
         } else {
            constexpr char response[] =
               "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK";
            send (client, response, sizeof (response) - 1, 0);
         }
      }
      for (const auto client : clients) {
         closesocket (client);
      }
   }

   SOCKET listener = INVALID_SOCKET;
   unsigned short port = 0;
   std::atomic<bool> stop = false;
   std::thread thread;
};

TEST (HttpCancellation, SilentServerIsCancelledPromptlyAndLaneCanBeReused)
{
   gv::core::http::Global curl;
   SilentPeer server;
   const auto url = server.url ();
   CURL* easy = curl_easy_init ();
   CURLM* multi = curl_multi_init ();
   ASSERT_NE (easy, nullptr);
   ASSERT_NE (multi, nullptr);
   curl_easy_setopt (easy, CURLOPT_URL, url.c_str ());
   curl_easy_setopt (easy, CURLOPT_PROXY, "");
   curl_easy_setopt (easy, CURLOPT_TIMEOUT_MS, 3000L);
   curl_easy_setopt (
      easy, CURLOPT_WRITEFUNCTION,
      +[] (char*, std::size_t size, std::size_t count, void*) { return size * count; });
   std::atomic<std::uint64_t> epoch { 0 };
   auto transfer = std::async (std::launch::async, [&] {
      return gv::core::http::perform_interruptible (multi, easy, epoch, 0);
   });
   EXPECT_EQ (server.received.get_future ().wait_for (std::chrono::seconds { 2 }),
              std::future_status::ready);
   const auto cancelled_at = std::chrono::steady_clock::now ();
   ++epoch;
   EXPECT_EQ (transfer.get (), CURLE_ABORTED_BY_CALLBACK);
   const auto elapsed = std::chrono::steady_clock::now () - cancelled_at;
   EXPECT_LT (elapsed, std::chrono::milliseconds { 200 });
   RecordProperty (
      "cancellation_ms",
      static_cast<int> (std::chrono::duration_cast<std::chrono::milliseconds> (elapsed).count ()));

   EXPECT_EQ (gv::core::http::perform_interruptible (multi, easy, epoch, 0),
              CURLE_ABORTED_BY_CALLBACK);
   EXPECT_EQ (gv::core::http::perform_interruptible (multi, easy, epoch, 1), CURLE_OK);
   long status = 0;
   curl_easy_getinfo (easy, CURLINFO_RESPONSE_CODE, &status);
   EXPECT_EQ (status, 200);
   curl_easy_cleanup (easy);
   curl_multi_cleanup (multi);
}

}

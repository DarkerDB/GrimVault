#include <gv/core/api_contract.h>
#include <gv/core/env_resolver.h>
#include <gv/core/environment.h>
#include <gv/core/http.h>
#include <gv/core/logger.h>

#include <chrono>
#include <cstddef>
#include <limits>
#include <string_view>

namespace gv::core::http {

CURLcode perform_interruptible (CURLM* multi, CURL* easy, const std::atomic<std::uint64_t>& epoch,
                                std::uint64_t ticket)
{
   if (epoch.load () != ticket) {
      return CURLE_ABORTED_BY_CALLBACK;
   }
   if (!multi || !easy || curl_multi_add_handle (multi, easy) != CURLM_OK) {
      return CURLE_FAILED_INIT;
   }

   CURLcode result = CURLE_RECV_ERROR;
   for (;;) {
      if (epoch.load () != ticket) {
         result = CURLE_ABORTED_BY_CALLBACK;
         break;
      }

      int running = 0;
      if (curl_multi_perform (multi, &running) != CURLM_OK) {
         break;
      }
      int remaining = 0;
      bool done = false;
      while (auto* message = curl_multi_info_read (multi, &remaining)) {
         if (message->msg == CURLMSG_DONE && message->easy_handle == easy) {
            result = message->data.result;
            done = true;
         }
      }
      if (done || running == 0) {
         break;
      }
      if (curl_multi_poll (multi, nullptr, 0, 20, nullptr) != CURLM_OK) {
         break;
      }
   }

   curl_multi_remove_handle (multi, easy);
   if (epoch.load () != ticket) {
      return CURLE_ABORTED_BY_CALLBACK;
   }
   return result;
}

namespace {

struct WriteState {
   std::string* body = nullptr;
   std::size_t limit = 0;
   bool exceeded = false;
};

std::size_t write_cb (char* ptr, std::size_t size, std::size_t nmemb, void* user)
{
   if (size != 0 && nmemb > std::numeric_limits<std::size_t>::max () / size) return 0;

   const std::size_t n = size * nmemb;
   auto* state = static_cast<WriteState*> (user);
   if (!state || !state->body || state->body->size () > state->limit ||
       n > state->limit - state->body->size ()) {
      if (state) state->exceeded = true;
      return 0;
   }
   state->body->append (ptr, n);
   return n;
}

struct CancelState {
   const std::atomic<std::uint64_t>* epoch = nullptr;
   std::uint64_t request_epoch = 0;
};

int progress_cb (void* user, curl_off_t, curl_off_t, curl_off_t, curl_off_t)
{
   const auto* state = static_cast<const CancelState*> (user);
   return state && state->epoch->load (std::memory_order_relaxed) != state->request_epoch;
}

std::string log_url (std::string_view url)
{
   return std::string { url.substr (0, url.find_first_of ("?#")) };
}

}  // namespace

Global::Global () : initialized_ (curl_global_init (CURL_GLOBAL_DEFAULT) == CURLE_OK) {}

Global::~Global ()
{
   if (initialized_) curl_global_cleanup ();
}

void apply_tls (CURL* curl, const std::string& ca_bundle)
{
   const auto insecure = environment::get ("GRIMVAULT_INSECURE_DEV_TLS");
   const bool explicitly_insecure =
      active_env ().name == "dev" && !insecure.empty () && insecure != "0";
   const bool strict_tls = !explicitly_insecure;

   curl_easy_setopt (curl, CURLOPT_SSL_VERIFYPEER, strict_tls ? 1L : 0L);
   curl_easy_setopt (curl, CURLOPT_SSL_VERIFYHOST, strict_tls ? 2L : 0L);
#ifdef _WIN32
   // The vcpkg build uses OpenSSL, whose bundled roots do not include the
   // locally installed mkcert issuer trusted by Windows and the browser.
   // Merge the Windows certificate store so dev certificates and managed
   // enterprise roots work without weakening verification.
   curl_easy_setopt (curl, CURLOPT_SSL_OPTIONS,
                     CURLSSLOPT_NATIVE_CA | CURLSSLOPT_REVOKE_BEST_EFFORT);
#endif

   if (!ca_bundle.empty ()) {
      curl_easy_setopt (curl, CURLOPT_CAINFO, ca_bundle.c_str ());
   }
}

void apply_transport (CURL* curl, const Transport& transport)
{
   curl_easy_setopt (curl, CURLOPT_TIMEOUT_MS, static_cast<long> (transport.timeout.count ()));
   curl_easy_setopt (curl, CURLOPT_CONNECTTIMEOUT_MS,
                     static_cast<long> (transport.connect_timeout.count ()));
   curl_easy_setopt (curl, CURLOPT_FOLLOWLOCATION, transport.follow_redirects ? 1L : 0L);
   curl_easy_setopt (curl, CURLOPT_NOSIGNAL, 1L);
   curl_easy_setopt (curl, CURLOPT_TCP_KEEPALIVE, transport.keep_alive ? 1L : 0L);
   curl_easy_setopt (curl, CURLOPT_ACCEPT_ENCODING, "");
   curl_easy_setopt (curl, CURLOPT_HTTP_VERSION, CURL_HTTP_VERSION_2TLS);
#if LIBCURL_VERSION_NUM >= 0x075500
   curl_easy_setopt (curl, CURLOPT_PROTOCOLS_STR, transport.protocols.c_str ());
   curl_easy_setopt (curl, CURLOPT_REDIR_PROTOCOLS_STR, transport.protocols.c_str ());
#else
   const long protocols =
      transport.protocols == "https" ? CURLPROTO_HTTPS : CURLPROTO_HTTP | CURLPROTO_HTTPS;
   curl_easy_setopt (curl, CURLOPT_PROTOCOLS, protocols);
   curl_easy_setopt (curl, CURLOPT_REDIR_PROTOCOLS, protocols);
#endif
   apply_tls (curl, transport.ca_bundle);
}

Result<Response> perform (const Request& req)
{
   CURL* curl = curl_easy_init ();

   if (!curl) {
      return fail (Error::make (ErrorKind::ExternalApi, "http: curl_easy_init failed"));
   }

   curl_slist* headers = nullptr;

   headers = curl_slist_append (headers, std::string { api_contract::header_line }.c_str ());

   for (const auto& h : req.headers) {
      const auto line = h.name + ": " + h.value;
      headers = curl_slist_append (headers, line.c_str ());
   }

   if (!req.body.empty () && !req.content_type.empty ()) {
      const auto line = std::string { "Content-Type: " } + req.content_type;
      headers = curl_slist_append (headers, line.c_str ());
   }

   headers = curl_slist_append (headers, "Accept: application/json");

   Response res;
   WriteState write_state { &res.body, req.max_response_bytes, false };
   char err_buf[CURL_ERROR_SIZE] { 0 };

   curl_easy_setopt (curl, CURLOPT_ERRORBUFFER, err_buf);
   curl_easy_setopt (curl, CURLOPT_URL, req.url.c_str ());
   curl_easy_setopt (curl, CURLOPT_HTTPHEADER, headers);
   curl_easy_setopt (curl, CURLOPT_WRITEFUNCTION, &write_cb);
   curl_easy_setopt (curl, CURLOPT_WRITEDATA, &write_state);
   apply_transport (curl, {
                             .ca_bundle = req.ca_bundle,
                             .protocols = req.protocols,
                             .timeout = req.timeout,
                             .follow_redirects = req.follow_redirects,
                          });

   CancelState cancel_state;
   if (req.cancel_epoch) {
      cancel_state = { req.cancel_epoch, req.cancel_epoch_at };
      curl_easy_setopt (curl, CURLOPT_NOPROGRESS, 0L);
      curl_easy_setopt (curl, CURLOPT_XFERINFOFUNCTION, &progress_cb);
      curl_easy_setopt (curl, CURLOPT_XFERINFODATA, &cancel_state);
   }

   if (!req.body.empty ()) {
      curl_easy_setopt (curl, CURLOPT_POSTFIELDS, req.body.data ());
      curl_easy_setopt (curl, CURLOPT_POSTFIELDSIZE, static_cast<long> (req.body.size ()));
   }
   if (req.method == "POST") {
      curl_easy_setopt (curl, CURLOPT_POST, 1L);
   } else if (req.method != "GET") {
      curl_easy_setopt (curl, CURLOPT_CUSTOMREQUEST, req.method.c_str ());
   }

   const auto t0 = std::chrono::steady_clock::now ();
   const CURLcode rc = curl_easy_perform (curl);
   curl_easy_getinfo (curl, CURLINFO_RESPONSE_CODE, &res.status);
   res.elapsed = std::chrono::duration_cast<std::chrono::milliseconds> (
      std::chrono::steady_clock::now () - t0);

   curl_slist_free_all (headers);
   curl_easy_cleanup (curl);

   if (rc != CURLE_OK) {
      if (rc == CURLE_ABORTED_BY_CALLBACK) {
         return fail (Error::make (ErrorKind::ExternalApi, "http: request cancelled"));
      }
      if (rc == CURLE_WRITE_ERROR && write_state.exceeded) {
         return fail (Error::make (ErrorKind::ExternalApi, "http: response exceeded {} bytes",
                                   req.max_response_bytes));
      }
      // err_buf carries the schannel/openssl-specific reason; fall back
      // to the generic per-code message when libcurl didn't populate it.
      const std::string detail = err_buf[0] ? err_buf : curl_easy_strerror (rc);
      log::api.event ("http.error", {
                                       { "method", req.method },
                                       { "url", log_url (req.url) },
                                       { "curl_err", curl_easy_strerror (rc) },
                                       { "detail", detail },
                                    });
      return fail (Error::make (ErrorKind::ExternalApi, "http: curl failed (code {}): {}",
                                static_cast<int> (rc), detail));
   }

   log::api.event ("http.request", {
                                      { "method", req.method },
                                      { "url", log_url (req.url) },
                                      { "status", std::to_string (res.status) },
                                      { "ms", std::to_string (res.elapsed.count ()) },
                                   });
   return res;
}

}  // namespace gv::core::http

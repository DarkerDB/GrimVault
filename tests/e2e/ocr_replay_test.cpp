#include <gv/core/environment.h>
#include <gv/ocr/language.h>
#include <gv/ocr/paddle_recognizer.h>
#include <gv/ocr/preprocessor.h>

#include <gtest/gtest.h>
#include <nlohmann/json.hpp>
#include <opencv2/imgcodecs.hpp>
#include <opencv2/imgproc.hpp>

#include <algorithm>
#include <array>
#include <cctype>
#include <memory>
#include <string>
#include <vector>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <map>

namespace {

// Whitespace is presentation; signs, decimal points, digits and letters are
// semantic. Example: "Move Speed -12" compares equal to "MoveSpeed-12".
std::string semantic_text (std::string text)
{
   std::erase_if (text, [] (unsigned char value) { return std::isspace (value); });
   return text;
}

// Replay independently labelled crops through the shipping recognizer. Missing
// images/models, empty manifests and wrong predictions fail instead of skipping.
void replay (const std::filesystem::path& manifest)
{
   namespace fs = std::filesystem;
   std::ifstream file { manifest };
   ASSERT_TRUE (file.good ()) << manifest.string ();
   nlohmann::json data;
   file >> data;
   ASSERT_EQ (data.at ("schema"), 1);
   ASSERT_FALSE (data.at ("cases").empty ());
   std::map<gv::ocr::LanguageFamily, std::unique_ptr<gv::ocr::PaddleRecognizer>> models;
   std::vector<double> elapsed;
   for (const auto& sample : data.at ("cases")) {
      SCOPED_TRACE (sample.at ("id").get<std::string> ());
      const auto family = gv::ocr::family_of (sample.at ("locale").get<std::string> ());
      auto& model = models[family];
      if (!model) {
         model = std::make_unique<gv::ocr::PaddleRecognizer> ();
         model->set_family (family);
         const auto root = fs::path { GRIMVAULT_TEST_MODELS_DIR } / "paddle" /
                           std::string { gv::ocr::family_dir (family) };
         const auto initialized = model->initialize (root / gv::ocr::model_files::rec_tooltip_body,
                                                     root / gv::ocr::model_files::rec_tooltip_dict);
         ASSERT_TRUE (initialized.has_value ()) << initialized.error ().message;
      }
      const auto path = manifest.parent_path () / sample.at ("image").get<std::string> ();
      const auto image = cv::imread (path.string (), cv::IMREAD_UNCHANGED);
      ASSERT_FALSE (image.empty ()) << path.string ();
      const auto box = sample.at ("rect").get<std::array<int, 4>> ();
      const cv::Rect rect { box[0], box[1], box[2], box[3] };
      ASSERT_EQ (rect & cv::Rect (0, 0, image.cols, image.rows), rect);
      const bool title = sample.value ("title", false);
      const auto warmup = model->read (image (rect), title);
      ASSERT_TRUE (warmup.has_value ());
      for (const auto scale : sample.at ("scales").get<std::vector<double>> ()) {
         SCOPED_TRACE (scale);
         cv::Mat line;
         cv::resize (image (rect), line, {}, scale, scale, cv::INTER_LINEAR);
         const auto bands = gv::ocr::preprocess::line_bands (line);
         ASSERT_EQ (bands.size (), 1u);
         line = gv::ocr::preprocess::trim_cols (line (bands.front (), cv::Range::all ()));
         const auto started = std::chrono::steady_clock::now ();
         const auto result = model->read (line, title);
         const auto ms =
            std::chrono::duration<double, std::milli> (std::chrono::steady_clock::now () - started)
               .count ();
         ASSERT_TRUE (result.has_value ()) << result.error ().message;
         EXPECT_EQ (semantic_text (result->text), semantic_text (sample.at ("expected")))
            << "prediction=" << result->text;
         EXPECT_LT (ms, data.at ("max_warm_line_ms").get<double> ());
         elapsed.push_back (ms);
      }
   }
   ASSERT_FALSE (elapsed.empty ());
   std::sort (elapsed.begin (), elapsed.end ());
   const auto p95 = elapsed[std::min (elapsed.size () - 1, elapsed.size () * 95 / 100)];
   ::testing::Test::RecordProperty ("replay_cases", static_cast<int> (elapsed.size ()));
   ::testing::Test::RecordProperty ("warm_line_p95_ms", std::to_string (p95));
}

TEST (OcrReplay, RequiredPublicCorpusPreservesEveryRoll)
{
   replay (std::filesystem::path { GRIMVAULT_TEST_SOURCE_DIR } / "tests/fixtures/replay.json");
   const auto additional = gv::core::environment::get ("GRIMVAULT_OCR_REPLAY_MANIFEST");
   if (!additional.empty ()) {
      replay (additional);
   }
}

}

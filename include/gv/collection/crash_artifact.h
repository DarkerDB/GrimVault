#pragma once

#include <cstddef>
#include <filesystem>
#include <string_view>

namespace gv::api {
struct CollectionSample;
}

namespace gv::collection {

class Collector;

void prune_crash_artifacts (const std::filesystem::path& directory);

std::size_t submit_pending_crashes (Collector& collector, const std::filesystem::path& directory,
                                    std::string_view install_id, std::string_view environment);

void mark_crash_delivered (const api::CollectionSample& sample);

}

#include "core/AudioFiltering.hpp"
#include "core/Types.hpp"
#include <algorithm>
#include <cctype>

namespace multiaudio {

std::string AudioFiltering::ToLowerAscii(const std::string& s) {
    std::string out = s;
    std::transform(out.begin(), out.end(), out.begin(), [](unsigned char c) {
        return static_cast<char>(std::tolower(c));
    });
    return out;
}

bool AudioFiltering::IsVirtualSink(const std::string& sinkName, const std::string& description) {
    std::string n = ToLowerAscii(sinkName);
    std::string d = ToLowerAscii(description);
    return n.find(VIRTUAL_SINK_NAME) != std::string::npos
        || n.find("multicaster") != std::string::npos
        || d.find("multicaster") != std::string::npos
        || n.find("multiaudio") != std::string::npos
        || d.find("multiaudio") != std::string::npos;
}

bool AudioFiltering::ShouldExcludeSink(const std::string& sinkName, const std::string& description) {
    if (sinkName.empty()) return true;
    if (IsVirtualSink(sinkName, description)) return true;

    std::string n = ToLowerAscii(sinkName);
    std::string d = ToLowerAscii(description);

    // Exclude dummy / null / monitor sinks that should not appear as hardware outputs
    if (n == "auto_null" || n.find(".monitor") != std::string::npos) return true;
    if (d.find("dummy output") != std::string::npos) return true;
    return false;
}

bool AudioFiltering::IsBluetoothSink(const std::string& sinkName, const std::string& description) {
    std::string n = ToLowerAscii(sinkName);
    std::string d = ToLowerAscii(description);

    auto has = [](const std::string& haystack, const char* needle) {
        return haystack.find(needle) != std::string::npos;
    };

    return has(n, "bluez") || has(n, "bluetooth") || has(n, "a2dp")
        || has(d, "bluetooth") || has(d, "headphones") || has(d, "headset")
        || has(d, "jbl") || has(d, "zeb") || has(d, "buds") || has(d, "airpods")
        || has(d, "sony wh") || has(d, "sony wf") || has(d, "bose");
}

} // namespace multiaudio

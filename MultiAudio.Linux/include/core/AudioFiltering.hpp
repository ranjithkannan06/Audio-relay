#pragma once

#include <string>

namespace multiaudio {

class AudioFiltering {
public:
    static bool ShouldExcludeSink(const std::string& sinkName, const std::string& description);
    static bool IsVirtualSink(const std::string& sinkName, const std::string& description);
    static bool IsBluetoothSink(const std::string& sinkName, const std::string& description);
    static std::string ToLowerAscii(const std::string& s);
};

} // namespace multiaudio

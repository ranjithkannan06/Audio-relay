#pragma once

#include "core/Types.hpp"
#include <mutex>
#include <string>

namespace multiaudio {

class SettingsStorage {
public:
    static std::string GetConfigFilePath();
    static AppSettings Load();
    static bool SaveImmediate(const AppSettings& settings);
    static bool SaveImmediateToPath(const AppSettings& settings, const std::string& path);
    static AppSettings LoadFromPath(const std::string& path);
};

} // namespace multiaudio

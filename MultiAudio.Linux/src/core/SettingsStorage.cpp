#include "core/SettingsStorage.hpp"
#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <fstream>
#include <sstream>
#include <sys/stat.h>

namespace multiaudio {

namespace {

std::string EscapeJson(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char c : s) {
        switch (c) {
            case '\"': out += "\\\""; break;
            case '\\': out += "\\\\"; break;
            case '\n': out += "\\n"; break;
            case '\r': out += "\\r"; break;
            case '\t': out += "\\t"; break;
            default: out += c; break;
        }
    }
    return out;
}

std::string UnescapeJson(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    for (size_t i = 0; i < s.size(); ++i) {
        if (s[i] == '\\' && i + 1 < s.size()) {
            char next = s[i + 1];
            if (next == 'n') { out += '\n'; ++i; continue; }
            if (next == 'r') { out += '\r'; ++i; continue; }
            if (next == 't') { out += '\t'; ++i; continue; }
            out += next;
            ++i;
            continue;
        }
        out += s[i];
    }
    return out;
}

bool EnsureDirectory(const std::string& dir) {
    struct stat st{};
    if (stat(dir.c_str(), &st) == 0) {
        return S_ISDIR(st.st_mode);
    }
    size_t pos = 0;
    std::string current;
    if (!dir.empty() && dir[0] == '/') {
        current = "/";
        pos = 1;
    }
    while (pos <= dir.size()) {
        size_t slash = dir.find('/', pos);
        std::string part = (slash == std::string::npos) ? dir.substr(pos) : dir.substr(pos, slash - pos);
        if (!part.empty()) {
            if (current.empty() || current.back() != '/') current += "/";
            current += part;
            mkdir(current.c_str(), 0755);
        }
        if (slash == std::string::npos) break;
        pos = slash + 1;
    }
    return stat(dir.c_str(), &st) == 0 && S_ISDIR(st.st_mode);
}

std::string Trim(const std::string& s) {
    size_t start = 0;
    while (start < s.size() && std::isspace(static_cast<unsigned char>(s[start]))) ++start;
    size_t end = s.size();
    while (end > start && std::isspace(static_cast<unsigned char>(s[end - 1]))) --end;
    return s.substr(start, end - start);
}

bool ExtractKeyValue(const std::string& line, std::string& key, std::string& value) {
    size_t q1 = line.find('\"');
    if (q1 == std::string::npos) return false;
    size_t q2 = q1 + 1;
    while (q2 < line.size()) {
        if (line[q2] == '\"' && line[q2 - 1] != '\\') break;
        ++q2;
    }
    if (q2 >= line.size()) return false;
    key = UnescapeJson(line.substr(q1 + 1, q2 - q1 - 1));

    size_t colon = line.find(':', q2 + 1);
    if (colon == std::string::npos) return false;
    value = Trim(line.substr(colon + 1));
    if (!value.empty() && value.back() == ',') {
        value = Trim(value.substr(0, value.size() - 1));
    }
    return true;
}

std::string StripQuotes(const std::string& v) {
    if (v.size() >= 2 && v.front() == '\"' && v.back() == '\"') {
        return UnescapeJson(v.substr(1, v.size() - 2));
    }
    return v;
}

} // namespace

std::string SettingsStorage::GetConfigFilePath() {
    const char* xdg = std::getenv("XDG_CONFIG_HOME");
    std::string baseDir;
    if (xdg && xdg[0] != '\0') {
        baseDir = xdg;
    } else {
        const char* home = std::getenv("HOME");
        baseDir = (home && home[0] != '\0') ? std::string(home) + "/.config" : "/tmp";
    }
    return baseDir + "/MultiAudio/settings.json";
}

AppSettings SettingsStorage::Load() {
    return LoadFromPath(GetConfigFilePath());
}

bool SettingsStorage::SaveImmediate(const AppSettings& settings) {
    return SaveImmediateToPath(settings, GetConfigFilePath());
}

AppSettings SettingsStorage::LoadFromPath(const std::string& path) {
    AppSettings s;
    std::ifstream in(path);
    if (!in.is_open()) return s;

    std::string line;
    bool inDevices = false;
    std::string currentDevId;
    SavedDeviceSettings currentDev;
    bool inDeviceEntry = false;

    while (std::getline(in, line)) {
        std::string t = Trim(line);
        if (t.empty()) continue;

        if (!inDevices && t.find("\"devices\"") != std::string::npos && t.find('{') != std::string::npos) {
            inDevices = true;
            continue;
        }

        if (inDevices) {
            if (!inDeviceEntry && t.front() == '}') {
                inDevices = false;
                continue;
            }
            if (inDeviceEntry && (t == "}" || t == "},")) {
                if (!currentDevId.empty()) {
                    currentDev.deviceId = currentDevId;
                    s.devices[currentDevId] = currentDev;
                }
                inDeviceEntry = false;
                currentDevId.clear();
                continue;
            }
            std::string key, val;
            if (ExtractKeyValue(t, key, val)) {
                if (!inDeviceEntry && val.find('{') == 0) {
                    inDeviceEntry = true;
                    currentDevId = key;
                    currentDev = SavedDeviceSettings{};
                    currentDev.deviceId = key;
                } else if (inDeviceEntry) {
                    if (key == "deviceName") currentDev.deviceName = StripQuotes(val);
                    else if (key == "volume") {
                        try { currentDev.volume = std::clamp(std::stof(val), 0.0f, 1.0f); } catch (...) {}
                    } else if (key == "muted") currentDev.muted = (val == "true");
                    else if (key == "delayMs") {
                        try { currentDev.delayMs = std::clamp(std::stod(val), 0.0, 500.0); } catch (...) {}
                    } else if (key == "enabled") currentDev.enabled = (val == "true");
                }
            }
            continue;
        }

        std::string key, val;
        if (ExtractKeyValue(t, key, val)) {
            if (key == "masterVolume") {
                try { s.masterVolume = std::clamp(std::stof(val), 0.0f, 1.0f); } catch (...) {}
            } else if (key == "masterMuted") s.masterMuted = (val == "true");
            else if (key == "autoAddNewDevices") s.autoAddNewDevices = (val == "true");
            else if (key == "keepMultiCasterAsDefault") s.keepMultiCasterAsDefault = (val == "true");
            else if (key == "restorePreviousOutputOnExit") s.restorePreviousOutputOnExit = (val == "true");
            else if (key == "previousDefaultSink") s.previousDefaultSink = StripQuotes(val);
            else if (key == "profile") {
                try {
                    int p = std::stoi(val);
                    if (p >= 0 && p <= 3) s.profile = static_cast<BufferProfile>(p);
                } catch (...) {}
            }
        }
    }

    return s;
}

bool SettingsStorage::SaveImmediateToPath(const AppSettings& settings, const std::string& path) {
    size_t slash = path.find_last_of('/');
    if (slash != std::string::npos) {
        EnsureDirectory(path.substr(0, slash));
    }

    std::string tmpPath = path + ".tmp";
    std::ofstream out(tmpPath, std::ios::trunc);
    if (!out.is_open()) return false;

    out << "{\n";
    out << "  \"masterVolume\": " << settings.masterVolume << ",\n";
    out << "  \"masterMuted\": " << (settings.masterMuted ? "true" : "false") << ",\n";
    out << "  \"autoAddNewDevices\": " << (settings.autoAddNewDevices ? "true" : "false") << ",\n";
    out << "  \"keepMultiCasterAsDefault\": " << (settings.keepMultiCasterAsDefault ? "true" : "false") << ",\n";
    out << "  \"restorePreviousOutputOnExit\": " << (settings.restorePreviousOutputOnExit ? "true" : "false") << ",\n";
    out << "  \"profile\": " << static_cast<int>(settings.profile) << ",\n";
    out << "  \"previousDefaultSink\": \"" << EscapeJson(settings.previousDefaultSink) << "\",\n";
    out << "  \"devices\": {\n";

    size_t idx = 0;
    for (const auto& [devId, entry] : settings.devices) {
        out << "    \"" << EscapeJson(devId) << "\": {\n";
        out << "      \"deviceName\": \"" << EscapeJson(entry.deviceName) << "\",\n";
        out << "      \"volume\": " << entry.volume << ",\n";
        out << "      \"muted\": " << (entry.muted ? "true" : "false") << ",\n";
        out << "      \"delayMs\": " << entry.delayMs << ",\n";
        out << "      \"enabled\": " << (entry.enabled ? "true" : "false") << "\n";
        out << "    }" << (++idx < settings.devices.size() ? "," : "") << "\n";
    }
    out << "  }\n";
    out << "}\n";
    out.close();

    return std::rename(tmpPath.c_str(), path.c_str()) == 0;
}

} // namespace multiaudio

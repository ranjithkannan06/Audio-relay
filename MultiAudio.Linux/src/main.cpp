#include "core/PulseAudioEngine.hpp"
#include "ui/MainWindow.hpp"

#include <QApplication>
#include <QSocketNotifier>
#include <csignal>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <memory>
#include <string>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

namespace {

volatile std::sig_atomic_t g_quitRequested = 0;

void OnPosixSignal(int) {
    g_quitRequested = 1;
}

std::string GetInstanceSocketPath() {
    const char* runtime = std::getenv("XDG_RUNTIME_DIR");
    std::string dir = (runtime && runtime[0] != '\0') ? runtime : "/tmp";
    return dir + "/multiaudio_" + std::to_string(static_cast<unsigned long>(getuid())) + ".sock";
}

bool TryNotifyExistingInstance(const std::string& sockPath) {
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) return false;

    sockaddr_un addr{};
    addr.sun_family = AF_UNIX;
    if (sockPath.size() >= sizeof(addr.sun_path)) {
        close(fd);
        return false;
    }
    std::strncpy(addr.sun_path, sockPath.c_str(), sizeof(addr.sun_path) - 1);

    if (connect(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == 0) {
        // The listener raises the window on accept and closes immediately.
        // Writing a payload here races that close and can cause SIGPIPE.
        close(fd);
        return true;
    }
    close(fd);
    return false;
}

int CreateSingleInstanceServer(const std::string& sockPath) {
    unlink(sockPath.c_str());
    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) return -1;

    sockaddr_un addr{};
    addr.sun_family = AF_UNIX;
    if (sockPath.size() >= sizeof(addr.sun_path)) {
        close(fd);
        return -1;
    }
    std::strncpy(addr.sun_path, sockPath.c_str(), sizeof(addr.sun_path) - 1);

    if (bind(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0 || listen(fd, 4) != 0) {
        close(fd);
        return -1;
    }
    return fd;
}

void PrintUsage() {
    std::cout << "MultiAudio for Linux (PulseAudio / PipeWire Multi-Device Audio Router)\n"
              << "Usage: MultiAudio [options]\n\n"
              << "Options:\n"
              << "  --minimized         Start hidden in system tray\n"
              << "  --headless          Run audio routing daemon in terminal without GUI\n"
              << "  --check-driver      Exit 0 if MultiCaster virtual sink is present, else 1\n"
              << "  --install-driver    Load MultiCaster virtual sink and set as default\n"
              << "  --restore-default   Restore previous default sink\n"
              << "  --list-devices      List active Bluetooth output sinks\n"
              << "  --version           Print version and exit\n"
              << "  --help              Show this help\n";
}

} // namespace

int main(int argc, char* argv[]) {
    bool startMinimized = false;
    bool headless = false;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--help" || arg == "-h") {
            PrintUsage();
            return 0;
        }
        if (arg == "--version" || arg == "-v") {
            std::cout << "MultiAudio Linux 1.0.0\n";
            return 0;
        }
        if (arg == "--check-driver") {
            return multiaudio::PulseAudioEngine::CheckVirtualSinkCli() ? 0 : 1;
        }
        if (arg == "--install-driver") {
            return multiaudio::PulseAudioEngine::InstallVirtualSinkCli();
        }
        if (arg == "--restore-default") {
            return multiaudio::PulseAudioEngine::RestoreDefaultCli() ? 0 : 1;
        }
        if (arg == "--list-devices") {
            multiaudio::PulseAudioEngine eng;
            if (!eng.Start()) {
                std::cerr << "Error: " << eng.LastError() << "\n";
                return 1;
            }
            auto devs = eng.GetDevices();
            std::cout << "Active Linux Audio Sinks (" << devs.size() << "):\n";
            for (const auto& d : devs) {
                std::cout << "  - " << d.name << " [" << d.id << "] (" << d.sampleRate << " Hz"
                          << (d.isBluetooth ? ", Bluetooth" : ", Wired") << ")\n";
            }
            eng.Stop(false);
            return 0;
        }
        if (arg == "--minimized") {
            startMinimized = true;
        }
        if (arg == "--headless") {
            headless = true;
        }
    }

    if (headless) {
        std::signal(SIGINT, OnPosixSignal);
        std::signal(SIGTERM, OnPosixSignal);
        multiaudio::PulseAudioEngine engine;
        if (!engine.Start()) {
            std::cerr << "Failed to connect to PulseAudio/PipeWire: " << engine.LastError() << "\n";
            return 1;
        }
        if (!engine.SetupVirtualSinkAndDefault()) {
            std::cerr << "Could not create or select the MultiCaster output. Check the audio server's module permissions.\n";
            engine.Stop(false);
            return 1;
        }
        std::cout << "MultiAudio headless daemon running (Ctrl+C to stop cleanly)...\n";
        while (!g_quitRequested) {
            sleep(1);
        }
        engine.Stop();
        return 0;
    }

    if (qEnvironmentVariableIsEmpty("DISPLAY") && qEnvironmentVariableIsEmpty("WAYLAND_DISPLAY")
        && qEnvironmentVariableIsEmpty("QT_QPA_PLATFORM") && !qEnvironmentVariableIsSet("WAYLAND_SOCKET")) {
        std::cerr << "No desktop display detected. Run MultiAudio --headless or --help.\n";
        return 1;
    }

    // Single-instance check for GUI mode
    std::string sockPath = GetInstanceSocketPath();
    if (TryNotifyExistingInstance(sockPath)) {
        return 0;
    }
    int listenFd = CreateSingleInstanceServer(sockPath);

    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    app.setApplicationName("MultiAudio");

    auto engine = std::make_shared<multiaudio::PulseAudioEngine>();

    // Do not redirect desktop sound before the user chooses Set up.

    multiaudio::MainWindow win(engine);
    engine->Start();

    std::unique_ptr<QSocketNotifier> ipcNotifier;
    if (listenFd >= 0) {
        ipcNotifier = std::make_unique<QSocketNotifier>(listenFd, QSocketNotifier::Read);
        QObject::connect(ipcNotifier.get(), &QSocketNotifier::activated, &win, [&]() {
            int client = accept(listenFd, nullptr, nullptr);
            if (client >= 0) {
                close(client);
                win.ShowAndFocus();
            }
        });
    }

    if (!startMinimized || !QSystemTrayIcon::isSystemTrayAvailable()) {
        win.ShowAndFocus();
    }

    int rc = app.exec();
    ipcNotifier.reset();
    if (listenFd >= 0) {
        close(listenFd);
        unlink(sockPath.c_str());
    }
    engine->Stop();
    return rc;
}

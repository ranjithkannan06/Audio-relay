#import <CoreAudio/CoreAudio.h>
#import <Foundation/Foundation.h>
#include "../Dashboard/MixerServer.hpp"
#include <QApplication>
#include <QCheckBox>
#include <QLabel>
#include <QMenu>
#include <QMessageBox>
#include <QPushButton>
#include <QScrollArea>
#include <QIcon>
#include <QSystemTrayIcon>
#include <QVBoxLayout>
#include <QWindow>

namespace {
constexpr auto systemId = kAudioObjectSystemObject;
constexpr auto output = kAudioDevicePropertyScopeOutput;
constexpr auto global = kAudioObjectPropertyScopeGlobal;
constexpr auto defaultKey = kAudioHardwarePropertyDefaultOutputDevice;

template<class T>
T property(AudioObjectID id, AudioObjectPropertySelector key) {
    AudioObjectPropertyAddress address{key, global, 0};
    T value{};
    UInt32 size = sizeof(value);
    if (AudioObjectGetPropertyData(id, &address, 0, nullptr, &size, &value)) return {};
    return value;
}

QString readString(AudioDeviceID id, AudioObjectPropertySelector key) {
    auto value = property<CFStringRef>(id, key);
    if (!value) return {};
    auto text = QString::fromCFString(value);
    CFRelease(value);
    return text;
}

bool setDefault(AudioDeviceID id) {
    AudioObjectPropertyAddress address{defaultKey, global, 0};
    return id && !AudioObjectSetPropertyData(systemId, &address, 0, nullptr, sizeof(id), &id);
}

struct Device {
    AudioDeviceID id = 0;
    QString name;
    bool operator==(const Device& other) const { return id == other.id && name == other.name; }
};
using Devices = QMap<QString, Device>;

bool connectedOutputs(Devices& result) {
    AudioObjectPropertyAddress devices{kAudioHardwarePropertyDevices, global, 0};
    UInt32 size = 0;
    if (AudioObjectGetPropertyDataSize(systemId, &devices, 0, nullptr, &size)) return false;
    QList<AudioDeviceID> ids(size / sizeof(AudioDeviceID));
    if (AudioObjectGetPropertyData(systemId, &devices, 0, nullptr, &size, ids.data())) return false;
    for (auto id : ids) {
        auto transport = property<UInt32>(id, kAudioDevicePropertyTransportType);
        if (transport != kAudioDeviceTransportTypeBluetooth && transport != kAudioDeviceTransportTypeBluetoothLE) continue;
        AudioObjectPropertyAddress streams{kAudioDevicePropertyStreams, output, 0};
        UInt32 bytes = 0;
        if (AudioObjectGetPropertyDataSize(id, &streams, 0, nullptr, &bytes) || !bytes) continue;
        auto uid = readString(id, kAudioDevicePropertyDeviceUID);
        if (!uid.isEmpty()) result.insert(uid, Device{id, readString(id, kAudioObjectPropertyName)});
    }
    return true;
}

// Keep ownership of the temporary multi-output device only while routing.
// A single selection can use the Bluetooth endpoint directly.
class Router {
    AudioDeviceID aggregate = 0, previous = 0, current = 0;
public:
    Devices devices;
    QStringList selected;
    QString status = "Choose a Bluetooth output.";
    ~Router() { stop(); }

    void stop() {
        if (current && property<AudioDeviceID>(systemId, defaultKey) == current)
            setDefault(previous);
        if (aggregate) AudioHardwareDestroyAggregateDevice(aggregate);
        current = aggregate = previous = 0;
        selected.clear();
        status = "Choose a Bluetooth output.";
    }

    bool route(QStringList selection) {
        if (selection.empty()) { stop(); return true; }
        const auto before = property<AudioDeviceID>(systemId, defaultKey);
        AudioDeviceID next = devices.value(selection.first()).id;
        AudioDeviceID created = 0;
        if (selection.size() > 1) {
            NSMutableArray* members = [NSMutableArray array];
            for (const auto& uid : selection) {
                [members addObject:@{
                    @kAudioSubDeviceUIDKey: uid.toNSString(),
                    @kAudioSubDeviceDriftCompensationKey: @(uid != selection.first())
                }];
            }
            NSDictionary* config = @{
                @kAudioAggregateDeviceNameKey: @"MultiAudio Bluetooth",
                @kAudioAggregateDeviceUIDKey: [[NSUUID UUID] UUIDString],
                @kAudioAggregateDeviceIsStackedKey: @YES,
                @kAudioAggregateDeviceIsPrivateKey: @NO,
                @kAudioAggregateDeviceSubDeviceListKey: members
            };
            if (AudioHardwareCreateAggregateDevice((__bridge CFDictionaryRef)config, &created)) return false;
            next = created;
        }
        if (!setDefault(next)) {
            if (created) AudioHardwareDestroyAggregateDevice(created);
            return false;
        }
        if (!current || before != current) previous = before;
        if (aggregate) AudioHardwareDestroyAggregateDevice(aggregate);
        aggregate = created;
        current = next;
        selected = selection;
        status = "Routing to " + QString::number(selected.size()) + " Bluetooth output(s).";
        return true;
    }

    bool refresh() {
        Devices latest;
        if (!connectedOutputs(latest)) return false;
        if (current && property<AudioDeviceID>(systemId, defaultKey) != current) {
            stop();
            devices = latest;
            return true;
        }
        if (latest == devices) return false;
        auto remaining = selected;
        bool changed = false;
        for (const auto& uid : selected) {
            if (!latest.contains(uid)) remaining.removeAll(uid);
            if (!(latest.value(uid) == devices.value(uid))) changed = true;
        }
        devices = latest;
        if (changed && !route(remaining)) { stop(); status = "Output disconnected. Select your speakers again."; }
        return true;
    }
};
}

int main(int argc, char** argv) {
    QApplication app(argc, argv);
    app.setQuitOnLastWindowClosed(false);
    app.setWindowIcon(QIcon(":/multiaudio.svg"));
    Router router;
    QWidget window;
    window.setWindowTitle("MultiAudio");
    window.resize(520, 540);
    window.setMinimumSize(320, 270);
    window.setStyleSheet("QWidget{background:#101318;color:#ecf2fa;font-size:15px}"
                         "QCheckBox,QPushButton{padding:15px;border-radius:10px;background:#1a1f27}"
                         "QCheckBox:checked,QPushButton:hover{color:#70e5c0;background:#1c3435}");
    auto* layout = new QVBoxLayout(&window);
    layout->setContentsMargins(22,22,22,22);
    auto* title = new QLabel("Bluetooth outputs");
    title->setStyleSheet("font-size:24px;font-weight:bold");
    layout->addWidget(title);
    auto* status = new QLabel;
    status->setWordWrap(true);
    layout->addWidget(status);
    auto* scroll = new QScrollArea;
    scroll->setWidgetResizable(true);
    scroll->setFrameShape(QFrame::NoFrame);
    layout->addWidget(scroll);
    auto* dashboard = new QPushButton("Open local dashboard");
    layout->addWidget(dashboard);
    auto* stop = new QPushButton("Stop routing");
    layout->addWidget(stop);

    auto toggle = [&](QString uid, bool enabled) {
        auto list = router.selected;
        list.removeAll(uid);
        if (enabled) list.append(uid);
        if (!router.route(list)) router.status = "Could not switch outputs. Check Audio MIDI Setup and try again.";
    };
    std::function<void()> render;
    render = [&] {
        status->setText(router.status);
        auto* body = new QWidget;
        auto* rows = new QVBoxLayout(body);
        if (router.devices.empty()) {
            auto* empty = new QLabel("Connect speakers or headphones in Bluetooth settings.");
            empty->setWordWrap(true);
            rows->addWidget(empty);
        }
        for (const auto& uid : router.devices.keys()) {
            auto* check = new QCheckBox(router.devices[uid].name);
            check->setChecked(router.selected.contains(uid));
            rows->addWidget(check);
            QObject::connect(check, &QCheckBox::clicked, &window, [&,uid](bool enabled) {
                toggle(uid, enabled);
                QTimer::singleShot(0, &window, render);
            });
        }
        rows->addStretch();
        scroll->setWidget(body);
    };
    MixerServer server(&window, [&](QJsonObject cmd) -> QJsonObject {
        if (!cmd.isEmpty()) {
            auto uid = cmd["id"].toString();
            if (!router.devices.contains(uid) || cmd["field"] != "enabled" || !cmd["value"].isBool()) return {};
            toggle(uid, cmd["value"].toBool());
            render();
        }
        QJsonArray devices;
        for (const auto& uid : router.devices.keys())
            devices.append(QJsonObject{{"id", uid}, {"name", router.devices[uid].name},
                                        {"enabled", router.selected.contains(uid)}});
        return {{"devices", devices}, {"status", router.status}};
    });
    QObject::connect(dashboard, &QPushButton::clicked, [&] {
        if (!server.openDashboard()) QMessageBox::warning(&window, "MultiAudio", "Could not open dashboard.");
    });
    QObject::connect(stop, &QPushButton::clicked, [&] { router.stop(); render(); });
    QMenu menu;
    menu.addAction("Open MultiAudio", &window, [&] { window.showNormal(); window.raise(); window.activateWindow(); });
    menu.addAction("Open dashboard", dashboard, &QPushButton::click);
    menu.addAction("Quit MultiAudio", &app, &QApplication::quit);
    QSystemTrayIcon tray(QIcon(":/multiaudio.svg"));
    tray.setToolTip("MultiAudio");
    tray.setContextMenu(&menu);
    tray.show();
    QTimer refresh;
    QObject::connect(&refresh, &QTimer::timeout, [&] { if (router.refresh()) render(); });
    refresh.start(2000);
    router.refresh();
    render();
    window.show();
    return app.exec();
}

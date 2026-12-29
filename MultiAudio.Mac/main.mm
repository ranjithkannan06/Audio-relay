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
#include <QSlider>
#include <QSettings>
#include <QSignalBlocker>
#include <cmath>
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
template<class T>
bool control(AudioDeviceID id, AudioObjectPropertySelector selector, T& value, bool write = false) {
    AudioObjectPropertyAddress address{selector, output, 0};
    Boolean writable = false;
    if (AudioObjectIsPropertySettable(id, &address, &writable) || !writable) return false;
    UInt32 size = sizeof(value);
    if (write) return AudioObjectSetPropertyData(id, &address, 0, nullptr, size, &value) == noErr;
    return AudioObjectGetPropertyData(id, &address, 0, nullptr, &size, &value) == noErr;
}

class Router {
    QSettings settings{"MultiAudio", "Bluetooth"};
    int delay(const QString& uid) const {
        return qBound(0, settings.value("delay/" + uid, 0).toInt(), 500);
    }
    int frames(const QString& uid) const {
        double rate = property<Float64>(devices.value(uid).id, kAudioDevicePropertyNominalSampleRate);
        return qRound(delay(uid) * rate / 1000.);
    }
    AudioDeviceID aggregate = 0, previous = 0, current = 0;
public:
    Devices devices;
    QStringList selected;
    QString status = "Choose a Bluetooth output.";
    QJsonObject state(const QString& uid) const {
        const auto d = devices.value(uid);
        const auto hz = property<Float64>(d.id, kAudioDevicePropertyNominalSampleRate);
        QJsonObject result{{"id", uid}, {"name", d.name}, {"enabled", selected.contains(uid)},
            {"detail", QString("%1 kHz / %2 frames offset").arg(hz / 1000., 0, 'f', 1).arg(frames(uid))},
            {"delay", delay(uid)}};
        Float32 volume{};
        UInt32 muted{};
        if (control(d.id, kAudioDevicePropertyVolumeScalar, volume)) result["volume"] = qRound(volume * 100);
        if (control(d.id, kAudioDevicePropertyMute, muted)) result["muted"] = muted != 0;
        return result;
    }

    bool change(const QString& uid, const QString& field, QJsonValue value) {
        if (!devices.contains(uid)) return false;
        int n = value.toInt(-1);
        auto id = devices.value(uid).id;
        if (field == "volume" && n >= 0 && n <= 100) {
            Float32 v = n / 100.f;
            return control(id, kAudioDevicePropertyVolumeScalar, v, true);
        }
        if (field == "muted" && value.isBool()) {
            UInt32 m = value.toBool();
            return control(id, kAudioDevicePropertyMute, m, true);
        }
        if (field == "delay" && n >= 0 && n <= 500) {
            int before = delay(uid);
            if (before == n) return true;
            settings.setValue("delay/" + uid, n);
            if (!selected.contains(uid) || route(selected)) return true;
            settings.setValue("delay/" + uid, before);
        }
        return false;
    }

    // A group control is available only when every selected endpoint
    // supports it. Roll back already applied writes if one device vanishes.
    QJsonObject group() const {
        if (selected.empty()) return {};
        bool canMute = true, canVolume = true, allMuted = true;
        int loudest = 0;
        for (const auto& uid : selected) {
            const auto snapshot = state(uid);
            canMute &= snapshot.contains("muted");
            canVolume &= snapshot.contains("volume");
            allMuted &= snapshot["muted"].toBool();
            loudest = qMax(loudest, snapshot["volume"].toInt());
        }
        if (!canVolume && !canMute) return {};
        QJsonObject result{{"id", ""}, {"name", "Selected devices"}};
        if (canMute) result["muted"] = allMuted;
        if (canVolume) result["volume"] = loudest;
        return result;
    }

    bool changeGroup(QString field, QJsonValue value) {
        if ((field != "volume" && field != "muted") || !group().contains(field)) return false;
        QMap<QString,QJsonValue> old;
        for (const auto& uid : selected) {
            const auto before = state(uid).value(field);
            if (!change(uid,field,value)) {
                for (auto it = old.cbegin(); it != old.cend(); ++it)
                    change(it.key(),field,it.value());
                return false;
            }
            old.insert(uid,before);
        }
        return true;
    }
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
        if (selection.size() > 1 || delay(selection.first()) > 0) {
            NSMutableArray* members = [NSMutableArray array];
            for (const auto& uid : selection) {
                [members addObject:@{
                    @kAudioSubDeviceUIDKey: uid.toNSString(),
                    @kAudioSubDeviceExtraOutputLatencyKey: @(frames(uid)),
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
    window.setObjectName("mixer");
    window.setStyleSheet(R"(
        QWidget {background:transparent;color:#eff6ff;font-size:14px}
        #mixer {background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #153644,stop:0.55 #10192e,stop:1 #272343)}
        #device,QPushButton {border:1px solid rgba(190,230,255,48);border-radius:14px;background:rgba(185,218,255,24)}
        QPushButton {padding:12px}
        QCheckBox:checked,QPushButton:hover{color:#75efdb}
    )");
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
            auto* card = new QFrame;
            card->setObjectName("device");
            auto* controls = new QVBoxLayout(card);
            controls->setContentsMargins(16,16,16,16);
            auto state = router.state(uid);
            auto* check = new QCheckBox(router.devices[uid].name);
            check->setChecked(router.selected.contains(uid));
            controls->addWidget(check);
            controls->addWidget(new QLabel(state["detail"].toString()));
            if (state.contains("muted")) {
                auto* mute = new QCheckBox("Mute device");
                mute->setChecked(state["muted"].toBool());
                controls->addWidget(mute);
                QObject::connect(mute, &QCheckBox::clicked, &window, [&,uid](bool on) {
                    if (!router.change(uid,"muted",on)) router.status = "Mute unavailable.";
                    QTimer::singleShot(0, &window, render);
                });
            }
            for (QString field : QStringList{"volume","delay"}) {
                if (!state.contains(field)) continue;
                auto* label = new QLabel;
                auto* slider = new QSlider(Qt::Horizontal);
                slider->setRange(0,field == "volume" ? 100 : 500);
                slider->setValue(state[field].toInt());
                slider->setAccessibleName(router.devices[uid].name + " " + field);
                auto update = [field,label](int n) {
                    label->setText(field == "volume" ? QString("Device volume   %1%").arg(n)
                                                      : QString("Delay   %1 ms").arg(n));
                };
                update(slider->value());
                QObject::connect(slider, &QSlider::sliderMoved, label, update);
                slider->setTracking(false);
                QObject::connect(slider, &QSlider::valueChanged, &window, [&,uid,field,update](int n) {
                    update(n);
                    if (!router.change(uid,field,n)) router.status = "Could not apply device settings.";
                    QTimer::singleShot(0, &window, render);
                });
                controls->addWidget(label);
                controls->addWidget(slider);
            }
            rows->addWidget(card);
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
            if (!cmd["id"].isString()) return {};
            if (uid.isEmpty()) {
                if (!router.changeGroup(cmd["field"].toString(),cmd.value("value"))) return {};
            } else if (!router.devices.contains(uid)) return {};
            else if (cmd["field"].toString() == "enabled" && cmd["value"].isBool())
                toggle(uid, cmd["value"].toBool());
            else if (!router.change(uid,cmd["field"].toString(),cmd.value("value"))) return {};
            render();
        }
        QJsonArray devices;
        for (const auto& uid : router.devices.keys())
            devices.append(router.state(uid));
        QJsonObject snapshot{{"devices", devices}, {"status", router.status}};
        auto master = router.group();
        if (!master.isEmpty()) snapshot["master"] = master;
        return snapshot;
    });
    QObject::connect(dashboard, &QPushButton::clicked, [&] {
        if (!server.openDashboard()) QMessageBox::warning(&window, "MultiAudio", "Could not open dashboard.");
    });
    QObject::connect(stop, &QPushButton::clicked, [&] { router.stop(); render(); });
    if (app.arguments().contains("--self-test")) {
        render();
        return QFile::exists(":/index.html") && server.start().isValid() && scroll->widget() ? 0 : 1;
    }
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

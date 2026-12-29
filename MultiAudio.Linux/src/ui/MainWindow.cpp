#include "../../../Dashboard/MixerServer.hpp"
#include "ui/MainWindow.hpp"

#include <QApplication>
#include <QCheckBox>
#include <QCloseEvent>
#include <QCursor>
#include <QFrame>
#include <QGuiApplication>
#include <QHBoxLayout>
#include <QHideEvent>
#include <QIcon>
#include <QIntValidator>
#include <QKeyEvent>
#include <QLabel>
#include <QLineEdit>
#include <QMenu>
#include <QMessageBox>
#include <QMouseEvent>
#include <QPainter>
#include <QPixmap>
#include <QProgressBar>
#include <QPushButton>
#include <QRadioButton>
#include <QScreen>
#include <QScrollArea>
#include <QShowEvent>
#include <QSlider>
#include <QStackedWidget>
#include <QTimer>
#include <QVBoxLayout>
#include <algorithm>
#include <cmath>

namespace multiaudio {

namespace {

QIcon CreateAppIcon() {
    QPixmap pm(64, 64);
    pm.fill(Qt::transparent);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing, true);

    p.setBrush(QColor("#101318"));
    p.setPen(QPen(QColor("#23b7b0"), 4));
    p.drawEllipse(4, 4, 56, 56);

    p.setPen(Qt::NoPen);
    p.setBrush(QColor("#f4f4f5"));
    p.drawRoundedRect(17, 24, 5, 16, 2, 2);
    p.drawRoundedRect(26, 16, 5, 32, 2, 2);
    p.drawRoundedRect(35, 12, 5, 40, 2, 2);
    p.drawRoundedRect(44, 22, 5, 20, 2, 2);

    return QIcon(pm);
}

QString StateBadgeStyle(DeviceStreamingState st, bool routingActive) {
    QString fg = "#22c55e";
    QString bg = "rgba(34,197,94,35)";
    if (st == DeviceStreamingState::Playing && !routingActive) {
        fg = "#f59e0b";
        bg = "rgba(245,158,11,35)";
    } else if (st == DeviceStreamingState::Gated || st == DeviceStreamingState::Disconnected) {
        fg = "#bdcde0";
        bg = "rgba(161,161,170,35)";
    } else if (st == DeviceStreamingState::Resetting || st == DeviceStreamingState::Stalled) {
        fg = "#f59e0b";
        bg = "rgba(245,158,11,35)";
    } else if (st == DeviceStreamingState::Error || st == DeviceStreamingState::Starved) {
        fg = "#ef4444";
        bg = "rgba(239,68,68,35)";
    }
    return QString("QLabel { color: %1; background: %2; border: 1px solid %1; border-radius: 5px; padding: 2px 7px; font-size: 11px; font-weight: 600; }").arg(fg, bg);
}

QString DarkStylesheet() {
    return R"(
        QWidget {
            background-color: transparent;
            color: #f4f4f5;
            font-family: "Segoe UI", "Inter", "Ubuntu", sans-serif;
            font-size: 13px;
        }
        QMainWindow {background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 #153644,stop:0.55 #10192e,stop:1 #272343);}
        QMenu,QToolTip {background:#15253a;color:white;}
        QFrame#Card {
            background:qlineargradient(x1:0,y1:0,x2:1,y2:1,stop:0 rgba(192,229,255,45),stop:1 rgba(143,164,223,25));
            border: 1px solid rgba(198,229,255,48);
            border-radius: 14px;
        }
        QFrame#HeaderBar {
            background-color:rgba(92,181,202,24);
            border-bottom: 1px solid rgba(198,229,255,48);
        }
        QPushButton {
            background-color: #27272a;
            border: 1px solid rgba(198,229,255,48);
            border-radius: 6px;
            padding: 5px 10px;
            color: #f4f4f5;
            font-weight: 600;
        }
        QPushButton:hover {
            background-color: rgba(198,229,255,48);
        }
        QPushButton#ToolBtn {
            background-color: transparent;
            border: none;
            min-width: 28px;
            min-height: 28px;
            padding: 4px;
            border-radius: 6px;
        }
        QPushButton#ToolBtn:hover {
            background-color: rgba(198,229,255,48);
        }
        QSlider::groove:horizontal {
            height: 6px;
            background: rgba(198,229,255,48);
            border-radius: 3px;
        }
        QSlider::sub-page:horizontal {
            background: #23b7b0;
            border-radius: 3px;
        }
        QSlider::handle:horizontal {
            background: #ffffff;
            border: 2px solid #23b7b0;
            width: 14px;
            height: 14px;
            margin: -5px 0;
            border-radius: 14px;
        }
        QProgressBar {
            background-color: #27272a;
            border: none;
            border-radius: 2px;
            height: 4px;
        }
        QProgressBar::chunk {
            background-color: #22c55e;
            border-radius: 2px;
        }
        QLineEdit {
            background-color: #101318;
            border: 1px solid rgba(198,229,255,48);
            border-radius: 4px;
            padding: 3px 6px;
            color: #f4f4f5;
        }
        QScrollArea {
            border: none;
        }
        QScrollBar:vertical {
            background: transparent;
            width: 7px;
        }
        QScrollBar::handle:vertical {
            background: rgba(198,229,255,48);
            border-radius: 3px;
            min-height: 20px;
        }
    )";
}

} // namespace

class DeviceCardWidget : public QFrame {
public:
    DeviceCardWidget(const DeviceOutputInfo& info, std::shared_ptr<PulseAudioEngine> engine, QWidget* parent = nullptr)
        : QFrame(parent), id_(info.id), engine_(std::move(engine)) {
        setObjectName("Card");
        auto* root = new QVBoxLayout(this);
        root->setContentsMargins(14, 12, 14, 12);
        root->setSpacing(8);

        // Row 1: Enable switch, Name, State Badge
        auto* topRow = new QHBoxLayout();
        enableChk_ = new QCheckBox();
        enableChk_->setChecked(info.enabled);
        connect(enableChk_, &QCheckBox::toggled, this, [this](bool on) {
            if (!syncing_) {
                engine_->SetDeviceEnabled(id_, on);
                if (!on) levelBar_->setValue(0);
            }
        });

        nameLbl_ = new QLabel(QString::fromStdString(info.name));
        nameLbl_->setStyleSheet("font-weight: 600; font-size: 14px; background: transparent;");
        nameLbl_->setWordWrap(true);
        nameLbl_->setTextFormat(Qt::PlainText);
        nameLbl_->setMinimumWidth(80);
        nameLbl_->setToolTip(nameLbl_->text());

        stateLbl_ = new QLabel();
        topRow->addWidget(enableChk_);
        topRow->addWidget(nameLbl_, 1);
        topRow->addWidget(stateLbl_);
        root->addLayout(topRow);

        // Row 2: Mute, Volume slider, Volume readout + Effective level
        auto* volRow = new QHBoxLayout();
        muteBtn_ = new QPushButton();
        muteBtn_->setObjectName("ToolBtn");
        muteBtn_->setChecked(info.muted);
        connect(muteBtn_, &QPushButton::clicked, this, [this]() {
            bool m = !muted_;
            SetMutedUi(m);
            engine_->SetDeviceMuted(id_, m);
        });

        volSlider_ = new QSlider(Qt::Horizontal);
        volSlider_->setRange(0, 100);
        volSlider_->setValue(static_cast<int>(std::llround(info.volume * 100.0f)));
        connect(volSlider_, &QSlider::valueChanged, this, [this](int val) {
            volPctLbl_->setText(QString("%1%").arg(val));
            if (!syncing_) {
                vol_ = static_cast<float>(val) / 100.0f;
                engine_->SetDeviceVolume(id_, vol_);
                UpdateEffectiveLevel();
            }
        });

        auto* readoutCol = new QVBoxLayout();
        readoutCol->setSpacing(1);
        volPctLbl_ = new QLabel(QString("%1%").arg(volSlider_->value()));
        volPctLbl_->setAlignment(Qt::AlignRight);
        volPctLbl_->setStyleSheet("font-weight: 600; background: transparent;");
        effectiveLbl_ = new QLabel();
        effectiveLbl_->setAlignment(Qt::AlignRight);
        effectiveLbl_->setStyleSheet("color: #bdcde0; font-size: 10px; background: transparent;");
        readoutCol->addWidget(volPctLbl_);
        readoutCol->addWidget(effectiveLbl_);

        volRow->addWidget(muteBtn_);
        volRow->addWidget(volSlider_, 1);
        volRow->addLayout(readoutCol);
        root->addLayout(volRow);

        // Meter
        levelBar_ = new QProgressBar();
        levelBar_->setRange(0, 100);
        levelBar_->setTextVisible(false);
        levelBar_->setValue(0);
        root->addWidget(levelBar_);

        // Row 3: Delay -5 / input / +5 and Reset
        auto* delayRow = new QHBoxLayout();
        auto* delayLbl = new QLabel("Delay:");
        delayLbl->setStyleSheet("color: #bdcde0; font-size: 12px; background: transparent;");

        auto* minusBtn = new QPushButton("-5");
        minusBtn->setFixedWidth(36);
        delayEdit_ = new QLineEdit(QString::number(static_cast<int>(std::llround(info.delayMs))));
        delayEdit_->setFixedWidth(52);
        delayEdit_->setAlignment(Qt::AlignCenter);
        delayEdit_->setValidator(new QIntValidator(0, 500, delayEdit_));
        auto* msLbl = new QLabel("ms");
        msLbl->setStyleSheet("color: #bdcde0; font-size: 12px; background: transparent;");
        auto* plusBtn = new QPushButton("+5");
        plusBtn->setFixedWidth(36);

        auto* resetBtn = new QPushButton("Reset");
        connect(minusBtn, &QPushButton::clicked, this, [this]() {
            double d = std::max(0.0, delayMs_ - 5.0);
            SetDelayUi(d);
            engine_->SetDeviceDelay(id_, d);
        });
        connect(plusBtn, &QPushButton::clicked, this, [this]() {
            double d = std::min(500.0, delayMs_ + 5.0);
            SetDelayUi(d);
            engine_->SetDeviceDelay(id_, d);
        });
        connect(delayEdit_, &QLineEdit::editingFinished, this, [this]() {
            double d = std::clamp(delayEdit_->text().toDouble(), 0.0, 500.0);
            SetDelayUi(d);
            engine_->SetDeviceDelay(id_, d);
        });
        connect(resetBtn, &QPushButton::clicked, this, [this]() {
            engine_->ResetDevice(id_);
            syncing_ = true;
            vol_ = 1.0f;
            volSlider_->setValue(100);
            muted_ = false;
            SetMutedUi(false);
            SetDelayUi(0.0);
            syncing_ = false;
            UpdateEffectiveLevel();
        });

        delayRow->addWidget(delayLbl);
        delayRow->addWidget(minusBtn);
        delayRow->addWidget(delayEdit_);
        delayRow->addWidget(msLbl);
        delayRow->addWidget(plusBtn);
        delayRow->addStretch(1);
        delayRow->addWidget(resetBtn);
        root->addLayout(delayRow);

        // Row 4: Format + Target badge
        auto* metaRow = new QHBoxLayout();
        formatLbl_ = new QLabel(QString("%1 kHz, float32").arg(info.sampleRate / 1000.0, 0, 'f', 1));
        formatLbl_->setStyleSheet("color: #bdcde0; font-size: 11px; background: transparent;");
        targetLbl_ = new QLabel();
        targetLbl_->setStyleSheet("color: #38bdf8; font-size: 11px; font-weight: 600; background: transparent;");
        metaRow->addWidget(formatLbl_);
        metaRow->addWidget(targetLbl_);
        metaRow->addStretch(1);
        root->addLayout(metaRow);

        UpdateFromInfo(info);
    }

    void UpdateFromInfo(const DeviceOutputInfo& info) {
        syncing_ = true;
        nameLbl_->setText(QString::fromStdString(info.name));
        enableChk_->setChecked(info.enabled);
        vol_ = info.volume;
        if (!volSlider_->isSliderDown()) {
            volSlider_->setValue(static_cast<int>(std::llround(info.volume * 100.0f)));
        }
        SetMutedUi(info.muted);
        SetDelayUi(info.delayMs);
        syncing_ = false;

        bool routing = engine_->IsRoutingActive();
        stateLbl_->setText(StreamingStateToString(info.state, routing));
        stateLbl_->setStyleSheet(StateBadgeStyle(info.state, routing));
        targetLbl_->setText(QString("buffer target: %1 ms (auto)").arg(info.targetMs, 0, 'f', 0));
        UpdateEffectiveLevel();

        float lvl = (info.enabled && !info.muted) ? std::max(info.peakLevel, info.rmsLevel) : 0.0f;
        displayLevel_ = (lvl >= displayLevel_) ? lvl : (displayLevel_ * 0.72f + lvl * 0.28f);
        levelBar_->setValue(std::clamp(static_cast<int>(std::llround(displayLevel_ * 100.0f)), 0, 100));
    }

    void UpdateEffectiveLevel() {
        float eff = (muted_ || engine_->MasterMuted()) ? 0.0f : (vol_ * engine_->MasterVolume());
        int pct = static_cast<int>(std::llround(eff * 100.0f));
        QString dbStr = (eff <= 0.0001f) ? "-∞ dB" : QString("%1 dB").arg(20.0 * std::log10(eff), 0, 'f', 1);
        effectiveLbl_->setText(QString("Effective: %1% (%2)").arg(pct).arg(dbStr));
    }

private:
    void SetMutedUi(bool m) {
        muted_ = m;
        muteBtn_->setText(m ? "🔇" : "🔊");
        muteBtn_->setStyleSheet(m ? "color: #ef4444; background: transparent; border: none;" : "color: #d4d4d8; background: transparent; border: none;");
        UpdateEffectiveLevel();
    }

    void SetDelayUi(double d) {
        delayMs_ = d;
        if (!delayEdit_->hasFocus()) {
            delayEdit_->setText(QString::number(static_cast<int>(std::llround(d))));
        }
    }

    std::string id_;
    std::shared_ptr<PulseAudioEngine> engine_;
    bool syncing_ = false;
    float vol_ = 0.3f;
    bool muted_ = false;
    double delayMs_ = 0.0;
    float displayLevel_ = 0.0f;

    QCheckBox* enableChk_ = nullptr;
    QLabel* nameLbl_ = nullptr;
    QLabel* stateLbl_ = nullptr;
    QPushButton* muteBtn_ = nullptr;
    QSlider* volSlider_ = nullptr;
    QLabel* volPctLbl_ = nullptr;
    QLabel* effectiveLbl_ = nullptr;
    QProgressBar* levelBar_ = nullptr;
    QLineEdit* delayEdit_ = nullptr;
    QLabel* formatLbl_ = nullptr;
    QLabel* targetLbl_ = nullptr;
};

MainWindow::MainWindow(std::shared_ptr<PulseAudioEngine> engine, QWidget* parent)
    : QMainWindow(parent), engine_(std::move(engine)) {
    setWindowTitle("MultiAudio");
    setWindowIcon(CreateAppIcon());
    setMinimumSize(420, 340);
    resize(590, 710);
    setStyleSheet(DarkStylesheet());

    BuildUi();

    // System tray integration (PC Manager style)
    trayIcon_ = new QSystemTrayIcon(CreateAppIcon(), this);
    trayIcon_->setToolTip("MultiAudio - Virtual Audio Router");

    auto* menu = new QMenu(this);
    menu->addAction("Open MultiAudio", this, &MainWindow::ShowAndFocus);
    menu->addAction("Open dashboard", this, &MainWindow::OpenDashboard);
    menu->addAction("Settings", this, &MainWindow::OpenSettingsView);
    menu->addSeparator();
    menu->addAction("Exit MultiAudio", this, &MainWindow::ExitCompletely);
    trayIcon_->setContextMenu(menu);

    connect(trayIcon_, &QSystemTrayIcon::activated, this, [this](QSystemTrayIcon::ActivationReason reason) {
        if (reason == QSystemTrayIcon::Trigger || reason == QSystemTrayIcon::DoubleClick) {
            if (isVisible() && !isMinimized() && isActiveWindow()) {
                hide();
            } else {
                ShowAndFocus();
            }
        }
    });
    trayIcon_->show();

    meterTimer_ = new QTimer(this);
    meterTimer_->setInterval(100);
    connect(meterTimer_, &QTimer::timeout, this, &MainWindow::OnMeterTick);

    engine_->SetDevicesChangedCallback([this]() {
        QMetaObject::invokeMethod(this, "RefreshDevicesUi", Qt::QueuedConnection);
    });
    engine_->SetDefaultChangedCallback([this](bool) {
        QMetaObject::invokeMethod(this, "RefreshDevicesUi", Qt::QueuedConnection);
    });
    engine_->SetMasterVolumeChangedCallback([this](float vol, bool muted) {
        QMetaObject::invokeMethod(this, [this, vol, muted]() {
            masterVolSlider_->blockSignals(true);
            masterVolSlider_->setValue(static_cast<int>(std::llround(vol * 100.0f)));
            masterVolSlider_->blockSignals(false);
            masterVolLabel_->setText(QString("%1%").arg(masterVolSlider_->value()));
            masterMuteBtn_->setText(muted ? "🔇" : "🔊");
            UpdateAllEffectiveLabels();
        }, Qt::QueuedConnection);
    });
    engine_->SetDiagnosticsCallback([this](const DiagnosticsSnapshot& snap) {
        QMetaObject::invokeMethod(this, [this, snap]() {
            RefreshDiagnosticsUi(snap);
        }, Qt::QueuedConnection);
    });

    RefreshDevicesUi();
}

MainWindow::~MainWindow() {
    if (meterTimer_) meterTimer_->stop();
}

void MainWindow::BuildUi() {
    auto* central = new QWidget(this);
    auto* outer = new QVBoxLayout(central);
    outer->setContentsMargins(1, 1, 1, 1);

    auto* borderFrame = new QFrame();
    borderFrame->setObjectName("Shell");
    borderFrame->setStyleSheet("QFrame#Shell { border: 1px solid rgba(198,229,255,48); border-radius: 14px; }");
    auto* frameLayout = new QVBoxLayout(borderFrame);
    frameLayout->setContentsMargins(0, 0, 0, 0);

    pageStack_ = new QStackedWidget();
    pageStack_->addWidget(BuildMainPage());
    pageStack_->addWidget(BuildSettingsPage());
    frameLayout->addWidget(pageStack_);

    outer->addWidget(borderFrame);
    setCentralWidget(central);
}

QWidget* MainWindow::BuildMainPage() {
    auto* page = new QWidget();
    auto* layout = new QVBoxLayout(page);
    layout->setContentsMargins(0, 0, 0, 0);
    layout->setSpacing(0);

    // Header
    headerWidget_ = new QFrame();
    headerWidget_->setObjectName("HeaderBar");
    headerWidget_->installEventFilter(this);

    auto* hdrLayout = new QVBoxLayout(headerWidget_);
    hdrLayout->setContentsMargins(16, 12, 16, 12);
    hdrLayout->setSpacing(10);

    auto* topBar = new QHBoxLayout();
    auto* titleLbl = new QLabel("MultiAudio");
    titleLbl->setStyleSheet("font-size: 17px; font-weight: 700; background: transparent;");

    statusChipBtn_ = new QPushButton("⚠ Setup Needed");
    statusChipBtn_->setCursor(Qt::PointingHandCursor);
    connect(statusChipBtn_, &QPushButton::clicked, this, [this]() {
        setupBody_->setVisible(!setupBody_->isVisible());
    });

    auto* refreshBtn = new QPushButton("↻");
    refreshBtn->setObjectName("ToolBtn");
    refreshBtn->setToolTip("Refresh Audio Sinks");
    connect(refreshBtn, &QPushButton::clicked, this, [this]() {
        engine_->RefreshDevices();
    });

    auto* settingsBtn = new QPushButton("⚙");
    settingsBtn->setObjectName("ToolBtn");
    settingsBtn->setToolTip("Settings");
    connect(settingsBtn, &QPushButton::clicked, this, [this]() {
        pageStack_->setCurrentIndex(1);
    });

    topBar->addWidget(titleLbl);
    topBar->addSpacing(8);
    topBar->addWidget(statusChipBtn_);
    topBar->addStretch(1);
    topBar->addWidget(refreshBtn);
    topBar->addWidget(settingsBtn);
    hdrLayout->addLayout(topBar);

    // Master volume
    auto* masterRow = new QHBoxLayout();
    masterMuteBtn_ = new QPushButton(engine_->MasterMuted() ? "🔇" : "🔊");
    masterMuteBtn_->setObjectName("ToolBtn");
    connect(masterMuteBtn_, &QPushButton::clicked, this, [this]() {
        bool next = !engine_->MasterMuted();
        engine_->SetMasterMuted(next);
        masterMuteBtn_->setText(next ? "🔇" : "🔊");
        UpdateAllEffectiveLabels();
    });

    masterVolSlider_ = new QSlider(Qt::Horizontal);
    masterVolSlider_->setRange(0, 100);
    masterVolSlider_->setValue(static_cast<int>(std::llround(engine_->MasterVolume() * 100.0f)));
    masterVolLabel_ = new QLabel(QString("%1%").arg(masterVolSlider_->value()));
    masterVolLabel_->setFixedWidth(40);
    masterVolLabel_->setAlignment(Qt::AlignRight | Qt::AlignVCenter);
    masterVolLabel_->setStyleSheet("font-weight: 600; background: transparent;");

    connect(masterVolSlider_, &QSlider::valueChanged, this, [this](int val) {
        masterVolLabel_->setText(QString("%1%").arg(val));
        engine_->SetMasterVolume(static_cast<float>(val) / 100.0f);
        UpdateAllEffectiveLabels();
    });

    masterRow->addWidget(masterMuteBtn_);
    masterRow->addWidget(masterVolSlider_, 1);
    masterRow->addWidget(masterVolLabel_);
    hdrLayout->addLayout(masterRow);
    layout->addWidget(headerWidget_);

    // Scrollable body
    auto* scroll = new QScrollArea();
    scroll->setWidgetResizable(true);
    auto* bodyContainer = new QWidget();
    auto* body = new QVBoxLayout(bodyContainer);
    body->setContentsMargins(16, 12, 16, 16);
    body->setSpacing(12);

    // Virtual Audio Setup Card
    auto* setupCard = new QFrame();
    setupCard->setObjectName("Card");
    auto* setupLayout = new QVBoxLayout(setupCard);
    setupLayout->setContentsMargins(12, 10, 12, 10);
    setupHeaderBtn_ = new QPushButton("Virtual Audio Status (PulseAudio / PipeWire)  ▼");
    setupHeaderBtn_->setStyleSheet("text-align: left; border: none; background: transparent;");
    setupLayout->addWidget(setupHeaderBtn_);

    setupBody_ = new QWidget();
    auto* sbLayout = new QVBoxLayout(setupBody_);
    sbLayout->setContentsMargins(2, 6, 2, 2);
    sbLayout->setSpacing(5);

    chkDaemonLbl_ = new QLabel();
    chkVirtSinkLbl_ = new QLabel();
    chkDefaultLbl_ = new QLabel();
    chkSignalLbl_ = new QLabel();
    sbLayout->addWidget(chkDaemonLbl_);
    sbLayout->addWidget(chkVirtSinkLbl_);
    sbLayout->addWidget(chkDefaultLbl_);
    sbLayout->addWidget(chkSignalLbl_);

    auto* setupBtns = new QHBoxLayout();
    auto* makeDefBtn = new QPushButton("Setup & Make MultiCaster Default");
    connect(makeDefBtn, &QPushButton::clicked, this, [this]() {
        if (!engine_->SetupVirtualSinkAndDefault()) {
            QMessageBox::warning(this, "MultiAudio", "Could not activate virtual sink cleanly. Check that PulseAudio or PipeWire-Pulse is running.");
        }
        UpdateStatusChip();
    });
    auto* restoreDefBtn = new QPushButton("Restore Previous");
    connect(restoreDefBtn, &QPushButton::clicked, this, [this]() {
        keepDefChk_->setChecked(false);
        engine_->RestorePreviousDefaultSink();
        UpdateStatusChip();
    });
    setupBtns->addWidget(makeDefBtn);
    setupBtns->addWidget(restoreDefBtn);
    sbLayout->addLayout(setupBtns);
    setupLayout->addWidget(setupBody_);

    connect(setupHeaderBtn_, &QPushButton::clicked, this, [this]() {
        bool v = !setupBody_->isVisible();
        setupBody_->setVisible(v);
        setupHeaderBtn_->setText(v ? "Virtual Audio Status (PulseAudio / PipeWire)  ▲" : "Virtual Audio Status (PulseAudio / PipeWire)  ▼");
    });

    body->addWidget(setupCard);

    // Output devices header
    auto* devHdr = new QHBoxLayout();
    auto* devTitle = new QLabel("BLUETOOTH OUTPUTS");
    devTitle->setStyleSheet("color: #bdcde0; font-size: 11px; font-weight: 700;");
    devicesCountLbl_ = new QLabel("0 available");
    devicesCountLbl_->setStyleSheet("color: #bdcde0; font-size: 11px;");
    devHdr->addWidget(devTitle);
    devHdr->addStretch(1);
    devHdr->addWidget(devicesCountLbl_);
    body->addLayout(devHdr);

    emptyLbl_ = new QLabel("Connect Bluetooth headphones or speakers in system settings. They will appear here automatically.");
    emptyLbl_->setWordWrap(true);
    body->addWidget(emptyLbl_);
    devicesListLayout_ = new QVBoxLayout();
    devicesListLayout_->setSpacing(10);
    body->addLayout(devicesListLayout_);
    auto* dashboard = new QPushButton("Open local dashboard");
    connect(dashboard, &QPushButton::clicked, this, &MainWindow::OpenDashboard);
    body->addWidget(dashboard, 0, Qt::AlignLeft);

    // Diagnostics card
    auto* diagCard = new QFrame();
    diagCard->setObjectName("Card");
    auto* diagLayout = new QVBoxLayout(diagCard);
    diagLayout->setContentsMargins(12, 10, 12, 10);
    diagHeaderBtn_ = new QPushButton("Diagnostics & Buffer Health (~1 Hz)  ▼");
    diagHeaderBtn_->setStyleSheet("text-align: left; border: none; background: transparent; color: #38bdf8;");
    diagLayout->addWidget(diagHeaderBtn_);

    diagBody_ = new QWidget();
    diagBody_->setVisible(false);
    auto* dbLayout = new QVBoxLayout(diagBody_);
    diagCaptureRmsLbl_ = new QLabel("Capture RMS: -∞ dB");
    diagChunksLbl_ = new QLabel("Capture Chunks/s: 0");
    diagListLayout_ = new QVBoxLayout();
    dbLayout->addWidget(diagCaptureRmsLbl_);
    dbLayout->addWidget(diagChunksLbl_);
    dbLayout->addLayout(diagListLayout_);
    diagLayout->addWidget(diagBody_);

    connect(diagHeaderBtn_, &QPushButton::clicked, this, [this]() {
        bool v = !diagBody_->isVisible();
        diagBody_->setVisible(v);
        diagHeaderBtn_->setText(v ? "Diagnostics & Buffer Health (~1 Hz)  ▲" : "Diagnostics & Buffer Health (~1 Hz)  ▼");
    });

    body->addWidget(diagCard);
    body->addStretch(1);

    scroll->setWidget(bodyContainer);
    layout->addWidget(scroll, 1);
    return page;
}

QWidget* MainWindow::BuildSettingsPage() {
    auto* page = new QWidget();
    auto* layout = new QVBoxLayout(page);
    layout->setContentsMargins(16, 14, 16, 16);
    layout->setSpacing(12);

    auto* topRow = new QHBoxLayout();
    auto* backBtn = new QPushButton("← Back");
    connect(backBtn, &QPushButton::clicked, this, [this]() { pageStack_->setCurrentIndex(0); });
    auto* stTitle = new QLabel("Settings");
    stTitle->setStyleSheet("font-size: 16px; font-weight: 700;");
    topRow->addWidget(backBtn);
    topRow->addSpacing(8);
    topRow->addWidget(stTitle);
    topRow->addStretch(1);
    layout->addLayout(topRow);

    auto* scroll = new QScrollArea();
    scroll->setWidgetResizable(true);
    auto* bodyW = new QWidget();
    auto* body = new QVBoxLayout(bodyW);
    body->setSpacing(10);

    // Profiles
    auto* profCard = new QFrame();
    profCard->setObjectName("Card");
    auto* pl = new QVBoxLayout(profCard);
    pl->addWidget(new QLabel("BUFFER PROFILE"));
    profLowRadio_ = new QRadioButton("Low (~10 ms)");
    profBalRadio_ = new QRadioButton("Balanced (~25 ms) [Recommended]");
    profSafeRadio_ = new QRadioButton("Safe (~50 ms)");
    BufferProfile curP = engine_->Profile();
    profLowRadio_->setChecked(curP == BufferProfile::Low);
    profBalRadio_->setChecked(curP == BufferProfile::Balanced);
    profSafeRadio_->setChecked(curP == BufferProfile::Safe);

    connect(profLowRadio_, &QRadioButton::toggled, this, [this](bool c) { if (c) engine_->SetProfile(BufferProfile::Low); });
    connect(profBalRadio_, &QRadioButton::toggled, this, [this](bool c) { if (c) engine_->SetProfile(BufferProfile::Balanced); });
    connect(profSafeRadio_, &QRadioButton::toggled, this, [this](bool c) { if (c) engine_->SetProfile(BufferProfile::Safe); });

    pl->addWidget(profLowRadio_);
    pl->addWidget(profBalRadio_);
    pl->addWidget(profSafeRadio_);
    body->addWidget(profCard);

    // General toggles
    auto* genCard = new QFrame();
    genCard->setObjectName("Card");
    auto* gl = new QVBoxLayout(genCard);
    autoAddChk_ = new QCheckBox("Auto-add newly connected audio outputs");
    autoAddChk_->setChecked(engine_->AutoAddNewDevices());
    connect(autoAddChk_, &QCheckBox::toggled, this, [this](bool v) { engine_->SetAutoAddNewDevices(v); });

    keepDefChk_ = new QCheckBox("Keep MultiCaster as default output");
    keepDefChk_->setChecked(engine_->KeepMultiCasterAsDefault());
    connect(keepDefChk_, &QCheckBox::toggled, this, [this](bool v) { engine_->SetKeepMultiCasterAsDefault(v); });

    restoreExitChk_ = new QCheckBox("Restore previous output device on exit");
    restoreExitChk_->setChecked(engine_->RestorePreviousOutputOnExit());
    connect(restoreExitChk_, &QCheckBox::toggled, this, [this](bool v) { engine_->SetRestorePreviousOutputOnExit(v); });

    overrideNoticeLbl_ = new QLabel();
    overrideNoticeLbl_->setWordWrap(true);
    overrideNoticeLbl_->setStyleSheet("color: #fef3c7; background: #451a03; border: 1px solid #d97706; border-radius: 6px; padding: 8px;");
    overrideNoticeLbl_->setVisible(false);

    gl->addWidget(autoAddChk_);
    gl->addWidget(keepDefChk_);
    gl->addWidget(restoreExitChk_);
    gl->addWidget(overrideNoticeLbl_);
    body->addWidget(genCard);

    auto* facts = new QLabel(
        "• Linux Virtual Sink uses native PulseAudio / PipeWire module-null-sink.\n"
        "• Closing the window keeps MultiAudio active in the tray.\n"
        "• Add delay to the speaker that plays early.");
    facts->setWordWrap(true);
    facts->setStyleSheet("color: #bdcde0; font-size: 12px;");
    body->addWidget(facts);

    auto* quitBtn = new QPushButton("Exit MultiAudio Completely");
    quitBtn->setStyleSheet("background-color: #3f1d1d; border-color: #7f1d1d; color: #fca5a5;");
    connect(quitBtn, &QPushButton::clicked, this, &MainWindow::ExitCompletely);
    body->addWidget(quitBtn);

    body->addStretch(1);
    scroll->setWidget(bodyW);
    layout->addWidget(scroll, 1);
    return page;
}

void MainWindow::UpdateStatusChip() {
    bool daemonOk = engine_->IsDaemonConnected();
    bool virtOk = engine_->IsVirtualSinkFound();
    bool defOk = engine_->IsVirtualSinkDefault();

    if (!daemonOk) {
        statusChipBtn_->setText("✕ No Audio Server");
        statusChipBtn_->setStyleSheet("color: #ef4444; background: rgba(239,68,68,35); border: 1px solid #ef4444; border-radius: 12px; padding: 3px 10px; font-size: 11px;");
    } else if (virtOk && defOk) {
        statusChipBtn_->setText("● Active");
        statusChipBtn_->setStyleSheet("color: #34d399; background: rgba(16,185,129,35); border: 1px solid #10b981; border-radius: 12px; padding: 3px 10px; font-size: 11px;");
    } else {
        statusChipBtn_->setText("⚠ Setup needed");
        statusChipBtn_->setStyleSheet("color: #fbbf24; background: rgba(245,158,11,35); border: 1px solid #f59e0b; border-radius: 12px; padding: 3px 10px; font-size: 11px;");
    }

    chkDaemonLbl_->setText(daemonOk ? "✓ PulseAudio / PipeWire Server: Connected" : "✕ Audio Server: Not Running");
    chkVirtSinkLbl_->setText(virtOk ? "✓ MultiCaster Virtual Sink: Active" : "✕ MultiCaster Virtual Sink: Not Loaded");
    chkDefaultLbl_->setText(defOk ? "✓ MultiCaster is Default Output: Yes" : "✕ MultiCaster is Default Output: No");
    chkSignalLbl_->setText(signalReceived_ ? "✓ Capture Signal Received: Pass" : "⏳ Capture Signal Received: Waiting for audio...");

    if (!daemonOk || !virtOk || !defOk) {
        setupBody_->setVisible(true);
    }

    std::string notice = engine_->ManualOverrideNotice();
    overrideNoticeLbl_->setVisible(!notice.empty());
    overrideNoticeLbl_->setText(QString::fromStdString(notice));
}

void MainWindow::OpenDashboard() {
    if (!mixer_) mixer_ = new MixerServer(this, [this](QJsonObject cmd) -> QJsonObject {
        auto list = engine_->GetDevices();
        if (!cmd.isEmpty()) {
            if (!cmd["id"].isString()) return {};
            auto id = cmd["id"].toString().toStdString();
            if (!id.empty() && std::none_of(list.begin(), list.end(), [&](const auto& d) { return d.id == id; })) return {};
            auto field = cmd["field"].toString();
            auto value = cmd.value("value");
            int n = value.toInt(-1);
            if (field == "enabled" && value.isBool() && !id.empty()) engine_->SetDeviceEnabled(id, value.toBool());
            else if (field == "muted" && value.isBool()) {
                if (id.empty()) {
                    if (value.toBool() != engine_->MasterMuted()) masterMuteBtn_->click();
                } else engine_->SetDeviceMuted(id, value.toBool());
            } else if (field == "volume" && n >= 0 && n <= 100) {
                if (id.empty()) masterVolSlider_->setValue(n);
                else engine_->SetDeviceVolume(id, n / 100.f);
            } else if (field == "delay" && n >= 0 && n <= 500 && !id.empty()) engine_->SetDeviceDelay(id, n);
            else return {};
            list = engine_->GetDevices();
        }
        QJsonArray devices;
        bool active = engine_->IsRoutingActive();
        for (const auto& d : list) devices.append(QJsonObject{
            {"id", QString::fromStdString(d.id)}, {"name", QString::fromStdString(d.name)},
            {"volume", qRound(d.volume * 100)}, {"enabled", d.enabled}, {"muted", d.muted},
            {"delay", d.delayMs}, {"detail", StreamingStateToString(d.state, active)}});
        QJsonObject master{{"id", ""}, {"name", "Master volume"}, {"volume", qRound(engine_->MasterVolume() * 100)},
                           {"muted", engine_->MasterMuted()}};
        return {{"status", active ? "MultiCaster active" : "Open MultiAudio to finish audio setup."},
                {"master", master}, {"devices", devices}};
    });
    if (!mixer_->openDashboard()) QMessageBox::warning(this, "MultiAudio", "Could not open the local dashboard.");
}

void MainWindow::RefreshDevicesUi() {
    UpdateStatusChip();
    auto list = engine_->GetDevices();
    emptyLbl_->setVisible(list.empty());
    devicesCountLbl_->setText(QString("%1 available").arg(list.size()));

    QSet<QString> activeIds;
    for (const auto& info : list) {
        QString qid = QString::fromStdString(info.id);
        activeIds.insert(qid);
        if (deviceCards_.contains(qid)) {
            deviceCards_[qid]->UpdateFromInfo(info);
        } else {
            auto* card = new DeviceCardWidget(info, engine_);
            deviceCards_[qid] = card;
            devicesListLayout_->addWidget(card);
        }
    }

    auto keys = deviceCards_.keys();
    for (const QString& k : keys) {
        if (!activeIds.contains(k)) {
            DeviceCardWidget* card = deviceCards_.take(k);
            devicesListLayout_->removeWidget(card);
            card->deleteLater();
        }
    }
}

void MainWindow::OnMeterTick() {
    if (!isVisible()) return;
    auto list = engine_->GetDevices();
    for (const auto& info : list) {
        QString qid = QString::fromStdString(info.id);
        if (deviceCards_.contains(qid)) {
            deviceCards_[qid]->UpdateFromInfo(info);
        }
    }
}

void MainWindow::RefreshDiagnosticsUi(const DiagnosticsSnapshot& snap) {
    if (snap.captureRms > 0.001f && !signalReceived_) {
        signalReceived_ = true;
        UpdateStatusChip();
    }

    if (!isVisible() || !diagBody_->isVisible()) return;

    QString dbStr = (snap.captureRms <= 0.00001f) ? "-∞ dB" : QString("%1 dB").arg(20.0 * std::log10(snap.captureRms), 0, 'f', 1);
    diagCaptureRmsLbl_->setText(QString("Capture RMS: %1 (%2)").arg(dbStr).arg(snap.captureRms, 0, 'f', 3));
    diagChunksLbl_->setText(QString("Capture Chunks/s: %1 /s").arg(snap.chunksPerSecond));

    while (QLayoutItem* item = diagListLayout_->takeAt(0)) {
        if (item->widget()) item->widget()->deleteLater();
        delete item;
    }

    auto devs = engine_->GetDevices();
    for (const auto& info : devs) {
        auto it = snap.devices.find(info.id);
        if (it == snap.devices.end()) continue;
        const auto& d = it->second;
        auto* lbl = new QLabel(QString("%1 — Queue: %2 ms (tgt %3 ms) | Skips: %4 | Drift: %5 ppm | Underruns: %6 | Overflows: %7")
            .arg(QString::fromStdString(info.name))
            .arg(d.queuedMs, 0, 'f', 0)
            .arg(d.targetMs, 0, 'f', 0)
            .arg(d.skipEvents)
            .arg(d.driftPpm, 0, 'f', 1)
            .arg(d.underrunEvents)
            .arg(d.overflowEvents));
        lbl->setWordWrap(true);
        lbl->setStyleSheet("color: #d4d4d8; font-size: 11px; background: #101318; border: 1px solid #2e2e33; border-radius: 4px; padding: 6px;");
        diagListLayout_->addWidget(lbl);
    }
}

void MainWindow::UpdateAllEffectiveLabels() {
    for (auto* card : deviceCards_) {
        card->UpdateEffectiveLevel();
    }
}

void MainWindow::ShowAndFocus() {
    if (!hasUserPositioned_) {
        PositionNearTrayIfFirstShow();
    } else {
        ClampToAvailableGeometry();
    }
    show();
    if (isMinimized()) showNormal();
    raise();
    activateWindow();
}

void MainWindow::OpenSettingsView() {
    pageStack_->setCurrentIndex(1);
    ShowAndFocus();
}

void MainWindow::ExitCompletely() {
    allowClose_ = true;
    if (trayIcon_) trayIcon_->hide();
    close();
    QApplication::quit();
}

void MainWindow::closeEvent(QCloseEvent* event) {
    if (!allowClose_ && !QSystemTrayIcon::isSystemTrayAvailable()) {
        event->accept();
        QApplication::quit();
        return;
    }
    if (!allowClose_) {
        event->ignore();
        hide();
        return;
    }
    QMainWindow::closeEvent(event);
}

void MainWindow::keyPressEvent(QKeyEvent* event) {
    if (event->key() == Qt::Key_Escape) {
        if (pageStack_->currentIndex() == 1) {
            pageStack_->setCurrentIndex(0);
        } else {
            if (QSystemTrayIcon::isSystemTrayAvailable()) hide(); else showMinimized();
        }
        return;
    }
    QMainWindow::keyPressEvent(event);
}

void MainWindow::showEvent(QShowEvent* event) {
    QMainWindow::showEvent(event);
    if (!hasUserPositioned_) {
        PositionNearTrayIfFirstShow();
    }
    if (meterTimer_ && !meterTimer_->isActive()) {
        meterTimer_->start();
    }
}

void MainWindow::hideEvent(QHideEvent* event) {
    QMainWindow::hideEvent(event);
    if (meterTimer_) meterTimer_->stop();
}

bool MainWindow::eventFilter(QObject* obj, QEvent* event) {
    if (obj == headerWidget_) {
        if (event->type() == QEvent::MouseButtonPress) {
            auto* me = static_cast<QMouseEvent*>(event);
            if (me->button() == Qt::LeftButton) {
                QWidget* child = headerWidget_->childAt(me->pos());
                if (!child || (child != statusChipBtn_ && !qobject_cast<QPushButton*>(child) && !qobject_cast<QSlider*>(child))) {
                    dragging_ = true;
                    dragStartPos_ = pos();
                    dragOffset_ = me->globalPos() - frameGeometry().topLeft();
                    return true;
                }
            }
        } else if (event->type() == QEvent::MouseMove && dragging_) {
            auto* me = static_cast<QMouseEvent*>(event);
            move(me->globalPos() - dragOffset_);
            if ((pos() - dragStartPos_).manhattanLength() > 4) {
                hasUserPositioned_ = true;
            }
            return true;
        } else if (event->type() == QEvent::MouseButtonRelease && dragging_) {
            dragging_ = false;
            ClampToAvailableGeometry();
            return true;
        }
    }
    return QMainWindow::eventFilter(obj, event);
}

void MainWindow::PositionNearTrayIfFirstShow() {
    QScreen* scr = QGuiApplication::primaryScreen();
    if (!scr) return;
    QRect avail = scr->availableGeometry();
    int w = std::min(width(), avail.width() - 24);
    int h = std::min(height(), avail.height() - 48);
    resize(w, h);
    move(avail.right() - w - 12, std::max(avail.top() + 12, avail.bottom() - h - 12));
}

void MainWindow::ClampToAvailableGeometry() {
    QScreen* scr = QGuiApplication::screenAt(frameGeometry().center());
    if (!scr) scr = QGuiApplication::primaryScreen();
    if (!scr) return;
    QRect avail = scr->availableGeometry();
    int x = std::clamp(this->x(), avail.left() + 8, std::max(avail.left() + 8, avail.right() - width() - 8));
    int y = std::clamp(this->y(), avail.top() + 8, std::max(avail.top() + 8, avail.bottom() - height() - 8));
    move(x, y);
}

} // namespace multiaudio

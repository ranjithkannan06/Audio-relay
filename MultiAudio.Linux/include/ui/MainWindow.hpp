#pragma once

#include "core/PulseAudioEngine.hpp"
#include <QMainWindow>
#include <QMap>
#include <QSystemTrayIcon>
#include <memory>

class MixerServer;
class QCheckBox;
class QCloseEvent;
class QKeyEvent;
class QLabel;
class QLineEdit;
class QMouseEvent;
class QProgressBar;
class QPushButton;
class QRadioButton;
class QShowEvent;
class QHideEvent;
class QSlider;
class QStackedWidget;
class QTimer;
class QVBoxLayout;
class QWidget;

namespace multiaudio {

class DeviceCardWidget;

class MainWindow : public QMainWindow {
    Q_OBJECT
public:
    explicit MainWindow(std::shared_ptr<PulseAudioEngine> engine, QWidget* parent = nullptr);
    ~MainWindow() override;

    void OpenDashboard();
    void ShowAndFocus();
    void OpenSettingsView();
    void ExitCompletely();

protected:
    void closeEvent(QCloseEvent* event) override;
    void keyPressEvent(QKeyEvent* event) override;
    void showEvent(QShowEvent* event) override;
    void hideEvent(QHideEvent* event) override;
    bool eventFilter(QObject* obj, QEvent* event) override;

private slots:
    void OnMeterTick();
    void RefreshDevicesUi();
    void RefreshDiagnosticsUi(const DiagnosticsSnapshot& snap);

private:
    void BuildUi();
    QWidget* BuildMainPage();
    QWidget* BuildSettingsPage();
    void UpdateStatusChip();
    void PositionNearTrayIfFirstShow();
    void ClampToAvailableGeometry();
    void UpdateAllEffectiveLabels();

    std::shared_ptr<PulseAudioEngine> engine_;
    QSystemTrayIcon* trayIcon_ = nullptr;
    MixerServer* mixer_ = nullptr;
    QTimer* meterTimer_ = nullptr;

    bool allowClose_ = false;
    bool hasUserPositioned_ = false;
    bool dragging_ = false;
    bool signalReceived_ = false;
    QPoint dragOffset_;
    QPoint dragStartPos_;

    QStackedWidget* pageStack_ = nullptr;
    QWidget* headerWidget_ = nullptr;
    QPushButton* statusChipBtn_ = nullptr;

    // Master controls
    QPushButton* masterMuteBtn_ = nullptr;
    QSlider* masterVolSlider_ = nullptr;
    QLabel* masterVolLabel_ = nullptr;

    // Setup panel
    QPushButton* setupHeaderBtn_ = nullptr;
    QWidget* setupBody_ = nullptr;
    QLabel* chkDaemonLbl_ = nullptr;
    QLabel* chkVirtSinkLbl_ = nullptr;
    QLabel* chkDefaultLbl_ = nullptr;
    QLabel* chkSignalLbl_ = nullptr;

    // Device cards
    QLabel* emptyLbl_ = nullptr;
    QLabel* devicesCountLbl_ = nullptr;
    QVBoxLayout* devicesListLayout_ = nullptr;
    QMap<QString, DeviceCardWidget*> deviceCards_;

    // Diagnostics
    QPushButton* diagHeaderBtn_ = nullptr;
    QWidget* diagBody_ = nullptr;
    QLabel* diagCaptureRmsLbl_ = nullptr;
    QLabel* diagChunksLbl_ = nullptr;
    QVBoxLayout* diagListLayout_ = nullptr;

    // Settings controls
    QRadioButton* profLowRadio_ = nullptr;
    QRadioButton* profBalRadio_ = nullptr;
    QRadioButton* profSafeRadio_ = nullptr;
    QCheckBox* autoAddChk_ = nullptr;
    QCheckBox* keepDefChk_ = nullptr;
    QCheckBox* restoreExitChk_ = nullptr;
    QLabel* overrideNoticeLbl_ = nullptr;
};

} // namespace multiaudio

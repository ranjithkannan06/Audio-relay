using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Forms;
using System.Windows.Interop;

namespace MultiAudio.App;

public class TrayService : IDisposable
{
    private readonly NotifyIcon _notifyIcon;
    private readonly Window _window;
    private readonly MainViewModel _viewModel;
    private bool _isDisposed;

    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(IntPtr hWnd);

    public TrayService(Window window, MainViewModel viewModel)
    {
        _window = window;
        _viewModel = viewModel;

        _notifyIcon = new NotifyIcon
        {
            Text = "MultiAudio - Virtual Audio Router",
            Icon = CreateApplicationIcon(),
            Visible = true
        };

        var contextMenu = new ContextMenuStrip();
        var openItem = new ToolStripMenuItem("Open MultiAudio", null, (s, e) => ShowWindow());
        var settingsItem = new ToolStripMenuItem("Settings", null, (s, e) => ShowSettings());
        var exitItem = new ToolStripMenuItem("Exit MultiAudio", null, (s, e) => ExitApp());

        contextMenu.Items.Add(openItem);
        contextMenu.Items.Add("Open dashboard", null, (_, _) => ((App)App.Current).Mixer?.Open());
        contextMenu.Items.Add(settingsItem);
        contextMenu.Items.Add(new ToolStripSeparator());
        contextMenu.Items.Add(exitItem);

        _notifyIcon.ContextMenuStrip = contextMenu;
        _notifyIcon.MouseClick += OnTrayClick;
        _notifyIcon.MouseDoubleClick += (s, e) =>
        {
            if (e.Button == MouseButtons.Left) ShowWindow();
        };
    }

    private void OnTrayClick(object? sender, MouseEventArgs e)
    {
        if (e.Button == MouseButtons.Left)
        {
            ToggleWindow();
        }
    }

    public void ToggleWindow()
    {
        // Microsoft PC Manager behavior: if window is hidden, minimized, OR behind another window, bring it forward.
        // Only hide to tray if it is already visible AND focused in the foreground.
        if (_window.IsVisible && _window.WindowState != WindowState.Minimized && _window.IsActive)
        {
            _window.Hide();
        }
        else
        {
            ShowWindow();
        }
    }

    public void ShowWindow()
    {
        if (_window is MainWindow mw)
        {
            if (!mw.HasUserPositioned)
            {
                mw.PositionNearTray();
            }
            else
            {
                mw.ClampToWorkArea();
            }
        }
        else
        {
            PositionWindowNearTray();
        }

        if (!_window.IsVisible)
        {
            _window.Show();
        }

        if (_window.WindowState == WindowState.Minimized)
        {
            _window.WindowState = WindowState.Normal;
        }

        // Bring cleanly to foreground without staying Topmost
        bool wasTopmost = _window.Topmost;
        _window.Topmost = true;
        _window.Topmost = wasTopmost;

        var helper = new WindowInteropHelper(_window);
        if (helper.Handle != IntPtr.Zero)
        {
            SetForegroundWindow(helper.Handle);
        }

        _window.Activate();
        _window.Focus();

        if (_window is MainWindow mainWin && !mainWin.HasUserPositioned)
        {
            mainWin.PositionNearTray();
        }
    }

    public void ShowSettings()
    {
        _viewModel.IsSettingsOpen = true;
        ShowWindow();
    }

    public void PositionWindowNearTray()
    {
        var workArea = SystemParameters.WorkArea;
        var width = _window.ActualWidth > 0 ? _window.ActualWidth : (_window.Width > 0 ? _window.Width : 420);
        var height = _window.ActualHeight > 0 ? _window.ActualHeight : 540;
        _window.Left = workArea.Right - width - 12;
        _window.Top = Math.Max(workArea.Top + 12, workArea.Bottom - height - 12);
    }

    private void ExitApp()
    {
        if (_window is MainWindow mw)
        {
            mw.AllowClose = true;
        }
        DeviceSettingsStorage.FlushImmediate();
        _notifyIcon.Visible = false;
        _notifyIcon.Dispose();
        System.Windows.Application.Current.Shutdown();
    }

    private static Icon CreateApplicationIcon()
    {
        var iconPath = System.IO.Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "app.ico");
        if (System.IO.File.Exists(iconPath))
        {
            try
            {
                return new Icon(iconPath, SystemInformation.SmallIconSize);
            }
            catch
            {
                // Fall back to runtime generation
            }
        }

        // Generate crisp modern icon programmatically
        using var bmp = new Bitmap(32, 32);
        using var g = Graphics.FromImage(bmp);
        g.SmoothingMode = SmoothingMode.AntiAlias;

        // Dark rounded rectangle background
        using var bgBrush = new SolidBrush(System.Drawing.Color.FromArgb(24, 24, 27));
        g.FillEllipse(bgBrush, 1, 1, 30, 30);

        // Vibrant accent circle/ring
        using var ringPen = new System.Drawing.Pen(System.Drawing.Color.FromArgb(59, 130, 246), 2f);
        g.DrawEllipse(ringPen, 2, 2, 28, 28);

        // Soundwave bars
        using var waveBrush = new SolidBrush(System.Drawing.Color.FromArgb(255, 255, 255));
        g.FillRectangle(waveBrush, 8, 12, 2, 8);
        g.FillRectangle(waveBrush, 13, 8, 2, 16);
        g.FillRectangle(waveBrush, 18, 6, 2, 20);
        g.FillRectangle(waveBrush, 23, 11, 2, 10);

        var hIcon = bmp.GetHicon();
        return Icon.FromHandle(hIcon);
    }

    public void Dispose()
    {
        if (!_isDisposed)
        {
            _isDisposed = true;
            _notifyIcon.Visible = false;
            _notifyIcon.Dispose();
        }
    }
}

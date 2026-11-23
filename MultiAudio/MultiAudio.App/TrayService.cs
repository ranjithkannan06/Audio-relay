using System;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Windows;
using System.Windows.Forms;

namespace MultiAudio.App;

public class TrayService : IDisposable
{
    private readonly NotifyIcon _notifyIcon;
    private readonly Window _window;
    private readonly MainViewModel _viewModel;
    private bool _isDisposed;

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
        var exitItem = new ToolStripMenuItem("Exit", null, (s, e) => ExitApp());

        contextMenu.Items.Add(openItem);
        contextMenu.Items.Add(settingsItem);
        contextMenu.Items.Add(new ToolStripSeparator());
        contextMenu.Items.Add(exitItem);

        _notifyIcon.ContextMenuStrip = contextMenu;
        _notifyIcon.MouseClick += OnTrayClick;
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
        if (_window.IsVisible && _window.WindowState != WindowState.Minimized)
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
        PositionWindowNearTray();
        _window.Show();
        _window.WindowState = WindowState.Normal;
        _window.Activate();
        _window.Focus();
    }

    public void ShowSettings()
    {
        _viewModel.IsSettingsOpen = true;
        ShowWindow();
    }

    public void PositionWindowNearTray()
    {
        var workArea = SystemParameters.WorkArea;
        // Position window above taskbar in bottom-right corner
        _window.Left = workArea.Right - _window.Width - 14;
        _window.Top = workArea.Bottom - _window.Height - 14;
    }

    private void ExitApp()
    {
        _notifyIcon.Visible = false;
        _notifyIcon.Dispose();
        _viewModel.Engine.Dispose();
        System.Windows.Application.Current.Shutdown();
    }

    private static Icon CreateApplicationIcon()
    {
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

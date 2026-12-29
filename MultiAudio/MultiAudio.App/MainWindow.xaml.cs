using System;
using System.ComponentModel;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Controls.Primitives;
using System.Windows.Input;
using System.Windows.Media;

namespace MultiAudio.App;

public partial class MainWindow : Window
{
    private readonly MainViewModel _viewModel;
    public bool AllowClose { get; set; }
    public bool HasUserPositioned { get; private set; }

    public MainWindow(MainViewModel viewModel)
    {
        InitializeComponent();
        _viewModel = viewModel;
        DataContext = _viewModel;
        IsVisibleChanged += (_, _) => UpdateVisibility();
        StateChanged += (_, _) => UpdateVisibility();
        void UpdateVisibility() => _viewModel.SetWindowVisibility(IsVisible && WindowState != WindowState.Minimized);
        SizeChanged += (_, _) =>
        {
            if (IsVisible && WindowState == WindowState.Normal)
            {
                ClampToWorkArea();
            }
        };

        try
        {
            var processPath = Environment.ProcessPath;
            if (!string.IsNullOrEmpty(processPath) && System.IO.File.Exists(processPath))
            {
                using var icon = System.Drawing.Icon.ExtractAssociatedIcon(processPath);
                if (icon != null)
                {
                    Icon = System.Windows.Interop.Imaging.CreateBitmapSourceFromHIcon(
                        icon.Handle,
                        Int32Rect.Empty,
                        System.Windows.Media.Imaging.BitmapSizeOptions.FromEmptyOptions());
                }
            }
        }
        catch { }
    }

    public void PositionNearTray()
    {
        var workArea = SystemParameters.WorkArea;
        double width = ActualWidth > 0 ? ActualWidth : (Width > 0 ? Width : 420);
        double height = ActualHeight > 0 ? ActualHeight : 540;
        Left = workArea.Right - width - 12;
        Top = Math.Max(workArea.Top + 12, workArea.Bottom - height - 12);
        ClampToWorkArea();
    }

    public void ClampToWorkArea()
    {
        var workArea = SystemParameters.WorkArea;
        double width = ActualWidth > 0 ? ActualWidth : (Width > 0 ? Width : 420);
        double height = ActualHeight > 0 ? ActualHeight : 540;

        if (Left + width > workArea.Right - 8)
            Left = workArea.Right - width - 8;
        if (Left < workArea.Left + 8)
            Left = workArea.Left + 8;

        if (Top + height > workArea.Bottom - 8)
            Top = workArea.Bottom - height - 8;
        if (Top < workArea.Top + 8)
            Top = workArea.Top + 8;
    }

    private bool IsInteractiveHeaderElement(DependencyObject? source)
    {
        while (source != null)
        {
            if (source == StatusChipBorder ||
                source is System.Windows.Controls.Primitives.ButtonBase ||
                source is Slider ||
                source is System.Windows.Controls.TextBox)
            {
                return true;
            }
            source = VisualTreeHelper.GetParent(source);
        }
        return false;
    }

    private void OnHeaderMouseDown(object sender, MouseButtonEventArgs e)
    {
        if (e.ChangedButton == MouseButton.Left && !IsInteractiveHeaderElement(e.OriginalSource as DependencyObject))
        {
            double prevLeft = Left;
            double prevTop = Top;
            DragMove();
            if (Math.Abs(Left - prevLeft) > 2 || Math.Abs(Top - prevTop) > 2)
            {
                HasUserPositioned = true;
            }
        }
    }

    private void OpenDashboard(object sender, RoutedEventArgs e) => ((App)App.Current).Mixer?.Open();

    private void OnMinimizeButtonClick(object sender, RoutedEventArgs e)
    {
        WindowState = WindowState.Minimized;
    }

    private void OnCloseButtonClick(object sender, RoutedEventArgs e)
    {
        Hide();
    }

    protected override void OnClosing(CancelEventArgs e)
    {
        if (!AllowClose)
        {
            e.Cancel = true;
            Hide();
            return;
        }
        base.OnClosing(e);
    }

    private void OnStatusChipClick(object sender, MouseButtonEventArgs e)
    {
        e.Handled = true;
        _viewModel.IsSetupPanelExpanded = !_viewModel.IsSetupPanelExpanded;
    }

    private void OnSetupHeaderClick(object sender, MouseButtonEventArgs e)
    {
        _viewModel.IsSetupPanelExpanded = !_viewModel.IsSetupPanelExpanded;
    }

    private void OnDiagnosticsHeaderClick(object sender, MouseButtonEventArgs e)
    {
        _viewModel.IsDiagnosticsExpanded = !_viewModel.IsDiagnosticsExpanded;
    }

    protected override void OnKeyDown(System.Windows.Input.KeyEventArgs e)
    {
        base.OnKeyDown(e);
        if (e.Key == Key.Escape)
        {
            if (_viewModel.IsSettingsOpen)
            {
                _viewModel.IsSettingsOpen = false;
            }
            else
            {
                Hide();
            }
        }
    }
}

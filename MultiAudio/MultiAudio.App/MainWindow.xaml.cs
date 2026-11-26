using System;
using System.Windows;
using System.Windows.Input;

namespace MultiAudio.App;

public partial class MainWindow : Window
{
    private readonly MainViewModel _viewModel;

    public MainWindow(MainViewModel viewModel)
    {
        InitializeComponent();
        _viewModel = viewModel;
        DataContext = _viewModel;
        IsVisibleChanged += (s, e) => _viewModel?.SetWindowVisibility(IsVisible);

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

    private void OnHeaderMouseDown(object sender, MouseButtonEventArgs e)
    {
        if (e.ChangedButton == MouseButton.Left)
        {
            DragMove();
        }
    }

    private void OnCloseButtonClick(object sender, RoutedEventArgs e)
    {
        Hide();
    }

    private void OnStatusChipClick(object sender, MouseButtonEventArgs e)
    {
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
        if (e.Key == System.Windows.Input.Key.Escape)
        {
            Hide();
        }
    }
}

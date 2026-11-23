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
}

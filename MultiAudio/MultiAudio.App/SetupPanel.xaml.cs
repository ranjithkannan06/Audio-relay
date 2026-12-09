using System;
using System.Threading.Tasks;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using UserControl = System.Windows.Controls.UserControl;

namespace MultiAudio.App;

public partial class SetupPanel : UserControl
{
    public SetupPanel()
    {
        InitializeComponent();
    }

    private void OnSetupHeaderClick(object sender, MouseButtonEventArgs e)
    {
        if (DataContext is MainViewModel vm)
        {
            vm.IsSetupPanelExpanded = !vm.IsSetupPanelExpanded;
        }
    }

    private void OnMakeDefaultClick(object sender, RoutedEventArgs e)
    {
        if (DataContext is MainViewModel vm)
        {
            vm.MakeCableInputDefaultCommand.Execute(null);
        }
        else
        {
            DefaultDeviceSwitcher.MakeCableInputDefault();
        }
    }

    private void OnRestoreDefaultClick(object sender, RoutedEventArgs e)
    {
        if (DataContext is MainViewModel vm)
        {
            vm.RestorePreviousDefaultCommand.Execute(null);
        }
        else
        {
            DefaultDeviceSwitcher.RestorePreviousDefault();
        }
    }

    private async void OnInstallDriverClick(object sender, RoutedEventArgs e)
    {
        try
        {
            if (DataContext is MainViewModel vm)
            {
                vm.InstallDriverCommand.Execute(null);
            }
            else
            {
                await Task.Run(() => DriverSetup.InstallDriver());
            }
        }
        catch (Exception ex)
        {
            App.LogUnhandledException("SetupPanel.OnInstallDriverClick", ex);
        }
    }

    private void OnRenameCableClick(object sender, RoutedEventArgs e)
    {
        EndpointRenamer.RenameEndpointsElevated();
    }
}

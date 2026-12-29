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
}

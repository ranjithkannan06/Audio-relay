using System.IO;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using MultiAudio.Setup;
using Button = System.Windows.Controls.Button;
using CheckBox = System.Windows.Controls.CheckBox;
using ScrollViewer = System.Windows.Controls.ScrollViewer;

namespace MultiAudio.Tests;

[TestClass]
public class InstallerLayoutTests
{
    [DataTestMethod]
    [DataRow(520, 550, 120, false)]
    [DataRow(344, 256, 192, false)]
    [DataRow(460, 356, 144, true)]
    public void OptionsScrollAndActionsStayVisible(int width, int height, int dpi, bool uninstall)
    {
        Exception? failure = null;
        var thread = new Thread(() =>
        {
            try
            {
                var window = new InstallerWindow(uninstall);
                var content = (FrameworkElement)window.Content;
                var body = (ScrollViewer)window.FindName("Body");
                var action = (Button)window.FindName("ActionButton");
                var cancel = (Button)window.FindName("CancelButton");
                var last = (CheckBox)window.FindName("LaunchCheckBox");
                window.Content = null;
                content.Resources.MergedDictionaries.Add(window.Resources);
                content.SetValue(System.Windows.Documents.TextElement.ForegroundProperty, window.Foreground);
                content.SetValue(System.Windows.Documents.TextElement.FontSizeProperty, window.FontSize);
                content.SetValue(System.Windows.Documents.TextElement.FontFamilyProperty, window.FontFamily);
                content.Measure(new System.Windows.Size(width, height));
                content.Arrange(new Rect(0,0,width,height));
                content.UpdateLayout();
                Assert.AreEqual(uninstall ? "Uninstall" : "Install", action.Content);
                Assert.AreEqual("Cancel", cancel.Content);
                Assert.AreEqual(0d, body.ScrollableWidth);
                foreach (var button in new[]{action,cancel})
                {
                    var corner = button.TranslatePoint(new System.Windows.Point(button.ActualWidth,button.ActualHeight), content);
                    Assert.IsTrue(button.ActualWidth >= 100 && corner.X <= width && corner.Y <= height, $"Button {button.Content} width {button.ActualWidth}, corner {corner}");
                }
                if (!uninstall)
                {
                    body.ScrollToBottom();
                    content.UpdateLayout();
                    Assert.IsTrue(last.ActualHeight >= 18);
                    Assert.IsTrue(last.TranslatePoint(new System.Windows.Point(0,last.ActualHeight),body).Y <= body.ActualHeight + 1);
                    var startup = (CheckBox)window.FindName("StartupCheckBox");
                    if (width < 360) Assert.IsTrue(startup.ActualHeight > 28, "Startup label must wrap");
                    if (width >= 520) Assert.AreEqual(0d, body.ScrollableHeight);
                }
                var bitmap = new RenderTargetBitmap(width*dpi/96,height*dpi/96,dpi,dpi,PixelFormats.Pbgra32);
                bitmap.Render(content);
                var encoder = new PngBitmapEncoder();
                encoder.Frames.Add(BitmapFrame.Create(bitmap));
                using var file = File.Create(Path.Combine(AppContext.BaseDirectory, $"setup-{dpi}.png"));
                encoder.Save(file);
                window.Close();
            }
            catch (Exception ex) { failure = ex; }
        });
        thread.SetApartmentState(ApartmentState.STA);
        thread.Start();
        Assert.IsTrue(thread.Join(TimeSpan.FromSeconds(30)));
        Assert.IsNull(failure, failure?.ToString());
    }
}

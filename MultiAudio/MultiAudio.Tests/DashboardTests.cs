using System.Net;
using System.Net.Http;
using System.Text;
using System.Windows.Threading;
using MultiAudio.App;

namespace MultiAudio.Tests;

[TestClass]
public class DashboardTests
{
    [TestMethod]
    public async Task DashboardRejectsUntrustedRequestsBeforeAccessingTheMixer()
    {
        // No device model is needed for the HTTP boundary tests.
        var server = new Dashboard(null!, Dispatcher.CurrentDispatcher);
        try
        {
            var url = new Uri(await server.Start());
            Assert.AreEqual("127.0.0.1", url.Host);
            using var client = new HttpClient { BaseAddress = url, Timeout = TimeSpan.FromSeconds(5) };
            StringAssert.Contains(await client.GetStringAsync("/"), "Bluetooth mixer");
            StringContent Body(string json) => new(json, Encoding.UTF8, "application/json");
            Assert.AreEqual(HttpStatusCode.Forbidden, (await client.PostAsync("/api", Body("{}"))).StatusCode);
            client.DefaultRequestHeaders.Add("X-Mixer", url.Fragment[1..]);
            Assert.AreEqual(HttpStatusCode.Forbidden, (await client.PostAsync("/api", Body("{}"))).StatusCode);
            client.DefaultRequestHeaders.Add("Origin", url.GetLeftPart(UriPartial.Authority));
            Assert.AreEqual(HttpStatusCode.BadRequest, (await client.PostAsync("/api", Body("{"))).StatusCode);
        }
        finally { await server.Stop(); }
    }

    [TestMethod]
    public void UnsignedFileCannotPassDriverVerification()
    {
        Assert.IsFalse(DriverTrust.Verify(typeof(DashboardTests).Assembly.Location));
    }
}

using System.Diagnostics;
using System.IO;
using System.Net;
using System.Security.Cryptography;
using System.Text.Json;
using System.Windows.Threading;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Http;
using Microsoft.Extensions.Logging;

namespace MultiAudio.App;

public sealed class Dashboard(MainViewModel model, Dispatcher dispatcher)
{
    private readonly string token = Convert.ToHexString(RandomNumberGenerator.GetBytes(32));
    private WebApplication? server;
    private bool starting;

    public async void Open()
    {
        if (starting) return;
        starting = true;
        try
        {
            var url = await Start();
            Process.Start(new ProcessStartInfo(url) { UseShellExecute = true });
        }
        catch (Exception ex)
        {
            App.LogUnhandledException("Dashboard", ex);
            await Stop();
            System.Windows.MessageBox.Show("Could not open the local dashboard. Try again.", "MultiAudio");
        }
        finally { starting = false; }
    }

    internal async Task<string> Start()
    {
        if (server == null)
        {
            var builder = WebApplication.CreateSlimBuilder();
            builder.Logging.ClearProviders();
            builder.WebHost.ConfigureKestrel(options =>
            {
                options.Listen(IPAddress.Loopback, 0);
                options.Limits.MaxRequestBodySize = 4096;
                options.Limits.MaxConcurrentConnections = 16;
            });
            server = builder.Build();
            server.Run(Handle);
            await server.StartAsync();
        }
        return server.Urls.Single() + "/#" + token;
    }

    public async Task Stop()
    {
        var current = server;
        server = null;
        if (current != null) await current.DisposeAsync().ConfigureAwait(false);
    }

    private async Task Handle(HttpContext context)
    {
        var req = context.Request;
        var res = context.Response;
        var host = $"127.0.0.1:{context.Connection.LocalPort}";
        res.Headers.CacheControl = "no-store";
        res.Headers["Content-Security-Policy"] = "default-src 'none'; img-src data:; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'";
        if (req.Host.Value != host) { res.StatusCode = 403; return; }
        if (req.Method == "GET" && req.Path == "/")
        {
            res.ContentType = "text/html; charset=utf-8";
            using var html = typeof(Dashboard).Assembly.GetManifestResourceStream("Mixer.html")!;
            await html.CopyToAsync(res.Body);
            return;
        }
        if (req.Method != "POST" || req.Path != "/api" || req.Headers.Origin != "http://" + host ||
            req.Headers["X-Mixer"] != token || !req.HasJsonContentType())
        {
            res.StatusCode = 403;
            return;
        }
        try
        {
            using var doc = await JsonDocument.ParseAsync(req.Body, cancellationToken: context.RequestAborted);
            var result = await dispatcher.InvokeAsync(() => Apply(doc.RootElement), DispatcherPriority.Background, context.RequestAborted);
            if (result == null) { res.StatusCode = 400; return; }
            await res.WriteAsJsonAsync(result);
        }
        catch (JsonException) { res.StatusCode = 400; }
    }

    private object? Apply(JsonElement request)
    {
        if (request.ValueKind != JsonValueKind.Object) return null;
        if (request.EnumerateObject().Any())
        {
            if (!request.TryGetProperty("id", out var id) || id.ValueKind != JsonValueKind.String ||
                !request.TryGetProperty("field", out var field) || field.ValueKind != JsonValueKind.String ||
                !request.TryGetProperty("value", out var value)) return null;
            var device = model.Devices.FirstOrDefault(d => d.Id == id.GetString());
            if (id.GetString() != "" && device == null) return null;
            var isBool = value.ValueKind is JsonValueKind.True or JsonValueKind.False;
            int n = -1;
            bool number = value.ValueKind == JsonValueKind.Number && value.TryGetInt32(out n) && n >= 0;
            switch (field.GetString())
            {
                case "enabled" when isBool && device != null: device.Enabled = value.GetBoolean(); break;
                case "muted" when isBool:
                    if (device == null) model.MasterMuted = value.GetBoolean();
                    else device.Muted = value.GetBoolean();
                    break;
                case "volume" when number && n <= 100:
                    if (device == null) model.MasterVolumePercent = n;
                    else device.VolumePercent = n;
                    break;
                case "delay" when number && n <= 500 && device != null: device.DelayMs = n; break;
                default: return null;
            }
        }
        return new
        {
            status = model.Engine.IsRoutingActive ? "MultiCaster active" : "Open MultiAudio to finish audio setup.",
            master = new { id = "", name = "Master volume", volume = model.MasterVolumePercent, muted = model.MasterMuted },
            devices = model.Devices.Select(d => new { id = d.Id, name = d.Name, detail = d.StateText,
                enabled = d.Enabled, muted = d.Muted, volume = d.VolumePercent, delay = d.DelayMs }).ToArray()
        };
    }
}

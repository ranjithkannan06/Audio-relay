# Windows installer

Run this from the repository root with the .NET 8 SDK installed.

~~~powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\installer\build_installer.ps1
~~~

The script publishes a compressed, self-contained win-x64 executable. The WPF **MultiAudio.Setup** project embeds the published executable by default. Pass **-UseInnoSetup** to opt into the legacy installer when Inno Setup 6 is available. Both builds are copied to **dist/windows/**.

Exit the running app from the tray before replacing files. The native installer checks for an existing running installation. Setup needs administrator rights for Program Files, shortcuts and uninstall registration. Startup uses the current user's Run key with **--minimized**. The local dashboard needs no inbound LAN firewall rule.

Release builds omit third-party driver files by default. Pass **-BundleDriver** only for an authorized offline build. The driver archive at **MultiAudio/MultiAudio.App/Resources/VBCABLE_Driver_Pack.zip** is optional and ignored by Git. Without an embedded archive, the app can use a local package or download a driver. It verifies the installer with WinVerifyTrust and checks the publisher before requesting elevation. Confirm redistribution rights before sharing a build containing third-party files.

The app supports **--check-driver**, **--install-driver**, **--restore-default**, **--rename-endpoints** and **--restore-endpoints**. Only the first is a read-only check. Uninstall leaves VB-CABLE installed for other applications.

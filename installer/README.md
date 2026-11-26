# MultiAudio Installer & Deployment Automation

This directory contains the Inno Setup 6 installation package configuration and build automation for **MultiAudio**.

## Files
- `MultiAudio.iss`: Inno Setup 6 installation script.
- `build_installer.ps1`: Automated build and packaging script.
- `dist/`: Output directory for the published self-contained `MultiAudio.exe`.
- `Output/`: Output directory where Inno Setup places `MultiAudio-Setup.exe`.

## Installer Features (`MultiAudio.iss`)
1. **Per-machine installation**:
   - Target: `{autopf}\MultiAudio` (`C:\Program Files\MultiAudio`).
   - `PrivilegesRequired=admin`.
2. **Shortcuts & Startup**:
   - Start Menu shortcut.
   - Optional Desktop shortcut (`desktopicon` task).
   - Optional "Start with Windows" checkbox (`startwithwindows` task) running with `--minimized`.
3. **In-place Upgrade & Running Process Detection**:
   - Automatically detects and closes any running `MultiAudio.exe` instances before copying files during both installation and uninstallation.
4. **VB-CABLE Driver Integration (Contract with Agent C)**:
   - After copying files, executes `{app}\MultiAudio.exe --check-driver`.
   - Exit codes:
     - `0`: Driver is already installed (setup skips the driver prompt).
     - `1`: Driver is missing.
   - If missing, displays an interactive wizard page with a checked checkbox:
     - `"Install the free VB-CABLE virtual audio driver (required)"`
   - If ticked, executes `{app}\MultiAudio.exe --install-driver` with `runas` elevation.
     - Exit code `0`: Successfully installed.
     - Exit code `2`: Installation failed (displays alert).
     - Exit code `3`: Installed, restart required (`NeedRestart()` flagged).
5. **Windows Firewall Rule**:
   - Automatically registers an inbound Windows Firewall allow rule for `MultiAudio.exe` scoped strictly to the Private profile on installation.
   - Cleans up the firewall rule cleanly during uninstallation.
6. **Offline Driver Pack & Authenticode Security**:
   - Checks for local `VBCABLE_Driver_Pack*.zip` in the installer or app directory for offline setups before attempting HTTPS download.
   - Authenticode signature on `VBCABLE_Setup_x64.exe` is verified before execution to ensure authenticity.
7. **Safe Uninstaller**:
   - Gracefully closes any running `MultiAudio.exe`.
   - Executes `{app}\MultiAudio.exe --restore-default` to revert Windows default playback device before deleting files.
   - Removes application files, shortcuts, and startup registry entries (`HKLM` and `HKCU`).
   - Displays clear instructions on how the user can uninstall the VB-CABLE driver via Windows Apps & Features if desired (never uninstalls VB-CABLE silently to avoid breaking other applications).

## Build Automation (`build_installer.ps1`)
To build the distribution binary and compile the installer:

```powershell
powershell -ExecutionPolicy Bypass -File .\installer\build_installer.ps1
```

### Inno Setup Compiler Requirement
If Inno Setup 6 compiler (`iscc.exe`) is not installed on the system, the script:
1. Successfully publishes the self-contained single-file win-x64 binary to `installer/dist/MultiAudio.exe`.
2. Searches for `iscc.exe` in:
   - `PATH`
   - `${env:ProgramFiles(x86)}\Inno Setup 6\iscc.exe`
   - `${env:ProgramFiles}\Inno Setup 6\iscc.exe`
3. If missing, prints clear instructions with official download link (https://jrsoftware.org/isdl.php) and exits cleanly with code `0`.

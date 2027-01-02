"""Launch the extracted Qt package without touching the user's audio session."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile
import time

parser = argparse.ArgumentParser()
parser.add_argument("--binary", type=Path)
args = parser.parse_args()
with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    if args.binary:
        binary = args.binary.resolve(strict=True)
    else:
        arch = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
        subprocess.run(["dpkg-deb", "-x", f"dist/multiaudio-{arch}.deb", folder], check=True)
        binary = root / "usr/bin/MultiAudio"
    root.chmod(0o700)
    env = dict(os.environ, HOME=folder, XDG_RUNTIME_DIR=folder, XDG_CONFIG_HOME=folder,
               PULSE_SERVER="unix:" + folder + "/absent", QT_QPA_PLATFORM="offscreen")
    subprocess.run([binary, "--version"], env=env, check=True)
    process = subprocess.Popen([binary, "--minimized"], env=env)
    try:
        for step in range(3):
            time.sleep(4)
            assert process.poll() is None, "App quit while waiting for PulseAudio"
            for _ in range(10):
                subprocess.run([binary], env=env, check=True, timeout=3)
            print(next(line for line in Path(f"/proc/{process.pid}/status").read_text().splitlines()
                       if line.startswith("VmRSS:")))
    finally:
        process.terminate()
        process.wait(timeout=5)

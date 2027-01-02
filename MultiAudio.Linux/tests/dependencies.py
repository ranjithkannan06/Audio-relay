"""Exercise installer choices with isolated fake managers, never the host's."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / 'dependencies.sh'
BASH = shutil.which('bash')


class DependencyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.log = self.root / 'calls'
        self.stub('uname', 'echo aarch64')
        self.stub('sudo', 'echo sudo >> calls; exec "$@"')
        for command in ['cmake', 'ctest', 'make', 'c++', 'python3']:
            self.stub(command, 'exit 0')
        self.stub('pkg-config', 'test -e ready')
        for pm in ['apt-get', 'dnf', 'yum', 'pacman', 'zypper']:
            self.stub(pm, 'echo "$0 $*" >> calls; : > ready')

    def stub(self, name, body):
        path = self.root / name
        path.write_text('#!/bin/sh\n' + body + '\n')
        path.chmod(0o755)

    def run_script(self, distro='ubuntu', mode='--install', like='', code=0):
        (self.root / 'release').write_text(
            f'ID="{distro}"\nVERSION_ID=9\nID_LIKE=\'{like}\'\n')
        result = subprocess.run(
            [BASH, '-c', 'source "$1"; dependencies release "$2"', 'test', SCRIPT, mode],
            cwd=self.root, env={'PATH': str(self.root)}, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode, code, result.stdout)
        return result.stdout

    def test_plans(self):
        for ids, pm, qt in [
            ('ubuntu debian linuxmint kali pop', 'apt-get', 'qtbase5-dev'),
            ('rhel fedora almalinux rocky', 'dnf', 'qt5-qtbase-devel'),
            ('arch manjaro', 'pacman', 'qt5-base'),
            ('opensuse-leap opensuse-tumbleweed', 'zypper', 'libqt5-qtbase-devel'),
        ]:
            for distro in ids.split():
                with self.subTest(distro=distro):
                    plan = self.run_script(distro, '--plan')
                    self.assertIn('architecture aarch64', plan)
                    self.assertIn('Package manager: ' + pm, plan)
                    self.assertIn(qt, plan)
        self.assertFalse(self.log.exists())

    def test_legacy_manager_and_family(self):
        (self.root / 'dnf').unlink()
        self.run_script('derivative', like='rhel fedora')
        self.assertIn('/yum -y install', self.log.read_text())

    def test_install_is_idempotent(self):
        self.run_script()
        calls = self.log.read_text()
        self.assertIn('apt-get update', calls)
        self.assertIn('apt-get install', calls)
        self.assertEqual('sudo' in calls, os.geteuid() != 0)
        self.assertIn('already present', self.run_script())
        self.assertEqual(self.log.read_text(), calls)

    def test_failures(self):
        self.stub('apt-get', 'exit 42')
        self.run_script(code=42)
        self.stub('apt-get', 'exit 0')
        self.assertIn('verification failed', self.run_script(code=1))
        (self.root / 'apt-get').unlink()
        self.assertIn('No compatible manager', self.run_script(code=1))
        self.run_script(mode='--invalid', code=2)

    def test_missing_sudo(self):
        (self.root / 'sudo').unlink()
        if os.geteuid() == 0:
            self.run_script()
        else:
            self.assertIn('No sudo available', self.run_script(code=1))
            self.assertFalse(self.log.exists())


if __name__ == '__main__':
    unittest.main()

"""Install into the extracted folder. No admin rights or API key required."""
import argparse
from pathlib import Path
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parent
ENV = ROOT / ".venv"
PY = ENV / "Scripts" / "python.exe"


def shortcut():
    from win32com.client import Dispatch
    shell = Dispatch("WScript.Shell")
    desktop = Path(shell.SpecialFolders("Desktop"))
    name = desktop / "会議の文字起こし.lnk"
    link = shell.CreateShortcut(str(name))
    target = str(PY.with_name("pythonw.exe"))
    if name.exists() and (link.TargetPath != target or link.Arguments != '"app.py"'):
        print("Existing shortcut kept. Use Start.cmd.")
        return
    link.TargetPath = target
    link.Arguments = '"app.py"'
    link.WorkingDirectory = str(ROOT)
    link.Save()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--local", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--shortcut", action="store_true")
    args = parser.parse_args()
    if sys.version_info[:2] != (3, 14) or sys.maxsize <= 2**32:
        sys.exit("Python 3.14 x64 is required.")
    if args.shortcut:
        shortcut()
        return
    if not PY.exists():
        venv.create(ENV, with_pip=True)

    def run(*params):
        subprocess.run([str(PY), *params], cwd=ROOT, check=True)

    requirements = "requirements-local.txt" if args.local else "requirements.txt"
    run("-m", "pip", "install", "--only-binary=:all:", "-r", requirements)
    run("-m", "pip", "check")
    run("-c", "import app, minutes, loopback, api_transcriber, win32com.client")
    if args.local:
        run("-c", "import faster_whisper")
    if args.check:
        run("-m", "unittest", "-v")
    else:
        run("install.py", "--shortcut")


if __name__ == "__main__":
    main()

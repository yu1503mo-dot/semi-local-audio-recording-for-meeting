"""Run in the dedicated 3.14 x64 build environment with PyInstaller installed."""
import hashlib
import importlib.metadata as metadata
from pathlib import Path
import subprocess
import sys


def release_files():
    dist = Path("dist")
    exe = dist / "MeetingTranscriber.exe"
    with exe.open("rb") as binary:
        digest = hashlib.file_digest(binary, "sha256").hexdigest()
    (dist / "SHA256SUMS.txt").write_text(f"{digest}  {exe.name}\n", encoding="ascii")
    base = Path(sys.base_prefix)
    with (dist / "Licenses.txt").open("w", encoding="utf-8") as out:
        def include(label, file):
            if file.is_file():
                print("\n---", label, "---\n", file.read_text(encoding="utf-8", errors="replace"), file=out)
        include("MeetingTranscriber", Path("LICENSE"))
        include("Python", base / "LICENSE.txt")
        for file in (base / "tcl").glob("*/license.terms"):
            include(file.parent.name, file)
        for dep in metadata.distributions():
            if dep.name.lower() in ("pip", "setuptools"):
                continue
            for file in dep.files or ():
                if file.name.lower().startswith(("license", "copying", "notice")) and file.suffix.lower() in (
                        "", ".txt", ".rst", ".md", ".mit", ".bsd", ".apache"):
                    include(f"{dep.name} {dep.version} {file.name}", dep.locate_file(file))
    print(exe.name, digest)


if __name__ == "__main__":
    subprocess.run([sys.executable, "-m", "unittest", "-q"], check=True)
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--onefile", "--windowed",
                    "--name", "MeetingTranscriber", "--hidden-import", "win32timezone",
                    "--collect-submodules", "openai",
                    "--collect-data", "openai", "--copy-metadata", "webrtcvad-wheels",
                    "--add-data", "LICENSE;.", "app.py"], check=True)
    subprocess.run(["dist/MeetingTranscriber.exe", "--smoke-test"], check=True, timeout=180)
    release_files()

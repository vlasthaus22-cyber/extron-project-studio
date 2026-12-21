"""Build the closed Windows x64 distribution with a local, isolated build environment."""
from importlib.metadata import distribution
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "output"
NAME = "Extron-Project-Studio-1.0.1-Windows-x64"
EXAMPLES = ("primary/devices.json", "primary/display_demo.py", "primary/main.py", "primary/room_modes.py",
            "secondary/main.py", "secondary/training_display.py", "secondary/training_modes.py")


def licenses(target):
    target.mkdir()
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", target / "Python.txt")
    for package in ("PyInstaller", "reportlab", "Pillow", "charset-normalizer"):
        dist = distribution(package)
        license_files = [f for f in dist.files if f.name in ("COPYING.txt", "LICENSE", "LICENSE.txt")]
        if not license_files:
            raise RuntimeError(f"No license found for {package}")
        for i, file in enumerate(license_files):
            shutil.copyfile(file.locate(), target / f"{package}-{dist.version}-{i}.txt")


def build():
    if sys.platform != "win32" or sys.maxsize < 2**32 or sys.base_prefix == sys.prefix:
        raise SystemExit("Use a dedicated Windows x64 venv with PyInstaller and requirements-pdf.txt")
    sys.path.insert(0, str(ROOT))
    from app import ASSETS
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT, prefix="portable-") as work:
        dest = Path(work)
        args = [sys.executable, "-m", "PyInstaller", "--onedir", "--console", "--noupx",
                "--name", "ExtronStudio", "--log-level", "WARN", "--specpath", work,
                "--distpath", str(dest / "dist"), "--workpath", str(dest / "work"),
                "--hidden-import", "encodings.cp1251", "--hidden-import", "encodings.cp866"]
        assets = [Path("web") / name for name, _ in ASSETS.values()]
        assets.extend(Path("examples") / name for name in EXAMPLES)
        for file in assets:
            args.extend(["--add-data", f"{ROOT / file}:{file.parent}"])
        subprocess.run(args + [str(ROOT / "app.py")], check=True, cwd=ROOT)
        app = dest / "dist" / "ExtronStudio"
        licenses(app / "licenses")
        for file in ("README.md", "CHANGELOG.md", "ЗАПУСК.txt"):
            shutil.copyfile(ROOT / file, app / file)
        archive = OUT / (NAME + ".zip")
        with ZipFile(archive, "w", ZIP_DEFLATED, compresslevel=7) as bundle:
            for file in sorted(app.rglob("*")):
                if file.is_file():
                    if file.name.startswith(".env") or file.is_symlink():
                        raise RuntimeError("Unexpected file in build")
                    bundle.write(file, NAME + "/" + file.relative_to(app).as_posix())
        print(archive)


if __name__ == "__main__":
    build()

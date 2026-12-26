from pathlib import Path
import platform
import sys
import os
import shutil
import subprocess

from setuptools import Distribution, setup
from setuptools.command.build_py import build_py
from setuptools.command.bdist_wheel import bdist_wheel

ROOT = Path(__file__).resolve().parent
CRATE = ROOT / "native" / "reproject"


def binary_filename():
    if sys.platform == "darwin":
        return "libuep_reproject_native.dylib"
    if sys.platform.startswith("win"):
        return "uep_reproject_native.dll"
    return "libuep_reproject_native.so"



class UEPBuildPy(build_py):
    def run(self):
        super().run()
        if os.environ.get("UEP_SKIP_RUST_BUILD") == "1":
            return
        cargo = os.environ.get("CARGO") or shutil.which("cargo")
        if cargo is None:
            raise RuntimeError("UEP platform wheel build requires cargo")
        subprocess.run([cargo, "build", "--release", "--manifest-path", str(CRATE / "Cargo.toml")], check=True)
        source = CRATE / "target" / "release" / binary_filename()
        destination = Path(self.build_lib) / "uep" / "_native"
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination / binary_filename())


class UEPWheel(bdist_wheel):
    def get_tag(self):
        plat = super().get_tag()[2]
        if plat.startswith("macosx") and plat.endswith("_universal2"):
            arch = "arm64" if platform.machine() == "arm64" else "x86_64"
            plat = plat[:-len("universal2")] + arch
        return ("py3", "none", plat)


class UEPDistribution(Distribution):
    def has_ext_modules(self):
        return os.environ.get("UEP_SKIP_RUST_BUILD") != "1"


setup(cmdclass={"build_py": UEPBuildPy, "bdist_wheel": UEPWheel}, distclass=UEPDistribution)

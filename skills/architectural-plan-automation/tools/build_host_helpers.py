"""Precompile host isolation & popup helper C# classes into OwnedHostHelpers.dll."""
import os
from pathlib import Path
import subprocess

skill = Path(__file__).resolve().parents[1]
ctrl = skill / "host/controller"
csc = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
subprocess.run([
    str(csc), "/nologo", "/target:library", "/platform:x64", "/codepage:65001",
    "/out:" + str(ctrl / "OwnedHostHelpers.dll"),
    str(ctrl / "IsolatedCadHostNative.cs"),
    str(ctrl / "OwnedHostHelpers.cs"),
], check=True)

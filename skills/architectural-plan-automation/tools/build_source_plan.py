"""Build the managed original-plan writer against the local AutoCAD 2020 SDK."""
import argparse
import os
from pathlib import Path
import subprocess

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("cad", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sources = Path(__file__).resolve().parents[1] / "native/source_plan"
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    libraries = ["acmgd.dll", "acdbmgd.dll", "accoremgd.dll"]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        str(compiler), "/nologo", "/target:library", "/platform:x64", "/codepage:65001",
        "/out:" + str(args.output.resolve()),
        *["/r:" + str(args.cad.resolve() / lib) for lib in libraries],
        "/r:System.Web.Extensions.dll", "/r:System.Windows.Forms.dll",
        str(sources.parent / "PlanTextProperties.cs"),
        *[str(path) for path in sorted(sources.glob("*.cs"))],
    ], check=True)

if __name__ == "__main__":
    main()


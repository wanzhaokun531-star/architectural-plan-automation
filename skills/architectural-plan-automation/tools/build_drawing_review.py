import argparse
import os
from pathlib import Path
import subprocess

p=argparse.ArgumentParser()
p.add_argument("cad",type=Path)
a=p.parse_args()
skill=Path(__file__).resolve().parents[1]
csc=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
subprocess.run([str(csc),"/nologo","/target:library","/platform:x64","/codepage:65001",
                "/out:"+str(skill/"tools/PlanDrawingReview.dll"),
                *["/r:"+str(a.cad.resolve()/n) for n in ("acmgd.dll","acdbmgd.dll","accoremgd.dll")],
                "/r:System.Web.Extensions.dll","/r:System.Windows.Forms.dll",str(skill/"native/PlanOpeningFont.cs"),
                str(skill/"native/source_plan/PhysicalCurves.cs"),
                str(skill/"native/source_plan/OwnedSessionQuit.cs"),
                str(skill/"native/PlanTextProperties.cs"),str(skill/"native/PlanDrawingReview.cs")],check=True)

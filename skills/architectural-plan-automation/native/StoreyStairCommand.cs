using System;
using System.IO;
using System.Security.Cryptography;
using System.Diagnostics;
using System.Linq;
using System.Text;
using System.Web.Script.Serialization;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.Runtime;
using App = Autodesk.AutoCAD.ApplicationServices.Core.Application;

public class StoreyStairCommand
{
    public sealed class Parameters
    {
        public string id, command, expression, hand;
        public int[] flightRisers;
        public double[] originMM;
        public double riseMM, goingMM, widthMM, landingMM, wellGapMM, fromLevelMM, rotationDeg;
    }
    public sealed class Job
    {
        public string contract, source, spec, working, sourceSHA256, designSHA256;
        public Parameters stair;
    }

    public sealed class ComputedPlan
    {
        public string sourceSHA256, designSHA256;
        public Parameters[] stairs;
    }

    static string Hash(string path)
    {
        using (var stream = File.OpenRead(path))
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "");
    }

    static bool SamePath(string left, string right)
    {
        return String.Equals(Path.GetFullPath(left), Path.GetFullPath(right), StringComparison.OrdinalIgnoreCase);
    }

    static void VerifyComputedParameters(Job job)
    {
        var assembly = typeof(StoreyStairCommand).Assembly;
        string python;
        using (var reader = new StreamReader(assembly.GetManifestResourceStream("PlanStairPython")))
            python = reader.ReadToEnd().Trim();
        var info = new ProcessStartInfo(python, "-I -B -X utf8 - prepare --source \"" + Path.GetFullPath(job.source) +
                                       "\" --spec \"" + Path.GetFullPath(job.spec) + "\"") {
            UseShellExecute=false, CreateNoWindow=true, RedirectStandardInput=true,
            RedirectStandardOutput=true, RedirectStandardError=true,
            StandardOutputEncoding=Encoding.UTF8, StandardErrorEncoding=Encoding.UTF8
        };
        using (var process = Process.Start(info))
        {
            var result = process.StandardOutput.ReadToEndAsync();
            var errors = process.StandardError.ReadToEndAsync();
            using (var solver = assembly.GetManifestResourceStream("PlanStairSolver"))
                solver.CopyTo(process.StandardInput.BaseStream);
            process.StandardInput.Close();
            process.WaitForExit();
            if (process.ExitCode != 0) throw new InvalidDataException(errors.Result);
            var json = new JavaScriptSerializer();
            var plan = json.Deserialize<ComputedPlan>(result.Result);
            var expected = plan.stairs.SingleOrDefault(x => x.id == job.stair.id);
            if (expected == null || plan.sourceSHA256 != job.sourceSHA256 || plan.designSHA256 != job.designSHA256 ||
                json.Serialize(expected) != json.Serialize(job.stair))
                throw new InvalidDataException("楼梯任务字段与冻结输入重新计算的结果不一致");
        }
    }

    [CommandMethod("PLANSTAIRPLACE")]
    public void Place()
    {
        Document doc = App.DocumentManager.MdiActiveDocument;
        var ed = doc.Editor;
        var picked = ed.GetString(new PromptStringOptions("\n计算任务 JSON 路径：") {AllowSpaces = true});
        if (picked.Status != PromptStatus.OK) return;
        ObjectId created = ObjectId.Null;
        try
        {
            var job = new JavaScriptSerializer().Deserialize<Job>(File.ReadAllText(picked.StringResult.Trim('"')));
            var p = job.stair;
            if (job.contract != "plan.stair-native-job.v1" || p.command != "TRStair" ||
                SamePath(job.source, doc.Name) || !SamePath(job.working, doc.Name) ||
                Hash(job.source) != job.sourceSHA256 || Hash(job.spec) != job.designSHA256)
                throw new InvalidDataException("工作图或冻结计算输入不匹配");
            VerifyComputedParameters(job);
            if (doc.Database.Insunits != UnitsValue.Millimeters || !doc.Editor.CurrentUserCoordinateSystem.IsEqualTo(Matrix3d.Identity))
                throw new InvalidDataException("自动放置使用毫米模型及世界坐标系");
            if (p.flightRisers.Length != 2 || p.originMM.Length != 2 ||
                (p.hand != "左" && p.hand != "右"))
                throw new InvalidDataException("双跑参数不全");
            string floorButton = p.expression == "中间层" ? "中层" : p.expression;
            var point = new Point3d(p.originMM[0], p.originMM[1], 0);
            created = T20DoubleFlight.Create(doc, point, p.riseMM, p.flightRisers[0], p.flightRisers[1],
                       p.goingMM, 2*p.widthMM + p.wellGapMM, p.widthMM, p.landingMM, floorButton, p.hand+"边");
            using (var tr = doc.Database.TransactionManager.StartTransaction())
            {
                var stair = (Entity)tr.GetObject(created, OpenMode.ForWrite);
                if (stair.GetRXClass().DxfName != "TCH_RECTSTAIR") throw new InvalidDataException("返回的对象类不符");
                if (p.rotationDeg != 0) stair.TransformBy(Matrix3d.Rotation(p.rotationDeg * Math.PI/180, Vector3d.ZAxis, point));
                if (p.fromLevelMM != 0) stair.TransformBy(Matrix3d.Displacement(new Vector3d(0,0,p.fromLevelMM)));
                tr.Commit();
            }
            ed.WriteMessage("\n已放置 {0}，句柄 {1}。保存副本并独立重开核对各跑参数。",p.id,created.Handle);
        }
        catch (System.Exception error)
        {
            if (!created.IsNull && !created.IsErased)
            {
                using (var tr = doc.Database.TransactionManager.StartTransaction())
                {
                    tr.GetObject(created, OpenMode.ForWrite).Erase();
                    tr.Commit();
                }
            }
            ed.WriteMessage("\n楼梯放置未完成：{0}", error.Message);
        }
    }
}

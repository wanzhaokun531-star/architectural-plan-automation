using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Web.Script.Serialization;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.Runtime;
using Acad = Autodesk.AutoCAD.ApplicationServices.Core.Application;

public partial class SourcePlan
{
    internal static string _activeStepDir;
    static string Folder()
    {
        if (!string.IsNullOrEmpty(_activeStepDir)) return _activeStepDir;
        return File.ReadAllText(Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location), "job.txt")).Trim();
    }
    static JavaScriptSerializer Json() { return new JavaScriptSerializer { MaxJsonLength = int.MaxValue }; }
    static ObjectId Model(Database db) { return SymbolUtilityServices.GetBlockModelSpaceId(db); }
    static ObjectId Id(Database db, string h) { return db.GetObjectId(false, new Handle(Convert.ToInt64(h, 16)), 0); }
    static Entity Ent(Transaction tx, ObjectId id, bool write)
    {
        return (Entity)tx.GetObject(id, write ? OpenMode.ForWrite : OpenMode.ForRead);
    }
    static Point3d[] Gr(Entity entity)
    {
        return PlanTextProperties.ReadGrips(entity);
    }
    static Point3d Pt(double[] v) { return new Point3d(v[0],v[1],0); }
    static double[] XYZ(Point3d p) { return new[] {p.X,p.Y,p.Z}; }
    static string Glyph(Entity e)
    {
        var t=e as DBText;
        if(t!=null) return t.TextString;
        var m=e as MText;
        return m==null ? "" : m.Text;
    }
    static object Part(Entity e,int depth,Transaction tx,bool parentVisible)
    {
        var r=new Dictionary<string,object>{{"type",e.GetRXClass().Name},{"value",Glyph(e)}};
        var id=e.LayerId;
        var layer=id.IsNull?null:tx.GetObject(id,OpenMode.ForRead) as LayerTableRecord;
        bool visible=parentVisible && e.Visible && (layer==null || (!layer.IsOff && !layer.IsFrozen && layer.IsPlottable));
        r["visibleForPlot"]=visible;
        var dim=e as Dimension;
        if(dim!=null){
            using(var d=dim.GetDimstyleData()){
                if(!d.Dimtxsty.IsNull){
                    var style=(TextStyleTableRecord)tx.GetObject(d.Dimtxsty,OpenMode.ForRead);
                    r["dimensionFont"]=new{style=style.Name,font=style.FileName,big=style.BigFontFileName,height=d.Dimtxt*d.Dimscale,width=style.XScale};
                }
            }
            return r;
        }
        var line=e as Line;
        if(line!=null){r["a"]=XYZ(line.StartPoint);r["b"]=XYZ(line.EndPoint);}
        PhysicalCurves.Read(e,r);
        var t=e as DBText;
        if(t!=null){r["height"]=t.Height;r["width"]=t.WidthFactor;r["position"]=XYZ(t.Position);r["style"]=t.TextStyleName;}
        var mt=e as MText;
        if(mt!=null){r["height"]=mt.TextHeight;r["position"]=XYZ(mt.Location);r["style"]=mt.TextStyleName;}
        var br=e as BlockReference;
        if(br!=null){
            r["blockName"]=br.Name;
            r["isDynamicBlock"]=br.IsDynamicBlock;
            if(br.IsDynamicBlock){
                var dyn=new Dictionary<string,string>();
                try{
                    using(var props=br.DynamicBlockReferencePropertyCollection){
                        foreach(DynamicBlockReferenceProperty prop in props){
                            if(prop.Value==null)continue;
                            if(prop.Value is string || prop.Value is double || prop.Value is float || prop.Value is int || prop.Value is short || prop.Value is long || prop.Value is bool)
                                dyn[prop.PropertyName]=Convert.ToString(prop.Value,CultureInfo.InvariantCulture);
                        }
                    }
                }catch(Autodesk.AutoCAD.Runtime.Exception){}
                r["dynamicProperties"]=dyn;
            }
        }
        if(depth>=8 && (br!=null || e.GetRXClass().Name=="TDbColumn"))r["incomplete"]=true;
        if((depth<2 || (depth<8 && (br!=null || e.GetRXClass().Name=="TDbColumn"))) && (e.GetRXClass().Name=="TDbDimension2" || !(e is Curve || e is Hatch || e is Solid || e is Face || e is DBText || e is MText))){
            using(var kids=new DBObjectCollection()){
                try{e.Explode(kids);}catch(Autodesk.AutoCAD.Runtime.Exception ex){r["explodeStatus"]=ex.ErrorStatus.ToString();return r;}
                var p=new List<object>();
                foreach(DBObject ob in kids)using(ob){if(ob is Entity)p.Add(Part((Entity)ob,depth+1,tx,visible));}
                r["children"]=p;
            }
        }
        return r;
    }
    static List<object> ReadObjects(Database db,HashSet<string> handles,bool all)
    {
        var list=new List<object>();
        using(var tx=db.TransactionManager.StartTransaction()){
            foreach(ObjectId id in (BlockTableRecord)tx.GetObject(Model(db),OpenMode.ForRead)){
                var e=Ent(tx,id,false);var type=e.GetRXClass().Name;
                if(!handles.Contains(e.Handle.ToString()) && !(all && type=="TDbSymbElevation"))continue;
                var lr=(LayerTableRecord)tx.GetObject(e.LayerId,OpenMode.ForRead);
                var row=new Dictionary<string,object>{{"layer",e.Layer},{"layerACI",lr.Color.ColorIndex},{"aci",e.ColorIndex},{"handle",e.Handle.ToString()},{"type",type},{"geometry",Part(e,0,tx,true)}};
                if(type=="TDbWall"){
                    try{
                        var wall=e.AcadObject;
                        double wh,wb,wl,wr,wt;
                        string wUsage,wEnUsage,wEntName,wStyle;
                        if(PlanTextProperties.TryGetNumber(wall,"Height",out wh))row["wallHeight"]=wh;
                        if(PlanTextProperties.TryGetNumber(wall,"Elevation",out wb))row["wallBase"]=wb;
                        if(PlanTextProperties.TryGetNumber(wall,"LeftWidth",out wl))row["wallLeft"]=wl;
                        if(PlanTextProperties.TryGetNumber(wall,"RightWidth",out wr))row["wallRight"]=wr;
                        if(PlanTextProperties.TryGetNumber(wall,"TotalWidth",out wt))row["wallTotalWidth"]=wt;
                        if(PlanTextProperties.TryGetString(wall,"Usage",out wUsage))row["wallUsage"]=wUsage;
                        if(PlanTextProperties.TryGetString(wall,"EnUsage",out wEnUsage))row["wallEnUsage"]=wEnUsage;
                        if(PlanTextProperties.TryGetString(wall,"EntityName",out wEntName))row["wallEntityName"]=wEntName;
                        if(PlanTextProperties.TryGetString(wall,"Style",out wStyle))row["wallStyle"]=wStyle;
                    }catch(System.Exception){}
                    var wallCurve=e as Curve;
                    if(wallCurve!=null){
                        try{
                            var ws=wallCurve.StartPoint; var we=wallCurve.EndPoint;
                            row["wallStart"]=new[]{ws.X,ws.Y};
                            row["wallEnd"]=new[]{we.X,we.Y};
                        }catch(Autodesk.AutoCAD.Runtime.Exception){}
                    }
                }
                var br=e as BlockReference;
                if(br!=null){
                    row["blockName"]=br.Name;
                    row["isDynamicBlock"]=br.IsDynamicBlock;
                    if(br.IsDynamicBlock && !br.DynamicBlockTableRecord.IsNull){
                        row["effectiveBlockName"]=((BlockTableRecord)tx.GetObject(br.DynamicBlockTableRecord,OpenMode.ForRead)).Name;
                    }
                }
                try{row["grips"]=Gr(e).Select(XYZ).ToArray();}catch(Autodesk.AutoCAD.Runtime.Exception){}
                try{var box=e.GeometricExtents;row["bounds"]=new[]{XYZ(box.MinPoint),XYZ(box.MaxPoint)};}catch(Autodesk.AutoCAD.Runtime.Exception){}
                list.Add(row);
            }
        }
        return list;
    }
    static HashSet<string> WholeHandles(Database db) {
        using(var tx=db.TransactionManager.StartTransaction()){
            var space=(BlockTableRecord)tx.GetObject(Model(db),OpenMode.ForRead);
            return new HashSet<string>(space.Cast<ObjectId>().Select(id=>id.Handle.ToString()),StringComparer.OrdinalIgnoreCase);
        }
    }
    static void ListProperties(Document doc,ObjectId id,string target)
    {
        LogPublicCommand(target,delegate { doc.Editor.Command("_.LIST",id,""); });
    }
    static void LogPublicCommand(string target,Action command)
    {
        var oldQa=Acad.GetSystemVariable("QAFLAGS");
        string log=(string)Acad.GetSystemVariable("LOGFILENAME");
        long start=File.Exists(log)?new FileInfo(log).Length:0;
        var old=Acad.GetSystemVariable("LOGFILEMODE");
        Acad.SetSystemVariable("QAFLAGS",Convert.ToInt32(oldQa,CultureInfo.InvariantCulture)|2);
        Acad.SetSystemVariable("LOGFILEMODE",1);
        log=(string)Acad.GetSystemVariable("LOGFILENAME");if(File.Exists(log))start=new FileInfo(log).Length;else start=0;
        try{command();}
        finally{Acad.SetSystemVariable("LOGFILEMODE",old);Acad.SetSystemVariable("QAFLAGS",oldQa);}
        if(File.Exists(log))using(var f=new FileStream(log,FileMode.Open,FileAccess.Read,FileShare.ReadWrite)){
            f.Seek(Math.Min(start,f.Length),SeekOrigin.Begin);using(var reader=new StreamReader(f,System.Text.Encoding.Default,true))File.WriteAllText(target,reader.ReadToEnd());
        }
    }
    static void SurveyIn(Document doc, string dir)
    {
        string handlesPath = Path.Combine(dir, "survey-handles.txt");
        var rawLines = File.Exists(handlesPath) ? File.ReadAllLines(handlesPath) : new[] { "*" };
        var handles = new HashSet<string>(rawLines.Select(x => x.Trim()).Where(x => x.Length > 0), StringComparer.OrdinalIgnoreCase);
        if (handles.Count == 0) handles.Add("*");
        bool all = handles.Contains("*");
        if (all) handles = WholeHandles(doc.Database);
        var rows = ReadObjects(doc.Database, handles, false);
        var stairs = new Dictionary<string, object>();
        foreach (var h in handles)
        {
            bool businessObject = false, stair = false, multi = false, rxNameArc=false;
            using (var tx = doc.Database.TransactionManager.StartTransaction())
            {
                var e = Ent(tx, Id(doc.Database, h), false);
                var rxName = e.GetRXClass().Name;
                rxNameArc=rxName=="TDbArcStair";
                businessObject = rxNameArc || PlanTextProperties.IsOpening(rxName) || rxName == "TDbRectStair" || rxName == "TDbMultiStair" || (!all && rxName == "TDbDimension2");
                stair = rxName == "TDbRectStair";
                multi = rxName == "TDbMultiStair";
            }
            if (businessObject) ListProperties(doc, Id(doc.Database, h), Path.Combine(dir, "list-" + h + ".txt"));
            if (stair || rxNameArc)
            {
                // Inspect on the disposable work document. Never persist a precision change.
                var db = doc.Database;
                var originalPrecision = db.Luprec;
                try {
                    db.Luprec = 8;
                    if (db.Luprec == 8)
                        ListProperties(doc,Id(db,h),Path.Combine(dir,"list-precise-"+h+".txt"));
                } finally {
                    db.Luprec = originalPrecision;
                }
                if(rxNameArc)continue;
                Dictionary<string, string> fields;
                T20DoubleFlight.ReadOrApply(doc, Id(doc.Database, h), false, 0, 0, 0, 0, 0, 0, 0, "", "", out fields,
                    panel => File.WriteAllText(Path.Combine(dir,"stair-controls-"+h+".json"), Json().Serialize(ControlReport(panel))));
                stairs[h] = fields;
                fields["sourcePrecision"] = originalPrecision.ToString();
                fields["restoredPrecision"] = db.Luprec.ToString();
            }
            if (multi) stairs[h] = ReadOnlyStairForm(doc, Id(doc.Database, h));
        }
        var lib = new List<object>();
        foreach (var name in new[] { "floor-datum-style.dwg", "floor-zero-style.dwg", "floor-three-zero.dwg" })
            if (File.Exists(Path.Combine(dir, name))) using (var db = new Database(false, true))
                {
                    db.ReadDwgFile(Path.Combine(dir, name), FileOpenMode.OpenForReadAndAllShare, true, "");
                    db.CloseInput(true);
                    lib.Add(new { name, objects = ReadObjects(db, new HashSet<string>(), true) });
                }
        File.WriteAllText(Path.Combine(dir, "survey.json"), Json().Serialize(new { objects = rows, donors = lib, stairs = stairs }));
    }
    [CommandMethod("SOURCEPLANSURVEY")]
    public static void Survey()
    {
        string dir = Folder();
        try
        {
            SurveyIn(Acad.DocumentManager.MdiActiveDocument, dir);
            File.WriteAllText(Path.Combine(dir, "done"), "OK");
        }
        catch (System.Exception ex) { File.WriteAllText(Path.Combine(dir, "problem.txt"), ex.ToString()); }
    }
}

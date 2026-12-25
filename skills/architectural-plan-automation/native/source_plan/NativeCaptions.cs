using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Text.RegularExpressions;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Geometry;
public class Along {public double modelUnits{get;set;}public string other{get;set;}public string reason{get;set;}}
public class Caption {
    public string handle {get;set;}
    public string number {get;set;}
    public string kind {get;set;}
    public int side {get;set;}
    public int verifiedFlipSide {get;set;}
    public double? clearance {get;set;}
    public bool newNumber {get;set;}
    public string sourceNumber {get;set;}
    public Along approvedAlong {get;set;}

    public int PlacementSide(double[] offsets) {
        if(kind!="door" || offsets.Length==0) {
            if(verifiedFlipSide!=0) throw new InvalidDataException("Door flip lacks opening arc "+handle);
            return side;
        }
        var standard=offsets[0]>0 ? -1 : 1;
        if(verifiedFlipSide==0) return standard;
        if(verifiedFlipSide != -standard || side!=verifiedFlipSide || approvedAlong!=null ||
           offsets.Any(a=>!(a*standard<0)))
            throw new InvalidDataException("Door flip no longer matches swing "+handle);
        return verifiedFlipSide;
    }
}
public partial class SourcePlan{
    static readonly Dictionary<string,ObjectId> boundReferences=new Dictionary<string,ObjectId>(StringComparer.OrdinalIgnoreCase);

    static void FindCaption(Entity e,string label,List<Extents3d> boxes,List<Point3d> arcs,int depth){
        if(depth>8)throw new InvalidDataException("opening nesting");
        var t=e as DBText;if(t!=null){if(t.TextString==label)boxes.Add(t.GeometricExtents);return;}
        var a=e as Arc;if(a!=null){arcs.Add(a.GetPointAtParameter((a.StartParam+a.EndParam)*.5));return;}
        if(e is Curve||e is Solid||e is Hatch||e is MText||e is Face)return;
        using(var parts=new DBObjectCollection()){
            try{e.Explode(parts);}catch(Autodesk.AutoCAD.Runtime.Exception){return;}
            foreach(DBObject ob in parts)using(ob){var child=ob as Entity;if(child!=null)FindCaption(child,label,boxes,arcs,depth+1);}
        }
    }

    // Opening grips locate the centreline. A single swing door often has no drawn threshold.
    // In that case the adjacent host wall face supplies the jamb edge.
    static double CaptionFace(Database db, Transaction tx, Entity opening, Point3d mid, bool horizontal, int side)
    {
        var wallFaces = new List<double>();
        Func<Point3d,double> along = p => horizontal ? p.X : p.Y;
        Func<Point3d,double> across = p => horizontal ? p.Y : p.X;
        double m = along(mid), n = across(mid);
        var blocks = (BlockTable)tx.GetObject(db.BlockTableId, OpenMode.ForRead);
        var model = (BlockTableRecord)tx.GetObject(blocks[BlockTableRecord.ModelSpace], OpenMode.ForRead);
        foreach (ObjectId id in model)
        {
            if (id.ObjectClass.Name != "TDbWall") continue;
            var wall = (Entity)tx.GetObject(id, OpenMode.ForRead);
            var ends = Gr(wall);
            if (ends.Length < 2 || Math.Abs(across(ends[0]) - across(ends[1])) > .02
                || Math.Abs(along(ends[0])-along(ends[1])) < .02) continue;
            double start=along(ends[0]), end=along(ends[1]);
            if (m < Math.Min(start,end)-.02 || m > Math.Max(start,end)+.02) continue;
            var bb=wall.GeometricExtents;
            double lo=across(bb.MinPoint), hi=across(bb.MaxPoint);
            if(n>=lo-.02 && n<=hi+.02) wallFaces.Add(Math.Max(side*(lo-n),side*(hi-n)));
        }
        if(wallFaces.Count>0 && wallFaces.Max()-wallFaces.Min()>.02)
            throw new InvalidDataException("Ambiguous host wall face " + opening.Handle);
        AddFrameEdges(opening, along, across, m, n, side, wallFaces, 0);
        if(wallFaces.Count==0) throw new InvalidDataException("No caption reference face " + opening.Handle);
        return wallFaces.Max();
    }

    static void AddFrameEdges(Entity entity, Func<Point3d,double> along, Func<Point3d,double> across,
        double station, double middle, int side, List<double> offsets, int depth)
    {
        if(depth>8) throw new InvalidDataException("Opening frame nesting");
        var line=entity as Line;
        if(line!=null)
        {
            double a=along(line.StartPoint), b=along(line.EndPoint);
            double c=across(line.StartPoint), d=across(line.EndPoint);
            if(Math.Abs(c-d)<=.02 && Math.Abs(a-b)>.02 && station>=Math.Min(a,b)-.02 && station<=Math.Max(a,b)+.02)
                offsets.Add(side*((c+d)*.5-middle));
            return;
        }
        if(entity is Curve || entity is DBText || entity is MText || entity is Hatch || entity is Solid || entity is Face) return;
        using(var children=new DBObjectCollection()){
            try { entity.Explode(children); } catch(Autodesk.AutoCAD.Runtime.Exception) { return; }
            foreach(DBObject child in children) using(child)
            {
                var part=child as Entity;
                if(part!=null) AddFrameEdges(part,along,across,station,middle,side,offsets,depth+1);
            }
        }
    }

    static void CheckBlankSource(Caption row){
        var file=Path.Combine(Folder(),"list-source-"+row.handle+".txt");
        if(!File.Exists(file))throw new InvalidDataException("Missing source opening list "+row.handle);
        var match=Regex.Match(File.ReadAllText(file),@"(?m)^[ \t]*门窗编号[ \t]*[:：][ \t]*([^\r\n]*)");
        if(!match.Success||match.Groups[1].Value.Trim().Length!=0)
            throw new InvalidDataException("Blank original opening number required "+row.handle);
    }

    static string ActualNumber(string handle){
        var log=Path.Combine(Folder(),"list-relabelled-"+handle+".txt");
        if(!File.Exists(log))throw new InvalidDataException("Missing relabelled opening list "+handle);
        var m=Regex.Match(File.ReadAllText(log),@"(?m)^[ \t]*门窗编号[ \t]*[:：][ \t]*([^\r\n]*)");
        if(!m.Success)throw new InvalidDataException("No public number readback "+handle);
        return m.Groups[1].Value.Trim();
    }

    static void AddBoundReference(Document doc,ObjectId id,Caption row){
        var db=doc.Database;
        using(var tx=db.TransactionManager.StartTransaction()){
            var opening=Ent(tx,id,false);
            var g=Gr(opening);
            var mid=g[1]+(g[2]-g[1])*.5;
            bool h=Math.Abs(g[2].X-g[1].X)>Math.Abs(g[2].Y-g[1].Y);
            var normal=h?Vector3d.YAxis:Vector3d.XAxis;
            var layers=(LayerTable)tx.GetObject(db.LayerTableId,OpenMode.ForRead);
            var styles=(TextStyleTable)tx.GetObject(db.TextStyleTableId,OpenMode.ForRead);
            var t=new DBText();
            t.SetDatabaseDefaults(db);
            t.Layer=layers.Has("A-WINDOW-TEXT")?"A-WINDOW-TEXT":"PUB_TEXT";
            t.ColorIndex=256;
            t.TextStyleId=styles["_TCH_WINDOW"];
            t.Height=PlanTextProperties.CaptionHeight*100.0;
            t.WidthFactor=.65;
            t.Rotation=h?0:Math.PI/2;
            t.TextString=row.number;
            t.HorizontalMode=TextHorizontalMode.TextCenter;
            t.VerticalMode=TextVerticalMode.TextVerticalMid;
            var mark=mid+normal*(row.side*(PlanTextProperties.CaptionHeight*50.0+CaptionFace(db,tx,opening,mid,h,row.side)+120.0));
            if(row.approvedAlong!=null){
                if(string.IsNullOrWhiteSpace(row.approvedAlong.reason)||string.IsNullOrWhiteSpace(row.approvedAlong.other))
                    throw new InvalidDataException("unbound label exception");
                mark+=(h?Vector3d.XAxis:Vector3d.YAxis)*row.approvedAlong.modelUnits;
            }
            t.Position=mark;
            t.AlignmentPoint=mark;
            Append(db,tx,t);
            t.AdjustAlignment(db);
            t.CreateExtensionDictionary();
            var dict=(DBDictionary)tx.GetObject(t.ExtensionDictionary,OpenMode.ForWrite);
            var x=new Xrecord();
            x.Data=new ResultBuffer(new TypedValue((int)DxfCode.SoftPointerId,id));
            dict.SetAt("SOURCE_OPENING",x);
            tx.AddNewlyCreatedDBObject(x,true);
            boundReferences[row.handle]=t.ObjectId;
            tx.Commit();
        }
    }

    static void ApplyOwnNumber(Document doc,ObjectId id,Caption row){
        var editor=doc.Editor;
        var db=doc.Database;
        var oldGrouping=Application.GetSystemVariable("PICKSTYLE");
        var oldSnap=Application.GetSystemVariable("OSMODE");
        using(var previous=editor.GetCurrentView())
        using(var view=editor.GetCurrentView()){
            try{
                Application.SetSystemVariable("PICKSTYLE",0);
                Application.SetSystemVariable("OSMODE",0);
                using(var tx=db.TransactionManager.StartOpenCloseTransaction()){
                    var opening=Ent(tx,id,false);
                    var g=Gr(opening);
                    var mid=g[1]+(g[2]-g[1])*.5;
                    view.CenterPoint=new Point2d(mid.X,mid.Y);
                    view.Height=Math.Max(5000,g[1].DistanceTo(g[2])*2.5);
                    view.Width=view.Height*1.35;
                }
                editor.SetCurrentView(view);
                editor.Regen();
                LogPublicCommand(Path.Combine(Folder(),"command-caption-"+row.handle+".txt"),
                    delegate { using(var selection=SelectionSet.FromObjectIds(new[]{id})){editor.Command("TChWinLab",selection,"",row.number);} });
                // LIST reads the object directly. Keep the pre-command regen and per-opening verification.
                ListProperties(doc,id,Path.Combine(Folder(),"list-relabelled-"+row.handle+".txt"));
            }
            finally{
                editor.SetCurrentView(previous);
                Application.SetSystemVariable("OSMODE",oldSnap);
                Application.SetSystemVariable("PICKSTYLE",oldGrouping);
            }
        }
    }

    static void PlaceCaptions(Document doc,IEnumerable<Caption> rows,bool renumber) {
        foreach(var row in rows){
            var db=doc.Database;var id=Id(db,row.handle);
            var label=row.number;
            if(row.newNumber){
                if(String.IsNullOrWhiteSpace(row.sourceNumber) && !renumber){
                    CheckBlankSource(row);
                    continue;
                }
                if(renumber){
                    ApplyOwnNumber(doc,id,row);
                    var actual=ActualNumber(row.handle);
                    if(actual!=row.number){
                        if(String.IsNullOrWhiteSpace(actual)){
                            AddBoundReference(doc,id,row);
                            continue;
                        }
                        throw new InvalidDataException("Native opening renumber mismatch "+row.handle+" expected="+row.number+" actual="+actual);
                    }
                }
                else{
                    label=row.sourceNumber;
                }
            }
            using(var tx=db.TransactionManager.StartTransaction()){
                var e=Ent(tx,id,true);var g=Gr(e);
                var start=g[1];var end=g[2];
                if(e.GetRXClass().Name=="TDbCornerWin"){
                    start=g[0];end=g[PlanTextProperties.CaptionWing(e,label,g)];
                    if(Math.Min(Math.Abs(end.X-start.X),Math.Abs(end.Y-start.Y))>.02)
                        throw new InvalidDataException("Cannot establish oblique wall face for "+e.Handle);
                }
                var mid=start+(end-start)*.5;
                bool horizontal=Math.Abs(end.X-start.X)>Math.Abs(end.Y-start.Y);
                var normal=horizontal?Vector3d.YAxis:Vector3d.XAxis;
                var boxes=new List<Extents3d>();var arcs=new List<Point3d>();FindCaption(e,label,boxes,arcs,0);
                if(boxes.Count!=1)throw new InvalidDataException("opening number "+row.handle+" "+label);
                var box=boxes.Single();var center=box.MinPoint+(box.MaxPoint-box.MinPoint)*.5;var half=Math.Abs((box.MaxPoint-box.MinPoint).DotProduct(normal))*.5;
                var side=row.PlacementSide(arcs.Select(a=>(a-mid).DotProduct(normal)).ToArray());
                var distance=CaptionFace(db,tx,e,mid,horizontal,side)+120.0;
                var target=mid+normal*(side*(half+distance));
                if(row.approvedAlong!=null){if(string.IsNullOrWhiteSpace(row.approvedAlong.reason)||string.IsNullOrWhiteSpace(row.approvedAlong.other))throw new InvalidDataException("unbound label exception");target+=(horizontal?Vector3d.XAxis:Vector3d.YAxis)*row.approvedAlong.modelUnits;}
                // Opening grips can be at sill elevation while the exploded SHX caption lies on the plan plane.
                // Only the two sheet-plane coordinates are adopted by this placement rule.
                PlanTextProperties.MoveOpeningLabel(e,new Vector3d(target.X-center.X,target.Y-center.Y,0));tx.Commit();
            }
        }
    }
}

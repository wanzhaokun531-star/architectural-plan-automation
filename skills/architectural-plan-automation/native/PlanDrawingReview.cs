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
using Autodesk.AutoCAD.PlottingServices;
using Autodesk.AutoCAD.Runtime;
using App = Autodesk.AutoCAD.ApplicationServices.Core.Application;

public class PlanDrawingReview {
    static string _sessionDir;
    static System.Windows.Forms.Timer _sessionTimer;
    static bool _sessionBusy;
    static string _stepId;
    static string _stepOp;
    static string _stepDir;
    static Document _commandPreviousDoc;
    static Document _commandWorkDoc;
    static string _commandError;

    static double[] XY(Point3d p) { return new[]{p.X,p.Y}; }
    // Explode the current reference in WCS. A survey or matching extents cannot
    // distinguish a mirrored instance, a changed definition or a dynamic state.
    static object PhysicalProfile(Entity e, int depth, Transaction tx, bool parentVisible = true) {
        bool visibleForPlot = PlotVisible(e, tx, parentVisible);
        string type = e.GetRXClass().Name;
        if (e is Circle || e is Arc || e is Polyline || e is Ellipse || e is Spline ||
            e is Polyline2d || e is Polyline3d) {
            var data = new Dictionary<string,object>{{"type",type},{"visibleForPlot",visibleForPlot}};
            PhysicalCurves.Read(e,data);
            return data;
        }
        var ln = e as Line;
        if (ln != null) return new { type, visibleForPlot, a = XY(ln.StartPoint), b = XY(ln.EndPoint) };
        if (e is Hatch) return new { type };
        if (!(e is BlockReference) && type != "TDbColumn") return null;
        var parts = new List<object>();
        if (depth >= 8) return new { type, incomplete = true };
        using (var children = new DBObjectCollection()) {
            try {
                e.Explode(children);
                foreach (DBObject obj in children) {
                    var child = obj as Entity;
                    if (child == null) continue;
                    var profile = PhysicalProfile(child, depth+1, tx, visibleForPlot);
                    if (profile != null) parts.Add(profile);
                }
            } catch (Autodesk.AutoCAD.Runtime.Exception) {
                return new { type, incomplete = true };
            } finally {
                foreach (DBObject obj in children) obj.Dispose();
            }
        }
        return new { type, visibleForPlot, children = parts };
    }

    static double[][] Bounds(Entity e) {
        var box=e.GeometricExtents; return new[]{XY(box.MinPoint),XY(box.MaxPoint)};
    }
    static double[][] TextCorners(DBText text) {
        var turn = Matrix3d.Rotation(text.Rotation, Vector3d.ZAxis, text.Position);
        using (var flat = (DBText)text.Clone()) {
            flat.TransformBy(turn.Inverse());
            var b=flat.GeometricExtents;var lo=b.MinPoint;var hi=b.MaxPoint;
            return new[]{lo,new Point3d(hi.X,lo.Y,lo.Z),hi,new Point3d(lo.X,hi.Y,hi.Z)}
                .Select(p=>XY(p.TransformBy(turn))).ToArray();
        }
    }
    static double[][] TextCorners(MText text) {
        try {
            // The native layout includes attachment, line breaks, actual text direction and normal.
            var points=text.GetBoundingPoints().Cast<Point3d>().Select(XY).ToArray();
            if(points.Length!=4 || points.Any(p=>p.Any(v=>Double.IsNaN(v)||Double.IsInfinity(v))))return null;
            var x=points.Average(p=>p[0]);var y=points.Average(p=>p[1]);
            var ring=points.OrderBy(p=>Math.Atan2(p[1]-y,p[0]-x)).ToArray();
            for(int i=0;i<4;i++){
                var a=ring[i];var b=ring[(i+1)%4];var c=ring[(i+2)%4];
                if((b[0]-a[0])*(c[1]-b[1])-(b[1]-a[1])*(c[0]-b[0])<=1e-10)return null;
            }
            return ring;
        }catch(Autodesk.AutoCAD.Runtime.Exception){return null;}
    }
    static double[][] BlockFootprint(BlockReference blkRef,Transaction tx) {
        if(blkRef==null || blkRef.BlockTableRecord.IsNull)return null;
        var btr=tx.GetObject(blkRef.BlockTableRecord,OpenMode.ForRead) as BlockTableRecord;
        if(btr==null)return null;
        Extents3d? localExt=null;
        foreach(ObjectId oid in btr){
            var ent=tx.GetObject(oid,OpenMode.ForRead) as Entity;
            if(ent==null || !ent.Visible)continue;
            try{
                var ex=ent.GeometricExtents;
                if(!localExt.HasValue)localExt=ex;
                else{var cur=localExt.Value;cur.AddExtents(ex);localExt=cur;}
            }catch(Autodesk.AutoCAD.Runtime.Exception){}
        }
        if(!localExt.HasValue)return null;
        var e3=localExt.Value;
        var xform=blkRef.BlockTransform;
        var pts=new[]{
            new Point3d(e3.MinPoint.X,e3.MinPoint.Y,0).TransformBy(xform),
            new Point3d(e3.MaxPoint.X,e3.MinPoint.Y,0).TransformBy(xform),
            new Point3d(e3.MaxPoint.X,e3.MaxPoint.Y,0).TransformBy(xform),
            new Point3d(e3.MinPoint.X,e3.MaxPoint.Y,0).TransformBy(xform),
        };
        return pts.Select(XY).ToArray();
    }
    static void Inheritance(BlockTableRecord def,Transaction tx,ref int count,ref int wrong,int depth){
        // Inspect the reference's evaluated record, including visible dynamic members.
        // A dynamic family alone does not establish a colour or layer defect.
        if(depth>12||def.IsFromExternalReference||(def.IsAnonymous&&!def.Name.StartsWith("*U"))){wrong++;return;}
        foreach(ObjectId id in def){
            var e=tx.GetObject(id,OpenMode.ForRead) as Entity;
            if(e==null||!e.Visible)continue;
            if(e is Curve||e is Solid||e is Hatch||e is BlockReference){
                count++;
                if(e.Layer!="0"||e.ColorIndex!=256)wrong++;
                if(e is BlockReference)
                    Inheritance((BlockTableRecord)tx.GetObject(((BlockReference)e).BlockTableRecord,OpenMode.ForRead),tx,ref count,ref wrong,depth+1);
            }
        }
    }
    // A rectangular TV and its viewing rays share a block. Only use exact,
    // fully supported geometry; unknown members keep the conservative box.
    static object SimpleGeometry(BlockReference br,BlockTableRecord def,Transaction tx){
        var list=new List<object>();var xf=br.BlockTransform;
        foreach(ObjectId id in def){
            var e=(Entity)tx.GetObject(id,OpenMode.ForRead);
            if(!e.Visible)continue;
            var line=e as Line;var pl=e as Polyline;
            if(line!=null)list.Add(new{type="AcDbLine",a=XY(line.StartPoint.TransformBy(xf)),b=XY(line.EndPoint.TransformBy(xf))});
            else if(pl!=null&&pl.Closed&&!pl.HasBulges&&!pl.HasWidth){
                list.Add(new{type="AcDbPolyline",closed=true,vertices=Enumerable.Range(0,pl.NumberOfVertices).Select(i=>XY(pl.GetPoint3dAt(i).TransformBy(xf))).ToArray()});
            }else return null;
            if(list.Count>128)return null;
        }
        return new{children=list};
    }
    static bool WantsBlockFootprint(string blockName) {
        if(string.IsNullOrEmpty(blockName))return false;
        string clean=System.Text.RegularExpressions.Regex.Replace(blockName,@"^(?:\$\d+\$)+","");
        return clean=="空调挂机"||clean=="空调柜机"||clean=="A$C17957AA0"||clean.StartsWith("LH-A-留洞",StringComparison.Ordinal);
    }
    static Point3d[] Grips(Entity e) { return PlanTextProperties.ReadGrips(e); }
    static bool PlotVisible(Entity e,Transaction tx,bool parentVisible) {
        var layer=e.LayerId.IsNull?null:tx.GetObject(e.LayerId,OpenMode.ForRead) as LayerTableRecord;
        return parentVisible && e.Visible && (layer==null || (!layer.IsOff && !layer.IsFrozen && layer.IsPlottable));
    }
    static string[] PlotLayers(Entity e,string[] ancestors) {
        return (ancestors??new string[0]).Concat(new[]{e.Layer}).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
    }
    static void Leaves(Entity e, List<object> parts, int depth,Transaction tx,string[] ancestors=null,bool parentVisible=true,bool titleGeometry=false) {
        if(depth>8)throw new InvalidDataException("annotation nesting exceeds supported depth");
        bool printable=PlotVisible(e,tx,parentVisible);
        var lineage=PlotLayers(e,ancestors);
        var text=e as DBText;
        if(text!=null){
            var style=(TextStyleTableRecord)tx.GetObject(text.TextStyleId,OpenMode.ForRead);
            double[][] box;
            try{box=Bounds(text);}catch(Autodesk.AutoCAD.Runtime.Exception){return;}
            parts.Add(new{kind="text",visibleForPlot=printable,layerPath=lineage,aci=text.ColorIndex,value=text.TextString,bounds=box,corners=TextCorners(text),height=text.Height,width=text.WidthFactor,
                rotation=text.Rotation,layer=text.Layer,style=text.TextStyleName,
                titleFace=titleGeometry?style.Font.TypeFace:null,font=Path.GetFileNameWithoutExtension(style.FileName),bigfont=Path.GetFileNameWithoutExtension(style.BigFontFileName)});
            return;
        }
        var circle=e as Circle;
        if(circle!=null){parts.Add(new{kind="circle",visibleForPlot=printable,layer=e.Layer,layerPath=lineage,aci=e.ColorIndex,center=XY(circle.Center),radius=circle.Radius});return;}
        var arc=e as Arc;
        if(arc!=null){parts.Add(new{kind="arc",visibleForPlot=printable,layer=e.Layer,layerPath=lineage,aci=e.ColorIndex,middle=XY(arc.GetPointAtParameter((arc.StartParam+arc.EndParam)/2))});return;}
        var line=e as Line;
        if(line!=null){parts.Add(new{kind="line",visibleForPlot=printable,layer=e.Layer,layerPath=lineage,aci=e.ColorIndex,a=XY(line.StartPoint),b=XY(line.EndPoint)});return;}
        var mtext=e as MText;
        if(mtext!=null){
            if(mtext.TextStyleId.IsNull)return;
            var style=(TextStyleTableRecord)tx.GetObject(mtext.TextStyleId,OpenMode.ForRead);
            double[][] box;
            try{box=Bounds(mtext);}catch(Autodesk.AutoCAD.Runtime.Exception){box=null;}
            parts.Add(new{kind="text",visibleForPlot=printable,layerPath=lineage,aci=mtext.ColorIndex,sourceKind="mtext",value=mtext.Text,bounds=box,
                corners=TextCorners(mtext),height=mtext.TextHeight,width=mtext.Contents.Contains("\\W")?1.0:style.XScale,
                rotation=Math.Atan2(mtext.Direction.Y,mtext.Direction.X),layer=mtext.Layer,style=mtext.TextStyleName,
                titleFace=titleGeometry?style.Font.TypeFace:null,font=Path.GetFileNameWithoutExtension(style.FileName),bigfont=Path.GetFileNameWithoutExtension(style.BigFontFileName)});
            return;
        }
        if (depth == 0 && e.GetRXClass().Name == "TDbDrawingName") titleGeometry = true;
        if (titleGeometry) {
            var pl = e as Polyline;
            if (pl != null) {
                int segments = pl.Closed ? pl.NumberOfVertices : pl.NumberOfVertices - 1;
                for (int i = 0; i < segments; i++) {
                    if (Math.Abs(pl.GetBulgeAt(i)) > 1e-9) continue;
                    parts.Add(new { kind="titleStroke", visibleForPlot=printable, layer=e.Layer, layerPath=lineage,
                        a=XY(pl.GetPoint3dAt(i)), b=XY(pl.GetPoint3dAt((i+1)%pl.NumberOfVertices)),
                        startWidth=pl.GetStartWidthAt(i), endWidth=pl.GetEndWidthAt(i) });
                }
                return;
            }
            var solid = e as Solid;
            var face = e as Face;
            if (solid != null || face != null) {
                var corners = Enumerable.Range(0,4).Select(i=>XY(solid != null ? solid.GetPointAt((short)i) : face.GetVertexAt((short)i))).ToArray();
                parts.Add(new { kind="titleFace", visibleForPlot=printable, layer=e.Layer, layerPath=lineage, corners=corners });
                return;
            }
        }
        if(e is Curve||e is Solid||e is Face)return;
        using(var children=new DBObjectCollection()){
            try{e.Explode(children);}catch(Autodesk.AutoCAD.Runtime.Exception){return;}
            foreach(DBObject child in children)using(child){var entity=child as Entity;if(entity!=null)Leaves(entity,parts,depth+1,tx,lineage,printable,titleGeometry);}
        }
    }
    static void OutdoorLeaves(Entity e,List<object> result,Transaction tx,int depth,string[] ancestors,bool parentVisible) {
        if(depth>8)throw new InvalidDataException("AC block nesting exceeds supported depth");
        bool printable=PlotVisible(e,tx,parentVisible);
        var layers=PlotLayers(e,ancestors);
        var frame=e as Polyline;var line=e as Line;var text=e as DBText;
        if(frame!=null){
            bool straight=Enumerable.Range(0,frame.NumberOfVertices).All(i=>Math.Abs(frame.GetBulgeAt(i))<1e-10);
            result.Add(new {kind="frame",layer=e.Layer,layerPath=layers,visibleForPlot=printable,closed=frame.Closed&&straight,
                points=Enumerable.Range(0,frame.NumberOfVertices).Select(i=>XY(frame.GetPoint3dAt(i))).ToArray()});
        }else if(line!=null){
            result.Add(new {kind="line",layer=e.Layer,layerPath=layers,visibleForPlot=printable,
                points=new[]{XY(line.StartPoint),XY(line.EndPoint)}});
        }else if(text!=null){
            result.Add(new {kind="text",layer=e.Layer,layerPath=layers,visibleForPlot=printable,
                value=text.TextString,corners=TextCorners(text),
                mirroredX=text.IsMirroredInX,mirroredY=text.IsMirroredInY});
        }else if(e is BlockReference || e is MText || e.GetRXClass().Name=="TDbText"){
            int before=result.Count;
            using(var children=new DBObjectCollection()){
                try{e.Explode(children);}catch(Autodesk.AutoCAD.Runtime.Exception){}
                foreach(DBObject child in children)using(child){
                    var entity=child as Entity;
                    if(entity!=null)OutdoorLeaves(entity,result,tx,depth+1,layers,printable);
                }
            }
            if(result.Count==before)
                result.Add(new {kind=e.GetRXClass().Name,layer=e.Layer,layerPath=layers,visibleForPlot=printable});
        }else result.Add(new {kind=e.GetRXClass().Name,layer=e.Layer,layerPath=layers,visibleForPlot=printable});
    }
    static List<object> OutdoorParts(BlockReference insert,Transaction tx) {
        var result=new List<object>();
        OutdoorLeaves(insert,result,tx,0,null,true);
        return result;
    }

    static void CollectPaperDetails(Entity e, List<string> texts, HashSet<string> childLayers, int depth) {
        if (e == null || depth > 8) return;
        if (!string.IsNullOrEmpty(e.Layer)) childLayers.Add(e.Layer);
        var blk = e as BlockReference;
        if (blk != null) {
            var owner = e.Database;
            var tx = owner != null ? owner.TransactionManager.TopTransaction : null;
            if (tx != null && blk.AttributeCollection != null) {
                foreach (ObjectId attId in blk.AttributeCollection) {
                    var att = tx.GetObject(attId, OpenMode.ForRead) as AttributeReference;
                    if (att != null && !string.IsNullOrWhiteSpace(att.TextString)) texts.Add(att.TextString.Trim());
                }
            }
        }
        var t = e as DBText;
        if (t != null) {
            if (!string.IsNullOrWhiteSpace(t.TextString)) texts.Add(t.TextString.Trim());
            return;
        }
        var mt = e as MText;
        if (mt != null) {
            if (!string.IsNullOrWhiteSpace(mt.Text)) texts.Add(mt.Text.Trim());
            return;
        }
        if (e is Curve || e is Solid || e is Face || e is Hatch) return;
        using (var children = new DBObjectCollection()) {
            try { e.Explode(children); } catch (Autodesk.AutoCAD.Runtime.Exception) { return; }
            foreach (DBObject child in children) using (child) {
                var ce = child as Entity;
                if (ce != null) CollectPaperDetails(ce, texts, childLayers, depth + 1);
            }
        }
    }

    static void CollectBlockLines(Entity e, List<object> lines, int depth, Transaction tx, string[] ancestors = null, bool parentVisible = true) {
        if (e == null || depth > 8) return;
        bool printable = PlotVisible(e, tx, parentVisible);
        var lineage = PlotLayers(e, ancestors);
        var ln = e as Line;
        if (ln != null) {
            lines.Add(new { a = XY(ln.StartPoint), b = XY(ln.EndPoint), layer = ln.Layer, layerPath = lineage, aci = ln.ColorIndex, visibleForPlot = printable });
            return;
        }
        var pl = e as Polyline;
        if (pl != null) {
            int n = pl.NumberOfVertices;
            int segs = pl.Closed ? n : Math.Max(0, n - 1);
            for (int i = 0; i < segs; i++) {
                var p0 = pl.GetPoint3dAt(i);
                var p1 = pl.GetPoint3dAt((i + 1) % n);
                if (p0.DistanceTo(p1) > 1e-6)
                    lines.Add(new { a = XY(p0), b = XY(p1), layer = pl.Layer, layerPath = lineage, aci = pl.ColorIndex, visibleForPlot = printable });
            }
            return;
        }
        if (e is Curve || e is Solid || e is Face || e is Hatch || e is DBText || e is MText) return;
        using (var children = new DBObjectCollection()) {
            try { e.Explode(children); } catch (Autodesk.AutoCAD.Runtime.Exception) { return; }
            foreach (DBObject child in children) using (child) {
                var ce = child as Entity;
                if (ce != null) CollectBlockLines(ce, lines, depth + 1, tx, lineage, printable);
            }
        }
    }

    static List<object> ExtractBlockAttributes(BlockReference blkRef, Transaction tx) {
        var attrs = new List<object>();
        if (blkRef == null || blkRef.AttributeCollection == null) return attrs;
        foreach (ObjectId aid in blkRef.AttributeCollection) {
            var att = tx.GetObject(aid, OpenMode.ForRead) as AttributeReference;
            if (att == null || att.Invisible || !att.Visible) continue;
            double[][] abox = null;
            double[][] acorners = null;
            try { abox = Bounds(att); } catch (Autodesk.AutoCAD.Runtime.Exception) { }
            try { acorners = TextCorners(att); } catch (Autodesk.AutoCAD.Runtime.Exception) { }
            attrs.Add(new {
                tag = att.Tag ?? "",
                value = att.TextString ?? "",
                layer = att.Layer,
                aci = att.ColorIndex,
                bounds = abox,
                corners = acorners,
            });
        }
        return attrs;
    }

    static bool ShouldInspectModelBlock(BlockReference blkRef, Dictionary<string, object> data) {
        if (blkRef == null) return false;
        string layer = blkRef.Layer ?? "";
        string name = blkRef.Name ?? "";
        if (layer == "A-WALL" || layer == "A-表格" || layer == "PUB_TITLE" || layer == "PUB_TEXT"
            || layer == "A-模型图幅" || layer == "A-图框" || layer == "图框"
            || layer.IndexOf("图框", StringComparison.OrdinalIgnoreCase) >= 0
            || layer.IndexOf("表格", StringComparison.OrdinalIgnoreCase) >= 0
            || layer.IndexOf("说明", StringComparison.OrdinalIgnoreCase) >= 0
            || layer.IndexOf("图幅", StringComparison.OrdinalIgnoreCase) >= 0
            || name == "A$C908d61bb"
            || name == "fg54455445"
            || name == "gf454543"
            || name.StartsWith("PLAN_DEPTH_STRIP", StringComparison.OrdinalIgnoreCase)
            || name.StartsWith("PLAN_TITLEBLOCK", StringComparison.OrdinalIgnoreCase)
            || name.IndexOf("图例", StringComparison.OrdinalIgnoreCase) >= 0
            || name.IndexOf("底栏", StringComparison.OrdinalIgnoreCase) >= 0
            || name.IndexOf("说明", StringComparison.OrdinalIgnoreCase) >= 0
            || name.IndexOf("图框", StringComparison.OrdinalIgnoreCase) >= 0
            || name.IndexOf("图签", StringComparison.OrdinalIgnoreCase) >= 0) {
            return true;
        }
        if (layer == "0" && data.ContainsKey("bounds")) {
            var bb = data["bounds"] as double[][];
            if (bb != null && bb.Length == 2 && bb[0].Length >= 2 && bb[1].Length >= 2) {
                double dx = Math.Abs(bb[1][0] - bb[0][0]);
                double dy = Math.Abs(bb[1][1] - bb[0][1]);
                return Math.Max(dx, dy) >= 10000.0;
            }
        }
        return false;
    }

    sealed class AreaText {
        public ObjectId Layer;
        public Extents3d Bounds;
        public string Text;
    }

    static bool InsideViewport(AreaText area, Viewport vp) {
        if (vp.IsLayerFrozenInViewport(area.Layer)) return false;
        var min = area.Bounds.MinPoint;
        var max = area.Bounds.MaxPoint;
        double cos = Math.Cos(vp.TwistAngle), sin = Math.Sin(vp.TwistAngle);
        foreach (double x in new[] { min.X, max.X })
            foreach (double y in new[] { min.Y, max.Y }) {
                double dx = x - vp.ViewTarget.X, dy = y - vp.ViewTarget.Y;
                if (Math.Abs(dx*cos - dy*sin - vp.ViewCenter.X) > vp.Width/(2*vp.CustomScale) ||
                    Math.Abs(dx*sin + dy*cos - vp.ViewCenter.Y) > vp.Height/(2*vp.CustomScale)) return false;
            }
        return true;
    }

    static void ReadVisibleAreas(Database db, List<AreaText> areas,
                                 Dictionary<string, HashSet<string>> perLayout) {
        if (areas.Count == 0) return;
        var manager = LayoutManager.Current;
        var original = manager.CurrentLayout;
        try {
            foreach (var entry in perLayout) {
                // The On property describes the active layout only.
                manager.CurrentLayout = entry.Key;
                using (var tx = db.TransactionManager.StartOpenCloseTransaction()) {
                    var layout = (Layout)tx.GetObject(manager.GetLayoutId(entry.Key), OpenMode.ForRead);
                    foreach (ObjectId id in layout.GetViewports().Cast<ObjectId>().Skip(1)) {
                        var vp = (Viewport)tx.GetObject(id, OpenMode.ForRead);
                        if (!vp.On || !vp.Visible || vp.NonRectClipOn || vp.PerspectiveOn ||
                            vp.FrontClipOn || vp.BackClipOn || vp.CustomScale <= 0 ||
                            !vp.ViewDirection.GetNormal().IsEqualTo(Vector3d.ZAxis)) continue;
                        foreach (var area in areas)
                            if (InsideViewport(area, vp)) entry.Value.Add(area.Text);
                    }
                }
            }
        } finally {
            manager.CurrentLayout = original;
        }
    }

    static double[][] BoxToCorners(double[][] box) {
        if (box == null || box.Length != 2) return null;
        return new[] {
            new[] { box[0][0], box[0][1] },
            new[] { box[1][0], box[0][1] },
            new[] { box[1][0], box[1][1] },
            new[] { box[0][0], box[1][1] },
        };
    }

    static double[][] CornersToBox(double[][] corners) {
        if (corners == null || corners.Length == 0) return null;
        double x0 = corners.Min(p => p[0]), y0 = corners.Min(p => p[1]);
        double x1 = corners.Max(p => p[0]), y1 = corners.Max(p => p[1]);
        return new[] { new[] { x0, y0 }, new[] { x1, y1 } };
    }

    static void ExtractDimBlockGeometry(Dimension dim, string parentLayer, Transaction tx, List<object> segTexts, List<object> segLines) {
        if (dim == null) return;
        Matrix3d xform = Matrix3d.Displacement(dim.DimBlockPosition - Point3d.Origin);
        bool hasXform = !xform.IsEqualTo(Matrix3d.Identity);
        if (!dim.DimBlockId.IsNull) {
            var dimBtr = tx.GetObject(dim.DimBlockId, OpenMode.ForRead) as BlockTableRecord;
            if (dimBtr != null) {
                foreach (ObjectId cid in dimBtr) {
                    var ce = tx.GetObject(cid, OpenMode.ForRead) as Entity;
                    if (ce == null || !ce.Visible || ce is DBPoint) continue;
                    var mt = ce as MText;
                    if (mt != null) {
                        MText target = mt;
                        MText cloned = null;
                        if (hasXform) { cloned = (MText)mt.Clone(); cloned.TransformBy(xform); target = cloned; }
                        try {
                            string val = (target.Text ?? "").Trim();
                            if (!string.IsNullOrEmpty(val)) {
                                double[][] corners = TextCorners(target);
                                double[][] box = null;
                                try { box = Bounds(target); } catch (Autodesk.AutoCAD.Runtime.Exception) { }
                                if (corners == null && box != null) corners = BoxToCorners(box);
                                if (box == null && corners != null) box = CornersToBox(corners);
                                if (corners != null && box != null) {
                                    segTexts.Add(new {
                                        kind = "text",
                                        visibleForPlot = true,
                                        layerPath = new[] { parentLayer },
                                        aci = target.ColorIndex,
                                        sourceKind = "mtext",
                                        value = val,
                                        bounds = box,
                                        corners = corners,
                                        height = target.TextHeight,
                                        width = 1.0,
                                        rotation = Math.Atan2(target.Direction.Y, target.Direction.X),
                                        layer = parentLayer,
                                        style = target.TextStyleName,
                                    });
                                }
                            }
                        } finally {
                            if (cloned != null) cloned.Dispose();
                        }
                        continue;
                    }
                    var dt = ce as DBText;
                    if (dt != null) {
                        DBText target = dt;
                        DBText cloned = null;
                        if (hasXform) { cloned = (DBText)dt.Clone(); cloned.TransformBy(xform); target = cloned; }
                        try {
                            string val = (target.TextString ?? "").Trim();
                            if (!string.IsNullOrEmpty(val)) {
                                double[][] box = null;
                                double[][] corners = null;
                                try { box = Bounds(target); } catch (Autodesk.AutoCAD.Runtime.Exception) { }
                                try { corners = TextCorners(target); } catch (Autodesk.AutoCAD.Runtime.Exception) { }
                                if (corners == null && box != null) corners = BoxToCorners(box);
                                if (box == null && corners != null) box = CornersToBox(corners);
                                if (corners != null && box != null) {
                                    segTexts.Add(new {
                                        kind = "text",
                                        visibleForPlot = true,
                                        layerPath = new[] { parentLayer },
                                        aci = target.ColorIndex,
                                        sourceKind = "dbtext",
                                        value = val,
                                        bounds = box,
                                        corners = corners,
                                        height = target.Height,
                                        width = target.WidthFactor,
                                        rotation = target.Rotation,
                                        layer = parentLayer,
                                        style = target.TextStyleName,
                                    });
                                }
                            }
                        } finally {
                            if (cloned != null) cloned.Dispose();
                        }
                        continue;
                    }
                    var ln = ce as Line;
                    if (ln != null) {
                        Point3d p0 = hasXform ? ln.StartPoint.TransformBy(xform) : ln.StartPoint;
                        Point3d p1 = hasXform ? ln.EndPoint.TransformBy(xform) : ln.EndPoint;
                        if (p0.DistanceTo(p1) > 1e-6) {
                            segLines.Add(new { kind = "line", visibleForPlot = true, layer = parentLayer, layerPath = new[] { parentLayer }, aci = ln.ColorIndex, a = XY(p0), b = XY(p1) });
                        }
                        continue;
                    }
                    var pl = ce as Polyline;
                    if (pl != null) {
                        int n = pl.NumberOfVertices;
                        int sc = pl.Closed ? n : Math.Max(0, n - 1);
                        for (int i = 0; i < sc; i++) {
                            Point3d p0 = pl.GetPoint3dAt(i);
                            Point3d p1 = pl.GetPoint3dAt((i + 1) % n);
                            if (hasXform) { p0 = p0.TransformBy(xform); p1 = p1.TransformBy(xform); }
                            if (p0.DistanceTo(p1) > 1e-6) {
                                segLines.Add(new { kind = "line", visibleForPlot = true, layer = parentLayer, layerPath = new[] { parentLayer }, aci = pl.ColorIndex, a = XY(p0), b = XY(p1) });
                            }
                        }
                        continue;
                    }
                }
            }
        }
        if (segTexts.Count == 0) {
            var fbLeaves = new List<object>();
            Leaves(dim, fbLeaves, 0, tx, new[] { parentLayer }, true);
            foreach (var leaf in fbLeaves) {
                var kindProp = leaf.GetType().GetProperty("kind");
                string kind = kindProp != null ? Convert.ToString(kindProp.GetValue(leaf, null), CultureInfo.InvariantCulture) : "";
                if (kind == "text") segTexts.Add(leaf);
                else if (kind == "line") segLines.Add(leaf);
            }
        }
    }

    // Probe a disposable copy in the original owner, after enumeration. The
    // transaction is always aborted. Never call a setter on the reopened source.
    static void ProbeTitles(Database db, Dictionary<ObjectId,Dictionary<string,object>> jobs) {
        foreach(var job in jobs){
            var proof=job.Value;
            proof["verified"]=false;
            using(var trial=db.TransactionManager.StartTransaction()){
                try {
                    var source=(Entity)trial.GetObject(job.Key,OpenMode.ForRead);
                    var api=source.AcadObject;
                    var fields=new Dictionary<string,string>();
                    foreach(var key in new[]{"NameText","NameStyle","NameHeight","ScaleText","ScaleStyle","ScaleHeight","SpaceCoef","DimStyle","TextColor","ShowScale","Scale","LayoutRotation"})
                        fields[key]=Convert.ToString(api.GetType().InvokeMember(key,BindingFlags.GetProperty,null,api,null),CultureInfo.InvariantCulture);
                    proof["properties"]=fields;
                    var owner=(BlockTableRecord)trial.GetObject(source.OwnerId,OpenMode.ForWrite);
                    var copy=(Entity)source.Clone();
                    owner.AppendEntity(copy);
                    trial.AddNewlyCreatedDBObject(copy,true);
                    var wrapper=copy.AcadObject;
                    var names=new List<string>();
                    const string probe="图名复核样本";
                    foreach(var kv in new Dictionary<string,string>{{"NameText",probe},{"ScaleText","1:75"}})
                        wrapper.GetType().InvokeMember(kv.Key,BindingFlags.SetProperty,null,wrapper,new object[]{kv.Value});
                    CollectPaperDetails(copy,names,new HashSet<string>(),0);
                    proof["trial"]=names.ToArray();
                    proof["verified"]=copy.GetRXClass().Name=="TDbDrawingName" && names.Contains(probe) && names.Contains("1:75");
                } catch(System.Exception ex){proof["error"]=ex.Message;}
                finally {trial.Abort();}
            }
        }
    }
    static void ReadModel(Document doc,string directory,JavaScriptSerializer json,List<ObjectId> flights=null) {
        var probes=new Dictionary<ObjectId,Dictionary<string,object>>();
        int layoutTitles=0;
        var db=doc.Database;
        var areas = new List<AreaText>();
        var perLayout = new Dictionary<string, HashSet<string>>();
        var paperSummary = new Dictionary<string,object>();
        var modelRows = new List<Dictionary<string,object>>();
        var dimEntries = new List<KeyValuePair<int, ObjectId>>();
        using(var tx=db.TransactionManager.StartTransaction()){
            var bt=(BlockTable)tx.GetObject(db.BlockTableId,OpenMode.ForRead);
            var model=(BlockTableRecord)tx.GetObject(bt[BlockTableRecord.ModelSpace],OpenMode.ForRead);
            var textTable=(TextStyleTable)tx.GetObject(db.TextStyleTableId,OpenMode.ForRead);
            var styleFacts=new Dictionary<string,object>();
            foreach(string name in new[]{"_TCH_DIM","_TCH_WINDOW"}){
                if(!textTable.Has(name))continue;
                var style=(TextStyleTableRecord)tx.GetObject(textTable[name],OpenMode.ForRead);
                styleFacts[name]=new { width=style.XScale, fixedHeight=style.TextSize };
            }
            File.WriteAllText(Path.Combine(directory,"textstyles.json"),json.Serialize(styleFacts),System.Text.Encoding.UTF8);
            var layouts=new List<KeyValuePair<int,string>>();
            var layoutDict=(DBDictionary)tx.GetObject(db.LayoutDictionaryId,OpenMode.ForRead);
            foreach(DBDictionaryEntry ent in layoutDict){
                var layout=(Layout)tx.GetObject(ent.Value,OpenMode.ForRead);
                if(layout.ModelType)continue;
                var paper=(BlockTableRecord)tx.GetObject(layout.BlockTableRecordId,OpenMode.ForRead);
                var viewCount=0;
                foreach(ObjectId id in paper) if(id.ObjectClass.DxfName=="VIEWPORT") ++viewCount;
                if(viewCount>1){
                    layouts.Add(new KeyValuePair<int,string>(layout.TabOrder,layout.LayoutName));
                    var pBlocks=new List<object>();
                    var pTexts=new List<object>();
                    foreach(ObjectId pid in paper){
                        if(pid.ObjectClass.DxfName=="VIEWPORT")continue;
                        var pe=(Entity)tx.GetObject(pid,OpenMode.ForRead);
                        var paperLayer = (LayerTableRecord)tx.GetObject(pe.LayerId, OpenMode.ForRead);
                        if (!pe.Visible || !paperLayer.IsPlottable || paperLayer.IsFrozen || paperLayer.IsOff) continue;
                        var ptype=pe.GetRXClass().Name;
                        double[][] pbox=null;
                        try{pbox=Bounds(pe);}catch(Autodesk.AutoCAD.Runtime.Exception){}
                        var pBlk=pe as BlockReference;
                        if(pBlk!=null){
                            var tList=new List<string>();
                            var lSet=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                            CollectPaperDetails(pe,tList,lSet,0);
                            var titleFields = new List<string>();
                            foreach (ObjectId aid in pBlk.AttributeCollection) {
                                var field = tx.GetObject(aid, OpenMode.ForRead) as AttributeReference;
                                if (field != null && (field.Tag == "图纸名称" || field.Tag == "图名"))
                                    titleFields.Add(field.Invisible || !field.Visible ? "" : field.TextString);
                            }
                            var allAttrs = ExtractBlockAttributes(pBlk, tx);
                            var labelParts=new List<object>();
                            Leaves(pe,labelParts,0,tx);
                            var blkLines=new List<object>();
                            CollectBlockLines(pe,blkLines,0,tx);
                            pBlocks.Add(new{handle=pe.Handle.ToString(),parts=labelParts,tableLines=blkLines,allAttributes=allAttrs,blockName=pBlk.Name,titleFields=titleFields,layer=pe.Layer,bounds=pbox,childLayers=lSet.OrderBy(x=>x,StringComparer.Ordinal).ToArray(),texts=tList});
                        }else if(ptype=="TDbSymbElevation"||ptype=="TDbSymbArrow"||ptype=="TDbOpening"||ptype=="TDbCornerWin"||ptype=="TDbDrawingName"||ptype=="TDbText"||ptype=="TDbSymbMultiLeader"||ptype=="TDbSymbComposing"||ptype=="AcDbText"||ptype=="AcDbMText"||ptype=="AcDbTable"||ptype=="TDbTable"){
                            var tList=new List<string>();
                            var lSet=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                            CollectPaperDetails(pe,tList,lSet,0);
                            var pParts=new List<object>();
                            if(ptype!="AcDbTable" && ptype!="TDbTable") Leaves(pe,pParts,0,tx);
                            Dictionary<string,object> titleProbe=null;
                            if(ptype=="TDbDrawingName"){
                                titleProbe=new Dictionary<string,object>();
                                probes[pid]=titleProbe;
                                layoutTitles++;
                            }
                            pTexts.Add(new{handle=pe.Handle.ToString(),type=ptype,layer=pe.Layer,bounds=pbox,texts=tList,parts=pParts,titleProbe=titleProbe});
                        }
                    }
                    var areaTexts = new HashSet<string>();
                    perLayout.Add(layout.LayoutName, areaTexts);
                    paperSummary[layout.LayoutName]=new{readbackSchemaVersion=2,blocks=pBlocks,texts=pTexts,modelAreaTexts=areaTexts};
                }
            }
            File.WriteAllText(Path.Combine(directory,"layouts.json"),json.Serialize(layouts.OrderBy(p=>p.Key).Select(p=>p.Value).ToArray()),System.Text.Encoding.UTF8);
            foreach(ObjectId id in model){
                var e=(Entity)tx.GetObject(id,OpenMode.ForRead);
                var type=e.GetRXClass().Name;var data=new Dictionary<string,object>();
                data["handle"]=e.Handle.ToString();data["type"]=type;data["layer"]=e.Layer;
                if(type=="TDbText" && e.Layer=="A-房间名称"){
                    var groups=e.GetPersistentReactorIds().Cast<ObjectId>().Where(k=>!k.IsNull && !k.IsErased &&
                        k.ObjectClass.DxfName=="GROUP").Select(k=>k.Handle.ToString()).ToArray();
                    if(groups.Length>0)data["textGroups"]=groups;
                }
                var hatch=e as Hatch;
                if(hatch!=null && (e.Layer=="A-PUB-HATCH" || e.Layer=="0")){
                    data["loopCount"]=hatch.NumberOfLoops;
                    data["hatchStyle"]=hatch.HatchStyle.ToString();
                    if(hatch.NumberOfLoops==2 && (hatch.LoopTypeAt(1)&HatchLoopTypes.Textbox)!=0){
                        var loop=hatch.GetLoopAt(1);
                        if(!loop.IsPolyline && loop.Curves.Count==4){
                            var pts=loop.Curves.Cast<Curve2d>().OfType<LineSegment2d>().Select(s=>s.StartPoint).ToArray();
                            if(pts.Length==4)data["textIsland"]=new[]{pts.Min(s=>s.X),pts.Min(s=>s.Y),pts.Max(s=>s.X),pts.Max(s=>s.Y)};
                        }
                    }
                }
                var lr=(LayerTableRecord)tx.GetObject(e.LayerId,OpenMode.ForRead);data["layerACI"]=lr.Color.ColorIndex;data["aci"]=e.ColorIndex;
                data["visibleForPlot"]=e.Visible && !lr.IsOff && !lr.IsFrozen && lr.IsPlottable;
                try{data["bounds"]=Bounds(e);}catch(Autodesk.AutoCAD.Runtime.Exception){}
                var dbText = e as DBText;
                if (e is MText) data["textInsertion"] = XY(((MText)e).Location);
                if (dbText != null) data["textInsertion"] = XY(dbText.Position);
                if ((dbText != null || e is MText || type == "TDbText") && e.Visible &&
                    lr.IsPlottable && !lr.IsOff && !lr.IsFrozen && data.ContainsKey("bounds")) {
                    var pieces = new List<string>();
                    CollectPaperDetails(e, pieces, new HashSet<string>(), 0);
                    foreach (var value in pieces.Concat(new[]{String.Concat(pieces)}).Distinct())
                        foreach (var line in value.Split(new[]{'\r','\n'}, StringSplitOptions.RemoveEmptyEntries))
                            if (line.Contains("㎡") || line.Contains("平方米") || line.IndexOf("m", StringComparison.OrdinalIgnoreCase) >= 0 &&
                                (line.Contains("²") || line.Contains("2")))
                                areas.Add(new AreaText { Layer=e.LayerId, Bounds=e.GeometricExtents, Text=line.Trim() });
                }
                if(type=="TDbOpening"){
                    var opening=e.AcadObject;
                    data["openingTextHeight"]=PlanTextProperties.Number(opening,"TextHeight");
                    data["openingScale"]=PlanTextProperties.Number(opening,"Scale");
                    data["openingLabel"]=PlanTextProperties.Value(opening,"Label");
                    double ow,oh,ows,ods;
                    if(PlanTextProperties.TryGetNumber(opening,"Width",out ow))data["openingWidth"]=ow;
                    if(PlanTextProperties.TryGetNumber(opening,"Height",out oh))data["openingHeight"]=oh;
                    if(PlanTextProperties.TryGetNumber(opening,"WinSill",out ows))data["openingWinSill"]=ows;
                    if(PlanTextProperties.TryGetNumber(opening,"DoorSill",out ods))data["openingDoorSill"]=ods;
                    string tsName,tlName;
                    if(PlanTextProperties.TryGetString(opening,"TextStyle",out tsName))data["openingTextStyle"]=tsName;
                    if(PlanTextProperties.TryGetString(opening,"TextLayer",out tlName))data["openingTextLayer"]=tlName;
                }
                if(type=="TDbCornerWin"){
                    var cw=e.AcadObject;
                    double v; string s;
                    if(PlanTextProperties.TryGetNumber(cw,"TextHeight",out v))data["openingTextHeight"]=v;
                    if(PlanTextProperties.TryGetNumber(cw,"Scale",out v))data["openingScale"]=v;
                    if(PlanTextProperties.TryGetString(cw,"Label",out s))data["openingLabel"]=s;
                    if(PlanTextProperties.TryGetNumber(cw,"Width1",out v))data["cornerWidth1"]=v;
                    if(PlanTextProperties.TryGetNumber(cw,"Width2",out v))data["cornerWidth2"]=v;
                    if(PlanTextProperties.TryGetNumber(cw,"Height",out v))data["openingHeight"]=v;
                    if(PlanTextProperties.TryGetNumber(cw,"SillHeight",out v))data["openingWinSill"]=v;
                    if(PlanTextProperties.TryGetNumber(cw,"Dist1",out v))data["cornerDist1"]=v;
                    if(PlanTextProperties.TryGetNumber(cw,"Dist2",out v))data["cornerDist2"]=v;
                    if(PlanTextProperties.TryGetString(cw,"TextStyle",out s))data["openingTextStyle"]=s;
                    if(PlanTextProperties.TryGetString(cw,"TextLayer",out s))data["openingTextLayer"]=s;
                }
                if(type=="TDbColumn"){
                    var col=e.AcadObject;
                    double cw,cd,ch;string chl,cs;
                    if(PlanTextProperties.TryGetNumber(col,"Width",out cw))data["columnWidth"]=cw;
                    if(PlanTextProperties.TryGetNumber(col,"Deep",out cd))data["columnDeep"]=cd;
                    if(PlanTextProperties.TryGetNumber(col,"Height",out ch))data["columnHeight"]=ch;
                    if(PlanTextProperties.TryGetString(col,"HatchLayer",out chl))data["columnHatchLayer"]=chl;
                    if(PlanTextProperties.TryGetString(col,"SectionShapeText",out cs))data["columnSection"]=cs;
                    if(data.ContainsKey("bounds")){
                        var bb=(double[][])data["bounds"];
                        data["closed"]=true;
                        data["vertices"]=new[]{new[]{bb[0][0],bb[0][1]},new[]{bb[1][0],bb[0][1]},new[]{bb[1][0],bb[1][1]},new[]{bb[0][0],bb[1][1]}};
                    }
                }
                if(type=="TDbWall"){
                    var wall=e.AcadObject;
                    double wh,wb,wl,wr,wt;
                    string wUsage,wEnUsage,wEntName,wStyle;
                    if(PlanTextProperties.TryGetNumber(wall,"Height",out wh))data["wallHeight"]=wh;
                    if(PlanTextProperties.TryGetNumber(wall,"Elevation",out wb))data["wallBase"]=wb;
                    if(PlanTextProperties.TryGetNumber(wall,"LeftWidth",out wl))data["wallLeft"]=wl;
                    if(PlanTextProperties.TryGetNumber(wall,"RightWidth",out wr))data["wallRight"]=wr;
                    if(PlanTextProperties.TryGetNumber(wall,"TotalWidth",out wt))data["wallTotalWidth"]=wt;
                    if(PlanTextProperties.TryGetString(wall,"Usage",out wUsage))data["wallUsage"]=wUsage;
                    if(PlanTextProperties.TryGetString(wall,"EnUsage",out wEnUsage))data["wallEnUsage"]=wEnUsage;
                    if(PlanTextProperties.TryGetString(wall,"EntityName",out wEntName))data["wallEntityName"]=wEntName;
                    if(PlanTextProperties.TryGetString(wall,"Style",out wStyle))data["wallStyle"]=wStyle;
                    var wallCurve=e as Curve;
                    if(wallCurve!=null){
                        try{
                            data["wallStart"]=XY(wallCurve.StartPoint);
                            data["wallEnd"]=XY(wallCurve.EndPoint);
                        }catch(Autodesk.AutoCAD.Runtime.Exception){}
                    }
                    try{
                        var box3=e.GeometricExtents;
                        data["wallExtentZ"]=new[]{box3.MinPoint.Z,box3.MaxPoint.Z};
                        data["wallExtentHeight"]=box3.MaxPoint.Z-box3.MinPoint.Z;
                    }catch(Autodesk.AutoCAD.Runtime.Exception){}
                }
                var blkRef=e as BlockReference;
                if(blkRef!=null || type=="TDbColumn") data["geometry"]=PhysicalProfile(e,0,tx);
                if(blkRef!=null){
                    data["blockName"]=blkRef.Name;
                    data["isDynamicBlock"]=blkRef.IsDynamicBlock;
                    data["blockPosition"]=XY(blkRef.Position);
                    data["blockRotation"]=Math.Round(blkRef.Rotation,6);
                    data["blockScale"]=new[]{Math.Round(blkRef.ScaleFactors.X,6),Math.Round(blkRef.ScaleFactors.Y,6),Math.Round(blkRef.ScaleFactors.Z,6)};
                    if(e.Layer=="A-家具"||e.Layer=="A-洁具、厨具"){
                        var def=(BlockTableRecord)tx.GetObject(blkRef.BlockTableRecord,OpenMode.ForRead);
                        int total=0,bad=0;
                        Inheritance(def,tx,ref total,ref bad,0);
                        data["inheritance"]=new{total,bad};
                        if(bad==0&&!blkRef.IsDynamicBlock){
                            // Keep the public nested paths for NC19, independently of the clearance profile.
                            data["lineworkProfile"]=data["geometry"];
                            data["geometry"]=SimpleGeometry(blkRef,def,tx);
                        }
                    }
                    string fpName=blkRef.Name;
                    if(blkRef.IsDynamicBlock && !blkRef.DynamicBlockTableRecord.IsNull){
                        var definition=(BlockTableRecord)tx.GetObject(blkRef.DynamicBlockTableRecord,OpenMode.ForRead);
                        data["effectiveBlockName"]=definition.Name;
                        data["authoringHandle"]=definition.Handle.ToString();
                        var parameterReport=new Dictionary<string,string>();
                        fpName=definition.Name;
                        var values=new Dictionary<string,string>();
                        using(var properties=blkRef.DynamicBlockReferencePropertyCollection){
                            foreach(DynamicBlockReferenceProperty property in properties){
                                if(!property.ReadOnly)
                                    parameterReport[property.PropertyName]=Convert.ToString(property.Value,System.Globalization.CultureInfo.InvariantCulture);
                                var value=property.Value as string;
                                if(value!=null)values[property.PropertyName]=value;
                            }
                        }
                        data["dynamicProperties"]=values;
                        data["dynamicParameters"]=parameterReport;
                    }
                    if(WantsBlockFootprint(fpName)){
                        var fp=BlockFootprint(blkRef,tx);
                        if(fp!=null)data["blockFootprint"]=fp;
                    }
                }
                if(type=="TDbDimension2"){
                    double dimScale=0.0;
                    if(PlanTextProperties.TryGetNumber(e.AcadObject,"Scale",out dimScale))data["dimensionScale"]=Math.Round(dimScale,2);
                    string rootStyle;
                    if (PlanTextProperties.TryGetString(e.AcadObject, "DimStyle", out rootStyle) &&
                        !String.IsNullOrEmpty(rootStyle)) {
                        data["dimensionRootStyle"] = rootStyle;
                        var dimTable = (DimStyleTable)tx.GetObject(db.DimStyleTableId, OpenMode.ForRead);
                        if (dimTable.Has(rootStyle)) data["dimensionRootHandle"] = dimTable[rootStyle].Handle.ToString();
                    }
                    dimEntries.Add(new KeyValuePair<int, ObjectId>(modelRows.Count, id));
                }
                if(type=="TDbWall"||type=="TDbColumn"||type=="TDbOpening"||type=="TDbCornerWin"||type=="TDbDimension2"||type=="TDbAxisLabelSet"||type=="TDbSymbElevation"||type=="TDbSymbComposing"||type=="TDbSymbArrow"||type=="TDbSymbMultiLeader"){
                    try{data["grips"]=Grips(e).Select(XY).ToArray();}catch(Autodesk.AutoCAD.Runtime.Exception){}
                }
                if(type=="TDbArcStair"||type=="TDbRectStair"){
                    if(flights!=null) flights.Add(id);
                    data["flightGrips"]=Grips(e).Select(v=>new[]{v.X,v.Y,v.Z}).ToArray();
                    data["flightHeight"]=e.GeometricExtents.MaxPoint.Z-e.GeometricExtents.MinPoint.Z;
                }
                if(type=="TDbArcStair"||type=="TDbOpening"||type=="TDbCornerWin"||type=="TDbAxisLabelSet"||type=="TDbSymbElevation"||type=="TDbSlopeRoof"||type=="TDbSymbArrow"||type=="TDbDrawingName"||type=="TDbSymbMultiLeader"||type=="TDbSymbComposing"||type=="TDbRectStair"||type=="TDbMultiStair"||type=="AcDbText"||type=="TDbText"||type=="AcDbMText"){
                    var parts=new List<object>();Leaves(e,parts,0,tx);data["parts"]=parts;
                }
                if (ShouldInspectModelBlock(blkRef, data)) {
                    var tList = new List<string>();
                    var lSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    CollectPaperDetails(e, tList, lSet, 0);
                    data["blockTexts"] = tList;
                    data["blockChildLayers"] = lSet.OrderBy(x => x, StringComparer.Ordinal).ToArray();
                    data["allAttributes"] = ExtractBlockAttributes(blkRef, tx);
                    var mParts = new List<object>();
                    Leaves(e, mParts, 0, tx);
                    data["blockParts"] = mParts;
                    var mLines = new List<object>();
                    CollectBlockLines(e, mLines, 0, tx);
                    data["tableLines"] = mLines;
                }
                if (e is BlockReference && (e.Layer=="A-空调设备" || e.Layer=="A-空调机位" || e.Layer=="A-空调、燃气专业设备" || e.Layer=="J-空调机位" || e.Layer=="A-空调燃气专业设备")) {
                    data["blockName"]=((BlockReference)e).Name;
                    data["acParts"]=OutdoorParts((BlockReference)e,tx);
                }
                var pl=e as Polyline;
                if(pl!=null || e is Circle || e is Arc) PhysicalCurves.Read(e,data);
                if(pl!=null && data.ContainsKey("vertices"))
                    data["vertices"]=Enumerable.Range(0,pl.NumberOfVertices).Select(j=>XY(pl.GetPoint3dAt(j))).ToArray();
                if(e is Line){var l=(Line)e;data["vertices"]=new[]{XY(l.StartPoint),XY(l.EndPoint)};}
                if((e is Line || pl!=null) && (string.Equals(e.Layer,"A-DOTE",StringComparison.OrdinalIgnoreCase) || string.Equals(e.Layer,"Defpoints",StringComparison.OrdinalIgnoreCase))){
                    data["linetypeScale"]=Math.Round(e.LinetypeScale,4);
                    data["dbLtscale"]=Math.Round(db.Ltscale,4);
                    ObjectId ltId=e.LinetypeId;
                    var ltRec=ltId.IsNull?null:tx.GetObject(ltId,OpenMode.ForRead) as LinetypeTableRecord;
                    if(ltRec==null || string.Equals(ltRec.Name,"ByLayer",StringComparison.OrdinalIgnoreCase)){
                        var lyr=e.LayerId.IsNull?null:tx.GetObject(e.LayerId,OpenMode.ForRead) as LayerTableRecord;
                        if(lyr!=null && !lyr.LinetypeObjectId.IsNull)ltRec=tx.GetObject(lyr.LinetypeObjectId,OpenMode.ForRead) as LinetypeTableRecord;
                    }
                    if(ltRec!=null)data["linetypePatternLength"]=Math.Round(ltRec.PatternLength,4);
                }
                if(type=="TDbDrawingName"){
                    var proof=new Dictionary<string,object>();
                    probes[id]=proof;data["titleProbe"]=proof;
                }
                modelRows.Add(data);
            }
        }
        if(probes.Count>0)
            ProbeTitles(db,probes);
        if (dimEntries.Count > 0) {
            using (var dimTx = db.TransactionManager.StartTransaction()) {
                try {
                    var msWrite = (BlockTableRecord)dimTx.GetObject(SymbolUtilityServices.GetBlockModelSpaceId(db), OpenMode.ForWrite);
                    foreach (var pair in dimEntries) {
                        var data = modelRows[pair.Key];
                        var e = (Entity)dimTx.GetObject(pair.Value, OpenMode.ForRead);
                        string parentLayer = e.Layer;
                        var widths = new List<double>();
                        var names = new List<string>();
                        var dimVals = new List<double>();
                        var dimSegments = new List<object>();
                        bool anyFixedExt = false;
                        double fixedExtVal = 0.0;
                        int segIdx = 0;
                        using (var parts = new DBObjectCollection()) {
                            try { e.Explode(parts); }
                            catch (Autodesk.AutoCAD.Runtime.Exception ex) {
                                if (ex.ErrorStatus != Autodesk.AutoCAD.Runtime.ErrorStatus.InvalidInput) throw;
                                foreach (DBObject item in parts) item.Dispose();
                                data["dimensionReadError"] = new {
                                    handle = e.Handle.ToString(), layer = parentLayer,
                                    nativeType = e.GetRXClass().Name, operation = "Entity.Explode",
                                    status = ex.ErrorStatus.ToString(), detail = ex.Message
                                };
                                continue;
                            }
                            foreach (DBObject part in parts) {
                                var dim = part as Dimension;
                                if (dim == null) { part.Dispose(); continue; }
                                bool usedCustomPos = !dim.UsingDefaultTextPosition;
                                Point3d savedPos = dim.TextPosition;
                                double meas = Math.Round(dim.Measurement, 2);
                                dimVals.Add(meas);
                                double styleWidth = 1.0;
                                string styleName = "";
                                object nativeStyle = null;
                                using (var definition = dim.GetDimstyleData()) {
                                    if (!dim.DimensionStyle.IsNull) {
                                        var record = (DimStyleTableRecord)dimTx.GetObject(dim.DimensionStyle, OpenMode.ForRead);
                                        double ds = definition.Dimscale;
                                        nativeStyle = new {
                                            name = record.Name, handle = record.Handle.ToString(), dimscale = ds,
                                            textHeight = definition.Dimtxt * ds, arrowSize = definition.Dimasz * ds,
                                            arrow = definition.Dimblk.IsNull ? "" : definition.Dimblk.Handle.ToString(),
                                            extensionTail = definition.Dimexe * ds, extensionStart = definition.Dimexo * ds,
                                            fixedOn = definition.DimfxlenOn, fixedLength = definition.Dimfxlen * ds,
                                            gap = definition.Dimgap * ds, lineExtension = definition.Dimdle * ds,
                                            measurementFactor = definition.Dimlfac, textMove = definition.Dimtmove,
                                            decimals = definition.Dimdec, units = definition.Dimlunit,
                                            textAbove = definition.Dimtad, textColor = definition.Dimclrt.ColorIndex,
                                            lineColor = definition.Dimclrd.ColorIndex, witnessColor = definition.Dimclre.ColorIndex
                                        };
                                    }
                                    var style = (TextStyleTableRecord)dimTx.GetObject(definition.Dimtxsty, OpenMode.ForRead);
                                    styleWidth = style.XScale;
                                    styleName = style.Name;
                                    widths.Add(styleWidth);
                                    names.Add(styleName);
                                    if (definition.DimfxlenOn) { anyFixedExt = true; fixedExtVal = Math.Round(definition.Dimfxlen * definition.Dimscale, 2); }
                                }
                                // Temporarily append inside an aborted transaction so AutoCAD generates the real *D block & SHX text corners
                                msWrite.AppendEntity(dim);
                                dimTx.AddNewlyCreatedDBObject(dim, true);
                                if (usedCustomPos) {
                                    dim.TextPosition = savedPos;
                                }
                                dim.RecomputeDimensionBlock(true);
                                var segTexts = new List<object>();
                                var segLines = new List<object>();
                                ExtractDimBlockGeometry(dim, parentLayer, dimTx, segTexts, segLines);
                                double[] tPos = null;
                                try { tPos = XY(dim.TextPosition); } catch (Autodesk.AutoCAD.Runtime.Exception) { }
                                dimSegments.Add(new {
                                    segIndex = segIdx,
                                    dimensionStyle = nativeStyle,
                                    chainHandle = e.Handle.ToString(),
                                    measurement = meas,
                                    textOverride = dim.DimensionText ?? "",
                                    usingDefaultTextPosition = !usedCustomPos,
                                    textPosition = tPos,
                                    textStyle = styleName,
                                    textWidthFactor = styleWidth,
                                    textParts = segTexts,
                                    lineParts = segLines,
                                });
                                segIdx++;
                            }
                        }
                        data["readbackSchemaVersion"] = 2;
                        data["dimensionWidths"] = widths;
                        data["dimensionStyles"] = names;
                        data["dimensionValues"] = dimVals;
                        data["dimensionSegments"] = dimSegments;
                        data["dimensionFixedExtOn"] = anyFixedExt;
                        data["dimensionFixedExtLen"] = fixedExtVal;
                    }
                } finally {
                    dimTx.Abort();
                }
            }
        }
        using (var log = new StreamWriter(Path.Combine(directory, "model.jsonl"), false, System.Text.Encoding.UTF8)) {
            foreach (var row in modelRows) log.WriteLine(json.Serialize(row));
        }
        ReadVisibleAreas(db, areas, perLayout);
        File.WriteAllText(Path.Combine(directory,"paper.json"),json.Serialize(paperSummary),System.Text.Encoding.UTF8);
    }
    static void Repair(Document doc,string directory){
        var db=doc.Database;
        var axisLayerFile=Path.Combine(directory,"column-layer.tsv");
        if(File.Exists(axisLayerFile)){
            var values=File.ReadAllText(axisLayerFile).Split('\t');
            if(values[0]!="A-DOTE")throw new InvalidDataException("unrecognised axis layer");
            using(var tx=db.TransactionManager.StartTransaction()){
                var lines=(LinetypeTable)tx.GetObject(db.LinetypeTableId,OpenMode.ForRead);
                if(!lines.Has("DOTE"))db.LoadLineTypeFile("DOTE",Path.Combine(directory,"axis.lin"));
                var layers=(LayerTable)tx.GetObject(db.LayerTableId,OpenMode.ForRead);
                if(!layers.Has(values[0])){
                    layers.UpgradeOpen();
                    using(var layer=new LayerTableRecord()){
                        layer.Name=values[0];layer.Color=Autodesk.AutoCAD.Colors.Color.FromColorIndex(Autodesk.AutoCAD.Colors.ColorMethod.ByAci,short.Parse(values[1],CultureInfo.InvariantCulture));
                        layer.LineWeight=(LineWeight)int.Parse(values[2],CultureInfo.InvariantCulture);layer.LinetypeObjectId=lines["DOTE"];
                        layers.Add(layer);tx.AddNewlyCreatedDBObject(layer,true);
                    }
                }
                tx.Commit();
            }
        }
        using(var tx=db.TransactionManager.StartTransaction()){
            foreach(var line in File.ReadAllLines(Path.Combine(directory,"repairs.tsv"))){
                var r=line.Split('\t');var id=db.GetObjectId(false,new Handle(Convert.ToInt64(r[1],16)),0);
                var e=(Entity)tx.GetObject(id,OpenMode.ForWrite);
                if(e.GetRXClass().Name!=r[2])throw new InvalidDataException("object type changed: "+r[1]);
                if(r[0]=="layer"){
                    var table=(LayerTable)tx.GetObject(db.LayerTableId,OpenMode.ForRead);
                    if(!table.Has(r[3]))throw new InvalidDataException("missing project layer: "+r[3]);
                    e.Layer=r[3];e.ColorIndex=256;
                }else if(r[0]=="column-axis"&&(r[2]=="AcDbPolyline"||r[2]=="TDbColumn")){
                    var extent=e.GeometricExtents;var lo=extent.MinPoint;var hi=extent.MaxPoint;
                    var cx=(lo.X+hi.X)/2;var cy=(lo.Y+hi.Y)/2;
                    var outline=e as Polyline;
                    if(outline!=null){
                        if(!outline.Closed||outline.NumberOfVertices!=4)throw new InvalidDataException("column outline changed");
                        var corners=new HashSet<int>();
                        for(int i=0;i<4;i++){
                            var v=outline.GetPoint3dAt(i);
                            if(Math.Abs(outline.GetBulgeAt(i))>1e-9||Math.Min(Math.Abs(v.X-lo.X),Math.Abs(v.X-hi.X))>.01||
                                Math.Min(Math.Abs(v.Y-lo.Y),Math.Abs(v.Y-hi.Y))>.01)throw new InvalidDataException("unsupported column outline");
                            corners.Add((v.X>cx?1:0)+(v.Y>cy?2:0));
                        }
                        if(corners.Count!=4)throw new InvalidDataException("nonrectangular column outline");
                    }else{
                        string shape;double width,depth;
                        if(e.GetRXClass().Name!="TDbColumn" ||
                            !PlanTextProperties.TryGetString(e.AcadObject,"SectionShapeText",out shape) || shape!="矩形" ||
                            !PlanTextProperties.TryGetNumber(e.AcadObject,"Width",out width) ||
                            !PlanTextProperties.TryGetNumber(e.AcadObject,"Deep",out depth) ||
                            Math.Abs(hi.X-lo.X-width)>.02 || Math.Abs(hi.Y-lo.Y-depth)>.02)
                            throw new InvalidDataException("unsupported native column footprint");
                    }
                    if(Math.Abs(cx-double.Parse(r[4],CultureInfo.InvariantCulture))>.01||
                        Math.Abs(cy-double.Parse(r[5],CultureInfo.InvariantCulture))>.01)throw new InvalidDataException("column centre changed");
                    if(r[3]!="0"&&r[3]!="1")throw new InvalidDataException("invalid column axis");
                    var a=r[3]=="0"?new Point3d(cx,lo.Y,lo.Z):new Point3d(lo.X,cy,lo.Z);
                    var b=r[3]=="0"?new Point3d(cx,hi.Y,lo.Z):new Point3d(hi.X,cy,lo.Z);
                    var owner=(BlockTableRecord)tx.GetObject(e.OwnerId,OpenMode.ForWrite);
                    using(var axis=new Line(a,b)){
                        axis.SetDatabaseDefaults(db);axis.Layer="A-DOTE";axis.Linetype="DOTE";axis.ColorIndex=256;
                        owner.AppendEntity(axis);tx.AddNewlyCreatedDBObject(axis,true);
                    }
                }else if(r[0]=="caption"&&PlanTextProperties.IsOpening(r[2])){
                    PlanTextProperties.MoveOpeningLabel(e,new Vector3d(double.Parse(r[3],CultureInfo.InvariantCulture),double.Parse(r[4],CultureInfo.InvariantCulture),0));
                }else throw new InvalidDataException("unknown repair "+r[0]);
            }
            tx.Commit();
        }
        db.SaveAs(Path.Combine(directory,"repaired.dwg"),DwgVersion.Current);
    }
    static void SampleClipCurve(Curve c,double a,double b,List<Point3d> points,int depth) {
        var start=c.GetPointAtParameter(a);var end=c.GetPointAtParameter(b);
        var middle=c.GetPointAtParameter((a+b)*.5);
        double error=0;
        foreach(double t in new[]{.25,.5,.75}) {
            var p=c.GetPointAtParameter(a+(b-a)*t);
            var chord=end-start;double length2=chord.DotProduct(chord);
            var nearest=length2<1e-14?start:start+chord*Math.Max(0,Math.Min(1,(p-start).DotProduct(chord)/length2));
            error=Math.Max(error,p.DistanceTo(nearest));
        }
        if(error>.01){
            if(depth>=18)throw new InvalidDataException("Viewport clip cannot be resolved to 0.01 paper mm");
            SampleClipCurve(c,a,(a+b)*.5,points,depth+1);
            SampleClipCurve(c,(a+b)*.5,b,points,depth+1);
        }else points.Add(end);
    }
    static List<Point3d> SampleBoundary(Curve curve) {
        var points=new List<Point3d>{curve.StartPoint};
        var pl=curve as Polyline;
        int pieces=pl!=null?pl.NumberOfVertices:16;
        for(int i=0;i<pieces;i++) {
            double range=curve.EndParam-curve.StartParam;
            SampleClipCurve(curve,curve.StartParam+range*i/pieces,curve.StartParam+range*(i+1)/pieces,points,0);
        }
        return points;
    }
    static object ClipBoundary(Viewport vp,Transaction tx) {
        if(!vp.NonRectClipOn)return null;
        var obj=tx.GetObject(vp.NonRectClipEntityId,OpenMode.ForRead);
        var curve=obj as Curve;
        if(curve!=null && curve.Closed)return SampleBoundary(curve).Select(XY).ToArray();
        var region=obj as Region;
        if(region==null)throw new InvalidDataException("Unsupported viewport clipping entity "+vp.Handle);
        var edges=new List<List<Point3d>>();
        using(var parts=new DBObjectCollection()){
            region.Explode(parts);
            foreach(DBObject part in parts)using(part){
                var edge=part as Curve;
                if(edge==null)throw new InvalidDataException("Unsupported viewport region edge "+vp.Handle);
                edges.Add(SampleBoundary(edge));
            }
        }
        var rings=new List<double[][]>();
        while(edges.Count>0){
            var ring=edges[0];edges.RemoveAt(0);
            while(ring[0].DistanceTo(ring[ring.Count-1])>.00001){
                var last=ring[ring.Count-1];
                int i=edges.FindIndex(e=>e[0].DistanceTo(last)<.00001 || e[e.Count-1].DistanceTo(last)<.00001);
                if(i<0)throw new InvalidDataException("Open viewport region "+vp.Handle);
                var next=edges[i];edges.RemoveAt(i);
                if(next[0].DistanceTo(last)>.00001)next.Reverse();
                ring.AddRange(next.Skip(1));
            }
            rings.Add(ring.Select(XY).ToArray());
        }
        if(rings.Count==0)throw new InvalidDataException("Empty viewport region "+vp.Handle);
        return rings.ToArray();
    }
    static void Plot(Document doc,string directory,string[] sheets){
        var db=doc.Database;var mgr=LayoutManager.Current;var original=mgr.CurrentLayout;
        var viewports=new Dictionary<string,List<object>>();
        try{
            for(int i=0;i<sheets.Length;i++){
                var name=sheets[i];if(String.Equals(name,"Model",StringComparison.OrdinalIgnoreCase))throw new InvalidDataException("paper layout required");
                mgr.CurrentLayout=name;doc.Editor.Regen();
                using(var tr=db.TransactionManager.StartTransaction())using(var info=new PlotInfo()){
                    info.Layout=mgr.GetLayoutId(name);var layout=(Layout)tr.GetObject(info.Layout,OpenMode.ForRead);
                    var paper=(BlockTableRecord)tr.GetObject(layout.BlockTableRecordId,OpenMode.ForRead);
                    var views=new List<object>();
                    var members=layout.GetViewports().Cast<ObjectId>().ToArray();
                    if(members.Length==0)throw new InvalidDataException("Cannot identify paper viewport for "+name);
                    foreach(ObjectId id in paper){
                        if(id.ObjectClass.DxfName!="VIEWPORT")continue;
                        var vp=(Viewport)tr.GetObject(id,OpenMode.ForRead);
                        bool baseView=id==members[0]||vp.Number==1;
                        var frozen=vp.GetFrozenLayers().Cast<ObjectId>().Select(
                            layerId=>((LayerTableRecord)tr.GetObject(layerId,OpenMode.ForRead)).Name).ToArray();
                        views.Add(new { handle=vp.Handle.ToString(),number=vp.Number,paperSpace=baseView,on=vp.On,
                            frozenLayers=frozen,clip=baseView||!vp.On?null:ClipBoundary(vp,tr),nonRectClip=vp.NonRectClipOn,
                            perspective=vp.PerspectiveOn,depthClip=vp.FrontClipOn||vp.BackClipOn,
                            paper=XY(vp.CenterPoint), centre=new[]{vp.ViewCenter.X,vp.ViewCenter.Y},
                            target=XY(vp.ViewTarget), scale=vp.CustomScale, width=vp.Width,height=vp.Height,
                            twist=vp.TwistAngle, directionZ=vp.ViewDirection.GetNormal().Z });
                    }
                    viewports[name]=views;
                    using(var validator=new PlotInfoValidator()){validator.MediaMatchingPolicy=MatchingPolicy.MatchEnabled;validator.Validate(info);}
                    string path=Path.Combine(directory,"sheet-"+(i+1)+".pdf");
                    using(var engine=PlotFactory.CreatePublishEngine())using(var page=new PlotPageInfo()){
                        engine.BeginPlot(null,null);engine.BeginDocument(info,doc.Name,null,1,true,path);
                        engine.BeginPage(page,info,true,null);engine.BeginGenerateGraphics(null);engine.EndGenerateGraphics(null);engine.EndPage(null);engine.EndDocument(null);engine.EndPlot(null);
                    }
                    File.AppendAllText(Path.Combine(directory,"plots.tsv"),String.Join("\t",name,Path.GetFileName(path),layout.CanonicalMediaName,layout.CurrentStyleSheet)+"\n",System.Text.Encoding.UTF8);
                }
            }
            File.WriteAllText(Path.Combine(directory,"viewports.json"),new JavaScriptSerializer().Serialize(viewports),System.Text.Encoding.UTF8);
        }finally{mgr.CurrentLayout=original;}
    }
    [CommandMethod("PLANREVIEWDRAWING",CommandFlags.Session)]
    public static void Execute(){
        var directory=File.ReadAllText(Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location),"job.txt")).Trim();
        try{
            var manager=App.DocumentManager;var previous=manager.MdiActiveDocument;
            var fix=File.Exists(Path.Combine(directory,"repairs.tsv"));var doc=manager.Open(Path.Combine(directory,"work.dwg"),!fix);manager.MdiActiveDocument=doc;
            try{using(doc.LockDocument()){
                var json=new JavaScriptSerializer();json.MaxJsonLength=Int32.MaxValue;
                ReadModel(doc,directory,json);
                if(fix)Repair(doc,directory);
                if(File.Exists(Path.Combine(directory,"layouts.txt")))Plot(doc,directory,File.ReadAllLines(Path.Combine(directory,"layouts.txt")));
            }}finally{doc.CloseAndDiscard();manager.MdiActiveDocument=previous;}
            File.WriteAllText(Path.Combine(directory,"completed.txt"),"OK");
        }catch(System.Exception error){File.WriteAllText(Path.Combine(directory,"problem.txt"),error.ToString());}
    }
    static string[] OpeningSignature(Database db){
        using(var tx=db.TransactionManager.StartTransaction()){
            var bt=(BlockTable)tx.GetObject(db.BlockTableId,OpenMode.ForRead);
            var model=(BlockTableRecord)tx.GetObject(bt[BlockTableRecord.ModelSpace],OpenMode.ForRead);
            var result=new List<string>();
            foreach(ObjectId id in model){
                var e=(Entity)tx.GetObject(id,OpenMode.ForRead);
                if(PlanTextProperties.IsOpening(e.GetRXClass().Name)){
                    var g=Grips(e);
                    result.Add(e.GetRXClass().Name+":"+e.Handle+":"+String.Join(",",g.Cast<Point3d>().SelectMany(XY).Select(x=>x.ToString("F4",CultureInfo.InvariantCulture))));
                }
            }
            return result.OrderBy(x=>x,StringComparer.Ordinal).ToArray();
        }
    }
    static void NormalizeOpeningFontDocument(Document doc,string directory){
        using(var original=new Database(false,true)){
            original.ReadDwgFile(Path.Combine(directory,"work.dwg"),FileOpenMode.OpenForReadAndAllShare,true,"");original.CloseInput(true);
            var signature=OpeningSignature(original);
            if(signature.Length==0||!signature.SequenceEqual(OpeningSignature(doc.Database)))throw new InvalidDataException("owned drawing opening signature");
        }
        var priorLayout=LayoutManager.Current.CurrentLayout;LayoutManager.Current.CurrentLayout="Model";
        using(var tx=doc.Database.TransactionManager.StartTransaction()){
            var table=(TextStyleTable)tx.GetObject(doc.Database.TextStyleTableId,OpenMode.ForRead);
            var style=(TextStyleTableRecord)tx.GetObject(table["_TCH_WINDOW"],OpenMode.ForRead);
            if(Math.Abs(style.TextSize-PlanTextProperties.CaptionHeight)>.001)
                throw new InvalidDataException("native caption height needs correction before width");
            if(Math.Abs(style.XScale-.65)>.001){style.UpgradeOpen();style.XScale=.65;}
            tx.Commit();
        }
        try{PlanOpeningFont.Normalize(doc);}finally{LayoutManager.Current.CurrentLayout=priorLayout;}
        doc.Editor.Regen();
        doc.Database.SaveAs(Path.Combine(directory,"repaired.dwg"),DwgVersion.Current);
    }
    [CommandMethod("PLANREVIEWFONT")]
    public static void Font(){
        var directory=File.ReadAllText(Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location),"job.txt")).Trim();
        try{
            NormalizeOpeningFontDocument(App.DocumentManager.MdiActiveDocument,directory);
            File.WriteAllText(Path.Combine(directory,"completed.txt"),"OK");
        }catch(System.Exception error){File.WriteAllText(Path.Combine(directory,"problem.txt"),error.ToString());}
    }
    static void WriteAtomicText(string path,string content){
        var tmp=path+"."+Guid.NewGuid().ToString("N")+".tmp";
        File.WriteAllText(tmp,content,new System.Text.UTF8Encoding(false));
        if(File.Exists(path))File.Delete(path);
        File.Move(tmp,path);
    }
    static void WriteStepDone(string stepDir,string id,string error){
        if(string.IsNullOrEmpty(stepDir))return;
        var json=new JavaScriptSerializer();
        var payload=json.Serialize(new{id=id??"",ok=string.IsNullOrEmpty(error),error=error??""});
        WriteAtomicText(Path.Combine(stepDir,"step.done.json"),payload);
    }
    [CommandMethod("PLANREVIEWSESSION",CommandFlags.Session)]
    public static void StartSession(){
        // A trailing prompt can repeat the startup command. Keep the same
        // queue owner and any in-flight step, rather than resetting its state.
        if (_sessionTimer != null) return;
        _sessionDir=File.ReadAllText(Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location),"job.txt")).Trim();
        _sessionBusy=false;_stepId=null;_stepOp=null;_stepDir=null;_commandPreviousDoc=null;_commandWorkDoc=null;_commandError=null;
        _sessionTimer=new System.Windows.Forms.Timer();
        var bootstrap = App.DocumentManager.MdiActiveDocument;
        _sessionTimer.Interval=50;
        _sessionTimer.Tick+=(sender,args)=>{
            if(_sessionBusy)return;
            try{
                var stepFile = Path.Combine(_sessionDir, "queue", "step.json");
                if (!File.Exists(stepFile)) return;
                var mgr=App.DocumentManager;
                if(mgr==null||mgr.MdiActiveDocument==null||mgr.Count==0)return;
                var cmdActive=Convert.ToInt32(App.GetSystemVariable("CMDACTIVE"),CultureInfo.InvariantCulture);
                if(cmdActive!=0)return;
                var activeFile=Path.Combine(_sessionDir,"queue","step.active.json");
                if(File.Exists(activeFile))File.Delete(activeFile);
                File.Move(stepFile,activeFile);
                var json=new JavaScriptSerializer();
                var payload=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(activeFile,System.Text.Encoding.UTF8));
                _stepId=Convert.ToString(payload["id"],CultureInfo.InvariantCulture);
                _stepOp=Convert.ToString(payload["op"],CultureInfo.InvariantCulture);
                _stepDir=Convert.ToString(payload["dir"],CultureInfo.InvariantCulture);
                _sessionBusy=true;
                if (_stepOp == "quit")
                {
                    new OwnedSessionQuit(bootstrap, _sessionDir, _stepDir, _stepId, "completed.txt", _sessionTimer).Schedule();
                    return;
                }
                string cmd = _stepOp == "font" ? "_PLANREVIEW_FONT_BEGIN\n" : "_PLANREVIEW_DO_STEP\n";
                mgr.MdiActiveDocument.SendStringToExecute(cmd,true,false,false);
            }catch(System.Exception error){
                if(_sessionTimer!=null)_sessionTimer.Stop();
                File.WriteAllText(Path.Combine(_sessionDir,"problem.txt"),error.ToString());
                _sessionBusy=false;
            }
        };
        _sessionTimer.Start();
        OwnedSessionQuit.SignalReady(_sessionDir);
        WriteAtomicText(Path.Combine(_sessionDir,"session-ready.json"),"{\"ready\":true}");
    }
    static List<ObjectId> _flightIds;
    static void ListProperties(Document doc,ObjectId id,string target)
    {
        LogPublicCommand(target,delegate { doc.Editor.Command("_.LIST",id,""); });
    }
    static void LogPublicCommand(string target,Action command)
    {
        var oldQa=App.GetSystemVariable("QAFLAGS");
        string log=(string)App.GetSystemVariable("LOGFILENAME");
        long start=File.Exists(log)?new FileInfo(log).Length:0;
        var old=App.GetSystemVariable("LOGFILEMODE");
        App.SetSystemVariable("QAFLAGS",Convert.ToInt32(oldQa,CultureInfo.InvariantCulture)|2);
        App.SetSystemVariable("LOGFILEMODE",1);
        log=(string)App.GetSystemVariable("LOGFILENAME");if(File.Exists(log))start=new FileInfo(log).Length;else start=0;
        try{command();}
        finally{App.SetSystemVariable("LOGFILEMODE",old);App.SetSystemVariable("QAFLAGS",oldQa);}
        if(File.Exists(log))using(var f=new FileStream(log,FileMode.Open,FileAccess.Read,FileShare.ReadWrite)){
            f.Seek(Math.Min(start,f.Length),SeekOrigin.Begin);using(var reader=new StreamReader(f,System.Text.Encoding.Default,true))File.WriteAllText(target,reader.ReadToEnd());
        }
    }

    [CommandMethod("PLANREVIEW_FLIGHTS")]
    public static void FlightExec(){
        var doc=_commandWorkDoc;
        if(doc==null||_flightIds==null||_stepOp!="plot")return;
        try{
            if(doc!=App.DocumentManager.MdiActiveDocument)throw new InvalidOperationException("Unexpected flight document");
            var db=doc.Database;
            var prior=db.Luprec;
            try{
                if(!db.TileMode)db.TileMode=true;
                db.Luprec=8;
                foreach(var id in _flightIds)
                    ListProperties(doc,id,Path.Combine(_stepDir,"list-precise-"+id.Handle+".txt"));
            }finally{db.Luprec=prior;}
        }catch(System.Exception error){
            // Report a failed measurement separately from the completed model and plot.
            File.WriteAllText(Path.Combine(_stepDir,"flight-error.txt"),error.ToString());
        }finally{
            _flightIds=null;
            doc.SendStringToExecute("_PLANREVIEW_FONT_END\n",true,false,false);
        }
    }

    [CommandMethod("PLANREVIEW_DO_STEP",CommandFlags.Session)]
    public static void DoStep(){
        bool queued=false;
        try{
            var manager=App.DocumentManager;var previous=manager.MdiActiveDocument;
            var fix=_stepOp=="repair"&&File.Exists(Path.Combine(_stepDir,"repairs.tsv"));
            var doPlot=_stepOp=="plot"&&File.Exists(Path.Combine(_stepDir,"layouts.txt"));
            var flights=doPlot&&File.Exists(Path.Combine(_stepDir,"flight-list.request"))?new List<ObjectId>():null;
            var doc=manager.Open(Path.Combine(_stepDir,"work.dwg"),!fix);
            manager.MdiActiveDocument=doc;
            try{
                using(doc.LockDocument()){
                    var json=new JavaScriptSerializer();json.MaxJsonLength=Int32.MaxValue;
                    ReadModel(doc,_stepDir,json,flights);
                    if(fix)Repair(doc,_stepDir);
                    if(doPlot)Plot(doc,_stepDir,File.ReadAllLines(Path.Combine(_stepDir,"layouts.txt")));
                }
                if(flights!=null&&flights.Count!=0){
                    _commandWorkDoc=doc;_commandPreviousDoc=previous;_commandError=null;_flightIds=flights;
                    doc.SendStringToExecute("_PLANREVIEW_FLIGHTS\n",true,false,false);
                    queued=true;
                    return;
                }
            }finally{
                if(!queued){
                    _flightIds=null;_commandWorkDoc=null;_commandPreviousDoc=null;
                    doc.CloseAndDiscard();
                    if(previous!=null)manager.MdiActiveDocument=previous;
                }
            }
            WriteStepDone(_stepDir,_stepId,null);
        }catch(System.Exception error){
            WriteStepDone(_stepDir,_stepId,error.ToString());
        }finally{
            if(!queued)_sessionBusy=false;
        }
    }
    [CommandMethod("PLANREVIEW_FONT_BEGIN",CommandFlags.Session)]
    public static void FontBegin(){
        try{
            _commandError=null;
            var manager=App.DocumentManager;_commandPreviousDoc=manager.MdiActiveDocument;
            var doc=manager.Open(Path.Combine(_stepDir,"work.dwg"),false);
            _commandWorkDoc=doc;manager.MdiActiveDocument=doc;
            doc.SendStringToExecute("_PLANREVIEW_FONT_EXEC\n",true,false,false);
        }catch(System.Exception error){
            try{if(_commandWorkDoc!=null)_commandWorkDoc.CloseAndDiscard();}catch{}
            try{if(_commandPreviousDoc!=null)App.DocumentManager.MdiActiveDocument=_commandPreviousDoc;}catch{}
            _commandWorkDoc=null;_commandPreviousDoc=null;
            WriteStepDone(_stepDir,_stepId,error.ToString());
            _sessionBusy=false;
        }
    }
    [CommandMethod("PLANREVIEW_FONT_EXEC")]
    public static void FontExec(){
        try{
            NormalizeOpeningFontDocument(App.DocumentManager.MdiActiveDocument,_stepDir);
        }catch(System.Exception error){
            _commandError=error.ToString();
        }finally{
            var active=_commandWorkDoc??App.DocumentManager.MdiActiveDocument;
            if(active!=null)active.SendStringToExecute("_PLANREVIEW_FONT_END\n",true,false,false);
        }
    }
    [CommandMethod("PLANREVIEW_FONT_END",CommandFlags.Session)]
    public static void FontEnd(){
        try{
            if(_commandWorkDoc!=null)_commandWorkDoc.CloseAndDiscard();
        }catch(System.Exception error){
            if(string.IsNullOrEmpty(_commandError))_commandError=error.ToString();
        }finally{
            try{if(_commandPreviousDoc!=null)App.DocumentManager.MdiActiveDocument=_commandPreviousDoc;}catch{}
            _commandWorkDoc=null;_commandPreviousDoc=null;
            WriteStepDone(_stepDir,_stepId,_commandError);
            _commandError=null;_sessionBusy=false;
        }
    }
}

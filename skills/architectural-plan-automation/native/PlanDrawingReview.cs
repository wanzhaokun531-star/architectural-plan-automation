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
    static Document _fontPreviousDoc;
    static Document _fontWorkDoc;
    static string _fontError;

    static double[] XY(Point3d p) { return new[]{p.X,p.Y}; }
    static double[][] Bounds(Entity e) {
        var box=e.GeometricExtents; return new[]{XY(box.MinPoint),XY(box.MaxPoint)};
    }
    static Point3dCollection Grips(Entity e) {
        var g=new Point3dCollection();e.GetGripPoints(g,new IntegerCollection(),new IntegerCollection());return g;
    }
    static void Leaves(Entity e, List<object> parts, int depth,Transaction tx) {
        if(depth>8)throw new InvalidDataException("annotation nesting exceeds supported depth");
        var text=e as DBText;
        if(text!=null){
            var style=(TextStyleTableRecord)tx.GetObject(text.TextStyleId,OpenMode.ForRead);
            double[][] box;
            try{box=Bounds(text);}catch(Autodesk.AutoCAD.Runtime.Exception){return;}
            parts.Add(new{kind="text",value=text.TextString,bounds=box,height=text.Height,width=text.WidthFactor,
                rotation=text.Rotation,layer=text.Layer,style=text.TextStyleName,
                font=Path.GetFileNameWithoutExtension(style.FileName),bigfont=Path.GetFileNameWithoutExtension(style.BigFontFileName)});
            return;
        }
        var circle=e as Circle;
        if(circle!=null){parts.Add(new{kind="circle",center=XY(circle.Center),radius=circle.Radius});return;}
        var arc=e as Arc;
        if(arc!=null){parts.Add(new{kind="arc",middle=XY(arc.GetPointAtParameter((arc.StartParam+arc.EndParam)/2))});return;}
        var line=e as Line;
        if(line!=null){parts.Add(new{kind="line",a=XY(line.StartPoint),b=XY(line.EndPoint)});return;}
        var mtext=e as MText;
        if(mtext!=null){
            if(mtext.TextStyleId.IsNull)return;
            var style=(TextStyleTableRecord)tx.GetObject(mtext.TextStyleId,OpenMode.ForRead);
            double[][] box;
            try{box=Bounds(mtext);}catch(Autodesk.AutoCAD.Runtime.Exception){return;}
            parts.Add(new{kind="text",sourceKind="mtext",value=mtext.Text,bounds=box,height=mtext.TextHeight,width=1.0,
                rotation=mtext.Rotation,layer=mtext.Layer,style=mtext.TextStyleName,
                font=Path.GetFileNameWithoutExtension(style.FileName),bigfont=Path.GetFileNameWithoutExtension(style.BigFontFileName)});
            return;
        }
        if(e is Curve||e is Solid||e is Face)return;
        using(var children=new DBObjectCollection()){
            try{e.Explode(children);}catch(Autodesk.AutoCAD.Runtime.Exception){return;}
            foreach(DBObject child in children)using(child){var entity=child as Entity;if(entity!=null)Leaves(entity,parts,depth+1,tx);}
        }
    }
    static void AddOutdoorTextPart(DBText label, List<object> result) {
        var turn = Matrix3d.Rotation(label.Rotation, Vector3d.ZAxis, label.Position);
        using (var flat = (DBText)label.Clone()) {
            flat.TransformBy(turn.Inverse());
            try {
                var extent = flat.GeometricExtents;
                var a = extent.MinPoint; var b = extent.MaxPoint;
                var corners = new[] { a, new Point3d(a.X, b.Y, a.Z), b, new Point3d(b.X, a.Y, a.Z) };
                result.Add(new { kind = "text", value = label.TextString, corners = corners.Select(p => XY(p.TransformBy(turn))).ToArray() });
            } catch (Autodesk.AutoCAD.Runtime.Exception) { }
        }
    }
    static void ExtractOutdoorTdbText(Entity e, List<object> result, int depth) {
        if (e == null || depth > 4) return;
        var dt = e as DBText;
        if (dt != null) { AddOutdoorTextPart(dt, result); return; }
        using (var sub = new DBObjectCollection()) {
            try { e.Explode(sub); } catch (Autodesk.AutoCAD.Runtime.Exception) { return; }
            foreach (DBObject item in sub) using (item) {
                var ce = item as Entity;
                if (ce != null) ExtractOutdoorTdbText(ce, result, depth + 1);
            }
        }
    }
    static List<object> OutdoorParts(BlockReference insert) {
        var result = new List<object>();
        using (var children = new DBObjectCollection()) {
            try { insert.Explode(children); } catch (Autodesk.AutoCAD.Runtime.Exception) { return result; }
            foreach (DBObject child in children) using (child) {
                var frame = child as Polyline;
                var diagonal = child as Line;
                var label = child as DBText;
                if (frame != null) {
                    bool straight = Enumerable.Range(0,frame.NumberOfVertices).All(i=>Math.Abs(frame.GetBulgeAt(i))<1e-10);
                    result.Add(new {kind="frame",closed=frame.Closed && straight,points=Enumerable.Range(0,frame.NumberOfVertices).Select(i=>XY(frame.GetPoint3dAt(i))).ToArray()});
                } else if (diagonal != null) {
                    result.Add(new {kind="line",points=new[]{XY(diagonal.StartPoint),XY(diagonal.EndPoint)}});
                } else if (label != null) {
                    AddOutdoorTextPart(label, result);
                } else if (child is Entity && child.GetRXClass().Name == "TDbText") {
                    int before = result.Count;
                    ExtractOutdoorTdbText((Entity)child, result, 0);
                    if (result.Count == before) result.Add(new {kind=child.GetRXClass().Name});
                } else result.Add(new {kind=child.GetRXClass().Name});
            }
        }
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

    static void ReadModel(Document doc,string directory,JavaScriptSerializer json) {
        var db=doc.Database;
        var areas = new List<AreaText>();
        var perLayout = new Dictionary<string, HashSet<string>>();
        var paperSummary = new Dictionary<string,object>();
        using(var log=new StreamWriter(Path.Combine(directory,"model.jsonl"),false,System.Text.Encoding.UTF8))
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
                            pBlocks.Add(new{handle=pe.Handle.ToString(),blockName=pBlk.Name,titleFields=titleFields,layer=pe.Layer,bounds=pbox,childLayers=lSet.OrderBy(x=>x,StringComparer.Ordinal).ToArray(),texts=tList});
                        }else if(ptype=="TDbDrawingName"||ptype=="TDbText"||ptype=="TDbSymbMultiLeader"||ptype=="TDbSymbComposing"||ptype=="AcDbText"||ptype=="AcDbMText"||ptype=="AcDbTable"||ptype=="TDbTable"){
                            var tList=new List<string>();
                            var lSet=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                            CollectPaperDetails(pe,tList,lSet,0);
                            pTexts.Add(new{handle=pe.Handle.ToString(),type=ptype,layer=pe.Layer,bounds=pbox,texts=tList});
                        }
                    }
                    var areaTexts = new HashSet<string>();
                    perLayout.Add(layout.LayoutName, areaTexts);
                    paperSummary[layout.LayoutName]=new{blocks=pBlocks,texts=pTexts,modelAreaTexts=areaTexts};
                }
            }
            File.WriteAllText(Path.Combine(directory,"layouts.json"),json.Serialize(layouts.OrderBy(p=>p.Key).Select(p=>p.Value).ToArray()),System.Text.Encoding.UTF8);
            foreach(ObjectId id in model){
                var e=(Entity)tx.GetObject(id,OpenMode.ForRead);
                var type=e.GetRXClass().Name;var data=new Dictionary<string,object>();
                data["handle"]=e.Handle.ToString();data["type"]=type;data["layer"]=e.Layer;
                var lr=(LayerTableRecord)tx.GetObject(e.LayerId,OpenMode.ForRead);data["layerACI"]=lr.Color.ColorIndex;data["aci"]=e.ColorIndex;
                data["visibleForPlot"]=e.Visible && !lr.IsOff && !lr.IsFrozen && lr.IsPlottable;
                try{data["bounds"]=Bounds(e);}catch(Autodesk.AutoCAD.Runtime.Exception){}
                var dbText = e as DBText;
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
                if(blkRef!=null){
                    data["blockName"]=blkRef.Name;
                    data["isDynamicBlock"]=blkRef.IsDynamicBlock;
                    data["blockPosition"]=XY(blkRef.Position);
                    if(blkRef.IsDynamicBlock && !blkRef.DynamicBlockTableRecord.IsNull){
                        var definition=(BlockTableRecord)tx.GetObject(blkRef.DynamicBlockTableRecord,OpenMode.ForRead);
                        data["effectiveBlockName"]=definition.Name;
                        var values=new Dictionary<string,string>();
                        using(var properties=blkRef.DynamicBlockReferencePropertyCollection){
                            foreach(DynamicBlockReferenceProperty property in properties){
                                var value=property.Value as string;
                                if(value!=null)values[property.PropertyName]=value;
                            }
                        }
                        data["dynamicProperties"]=values;
                    }
                }
                if(type=="TDbDimension2"){
                    var widths=new List<double>();
                    var names=new List<string>();
                    var dimVals=new List<double>();
                    double dimScale=0.0;
                    bool hasDimScale=PlanTextProperties.TryGetNumber(e.AcadObject,"Scale",out dimScale);
                    bool anyFixedExt=false;
                    double fixedExtVal=0.0;
                    using(var parts=new DBObjectCollection()){
                        e.Explode(parts);
                        foreach(DBObject part in parts) using(part){
                            var dim=part as Dimension;
                            if(dim==null)continue;
                            dimVals.Add(Math.Round(dim.Measurement,2));
                            using(var definition=dim.GetDimstyleData()){
                                var style=(TextStyleTableRecord)tx.GetObject(definition.Dimtxsty,OpenMode.ForRead);
                                widths.Add(style.XScale);
                                names.Add(style.Name);
                                if(definition.DimfxlenOn){anyFixedExt=true;fixedExtVal=Math.Round(definition.Dimfxlen*definition.Dimscale,2);}
                            }
                        }
                    }
                    data["dimensionWidths"]=widths;
                    data["dimensionStyles"]=names;
                    data["dimensionValues"]=dimVals;
                    if(hasDimScale)data["dimensionScale"]=Math.Round(dimScale,2);
                    data["dimensionFixedExtOn"]=anyFixedExt;
                    data["dimensionFixedExtLen"]=fixedExtVal;
                }
                if(type=="TDbWall"||type=="TDbColumn"||type=="TDbOpening"||type=="TDbCornerWin"||type=="TDbDimension2"||type=="TDbAxisLabelSet"||type=="TDbSymbElevation"||type=="TDbSymbComposing"||type=="TDbSymbArrow"||type=="TDbSymbMultiLeader"){
                    try{data["grips"]=Grips(e).Cast<Point3d>().Select(XY).ToArray();}catch(Autodesk.AutoCAD.Runtime.Exception){}
                }
                if(type=="TDbOpening"||type=="TDbCornerWin"||type=="TDbAxisLabelSet"||type=="TDbSymbElevation"||type=="TDbSlopeRoof"||type=="TDbSymbArrow"||type=="TDbDrawingName"||type=="TDbSymbMultiLeader"||type=="TDbSymbComposing"||type=="TDbRectStair"||type=="TDbMultiStair"||type=="AcDbText"||type=="TDbText"||type=="AcDbMText"){
                    var parts=new List<object>();Leaves(e,parts,0,tx);data["parts"]=parts;
                }
                if (ShouldInspectModelBlock(blkRef, data)) {
                    var tList = new List<string>();
                    var lSet = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                    CollectPaperDetails(e, tList, lSet, 0);
                    data["blockTexts"] = tList;
                    data["blockChildLayers"] = lSet.OrderBy(x => x, StringComparer.Ordinal).ToArray();
                }
                if (e is BlockReference && (e.Layer=="A-空调设备" || e.Layer=="A-空调机位" || e.Layer=="A-空调、燃气专业设备" || e.Layer=="J-空调机位" || e.Layer=="A-空调燃气专业设备")) {
                    data["blockName"]=((BlockReference)e).Name;
                    data["acParts"]=OutdoorParts((BlockReference)e);
                }
                var pl=e as Polyline;
                if(pl!=null){data["closed"]=pl.Closed;data["vertices"]=Enumerable.Range(0,pl.NumberOfVertices).Select(j=>XY(pl.GetPoint3dAt(j))).ToArray();}
                if(e is Line){var l=(Line)e;data["vertices"]=new[]{XY(l.StartPoint),XY(l.EndPoint)};}
                log.WriteLine(json.Serialize(data));
            }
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
                }else if(r[0]=="column-axis"&&r[2]=="AcDbPolyline"){
                    var outline=(Polyline)e;
                    if(!outline.Closed||outline.NumberOfVertices!=4)throw new InvalidDataException("column outline changed");
                    var extent=outline.GeometricExtents;var lo=extent.MinPoint;var hi=extent.MaxPoint;
                    var cx=(lo.X+hi.X)/2;var cy=(lo.Y+hi.Y)/2;
                    var corners=new HashSet<int>();
                    for(int i=0;i<4;i++){
                        var v=outline.GetPoint3dAt(i);
                        if(Math.Abs(outline.GetBulgeAt(i))>1e-9||Math.Min(Math.Abs(v.X-lo.X),Math.Abs(v.X-hi.X))>.01||
                            Math.Min(Math.Abs(v.Y-lo.Y),Math.Abs(v.Y-hi.Y))>.01)throw new InvalidDataException("unsupported column outline");
                        corners.Add((v.X>cx?1:0)+(v.Y>cy?2:0));
                    }
                    if(corners.Count!=4||Math.Abs(cx-double.Parse(r[4],CultureInfo.InvariantCulture))>.01||
                        Math.Abs(cy-double.Parse(r[5],CultureInfo.InvariantCulture))>.01)throw new InvalidDataException("column centre changed");
                    if(r[3]!="0"&&r[3]!="1")throw new InvalidDataException("invalid column axis");
                    var a=r[3]=="0"?new Point3d(cx,lo.Y,lo.Z):new Point3d(lo.X,cy,lo.Z);
                    var b=r[3]=="0"?new Point3d(cx,hi.Y,lo.Z):new Point3d(hi.X,cy,lo.Z);
                    var owner=(BlockTableRecord)tx.GetObject(e.OwnerId,OpenMode.ForWrite);
                    using(var axis=new Line(a,b)){
                        axis.SetDatabaseDefaults(db);axis.Layer="A-DOTE";axis.Linetype="DOTE";axis.ColorIndex=256;
                        owner.AppendEntity(axis);tx.AddNewlyCreatedDBObject(axis,true);
                    }
                }else if(r[0]=="caption"&&r[2]=="TDbOpening"){
                    var g=Grips(e);if(g.Count<4)throw new InvalidDataException("opening has no caption grip: "+r[1]);
                    int last=g.Count-1;var k=new IntegerCollection();k.Add(last);
                    e.MoveGripPointsAt(k,new Vector3d(double.Parse(r[3],CultureInfo.InvariantCulture),double.Parse(r[4],CultureInfo.InvariantCulture),0));
                    var after=Grips(e);if(g.Count!=after.Count||Enumerable.Range(0,last).Any(j=>g[j].DistanceTo(after[j])>.01))throw new InvalidDataException("opening moved: "+r[1]);
                }else throw new InvalidDataException("unknown repair "+r[0]);
            }
            tx.Commit();
        }
        db.SaveAs(Path.Combine(directory,"repaired.dwg"),DwgVersion.Current);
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
                    foreach(ObjectId id in paper){
                        if(id.ObjectClass.DxfName!="VIEWPORT")continue;
                        var vp=(Viewport)tr.GetObject(id,OpenMode.ForRead);
                        // Number and On describe the editor viewport, including -1 for plotted layouts.
                        views.Add(new { paper=XY(vp.CenterPoint), centre=new[]{vp.ViewCenter.X,vp.ViewCenter.Y},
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
                if(e.GetRXClass().Name=="TDbOpening"){
                    var g=Grips(e);
                    result.Add(e.Handle+":"+String.Join(",",g.Cast<Point3d>().Take(3).SelectMany(XY).Select(x=>x.ToString("F4",CultureInfo.InvariantCulture))));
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
            if(Math.Abs(style.XScale-.65)>.001||Math.Abs(style.TextSize-3)>.001)throw new InvalidDataException("native base style needs correction first");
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
        _sessionDir=File.ReadAllText(Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location),"job.txt")).Trim();
        _sessionBusy=false;_stepId=null;_stepOp=null;_stepDir=null;_fontPreviousDoc=null;_fontWorkDoc=null;_fontError=null;
        if(_sessionTimer!=null){_sessionTimer.Stop();_sessionTimer.Dispose();_sessionTimer=null;}
        _sessionTimer=new System.Windows.Forms.Timer();
        _sessionTimer.Interval=50;
        _sessionTimer.Tick+=(sender,args)=>{
            if(_sessionBusy)return;
            try{
                var mgr=App.DocumentManager;
                if(mgr==null||mgr.MdiActiveDocument==null||mgr.Count==0)return;
                var cmdActive=Convert.ToInt32(App.GetSystemVariable("CMDACTIVE"),CultureInfo.InvariantCulture);
                if(cmdActive!=0)return;
                var stepFile=Path.Combine(_sessionDir,"queue","step.json");
                if(!File.Exists(stepFile))return;
                var activeFile=Path.Combine(_sessionDir,"queue","step.active.json");
                if(File.Exists(activeFile))File.Delete(activeFile);
                File.Move(stepFile,activeFile);
                var json=new JavaScriptSerializer();
                var payload=json.Deserialize<Dictionary<string,object>>(File.ReadAllText(activeFile,System.Text.Encoding.UTF8));
                _stepId=Convert.ToString(payload["id"],CultureInfo.InvariantCulture);
                _stepOp=Convert.ToString(payload["op"],CultureInfo.InvariantCulture);
                _stepDir=Convert.ToString(payload["dir"],CultureInfo.InvariantCulture);
                _sessionBusy=true;
                string cmd=_stepOp=="quit"?"_PLANREVIEW_SESSION_QUIT\n":_stepOp=="font"?"_PLANREVIEW_FONT_BEGIN\n":"_PLANREVIEW_DO_STEP\n";
                mgr.MdiActiveDocument.SendStringToExecute(cmd,true,false,false);
            }catch(System.Exception error){
                if(_sessionTimer!=null)_sessionTimer.Stop();
                File.WriteAllText(Path.Combine(_sessionDir,"problem.txt"),error.ToString());
                _sessionBusy=false;
            }
        };
        _sessionTimer.Start();
        WriteAtomicText(Path.Combine(_sessionDir,"session-ready.json"),"{\"ready\":true}");
    }
    [CommandMethod("PLANREVIEW_DO_STEP",CommandFlags.Session)]
    public static void DoStep(){
        try{
            var manager=App.DocumentManager;var previous=manager.MdiActiveDocument;
            var fix=_stepOp=="repair"&&File.Exists(Path.Combine(_stepDir,"repairs.tsv"));
            var doPlot=_stepOp=="plot"&&File.Exists(Path.Combine(_stepDir,"layouts.txt"));
            var doc=manager.Open(Path.Combine(_stepDir,"work.dwg"),!fix);
            manager.MdiActiveDocument=doc;
            try{
                using(doc.LockDocument()){
                    var json=new JavaScriptSerializer();json.MaxJsonLength=Int32.MaxValue;
                    ReadModel(doc,_stepDir,json);
                    if(fix)Repair(doc,_stepDir);
                    if(doPlot)Plot(doc,_stepDir,File.ReadAllLines(Path.Combine(_stepDir,"layouts.txt")));
                }
            }finally{
                doc.CloseAndDiscard();
                if(previous!=null)manager.MdiActiveDocument=previous;
            }
            WriteStepDone(_stepDir,_stepId,null);
        }catch(System.Exception error){
            WriteStepDone(_stepDir,_stepId,error.ToString());
        }finally{
            _sessionBusy=false;
        }
    }
    [CommandMethod("PLANREVIEW_FONT_BEGIN",CommandFlags.Session)]
    public static void FontBegin(){
        try{
            _fontError=null;
            var manager=App.DocumentManager;_fontPreviousDoc=manager.MdiActiveDocument;
            var doc=manager.Open(Path.Combine(_stepDir,"work.dwg"),false);
            _fontWorkDoc=doc;manager.MdiActiveDocument=doc;
            doc.SendStringToExecute("_PLANREVIEW_FONT_EXEC\n",true,false,false);
        }catch(System.Exception error){
            try{if(_fontWorkDoc!=null)_fontWorkDoc.CloseAndDiscard();}catch{}
            try{if(_fontPreviousDoc!=null)App.DocumentManager.MdiActiveDocument=_fontPreviousDoc;}catch{}
            _fontWorkDoc=null;_fontPreviousDoc=null;
            WriteStepDone(_stepDir,_stepId,error.ToString());
            _sessionBusy=false;
        }
    }
    [CommandMethod("PLANREVIEW_FONT_EXEC")]
    public static void FontExec(){
        try{
            NormalizeOpeningFontDocument(App.DocumentManager.MdiActiveDocument,_stepDir);
        }catch(System.Exception error){
            _fontError=error.ToString();
        }finally{
            var active=_fontWorkDoc??App.DocumentManager.MdiActiveDocument;
            if(active!=null)active.SendStringToExecute("_PLANREVIEW_FONT_END\n",true,false,false);
        }
    }
    [CommandMethod("PLANREVIEW_FONT_END",CommandFlags.Session)]
    public static void FontEnd(){
        try{
            if(_fontWorkDoc!=null)_fontWorkDoc.CloseAndDiscard();
        }catch(System.Exception error){
            if(string.IsNullOrEmpty(_fontError))_fontError=error.ToString();
        }finally{
            try{if(_fontPreviousDoc!=null)App.DocumentManager.MdiActiveDocument=_fontPreviousDoc;}catch{}
            _fontWorkDoc=null;_fontPreviousDoc=null;
            WriteStepDone(_stepDir,_stepId,_fontError);
            _fontError=null;_sessionBusy=false;
        }
    }
    [CommandMethod("PLANREVIEW_SESSION_QUIT",CommandFlags.Session)]
    public static void SessionQuit(){
        try{
            if(_sessionTimer!=null){_sessionTimer.Stop();_sessionTimer.Dispose();_sessionTimer=null;}
            WriteStepDone(_stepDir,_stepId,null);
            WriteAtomicText(Path.Combine(_sessionDir,"completed.txt"),"OK");
            var doc=App.DocumentManager.MdiActiveDocument;
            if(doc!=null)doc.SendStringToExecute("_.QUIT\n_Y\n",true,false,false);
        }catch(System.Exception error){
            File.WriteAllText(Path.Combine(_sessionDir,"problem.txt"),error.ToString());
        }finally{
            _sessionBusy=false;
        }
    }
}

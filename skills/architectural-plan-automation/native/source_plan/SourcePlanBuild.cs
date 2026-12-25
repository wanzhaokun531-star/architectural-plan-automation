using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using Autodesk.AutoCAD.Runtime;
using Autodesk.AutoCAD.Geometry;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Colors;
using Autodesk.AutoCAD.PlottingServices;
using App=Autodesk.AutoCAD.ApplicationServices.Core.Application;

public class LayerSpec {public string name{get;set;} public int aci{get;set;} public int weight{get;set;}}
public class Item {public double[][] endTrim{get;set;}public string h{get;set;}public string layer{get;set;}public string type{get;set;}}
public class Axis {public double[] foldAt{get;set;}public string key{get;set;}public string number{get;set;}public string donor{get;set;}public double[] anchor{get;set;}public double[] centre{get;set;}}
public class Chain {public bool clearWitnessRow{get;set;}public bool fromSegmentCenter{get;set;}public double[] textNormalMM{get;set;}public double[] textAlongMM{get;set;}public int[] oppositeText{get;set;}public string key{get;set;}public string role{get;set;}public double[][] points{get;set;}public double offset{get;set;}public double scale{get;set;}public double fixedExtLen{get;set;}public double? visibleExtensionStartMM{get;set;}}
public class Segment {public double[] a{get;set;}public double[] b{get;set;}}
public class ModelLabel {public string value{get;set;}public double[] p{get;set;}public double height{get;set;}public string layer{get;set;}}
public class Room {public double[] indexAt{get;set;}public string hatchGap{get;set;}public string targetLayer{get;set;}public double rotation{get;set;}public string h{get;set;}public string name{get;set;}public double[] center{get;set;}}
public class Datum {
    public double[] point { get; set; }
    public string value { get; set; }
    public double textOffsetX { get; set; }
    public double textOffsetY { get; set; }
    public double[] priorTextGrip { get; set; }
}
public class FloorWalls {public double height{get;set;}public string[] handles{get;set;}}
public class Inset {public string[] handles{get;set;}public string prefix{get;set;}public double[] center{get;set;}public string[] notes{get;set;}}
public class ExtraView {public double[] center{get;set;}public double[] paper{get;set;}public double width{get;set;}public double height{get;set;}}
public class MovedLabel {public string h{get;set;}public double[] lowerLeft{get;set;}public double rotation{get;set;}}
public class SourceLeader {public string h{get;set;}public double[][] points{get;set;}}
public class Panel {public ExtraView[] sourceNoteViews{get;set;} public ExtraView notesView{get;set;}public double paperX{get;set;}public double paperY{get;set;}public bool separateMirrors{get;set;}public Inset detail{get;set;}public string name{get;set;}public string title{get;set;}public string level{get;set;}public string code{get;set;}public double[] center{get;set;}public double width{get;set;}public double height{get;set;}}
public class StairJob {
    public string handle{get;set;} public string floor{get;set;} public string hand{get;set;}
    public double rise{get;set;} public int first{get;set;} public int second{get;set;}
    public double going{get;set;} public double well{get;set;} public double flight{get;set;}
    public double landing{get;set;}
    public double[][] stairTarget{get;set;}
    public bool accessNorth{get;set;}
}
public class ReferenceGroupMove {public bool quarterTurn{get;set;}public string[] handles{get;set;} public string layer{get;set;} public double[] displacement{get;set;}}
public class OpeningMove {public bool reverseHinge{get;set;} public bool mirrorAcrossWall{get;set;} public string handle{get;set;} public double[] delta{get;set;}}
public class OpeningUpdate {public string handle{get;set;} public double? width{get;set;} public double? width1{get;set;} public double? width2{get;set;} public double? dist1{get;set;} public double? dist2{get;set;} public double? height{get;set;} public double? winSill{get;set;} public double? doorSill{get;set;} public string anchor{get;set;} public string hostWallHandle{get;set;} public double? minJambMM{get;set;}}
public class OpeningAdd {public string id{get;set;} public string donorHandle{get;set;} public double[] point{get;set;} public double? rotationDeg{get;set;} public double? width{get;set;} public double? height{get;set;} public double? winSill{get;set;} public double? doorSill{get;set;} public string label{get;set;} public string hostWallHandle{get;set;} public double? minJambMM{get;set;}}
public class PaperNoteAddition {public string layout{get;set;} public string[] lines{get;set;} public double[] position{get;set;}}
public class Job {
    public string[] plainNotes {get;set;}
    public FurnitureSet[] furnitureSets {get;set;}
    public FlightInsertion[] nativeFlights{get;set;}
    public Room[] nativeLabels{get;set;}
    public bool verifySharedNodes{get;set;}
    public CoincidentPair[] coincidentLines{get;set;}
    public SourceChange[] sourceChanges{get;set;}
    public string rootSourceSHA256{get;set;}
    public ShortValuePlacement[] shortValuePlacements { get; set; }
    public DimensionChainLayout[] dimensionChainLayouts { get; set; }
    public double plotScale {get;set;}
    public bool acOnly {get;set;}
    public OutdoorSymbol[] acBlocks {get;set;}
    public PaperNoteAddition[] paperNoteAdditions{get;set;}
    public ReferenceGroupMove[] referenceGroupMoves{get;set;}
    public string[] openingDeletes{get;set;}
    public OpeningAdd[] openingAdds{get;set;}
    public OpeningUpdate[] openingUpdates{get;set;}
    public OpeningMove[] openingMoves{get;set;}
    public MovedLabel[] movedLabels{get;set;}public SourceLeader[] leaders{get;set;}
    public string project {get;set;} public string sourceSHA256{get;set;}public Axis[] axes{get;set;}public Chain[] dimensions{get;set;}
    public Segment[] lines{get;set;}public double[][][] arrows{get;set;}public double[][] frames{get;set;}public ModelLabel[] texts{get;set;}
    public Dictionary<string,string> donors{get;set;}public LayerSpec[] layerSpecs{get;set;}public Item[] layers{get;set;}public Item[] retire{get;set;}
    public Caption[] captions{get;set;}public Room[] rooms{get;set;}public Datum[] datums{get;set;}public Panel[] panels{get;set;}public FloorWalls[] walls{get;set;}public StairJob[] stairJobs{get;set;}
    public PlanStroke[] architecturalLines{get;set;}public PageDetails[] pageDetails{get;set;}public NativeStairInput[] multiFlights{get;set;}
    public ColumnReplacement[] columnReplacements{get;set;}
    public string[] excludedWalls{get;set;}public bool verifyAllWalls{get;set;}
    public string constructionTemplateDwg{get;set;}
    public DepthTemplateClone[] templateClones{get;set;}
    public DepthHoleSpec[] kitchenBathHoles{get;set;}
    public DepthWaterHeaterSpec[] waterHeaters{get;set;}
    public DepthSlopeArrowSpec[] slopeArrows{get;set;}
    public DepthRainwaterPipeSpec[] rainwaterPipes{get;set;}
    public DepthPaperSheetSpec[] depthPaperSheets{get;set;}
}
public partial class SourcePlan{
    static void Word(Document doc,string stage){File.AppendAllText(Path.Combine(Folder(),"stage.log"),stage+Environment.NewLine);}
    static ObjectId Append(Database db, Transaction tx, Entity e){
        var space=(BlockTableRecord)tx.GetObject(Model(db),OpenMode.ForWrite);var id=space.AppendEntity(e);tx.AddNewlyCreatedDBObject(e,true);return id;
    }
    static HashSet<ObjectId> Whole(Database db){
        using(var tx=db.TransactionManager.StartTransaction())return new HashSet<ObjectId>(((BlockTableRecord)tx.GetObject(Model(db),OpenMode.ForRead)).Cast<ObjectId>());
    }
    static ObjectId Clone(Database target,Database source,ObjectId id){
        using(var mapping=new IdMapping()){
            source.WblockCloneObjects(new ObjectIdCollection(new[]{id}),Model(target),mapping,DuplicateRecordCloning.Replace,false);
            return mapping[id].Value;
        }
    }
    static void Grip(Entity e,int i,Point3d point){
        var delta=point-Gr(e)[i];if(delta.Length<=.00001)return;
        var ids=new IntegerCollection();ids.Add(i);e.MoveGripPointsAt(ids,delta);
    }
    static void SetUp(Database db,Job job,string seedStyle){
        using(var tx=db.TransactionManager.StartTransaction()){
            var linetypes=(LinetypeTable)tx.GetObject(db.LinetypeTableId,OpenMode.ForRead);
            if(!job.acOnly){
                foreach(string l in new[]{"DASHED","DOTE"}) if(!linetypes.Has(l)){
                    string file=Path.Combine(Folder(),"ACAD.LIN");
                    if(File.ReadAllText(file).IndexOf("*"+l+",",StringComparison.OrdinalIgnoreCase)>=0)db.LoadLineTypeFile(l,file);
                    else if(l=="DOTE"){
                        var rec=new LinetypeTableRecord();rec.Name=l;rec.AsciiDescription="Axis";rec.NumDashes=4;rec.PatternLength=24;
                        rec.SetDashLengthAt(0,16);rec.SetDashLengthAt(1,-3);rec.SetDashLengthAt(2,2);rec.SetDashLengthAt(3,-3);
                        linetypes.UpgradeOpen();linetypes.Add(rec);tx.AddNewlyCreatedDBObject(rec,true);
                    }
                }
            }
            var table=(LayerTable)tx.GetObject(db.LayerTableId,OpenMode.ForRead);
            if(!job.acOnly && table.Has("WINDOW_TEXT")&&!table.Has("A-WINDOW-TEXT"))((LayerTableRecord)tx.GetObject(table["WINDOW_TEXT"],OpenMode.ForWrite)).Name="A-WINDOW-TEXT";
            foreach(var s in job.layerSpecs){
                LayerTableRecord layer;
                if(table.Has(s.name))layer=(LayerTableRecord)tx.GetObject(table[s.name],OpenMode.ForWrite);
                else{if(!table.IsWriteEnabled)table.UpgradeOpen();layer=new LayerTableRecord();layer.Name=s.name;table.Add(layer);tx.AddNewlyCreatedDBObject(layer,true);}
                layer.Color=Color.FromColorIndex(ColorMethod.ByAci,(short)s.aci);
                if(Enum.IsDefined(typeof(LineWeight),s.weight))layer.LineWeight=(LineWeight)s.weight;
                layer.IsOff=false;
                layer.IsFrozen=false;
                layer.IsPlottable=(s.name!="参考-原图框" && s.name!="Defpoints");
                if(s.name=="Defpoints" && linetypes.Has("DASHED"))layer.LinetypeObjectId=linetypes["DASHED"];
                if(s.name=="A-DOTE" && linetypes.Has("DOTE"))layer.LinetypeObjectId=linetypes["DOTE"];
            }
            var styles=(TextStyleTable)tx.GetObject(db.TextStyleTableId,OpenMode.ForRead);
            if(job.acOnly){
                if(!styles.Has("FY_HZ")){
                    if(!styles.IsWriteEnabled)styles.UpgradeOpen();
                    var t=new TextStyleTableRecord();t.Name="FY_HZ";styles.Add(t);tx.AddNewlyCreatedDBObject(t,true);
                    t.FileName="tssdeng.shx";t.BigFontFileName="hztxt.shx";t.XScale=.7;t.TextSize=0;
                }
                tx.Commit();
                return;
            }
            foreach(var n in new[]{"FY_HZ","_TCH_DIM","_TCH_WINDOW"}){
                TextStyleTableRecord t;
                if(styles.Has(n))t=(TextStyleTableRecord)tx.GetObject(styles[n],OpenMode.ForWrite);
                else{if(!styles.IsWriteEnabled)styles.UpgradeOpen();t=new TextStyleTableRecord();t.Name=n;styles.Add(t);tx.AddNewlyCreatedDBObject(t,true);}
                t.FileName=n=="FY_HZ"?"tssdeng.shx":"simplex.shx";t.BigFontFileName=n=="FY_HZ"?"hztxt.shx":"gbcbig.shx";
                t.XScale=n=="_TCH_WINDOW"?.65:n=="_TCH_DIM"?PlanTextProperties.DimensionWidth:.7;t.TextSize=n=="_TCH_WINDOW"?PlanTextProperties.CaptionHeight:0;
            }
            TextStyleTableRecord title;
            if(styles.Has("FY_FS"))title=(TextStyleTableRecord)tx.GetObject(styles["FY_FS"],OpenMode.ForWrite);
            else{if(!styles.IsWriteEnabled)styles.UpgradeOpen();title=new TextStyleTableRecord();title.Name="FY_FS";styles.Add(title);tx.AddNewlyCreatedDBObject(title,true);}
            title.Font=new Autodesk.AutoCAD.GraphicsInterface.FontDescriptor("新宋体",false,false,134,0);
            title.XScale=.7;title.TextSize=0;
            var dims=(DimStyleTable)tx.GetObject(db.DimStyleTableId,OpenMode.ForRead);
            foreach(ObjectId id in dims){
                var dim=(DimStyleTableRecord)tx.GetObject(id,OpenMode.ForRead);
                if(seedStyle == null || !InStyleFamily(dim.Name,seedStyle))continue;
                double dsScale=dim.Name==seedStyle?1.0:ParseDimStyleScale(dim.Name,100.0);
                dim.UpgradeOpen();dim.Dimtxsty=styles["_TCH_DIM"];dim.Dimtxt=(2.8*dsScale)/Math.Max(1,dim.Dimscale);dim.Dimtmove=2;
            }
            foreach(var item in job.layers){
                var e=Ent(tx,Id(db,item.h),true);
                if(item.layer=="参考-旧图签附注"){
                    var cls=e.GetRXClass().Name;
                    if(cls!="AcDbText" && cls!="TDbText" && cls!="AcDbBlockReference")
                        throw new InvalidDataException("Invalid legacy sheet item "+item.h);
                    e.Layer=item.layer;
                    continue;
                }
                e.Layer=item.layer;
                e.ColorIndex=256;
                if(item.endTrim!=null){
                    var outline=e as Polyline;
                    var pts=item.endTrim;
                    if(item.layer!="A-家具"||outline==null||!outline.Closed||outline.NumberOfVertices!=4||pts.Length!=4)
                        throw new InvalidDataException("Expected registered furniture outline");
                    for(int t=0;t<4;t++){
                        if(outline.GetBulgeAt(t)!=0)throw new InvalidDataException("Nonlinear outline");
                        outline.SetPointAt(t,new Point2d(pts[t][0],pts[t][1]));
                    }
                }
                var text=e as DBText;
                if(text!=null && item.layer!="参考-原图框"){
                    text.TextStyleId=styles["FY_HZ"];
                    text.Height=400;
                    text.WidthFactor=.7;
                    text.AdjustAlignment(db);
                }
            }
            // Keep the handle, content and attachment of simple, registered notes.
            foreach(var h in job.plainNotes??new string[0]){
                var mt=Ent(tx,Id(db,h),true) as MText;
                if(mt==null||mt.Layer!="PUB_TEXT"||mt.Contents.Contains("%<")||mt.Text.Contains("\n")||mt.Text.Length>12)
                    throw new InvalidDataException("原注包含字段或多行 "+h);
                string value=mt.Text;
                if(value.IndexOfAny(new[]{'\\','{','}'})>=0)throw new InvalidDataException("原注转义符 "+h);
                mt.TextStyleId=styles["FY_HZ"];
                mt.TextHeight=400;
                mt.Contents=value;
                if(mt.Text!=value)throw new InvalidDataException("原注内容变化 "+h);
            }
            foreach(var instruction in job.movedLabels??new MovedLabel[0]){
                var text=(DBText)Ent(tx,Id(db,instruction.h),true);
                if(instruction.rotation!=0)text.TransformBy(Matrix3d.Rotation(instruction.rotation,Vector3d.ZAxis,text.Position));
                var corner=text.GeometricExtents.MinPoint;
                text.TransformBy(Matrix3d.Displacement(Pt(instruction.lowerLeft)-new Point3d(corner.X,corner.Y,0)));
            }
            foreach(var instruction in job.leaders??new SourceLeader[0]){
                var line=(Polyline)Ent(tx,Id(db,instruction.h),true);
                if(line.NumberOfVertices!=instruction.points.Length)throw new InvalidDataException("Source leader geometry "+instruction.h);
                for(int i=0;i<line.NumberOfVertices;i++)line.SetPointAt(i,new Point2d(instruction.points[i][0],instruction.points[i][1]));
            }
            tx.Commit();
        }
    }
    static double ComputeAdaptiveLinetypeScale(Database db, Transaction tx, string layerName, double entityLengthMM, double targetPaperCycleMM, double plotScale){
        double effScale=plotScale>0?plotScale:100.0;
        var layers=(LayerTable)tx.GetObject(db.LayerTableId,OpenMode.ForRead);
        if(!layers.Has(layerName))return Math.Round(targetPaperCycleMM,4);
        var ltr=(LayerTableRecord)tx.GetObject(layers[layerName],OpenMode.ForRead);
        if(ltr.LinetypeObjectId.IsNull)return 1.0;
        var ltRec=tx.GetObject(ltr.LinetypeObjectId,OpenMode.ForRead) as LinetypeTableRecord;
        double patLen=ltRec!=null?ltRec.PatternLength:0.0;
        if(patLen<=1e-6)return 1.0;
        double targetModelCycle=targetPaperCycleMM*effScale;
        if(entityLengthMM>1e-3 && entityLengthMM<targetModelCycle*2.2)
            targetModelCycle=Math.Max(400.0,entityLengthMM/2.5);
        double dbLt=Math.Max(db.Ltscale,1e-6);
        return Math.Max(0.1,Math.Round(targetModelCycle/(patLen*dbLt),4));
    }
    static void AddLines(Database db,Job job){
        using(var tx=db.TransactionManager.StartTransaction()){
            foreach(var c in job.lines){var e=new Line(Pt(c.a),Pt(c.b));e.Layer="A-DOTE";e.Linetype="ByLayer";e.ColorIndex=256;e.LinetypeScale=1.0;Append(db,tx,e);}
            foreach(var f in job.frames){
                var p=new Polyline();foreach(var v in new[]{new Point2d(f[0],f[1]),new Point2d(f[2],f[1]),new Point2d(f[2],f[3]),new Point2d(f[0],f[3])})p.AddVertexAt(p.NumberOfVertices,v,0,0,0);
                p.Closed=true;p.Layer="Defpoints";p.ColorIndex=256;p.LinetypeScale=1.0;Append(db,tx,p);
            }
            foreach(var a in job.arrows){
                var p=new Polyline();foreach(var point in a)p.AddVertexAt(p.NumberOfVertices,new Point2d(point[0],point[1]),0,0,0);p.Layer="DIM_SYMB";Append(db,tx,p);
            }
            var styles=(TextStyleTable)tx.GetObject(db.TextStyleTableId,OpenMode.ForRead);
            foreach(var text in job.texts){
                var e=new DBText();e.SetDatabaseDefaults(db);e.TextStyleId=styles["FY_HZ"];e.Height=text.height;e.WidthFactor=.7;e.TextString=text.value;e.Position=Pt(text.p);e.Layer=text.layer;Append(db,tx,e);
            }
            tx.Commit();
        }
    }
    static void RoomGlyphs(Entity e,int depth,List<string> words,List<double> heights,ObjectId style){
        var single=e as DBText;
        if(single!=null){words.Add(single.TextString);if(single.TextStyleId!=style)throw new InvalidDataException("room glyph style "+single.TextStyleName);heights.Add(single.Height);return;}
        var multi=e as MText;
        if(multi!=null){words.Add(multi.Text);if(multi.TextStyleId!=style)throw new InvalidDataException("room text style");heights.Add(multi.TextHeight);return;}
        if(depth>5 || e is Curve || e is Hatch || e is Solid || e is Face)return;
        using(var children=new DBObjectCollection()){
            e.Explode(children);
            foreach(DBObject ob in children)using(ob){if(ob is Entity)RoomGlyphs((Entity)ob,depth+1,words,heights,style);}
        }
    }
    // An old text cutout may be much smaller than the replacement label.
    // Never rebuild the outside loop, including door arcs and re-entrant corners.
    static void RoomIsland(Database db,Transaction tx,Room room,Entity label,ObjectId original){
        if(String.IsNullOrEmpty(room.hatchGap) || original.IsNull || room.indexAt!=null)return;
        var hatch=Ent(tx,Id(db,room.hatchGap),false) as Hatch;
        if(hatch==null || hatch.OwnerId!=Model(db) || hatch.Layer!="A-PUB-HATCH" ||
           hatch.NumberOfLoops<1 || hatch.NumberOfLoops>2 || hatch.Associative || hatch.IsSolidFill ||
           hatch.IsGradient || hatch.HatchStyle==HatchStyle.Ignore ||
           !hatch.Normal.IsEqualTo(Vector3d.ZAxis) || Math.Abs(hatch.Elevation)>.01)return;
        var flags=HatchLoopTypes.Textbox|HatchLoopTypes.Outermost;
        if(hatch.NumberOfLoops==2){
            flags=hatch.LoopTypeAt(1);
            if((flags & HatchLoopTypes.Textbox)==0)return;
            var old=hatch.GetLoopAt(1);
            if(old.IsPolyline || old.Curves.Count!=4)return;
            var source=Ent(tx,original,false).GeometricExtents;
            foreach(Curve2d c in old.Curves){
                var edge=c as LineSegment2d;
                if(edge==null || Math.Min(Math.Abs(edge.Direction.X),Math.Abs(edge.Direction.Y))>.001)return;
                var p=edge.StartPoint;
                if(p.X<source.MinPoint.X-100 || p.X>source.MaxPoint.X+100 ||
                   p.Y<source.MinPoint.Y-100 || p.Y>source.MaxPoint.Y+100)return;
            }
        }
        var ext=label.GeometricExtents;
        var half=(ext.MaxPoint-ext.MinPoint)*.5+new Vector3d(100,100,0);
        var a=Pt(room.center)-half;var b=Pt(room.center)+half;
        var outer=hatch.GetLoopAt(0);
        if(!outer.IsPolyline)return;
        var poly=outer.Polyline;
        bool inside=false;
        for(int i=0;i<poly.Count;i++){
            var v=poly[i];var p=v.Vertex;var q=poly[(i+1)%poly.Count].Vertex;
            if(Math.Abs(v.Bulge)>1)return;
            double margin=.1+.5*Math.Abs(v.Bulge)*p.GetDistanceTo(q);
            if(Math.Max(p.X,q.X)+margin>=a.X && Math.Min(p.X,q.X)-margin<=b.X &&
               Math.Max(p.Y,q.Y)+margin>=a.Y && Math.Min(p.Y,q.Y)-margin<=b.Y)return;
            if((p.Y>a.Y)!=(q.Y>a.Y) && p.X+(q.X-p.X)*(a.Y-p.Y)/(q.Y-p.Y)>a.X)inside=!inside;
        }
        if(!inside)return;
        var pts=new[]{new Point2d(a.X,b.Y),new Point2d(b.X,b.Y),new Point2d(b.X,a.Y),new Point2d(a.X,a.Y)};
        var edges=new Curve2dCollection();
        using(var sub=db.TransactionManager.StartTransaction()){
            try{
                for(int i=0;i<4;i++)edges.Add(new LineSegment2d(pts[i],pts[(i+1)%4]));
                var h=(Hatch)sub.GetObject(hatch.ObjectId,OpenMode.ForWrite);
                if(h.NumberOfLoops==2)h.RemoveLoopAt(1);
                h.AppendLoop(flags,edges,new IntegerCollection(new[]{1,1,1,1}));
                h.EvaluateHatch(true);
                h.RecordGraphicsModified(true);
                sub.Commit();
            }catch(Autodesk.AutoCAD.Runtime.Exception){sub.Abort();}
            finally{foreach(Curve2d edge in edges)edge.Dispose();}
        }
    }
    // Reuse only verified, ungrouped and unrotated labels within one drawing.
    static void Rooms(Document doc,Job job){
        var prototypes=new Dictionary<Tuple<string,string>,ObjectId>();
        var db=doc.Database;
        foreach(var room in job.rooms.Concat(job.nativeLabels??new Room[0])){
            var extra=job.nativeLabels!=null && job.nativeLabels.Contains(room);
            var target=extra ? room.targetLayer : "A-房间名称";
            if(target!="A-房间名称" && target!="PUB_TEXT" && target!="DIM_SYMB")throw new InvalidDataException("文字用途不明");
            var id=extra && String.IsNullOrEmpty(room.h)?ObjectId.Null:Id(db,room.h);
            ObjectId style,seed=ObjectId.Null,labelId;
            string suffix=null;
            if(room.indexAt!=null){
                var m=System.Text.RegularExpressions.Regex.Match(room.name,@"^(.+?)(\([0-9]\))$");
                if(extra || !m.Success || Pt(room.indexAt).DistanceTo(Pt(room.center))>900)
                    throw new InvalidDataException("Invalid room suffix");
                suffix=m.Groups[2].Value;
            }
            var text=suffix==null ? room.name : room.name.Substring(0,room.name.Length-suffix.Length);
            var key=Tuple.Create(target,text);
            bool reuse=prototypes.TryGetValue(key,out labelId);
            using(var tx=db.TransactionManager.StartTransaction()){
                if(!id.IsNull){
                    var original=Ent(tx,id,false);
                    if(extra){
                        string value=original is MText?((MText)original).Text:original is DBText?((DBText)original).TextString:null;
                        if(value==null || value.Trim()!=room.name.Trim() || original.Layer!=target)throw new InvalidDataException("源文字变更 "+room.h);
                    }else VerifyRoomSource(original,room.name,room.h);
                }
                style=((TextStyleTable)tx.GetObject(db.TextStyleTableId,OpenMode.ForRead))["FY_HZ"];
                if(reuse){
                    labelId=Append(db,tx,(Entity)Ent(tx,labelId,false).Clone());
                }else{
                    var note=new DBText();note.SetDatabaseDefaults(db);note.TextStyleId=style;note.Height=400;
                    note.WidthFactor=.7;note.TextString=text;note.Layer=target;note.Position=Pt(room.center);
                    seed=Append(db,tx,note);
                }
                tx.Commit();
            }
            if(!reuse){
                var before=Whole(db);var oldStyle=db.Textstyle;db.Textstyle=style;
                try{using(var sel=SelectionSet.FromObjectIds(new[]{seed})){doc.Editor.Command("TTextConv",sel,"");}}finally{db.Textstyle=oldStyle;}
                var native=Whole(db).Except(before).Where(o=>o.ObjectClass.Name=="TDbText").ToArray();
                if(native.Length!=1)throw new InvalidDataException("Native room conversion "+room.h);
                labelId=native[0];
            }
            using(var tx=db.TransactionManager.StartTransaction()){
                var label=Ent(tx,labelId,true);
                var words=new List<string>();var heights=new List<double>();
                RoomGlyphs(label,0,words,heights,style);
                if(heights.Count==0 || String.Concat(words).Replace(" ","")!=text.Replace(" ",""))
                    throw new InvalidDataException("Room glyphs "+room.h+" "+String.Join("|",words));
                double height=heights[0];if(heights.Any(h=>Math.Abs(h-height)>.02))throw new InvalidDataException("Room glyph sizes "+room.h);
                if(Math.Abs(height-400)>.0001)label.TransformBy(Matrix3d.Scaling(400/height,Pt(room.center)));
                label.Layer=target;label.ColorIndex=256;
                if(room.rotation!=0)label.TransformBy(Matrix3d.Rotation(room.rotation,Vector3d.ZAxis,Pt(room.center)));
                var ext=label.GeometricExtents;var mid=ext.MinPoint+(ext.MaxPoint-ext.MinPoint)*.5;
                label.TransformBy(Matrix3d.Displacement(Pt(room.center)-mid));
                if(!extra)RoomIsland(db,tx,room,label,id);
                if(!id.IsNull)Ent(tx,id,true).Erase();
                if(!seed.IsNull && !seed.IsErased)Ent(tx,seed,true).Erase();
                tx.Commit();
            }
            if(!reuse && suffix==null && room.rotation==0)prototypes.Add(key,labelId);
            if(suffix!=null){
                var prior=Whole(db);
                Rooms(doc,new Job{rooms=new Room[0],nativeLabels=new[]{new Room{name=suffix,center=room.indexAt,targetLayer=target}}});
                using(var tx=db.TransactionManager.StartTransaction()){
                    var first=labelId;
                    var second=Whole(db).Except(prior).Single(o=>Ent(tx,o,false).GetRXClass().Name=="TDbText");
                    var groups=(DBDictionary)tx.GetObject(db.GroupDictionaryId,OpenMode.ForWrite);
                    var group=new Group(room.name,true);
                    groups.SetAt("*",group);tx.AddNewlyCreatedDBObject(group,true);
                    group.Append(first);group.Append(second);tx.Commit();
                }
            }
        }
    }
    static ObjectId Mark(Database db,Document doc,Datum datum){
        using(var lib=new Database(false,true)){
            var file=Path.Combine(Folder(),"floor-three-zero.dwg");
            lib.ReadDwgFile(file,FileOpenMode.OpenForReadAndAllShare,true,"");lib.CloseInput(true);
            ObjectId seed=ObjectId.Null;
            using(var tx=lib.TransactionManager.StartTransaction())foreach(ObjectId id in (BlockTableRecord)tx.GetObject(Model(lib),OpenMode.ForRead)){
                if(Ent(tx,id,false).GetRXClass().Name=="TDbSymbElevation"){seed=id;break;}
            }
            if(seed.IsNull)throw new InvalidDataException("Missing elevation template");
            // Keep the editing point away from source geometry until the business value reads back.
            var copy=Clone(db,lib,seed);
            using(var tx=db.TransactionManager.StartTransaction()){var e=Ent(tx,copy,true);e.TransformBy(Matrix3d.Displacement(new Point3d(1000,1000,0)-Gr(e)[0]));e.Layer="DIM_ELEV";tx.Commit();}
            if(datum.value!="±0.000"){
                using(var view=doc.Editor.GetCurrentView()){view.CenterPoint=new Point2d(1500,1000);view.Height=5000;view.Width=7000;doc.Editor.SetCurrentView(view);}
                doc.Editor.Regen();doc.Editor.Command("SOURCEPLANLEVEL",copy.Handle.ToString(),double.Parse(datum.value,System.Globalization.CultureInfo.InvariantCulture));
                var actual=PlanFloorElevation.Text(db,copy);
                if(Math.Abs(double.Parse(actual.Replace("±","+"),System.Globalization.CultureInfo.InvariantCulture)-double.Parse(datum.value,System.Globalization.CultureInfo.InvariantCulture))>.0001)throw new InvalidDataException("Native elevation value "+actual);
            }
            var printedValue = datum.textOffsetX == 0 && datum.textOffsetY == 0 ? null : PlanFloorElevation.Text(db, copy);
            using(var tx=db.TransactionManager.StartTransaction()){
                var e=Ent(tx,copy,true);
                e.TransformBy(Matrix3d.Displacement(Pt(datum.point)-Gr(e)[0]));
                if (datum.textOffsetX != 0 || datum.textOffsetY != 0)
                    OffsetElevationText(e, printedValue, Pt(datum.point), datum.textOffsetX,
                                        datum.priorTextGrip, datum.textOffsetY);
                tx.Commit();
            }
            return copy;
        }
    }
    static void Sheet(Document doc,Job job,Panel panel,Dictionary<string,string> made){
        var db=doc.Database;var lm=LayoutManager.Current;var id=lm.CreateLayout(panel.name);lm.CurrentLayout=panel.name;
        using(var tx=db.TransactionManager.StartTransaction()){
            var layout=(Layout)tx.GetObject(id,OpenMode.ForWrite);var val=PlotSettingsValidator.Current;
            string pc="FY-XS-2026.9-PDF.pc3";val.SetPlotConfigurationName(layout,pc,null);val.RefreshLists(layout);
            string media = val.GetCanonicalMediaNameList(layout).Cast<string>().FirstOrDefault(x => x.IndexOf("full_bleed_A3", StringComparison.OrdinalIgnoreCase) >= 0 && x.Contains("420.00_x_297.00"));
            if (string.IsNullOrEmpty(media))
                throw new InvalidDataException("PLOT_MEDIA_MISSING: 未找到匹配的图幅 full_bleed_A3 (420.00_x_297.00)");
            val.SetCanonicalMediaName(layout, media); val.SetPlotPaperUnits(layout, PlotPaperUnit.Millimeters); val.SetPlotRotation(layout, PlotRotation.Degrees000);
            val.SetPlotType(layout, Autodesk.AutoCAD.DatabaseServices.PlotType.Layout); val.SetUseStandardScale(layout, true); val.SetStdScaleType(layout, StdScaleType.StdScale1To1);
            string ctbName = "FY-XS-2026.9-A3 A4.ctb";
            if (!db.PlotStyleMode)
                throw new InvalidDataException("PSTYLEMODE_MISMATCH: 图纸当前为 STB 模式(PSTYLEMODE=0)，与 CTB 样式表不匹配，禁止自动 CONVERTPSTYLES");
            bool hasCtb = val.GetPlotStyleSheetList().Cast<string>().Any(sheetName => string.Equals(sheetName, ctbName, StringComparison.OrdinalIgnoreCase));
            if (!hasCtb)
                throw new InvalidDataException("PLOT_STYLESHEET_MISSING: 未找到打印样式表 " + ctbName);
            val.SetCurrentStyleSheet(layout, ctbName); layout.PlotPlotStyles = true; layout.PrintLineweights = true;
            var paper=(BlockTableRecord)tx.GetObject(layout.BlockTableRecordId,OpenMode.ForWrite);
            foreach(var oid in paper.Cast<ObjectId>().ToArray()){var v=tx.GetObject(oid,OpenMode.ForRead) as Viewport;if(v!=null&&v.Number!=1){v.UpgradeOpen();v.Erase();}}
            var vp=new Viewport();vp.SetDatabaseDefaults(db);paper.AppendEntity(vp);tx.AddNewlyCreatedDBObject(vp,true);vp.Layer="Defpoints";vp.CenterPoint=new Point3d(panel.paperX>0?panel.paperX:210,panel.paperY>0?panel.paperY:156.5,0);vp.Width=panel.width;vp.Height=panel.height;vp.ViewDirection=Vector3d.ZAxis;vp.ViewTarget=Point3d.Origin;vp.ViewCenter=new Point2d(panel.center[0],panel.center[1]);vp.CustomScale=.01;vp.On=true;vp.Locked=true;
            // Old sheet furniture stays editable in model space. Freeze only the new dedicated layer.
            if(job.layers.Any(item=>item.layer=="参考-旧图签附注")){
                var sheetLayers=(LayerTable)tx.GetObject(db.LayerTableId,OpenMode.ForRead);
                vp.FreezeLayersInViewport(new ObjectIdCollection(new[]{sheetLayers["参考-旧图签附注"]}).GetEnumerator());
            }
            var style=(TextStyleTable)tx.GetObject(db.TextStyleTableId,OpenMode.ForRead);var sid=style["FY_HZ"];
            var box=new Polyline();box.Layer="0";foreach(var p in new[]{new Point2d(7,6),new Point2d(413,6),new Point2d(413,291),new Point2d(7,291)})box.AddVertexAt(box.NumberOfVertices,p,0,0,0);
            box.Closed=true;paper.AppendEntity(box);tx.AddNewlyCreatedDBObject(box,true);
            foreach(var n in new[]{7.0,99.0,219.0,332.0,370.0})if(n>7){var rule=new Line(new Point3d(n,6,0),new Point3d(n,23,0));rule.Layer="0";paper.AppendEntity(rule);tx.AddNewlyCreatedDBObject(rule,true);}
            var head=new Line(new Point3d(7,23,0),new Point3d(413,23,0));head.Layer="0";paper.AppendEntity(head);tx.AddNewlyCreatedDBObject(head,true);
            if(panel.detail!=null){
                var df=panel.detail;var info=new HashSet<ObjectId>(df.handles.Select(h=>Id(db,h)));
                // The editable detail dimensions retain the template dimension layer.
                // Use a per-viewport frozen detail layer, so model-space source geometry stays inspectable.
                var layers=(LayerTable)tx.GetObject(db.LayerTableId,OpenMode.ForRead);
                var extra=(LayerTableRecord)tx.GetObject(layers["A-檐口节点"],OpenMode.ForRead);
                foreach(var target in info){var e=Ent(tx,target,true);e.Layer=extra.Name;}
                vp.FreezeLayersInViewport(new ObjectIdCollection(new[]{extra.ObjectId}).GetEnumerator());
                var inset=new Viewport();inset.SetDatabaseDefaults(db);paper.AppendEntity(inset);tx.AddNewlyCreatedDBObject(inset,true);
                inset.Layer="Defpoints";inset.CenterPoint=new Point3d(346,192,0);inset.Width=82;inset.Height=94;
                inset.ViewDirection=Vector3d.ZAxis;inset.ViewTarget=Point3d.Origin;inset.ViewCenter=new Point2d(df.center[0],df.center[1]);
                inset.CustomScale=.01;inset.On=true;inset.Locked=true;
                var others=layers.Cast<ObjectId>().Where(x=>x!=extra.ObjectId&&((LayerTableRecord)tx.GetObject(x,OpenMode.ForRead)).Name!="0" && ((LayerTableRecord)tx.GetObject(x,OpenMode.ForRead)).Name!="PUB_DIM").ToArray();
                inset.FreezeLayersInViewport(new ObjectIdCollection(others).GetEnumerator());
                var st=(TextStyleTable)tx.GetObject(db.TextStyleTableId,OpenMode.ForRead);
                for(int n=0;n<df.notes.Length;n++){
                    var label=new DBText();label.SetDatabaseDefaults(db);label.TextStyleId=st["FY_HZ"];label.Height=4;label.WidthFactor=.7;
                    label.TextString=df.notes[n];label.Position=new Point3d(307,132-n*8,0);paper.AppendEntity(label);tx.AddNewlyCreatedDBObject(label,true);
                }
                var divider=new Line(new Point3d(304,105,0),new Point3d(388,105,0));paper.AppendEntity(divider);tx.AddNewlyCreatedDBObject(divider,true);
            }
            if(panel.notesView!=null){
                var settings=panel.notesView;
                var view=new Viewport();view.SetDatabaseDefaults(db);paper.AppendEntity(view);tx.AddNewlyCreatedDBObject(view,true);
                view.Layer="Defpoints";view.CenterPoint=Pt(settings.paper);view.Width=settings.width;view.Height=settings.height;
                view.ViewDirection=Vector3d.ZAxis;view.ViewTarget=Point3d.Origin;view.ViewCenter=new Point2d(settings.center[0],settings.center[1]);
                view.CustomScale=.01;view.On=true;view.Locked=true;
                var noteLayers=(LayerTable)tx.GetObject(db.LayerTableId,OpenMode.ForRead);
                var hidden=noteLayers.Cast<ObjectId>().Where(layerId=>
                    ((LayerTableRecord)tx.GetObject(layerId,OpenMode.ForRead)).Name!="PUB_TEXT").ToArray();
                view.FreezeLayersInViewport(new ObjectIdCollection(hidden).GetEnumerator());
            }
            var names=new[]{job.project,panel.title,panel.level,"1:100",panel.code};var xx=new[]{12.0,106.0,226.0,339.0,375.0};var yy=new[]{11.0,10.6,11.5,10.8,11.5};
            for(int i=0;i<names.Length;i++){var t=new DBText();t.SetDatabaseDefaults(db);t.Layer="0";t.TextStyleId=(i==1||i==3)?style["FY_FS"]:sid;t.Height=i==1?7:i==3?5:4;t.WidthFactor=.7;t.Position=new Point3d(xx[i],yy[i],0);t.TextString=names[i];paper.AppendEntity(t);tx.AddNewlyCreatedDBObject(t,true);}
            tx.Commit();
        }
        doc.Editor.Regen();
    }
    static void CaptureWriterIdentity(string dir){
            string assembly=System.Reflection.Assembly.GetExecutingAssembly().Location;
            using(var hash=System.Security.Cryptography.SHA256.Create())
            using(var stream=File.OpenRead(assembly)){
                var loaded=BitConverter.ToString(hash.ComputeHash(stream)).Replace("-","");
                File.WriteAllText(Path.Combine(dir,"module-readback.sha256"),loaded);
            }
    }

    static void NormalizeJob(Job j){
        j.axes=j.axes??new Axis[0];j.dimensions=j.dimensions??new Chain[0];j.lines=j.lines??new Segment[0];
        j.arrows=j.arrows??new double[0][][];j.frames=j.frames??new double[0][];j.texts=j.texts??new ModelLabel[0];
        j.donors=j.donors??new Dictionary<string,string>();j.layerSpecs=j.layerSpecs??new LayerSpec[0];
        j.layers=j.layers??new Item[0];j.retire=j.retire??new Item[0];j.captions=j.captions??new Caption[0];
        j.rooms=j.rooms??new Room[0];j.datums=j.datums??new Datum[0];j.panels=j.panels??new Panel[0];
        j.walls=j.walls??new FloorWalls[0];j.stairJobs=j.stairJobs??new StairJob[0];
        j.architecturalLines=j.architecturalLines??new PlanStroke[0];
        j.pageDetails=j.pageDetails??new PageDetails[0];
        j.multiFlights=j.multiFlights??new NativeStairInput[0];
        j.columnReplacements=j.columnReplacements??new ColumnReplacement[0];
        j.excludedWalls=j.excludedWalls??new string[0];
        j.templateClones=j.templateClones??new DepthTemplateClone[0];
        j.kitchenBathHoles=j.kitchenBathHoles??new DepthHoleSpec[0];
        j.waterHeaters=j.waterHeaters??new DepthWaterHeaterSpec[0];
        j.slopeArrows=j.slopeArrows??new DepthSlopeArrowSpec[0];
        j.rainwaterPipes=j.rainwaterPipes??new DepthRainwaterPipeSpec[0];
        j.depthPaperSheets=j.depthPaperSheets??new DepthPaperSheetSpec[0];
    }

    static void FinishOwnCaptionsIn(Document doc,string dir){
        if(File.Exists(Path.Combine(dir,"project-repair.json"))&&!File.Exists(Path.Combine(dir,"plan.json"))){
            RepairPersistedAnnotations(doc,dir);
            return;
        }
        CaptureWriterIdentity(dir);
        var settings=Json().Deserialize<Job>(File.ReadAllText(Path.Combine(dir,"plan.json")));
        NormalizeJob(settings);
        var rows=settings.captions.Where(c=>c.newNumber)
            .OrderBy(c=>string.Equals(c.kind,"opening",StringComparison.OrdinalIgnoreCase)
                ||string.Equals(c.kind,"hole",StringComparison.OrdinalIgnoreCase)
                ||string.Equals(c.kind,"wall-opening",StringComparison.OrdinalIgnoreCase)?1:0)
            .ToArray();
        var ids=Whole(doc.Database);
        boundReferences.Clear();
        PlaceCaptions(doc,rows,true);
        var numbered = settings.captions.Where(c=>!String.IsNullOrWhiteSpace(c.number) && !boundReferences.ContainsKey(c.handle)).ToArray();
        if (NormalizeOpeningHeights(doc,numbered,dir))
        {
            foreach (var c in numbered) c.newNumber=false;
            PlaceCaptions(doc,numbered,false);
        }
        ids.UnionWith(boundReferences.Values);
        if(!ids.SetEquals(Whole(doc.Database)))throw new InvalidDataException("Opening edit changed model membership");
        doc.Editor.Regen();
        doc.Database.SaveAs(Path.Combine(dir,"candidate.dwg"),DwgVersion.Current);
        File.WriteAllText(Path.Combine(dir,"caption-references.json"),Json().Serialize(boundReferences.ToDictionary(x=>x.Key,x=>x.Value.Handle.ToString())));
        File.WriteAllText(Path.Combine(dir,"renumbered.json"),Json().Serialize(rows.ToDictionary(c=>c.handle,c=>ActualNumber(c.handle))));
    }

    [CommandMethod("SOURCEPLANCAPTIONS")]
    public static void FinishOwnCaptions(){
        string dir=Folder();
        try{
            FinishOwnCaptionsIn(App.DocumentManager.MdiActiveDocument,dir);
            File.WriteAllText(Path.Combine(dir,"done"),"OK");
        }catch(System.Exception ex){File.WriteAllText(Path.Combine(dir,"problem.txt"),ex.ToString());}
    }

    static void VerifyOpeningWithinHostWall(Database db, Transaction tx, Entity openingEnt, string handle, string hostWallHandle, double? minJambMM)
    {
        if (minJambMM.HasValue && minJambMM.Value < 0)
            throw new InvalidDataException("openingUpdate negative minJambMM " + handle);
        var gFinal = Gr(openingEnt);
        if (gFinal.Length < 3) return;
        double oDx = gFinal[2].X - gFinal[1].X;
        double oDy = gFinal[2].Y - gFinal[1].Y;
        double oLen = Math.Sqrt(oDx * oDx + oDy * oDy);
        if (oLen < 1.0) return;
        double oUx = oDx / oLen, oUy = oDy / oLen;
        double midX = (gFinal[1].X + gFinal[2].X) * 0.5;
        double midY = (gFinal[1].Y + gFinal[2].Y) * 0.5;

        Curve wallCurve = null;
        string matchedWallHandle = hostWallHandle;
        var cosTol = Math.Cos(10.0 * Math.PI / 180.0);
        if (!string.IsNullOrWhiteSpace(hostWallHandle))
        {
            var wallEnt = Ent(tx, Id(db, hostWallHandle), false);
            if (wallEnt.GetRXClass().Name != "TDbWall")
                throw new InvalidDataException("openingUpdate hostWallHandle non-wall " + hostWallHandle);
            wallCurve = wallEnt as Curve;
            if (wallCurve == null)
                throw new InvalidDataException("openingUpdate hostWallHandle not Curve " + hostWallHandle);
            var hWs = wallCurve.StartPoint;
            var hWe = wallCurve.EndPoint;
            double hDx = hWe.X - hWs.X, hDy = hWe.Y - hWs.Y;
            double hLen = Math.Sqrt(hDx * hDx + hDy * hDy);
            if (hLen < 1.0)
                throw new InvalidDataException("openingUpdate hostWallHandle degenerate " + hostWallHandle);
            double hUx = hDx / hLen, hUy = hDy / hLen;
            double hPerp = Math.Abs((midX - hWs.X) * (-hUy) + (midY - hWs.Y) * hUx);
            if (Math.Abs(hUx * oUx + hUy * oUy) < cosTol || hPerp > 300.0)
                throw new InvalidDataException("openingUpdate opening not aligned with hostWallHandle " + hostWallHandle + " perp=" + hPerp.ToString("F1"));
        }
        else
        {
            var candidates = new List<KeyValuePair<string, Curve>>();
            foreach (ObjectId oid in (BlockTableRecord)tx.GetObject(Model(db), OpenMode.ForRead))
            {
                var ent = Ent(tx, oid, false);
                if (ent.GetRXClass().Name != "TDbWall") continue;
                var c = ent as Curve;
                if (c == null) continue;
                Point3d s, ePt;
                try { s = c.StartPoint; ePt = c.EndPoint; }
                catch (Autodesk.AutoCAD.Runtime.Exception) { continue; }
                double wDx = ePt.X - s.X, wDy = ePt.Y - s.Y;
                double wLen = Math.Sqrt(wDx * wDx + wDy * wDy);
                if (wLen < 1.0) continue;
                double wUx = wDx / wLen, wUy = wDy / wLen;
                if (Math.Abs(wUx * oUx + wUy * oUy) < cosTol) continue;
                double relX = midX - s.X, relY = midY - s.Y;
                double tMid = relX * wUx + relY * wUy;
                double perp = Math.Abs(relX * (-wUy) + relY * wUx);
                if (perp <= 300.0 && tMid >= -50.0 && tMid <= wLen + 50.0)
                    candidates.Add(new KeyValuePair<string, Curve>(ent.Handle.ToString(), c));
            }
            if (candidates.Count != 1)
                throw new InvalidDataException("openingUpdate ambiguous or missing host wall for " + handle + " candidates=" + candidates.Count);
            matchedWallHandle = candidates[0].Key;
            wallCurve = candidates[0].Value;
        }
        if (wallCurve == null)
            throw new InvalidDataException("openingUpdate missing host wall curve for " + handle);

        var ws = wallCurve.StartPoint;
        var we = wallCurve.EndPoint;
        double dx = we.X - ws.X, dy = we.Y - ws.Y;
        double wallLen = Math.Sqrt(dx * dx + dy * dy);
        if (wallLen < 1.0) return;
        double ux = dx / wallLen, uy = dy / wallLen;
        double t1 = (gFinal[1].X - ws.X) * ux + (gFinal[1].Y - ws.Y) * uy;
        double t2 = (gFinal[2].X - ws.X) * ux + (gFinal[2].Y - ws.Y) * uy;
        double lo = Math.Min(t1, t2), hi = Math.Max(t1, t2);
        double jamb = minJambMM ?? 100.0;
        if (lo < jamb - 1.0 || hi > wallLen - jamb + 1.0)
            throw new InvalidDataException("openingUpdate jamb/wall-end violation " + handle + " on wall " + matchedWallHandle + " lo=" + lo.ToString("F1") + " hi=" + hi.ToString("F1") + " wallLen=" + wallLen.ToString("F1") + " minJamb=" + jamb.ToString("F1"));
    }

    static void VerifyNumericProperty(object acad, string propName, double? expected, string handle)
    {
        if (!expected.HasValue) return;
        double readback;
        if (!PlanTextProperties.TryGetNumber(acad, propName, out readback) || Math.Abs(readback - expected.Value) > 0.5)
            throw new InvalidDataException("openingUpdate " + propName + " verify failed " + handle + " got=" + readback + " want=" + expected.Value);
    }

    internal static int ApplyOpeningUpdates(Document doc, OpeningUpdate[] updates)
    {
        if (updates == null || updates.Length == 0) return 0;
        var db = doc.Database;
        int applied = 0;
        var oldSnap = App.GetSystemVariable("OSMODE");
        var oldOrtho = App.GetSystemVariable("ORTHOMODE");
        var oldPick = App.GetSystemVariable("PICKSTYLE");
        try
        {
            App.SetSystemVariable("OSMODE", 0);
            App.SetSystemVariable("ORTHOMODE", 0);
            App.SetSystemVariable("PICKSTYLE", 0);
            foreach (var u in updates)
            {
                if (u == null || string.IsNullOrWhiteSpace(u.handle))
                    throw new InvalidDataException("openingUpdate requires non-empty handle");
                if (u.width.HasValue && u.width.Value <= 0)
                    throw new InvalidDataException("openingUpdate width must be > 0 for " + u.handle);
                if (u.width1.HasValue && u.width1.Value <= 0)
                    throw new InvalidDataException("openingUpdate width1 must be > 0 for " + u.handle);
                if (u.width2.HasValue && u.width2.Value <= 0)
                    throw new InvalidDataException("openingUpdate width2 must be > 0 for " + u.handle);
                if (u.dist1.HasValue && u.dist1.Value < 0)
                    throw new InvalidDataException("openingUpdate dist1 must be >= 0 for " + u.handle);
                if (u.dist2.HasValue && u.dist2.Value < 0)
                    throw new InvalidDataException("openingUpdate dist2 must be >= 0 for " + u.handle);
                if (u.height.HasValue && u.height.Value <= 0)
                    throw new InvalidDataException("openingUpdate height must be > 0 for " + u.handle);
                if (u.winSill.HasValue && u.winSill.Value < 0)
                    throw new InvalidDataException("openingUpdate winSill must be >= 0 for " + u.handle);
                string anchor = string.IsNullOrWhiteSpace(u.anchor) ? "CENTER" : u.anchor.Trim().ToUpperInvariant();
                if (anchor != "CENTER" && anchor != "START" && anchor != "END")
                    throw new InvalidDataException("Invalid openingUpdate anchor: " + u.anchor);

                var id = Id(db, u.handle);
                Point3d[] gBefore;
                string rxName;
                using (var tx = db.TransactionManager.StartTransaction())
                {
                    var e = Ent(tx, id, true);
                    rxName = e.GetRXClass().Name;
                    if (rxName != "TDbOpening" && rxName != "TDbCornerWin")
                        throw new InvalidDataException("openingUpdate unsupported opening type " + rxName + " " + u.handle);
                    gBefore = Gr(e);
                    var acad = e.AcadObject;
                    if (rxName == "TDbCornerWin")
                    {
                        if (u.width1.HasValue) PlanTextProperties.SetProperty(acad, "Width1", u.width1.Value);
                        if (u.width2.HasValue) PlanTextProperties.SetProperty(acad, "Width2", u.width2.Value);
                        if (u.height.HasValue) PlanTextProperties.SetProperty(acad, "Height", u.height.Value);
                        if (u.winSill.HasValue) PlanTextProperties.SetProperty(acad, "SillHeight", u.winSill.Value);
                        if (u.dist1.HasValue) PlanTextProperties.SetProperty(acad, "Dist1", u.dist1.Value);
                        if (u.dist2.HasValue) PlanTextProperties.SetProperty(acad, "Dist2", u.dist2.Value);
                    }
                    else
                    {
                        if (u.width.HasValue) PlanTextProperties.SetProperty(acad, "Width", u.width.Value);
                        if (u.height.HasValue) PlanTextProperties.SetProperty(acad, "Height", u.height.Value);
                        if (u.winSill.HasValue) PlanTextProperties.SetProperty(acad, "WinSill", u.winSill.Value);
                        if (u.doorSill.HasValue) PlanTextProperties.SetProperty(acad, "DoorSill", u.doorSill.Value);
                    }
                    e.RecordGraphicsModified(true);
                    tx.Commit();
                }

                if (rxName == "TDbOpening" && u.width.HasValue && gBefore.Length >= 3)
                {
                    Point3d[] gAfter;
                    using (var tx = db.TransactionManager.StartTransaction())
                    {
                        gAfter = Gr(Ent(tx, id, false));
                    }
                    if (gAfter.Length >= 3)
                    {
                        Vector3d shift;
                        if (anchor == "START") shift = gBefore[1] - gAfter[1];
                        else if (anchor == "END") shift = gBefore[2] - gAfter[2];
                        else
                        {
                            var midBefore = gBefore[1] + (gBefore[2] - gBefore[1]) * 0.5;
                            var midAfter = gAfter[1] + (gAfter[2] - gAfter[1]) * 0.5;
                            shift = midBefore - midAfter;
                        }
                        if (shift.Length > 0.5)
                        {
                            using (var sel = SelectionSet.FromObjectIds(new[] { id }))
                            {
                                doc.Editor.Command("_.MOVE", sel, "", new Point3d(0, 0, 0), new Point3d(shift.X, shift.Y, 0));
                            }
                        }
                    }
                }

                using (var tx = db.TransactionManager.StartTransaction())
                {
                    var e = Ent(tx, id, false);
                    var acad = e.AcadObject;
                    if (rxName == "TDbCornerWin")
                    {
                        VerifyNumericProperty(acad, "Width1", u.width1, u.handle);
                        VerifyNumericProperty(acad, "Width2", u.width2, u.handle);
                        VerifyNumericProperty(acad, "Height", u.height, u.handle);
                        VerifyNumericProperty(acad, "SillHeight", u.winSill, u.handle);
                        VerifyNumericProperty(acad, "Dist1", u.dist1, u.handle);
                        VerifyNumericProperty(acad, "Dist2", u.dist2, u.handle);
                    }
                    else
                    {
                        VerifyNumericProperty(acad, "Width", u.width, u.handle);
                        if (u.width.HasValue)
                        {
                            var gFinal = Gr(e);
                            if (gFinal.Length >= 3 && Math.Abs(gFinal[1].DistanceTo(gFinal[2]) - u.width.Value) > 1.5)
                                throw new InvalidDataException("openingUpdate grip span verify failed " + u.handle + " got=" + gFinal[1].DistanceTo(gFinal[2]) + " want=" + u.width.Value);
                        }
                        VerifyNumericProperty(acad, "Height", u.height, u.handle);
                        VerifyNumericProperty(acad, "WinSill", u.winSill, u.handle);
                        VerifyNumericProperty(acad, "DoorSill", u.doorSill, u.handle);
                        if (u.width.HasValue || !string.IsNullOrWhiteSpace(u.hostWallHandle) || (u.minJambMM.HasValue && u.minJambMM.Value > 0))
                            VerifyOpeningWithinHostWall(db, tx, e, u.handle, u.hostWallHandle, u.minJambMM);
                    }
                }
                applied++;
            }
            doc.Editor.Regen();
        }
        finally
        {
            App.SetSystemVariable("OSMODE", oldSnap);
            App.SetSystemVariable("ORTHOMODE", oldOrtho);
            App.SetSystemVariable("PICKSTYLE", oldPick);
        }
        return applied;
    }

    internal static int ApplyOpeningDeletes(Document doc, string[] handles, out HashSet<ObjectId> deletedIds)
    {
        deletedIds = new HashSet<ObjectId>();
        if (handles == null || handles.Length == 0) return 0;
        var db = doc.Database;
        var ids = new List<ObjectId>();
        using (var tx = db.TransactionManager.StartTransaction())
        {
            foreach (var h in handles)
            {
                if (string.IsNullOrWhiteSpace(h))
                    throw new InvalidDataException("openingDelete requires non-empty handle");
                var oid = Id(db, h);
                if (oid.IsErased)
                    throw new InvalidDataException("openingDelete already erased " + h);
                var e = Ent(tx, oid, false);
                var rx = e.GetRXClass().Name;
                if (rx != "TDbOpening" && rx != "TDbCornerWin")
                    throw new InvalidDataException("openingDelete non-opening " + rx + " " + h);
                ids.Add(oid);
            }
        }
        var oldPickDel = App.GetSystemVariable("PICKSTYLE");
        try
        {
            App.SetSystemVariable("PICKSTYLE", 0);
            using (var sel = SelectionSet.FromObjectIds(ids.ToArray()))
            {
                doc.Editor.Command("_.ERASE", sel, "");
            }
        }
        finally
        {
            App.SetSystemVariable("PICKSTYLE", oldPickDel);
        }
        doc.Editor.Regen();
        for (int i = 0; i < ids.Count; i++)
        {
            if (!ids[i].IsErased)
                throw new InvalidDataException("openingDelete verify failed " + handles[i]);
            deletedIds.Add(ids[i]);
        }
        return deletedIds.Count;
    }

    static Point3d OpeningMidpoint(Entity e, out double angDeg)
    {
        var g = Gr(e);
        if (g.Length >= 3 && g[1].DistanceTo(g[2]) > 1.0)
        {
            angDeg = Math.Atan2(g[2].Y - g[1].Y, g[2].X - g[1].X) * 180.0 / Math.PI;
            return g[1] + (g[2] - g[1]) * 0.5;
        }
        angDeg = 0.0;
        var bb = e.GeometricExtents;
        return bb.MinPoint + (bb.MaxPoint - bb.MinPoint) * 0.5;
    }

    internal static int ApplyOpeningAdds(Document doc, OpeningAdd[] adds, string dir, out HashSet<ObjectId> addedIds)
    {
        addedIds = new HashSet<ObjectId>();
        if (adds == null || adds.Length == 0) return 0;
        var db = doc.Database;
        var proof = new List<object>();
        var oldSnap = App.GetSystemVariable("OSMODE");
        var oldOrtho = App.GetSystemVariable("ORTHOMODE");
        var oldPick = App.GetSystemVariable("PICKSTYLE");
        try
        {
            App.SetSystemVariable("OSMODE", 0);
            App.SetSystemVariable("ORTHOMODE", 0);
            App.SetSystemVariable("PICKSTYLE", 0);
            foreach (var add in adds)
            {
                if (add == null || string.IsNullOrWhiteSpace(add.donorHandle) || add.point == null || add.point.Length < 2)
                    throw new InvalidDataException("openingAdd requires donorHandle and point[2]");
                if (add.width.HasValue && add.width.Value <= 0)
                    throw new InvalidDataException("openingAdd width must be > 0");
                if (add.height.HasValue && add.height.Value <= 0)
                    throw new InvalidDataException("openingAdd height must be > 0");
                if (add.winSill.HasValue && add.winSill.Value < 0)
                    throw new InvalidDataException("openingAdd winSill must be >= 0");

                var donorId = Id(db, add.donorHandle);
                Point3d donorMid;
                double donorAngDeg;
                using (var tx = db.TransactionManager.StartTransaction())
                {
                    var donorEnt = Ent(tx, donorId, false);
                    if (donorEnt.GetRXClass().Name != "TDbOpening")
                        throw new InvalidDataException("openingAdd donor must be TDbOpening " + add.donorHandle);
                    donorMid = OpeningMidpoint(donorEnt, out donorAngDeg);
                }

                var targetPt = new Point3d(add.point[0], add.point[1], 0);
                var before = Whole(db);
                using (var sel = SelectionSet.FromObjectIds(new[] { donorId }))
                {
                    doc.Editor.Command("_.COPY", sel, "", donorMid, targetPt);
                }
                var after = Whole(db);
                after.ExceptWith(before);

                ObjectId newId = ObjectId.Null;
                using (var tx = db.TransactionManager.StartTransaction())
                {
                    foreach (ObjectId oid in after)
                    {
                        var ent = Ent(tx, oid, false);
                        if (ent.GetRXClass().Name == "TDbOpening")
                        {
                            if (!newId.IsNull)
                                throw new InvalidDataException("openingAdd produced multiple TDbOpening entities");
                            newId = oid;
                        }
                    }
                }
                if (newId.IsNull)
                    throw new InvalidDataException("openingAdd failed to create TDbOpening from donor " + add.donorHandle);

                if (add.rotationDeg.HasValue)
                {
                    double delta = ((add.rotationDeg.Value - donorAngDeg + 180.0) % 360.0 + 360.0) % 360.0 - 180.0;
                    if (Math.Abs(delta) > 0.05)
                    {
                        using (var sel = SelectionSet.FromObjectIds(new[] { newId }))
                        {
                            doc.Editor.Command("_.ROTATE", sel, "", targetPt, delta);
                        }
                        Point3d rotMid;
                        double tmpAng;
                        using (var tx = db.TransactionManager.StartTransaction())
                        {
                            rotMid = OpeningMidpoint(Ent(tx, newId, false), out tmpAng);
                        }
                        var drift = targetPt - rotMid;
                        if (drift.Length > 1.0)
                        {
                            using (var sel = SelectionSet.FromObjectIds(new[] { newId }))
                            {
                                doc.Editor.Command("_.MOVE", sel, "", new Point3d(0, 0, 0), new Point3d(drift.X, drift.Y, 0));
                            }
                        }
                    }
                }

                string newHandle = newId.Handle.ToString();
                if (add.width.HasValue || add.height.HasValue || add.winSill.HasValue || add.doorSill.HasValue
                    || !string.IsNullOrWhiteSpace(add.hostWallHandle) || (add.minJambMM.HasValue && add.minJambMM.Value > 0))
                {
                    ApplyOpeningUpdates(doc, new[]
                    {
                        new OpeningUpdate
                        {
                            handle = newHandle,
                            width = add.width,
                            height = add.height,
                            winSill = add.winSill,
                            doorSill = add.doorSill,
                            anchor = "CENTER",
                            hostWallHandle = add.hostWallHandle,
                            minJambMM = add.minJambMM
                        }
                    });
                }

                if (!string.IsNullOrWhiteSpace(add.label))
                {
                    string lbl = add.label.Trim();
                    using (var tx = db.TransactionManager.StartTransaction())
                    {
                        var ent = Ent(tx, newId, true);
                        var acad = ent.AcadObject;
                        PlanTextProperties.SetProperty(acad, "Label", lbl);
                        PlanTextProperties.SetCaptionStyleAndLayer(acad);
                        PlanTextProperties.SetCaptionHeight(acad);
                        ent.RecordGraphicsModified(true);
                        tx.Commit();
                    }
                    using (var tx = db.TransactionManager.StartTransaction())
                    {
                        var acad = Ent(tx, newId, false).AcadObject;
                        string actualLabel;
                        if (!PlanTextProperties.TryGetString(acad, "Label", out actualLabel) || actualLabel != lbl)
                            throw new InvalidDataException("openingAdd Label verify failed " + newHandle + " got=" + actualLabel + " want=" + lbl);
                    }
                }

                Point3d finalMid;
                double finalAng;
                double rw = 0, rh = 0;
                using (var tx = db.TransactionManager.StartTransaction())
                {
                    var ent = Ent(tx, newId, false);
                    finalMid = OpeningMidpoint(ent, out finalAng);
                    PlanTextProperties.TryGetNumber(ent.AcadObject, "Width", out rw);
                    PlanTextProperties.TryGetNumber(ent.AcadObject, "Height", out rh);
                }
                addedIds.Add(newId);
                proof.Add(new
                {
                    id = add.id ?? "",
                    donorHandle = add.donorHandle,
                    handle = newHandle,
                    center = new[] { Math.Round(finalMid.X, 3), Math.Round(finalMid.Y, 3) },
                    rotationDeg = Math.Round(finalAng, 3),
                    width = rw,
                    height = rh,
                    label = add.label ?? ""
                });
            }
            doc.Editor.Regen();
        }
        finally
        {
            App.SetSystemVariable("OSMODE", oldSnap);
            App.SetSystemVariable("ORTHOMODE", oldOrtho);
            App.SetSystemVariable("PICKSTYLE", oldPick);
        }
        if (!string.IsNullOrEmpty(dir))
            File.WriteAllText(Path.Combine(dir, "openings-added.json"), Json().Serialize(proof));
        return addedIds.Count;
    }

    static void WriteIn(Document doc,string dir,out string currentStage){
        currentStage="input";
        CaptureWriterIdentity(dir);
        var j=Json().Deserialize<Job>(File.ReadAllText(Path.Combine(dir,"plan.json")));
        NormalizeJob(j);
        CheckSourceRemoval(doc.Database,j.rootSourceSHA256,j.sourceSHA256,j.sourceChanges,j.retire,j.multiFlights,j.columnReplacements,j.openingDeletes);
        var db=doc.Database;LayoutManager.Current.CurrentLayout="Model";
        var checkedPairs=CheckCoincidentLines(db,j);
        var made=new Dictionary<string,string>();string st="input";Action<string> step=s=>{st=s;Word(doc,s);};
        try{
            step("original opening dimensions");
            foreach(var opening in j.captions){
                var openingId=Id(db,opening.handle);
                ListProperties(doc,openingId,Path.Combine(dir,"list-source-"+opening.handle+".txt"));
            }
            if(j.verifyAllWalls){
                step("verify all walls");
                var excl=new HashSet<string>(j.excludedWalls,StringComparer.OrdinalIgnoreCase);
                var expectedWalls=new HashSet<string>(j.walls.SelectMany(f=>f.handles??new string[0]),StringComparer.OrdinalIgnoreCase);
                var actualWalls=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
                using(var tx=db.TransactionManager.StartTransaction()){
                    foreach(ObjectId oid in (BlockTableRecord)tx.GetObject(Model(db),OpenMode.ForRead)){
                        var ent=Ent(tx,oid,false);
                        if(ent.GetRXClass().Name=="TDbWall"){
                            string hStr=ent.Handle.ToString();
                            if(!excl.Contains(hStr))actualWalls.Add(hStr);
                        }
                    }
                }
                if(!expectedWalls.SetEquals(actualWalls))
                    throw new InvalidDataException("Actual floor wall handles differ from frozen spec (expected="+expectedWalls.Count+" actual="+actualWalls.Count+")");
            }
            // TMultiStair may regenerate edited wall intersections. Run on the verified original network.
            if(j.multiFlights.Length>0){
                step("native multi-flight stairs");
                using(var tx=db.TransactionManager.StartTransaction()){
                    var table=(LayerTable)tx.GetObject(db.LayerTableId,OpenMode.ForRead);
                    foreach(var layerName in new[]{"A-楼梯","Defpoints"})if(!table.Has(layerName)){
                        if(!table.IsWriteEnabled)table.UpgradeOpen();
                        var item=new LayerTableRecord();item.Name=layerName;
                        if(layerName=="Defpoints")item.IsPlottable=false;
                        table.Add(item);tx.AddNewlyCreatedDBObject(item,true);
                    }
                    tx.Commit();
                }
                NativeMultiStairs(doc,j);
            }
            step("walls");
            foreach(var f in j.walls){
                var ids=(f.handles??new string[0]).Select(h=>Id(db,h)).ToArray();if(ids.Length==0)continue;
                var before=Whole(db);
                using(var sel=SelectionSet.FromObjectIds(ids)){doc.Editor.Command("TChHeight",sel,"",f.height,"","N");}
                if(!before.SetEquals(Whole(db)))throw new InvalidDataException("native wall identity changed");
                using(var tx=db.TransactionManager.StartTransaction())foreach(var id in ids){var e=Ent(tx,id,false);var b=e.GeometricExtents;if(Math.Abs(b.MaxPoint.Z-b.MinPoint.Z-f.height)>.02)throw new InvalidDataException("wall "+id.Handle);}
            }
            string seedStyle=null;
            var donors=new Dictionary<string,ObjectId>();
            var donorHandles=j.axes.Select(a=>a.donor).Concat(j.donors.Values).Where(h=>!string.IsNullOrEmpty(h)).Distinct().ToArray();
            if(donorHandles.Length>0){
                using(var lib=new Database(false,true)){lib.ReadDwgFile(Path.Combine(dir,"平面标注.dwg"),FileOpenMode.OpenForReadAndAllShare,true,"");lib.CloseInput(true);
                    seedStyle=IsolateTemplateFamily(db,lib);
                    foreach(var h in donorHandles)donors[h]=Clone(db,lib,Id(lib,h));
                }
            }
            step("layers");SetUp(db,j,seedStyle);
            if(!j.acOnly){
                if(j.openingDeletes!=null && j.openingDeletes.Length>0){
                    step("opening deletes");
                    HashSet<ObjectId> deletedOpenings;
                    ApplyOpeningDeletes(doc,j.openingDeletes,out deletedOpenings);
                }
                if(j.openingAdds!=null && j.openingAdds.Length>0){
                    step("opening adds");
                    HashSet<ObjectId> addedOpenings;
                    ApplyOpeningAdds(doc,j.openingAdds,dir,out addedOpenings);
                }
                if(j.openingMoves!=null && j.openingMoves.Length>0){
                    step("opening jamb moves");
                    var oldSnap=Autodesk.AutoCAD.ApplicationServices.Core.Application.GetSystemVariable("OSMODE");
                    var oldOrtho=Autodesk.AutoCAD.ApplicationServices.Core.Application.GetSystemVariable("ORTHOMODE");
                    var oldPick=Autodesk.AutoCAD.ApplicationServices.Core.Application.GetSystemVariable("PICKSTYLE");
                    try{
                        Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("OSMODE",0);
                        Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("ORTHOMODE",0);
                        Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("PICKSTYLE",0);
                        foreach(var mv in j.openingMoves){
                            if(string.IsNullOrEmpty(mv.handle) || mv.delta==null || mv.delta.Length<2)continue;
                            var id=Id(db,mv.handle);
                            Point3d g1Before;
                            using(var tx=db.TransactionManager.StartTransaction()){
                                var e=Ent(tx,id,false);
                                if(e.GetRXClass().Name!="TDbOpening")throw new InvalidDataException("openingMove non-opening "+mv.handle);
                                var g=Gr(e);
                                g1Before=g.Length>=2?g[1]:Point3d.Origin;
                            }
                            using(var sel=SelectionSet.FromObjectIds(new[]{id})){
                                doc.Editor.Command("_.MOVE",sel,"",new Point3d(0,0,0),new Point3d(mv.delta[0],mv.delta[1],0));
                            }
                            using(var tx=db.TransactionManager.StartTransaction()){
                                var e=Ent(tx,id,mv.mirrorAcrossWall);
                                var g=Gr(e);
                                if(g.Length<3)throw new InvalidDataException("missing opening grips "+mv.handle);
                                if(g.Length>=2){
                                    var expected=new Point3d(g1Before.X+mv.delta[0],g1Before.Y+mv.delta[1],g1Before.Z);
                                    if(g[1].DistanceTo(expected)>2.0)
                                        throw new InvalidDataException("openingMove verify failed "+mv.handle+" got="+g[1]+" want="+expected);
                                }
                                if(mv.reverseHinge && !mv.mirrorAcrossWall)
                                    throw new InvalidDataException("hinge reversal requires opposite swing "+mv.handle);
                                if(mv.mirrorAcrossWall){
                                    var normal=(g[2]-g[1]).CrossProduct(Vector3d.ZAxis).GetNormal();
                                    if(mv.reverseHinge){
                                        var center=g[1]+(g[2]-g[1])*.5;
                                        e.TransformBy(Matrix3d.Rotation(Math.PI,Vector3d.ZAxis,center));
                                    }else using(var plane=new Plane(g[1],normal)){
                                        e.TransformBy(Matrix3d.Mirroring(plane));
                                    }
                                    var after=Gr(e);
                                    if(after.Length<3 || after[0].DistanceTo(g[0])>.01 ||
                                       Math.Abs(after[1].DistanceTo(after[2])-g[1].DistanceTo(g[2]))>.01)
                                        throw new InvalidDataException("door mirror changed aperture "+mv.handle);
                                }
                                tx.Commit();
                            }
                        }
                    }finally{
                        Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("OSMODE",oldSnap);
                        Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("ORTHOMODE",oldOrtho);
                        Autodesk.AutoCAD.ApplicationServices.Core.Application.SetSystemVariable("PICKSTYLE",oldPick);
                    }
                    doc.Editor.Regen();
                }
                if(j.openingUpdates!=null && j.openingUpdates.Length>0){
                    step("opening updates");
                    ApplyOpeningUpdates(doc,j.openingUpdates);
                }

                Furniture(db,j,dir);
                step("opening styles");NormalizeViewScale(doc,j);CalibratePlottedDimensions(doc,dir);
                step("opening positions");
                var captions=j.captions.Where(c=>!String.IsNullOrWhiteSpace(c.number)).ToArray();
                NormalizeOpeningHeights(doc,captions,dir);
                PlaceCaptions(doc,captions,false);
                step("rooms");Rooms(doc,j);
            }
            foreach(var a in j.axes){
                using(var tx=db.TransactionManager.StartTransaction()){var e=(Entity)Ent(tx,donors[a.donor],false).Clone();var id=Append(db,tx,e);
                    var centre=Pt(a.centre);
                    if(a.foldAt!=null){
                        // A28: only the arm runs from the explicit bend to the native circle.
                        e.TransformBy(Matrix3d.Displacement(centre-Gr(e)[1]));
                        var bend=Pt(a.foldAt);
                        var old=(Gr(e)[0]-centre).GetNormal();
                        var arm=bend-centre;
                        if(Math.Abs(Math.Abs(arm.X)-Math.Abs(arm.Y))>.02 || arm.Length<=400)
                            throw new InvalidDataException("Invalid folded axis "+a.key);
                        var grips=Gr(e);
                        int stretch=-1;
                        double travel=0;
                        // Different Tianzheng prototypes expose the stretch grip at different indices.
                        for(int i=0;i<grips.Length && stretch<0;i++){
                            using(var probe=(Entity)e.Clone()){
                                Grip(probe,i,grips[i]+old*10);
                                var pts=Gr(probe);
                                double response=((pts[0]-pts[1])-(grips[0]-grips[1])).DotProduct(old)/10;
                                if(Math.Abs(response)<.001)continue;
                                double delta=(arm.Length-grips[0].DistanceTo(grips[1]))/response;
                                using(var trial=(Entity)e.Clone()){
                                    Grip(trial,i,grips[i]+old*delta);
                                    var check=Gr(trial);
                                    if(((check[0]-check[1])-old*arm.Length).Length<.02){stretch=i;travel=delta;}
                                }
                            }
                        }
                        if(stretch<0)throw new InvalidDataException("Native axis arm cannot be resized "+a.key);
                        Grip(e,stretch,grips[stretch]+old*travel);
                        e.TransformBy(Matrix3d.Displacement(centre-Gr(e)[1]));
                        double turn=Math.Atan2(arm.Y,arm.X)-Math.Atan2(old.Y,old.X);
                        e.TransformBy(Matrix3d.Rotation(turn,Vector3d.ZAxis,centre));
                        var actual=Gr(e);
                        if(actual[0].DistanceTo(bend)>.02 || actual[1].DistanceTo(centre)>.02)
                            throw new InvalidDataException("Native folded axis endpoints differ "+a.key);
                        var lead=new Line(Pt(a.anchor),bend);
                        lead.Layer="A-AXIS";lead.ColorIndex=256;Append(db,tx,lead);
                    } else {
                        // Set the original stem first. The circle grip activates T20's own dogleg.
                        var axisStart=Pt(a.anchor);
                        var direction=(Gr(e)[1]-Gr(e)[0]).GetNormal();
                        var unshifted=axisStart+direction*((centre-axisStart).DotProduct(direction));
                        e.TransformBy(Matrix3d.Displacement(unshifted-Gr(e)[1]));
                        Grip(e,0,axisStart);
                        if(centre.DistanceTo(unshifted)>.01) Grip(e,1,centre);
                        var actual=Gr(e);
                        if(actual[0].DistanceTo(axisStart)>.02 || actual[1].DistanceTo(centre)>.02)
                            throw new InvalidDataException("Native axis grip differs "+a.key);
                    }
                    e.Layer="A-AXIS";e.ColorIndex=256;e.Visible=true;made[a.key]=id.Handle.ToString();tx.Commit();}
            }
            var createdDimHandles=new Dictionary<string,string>(StringComparer.Ordinal);
            var createdDimMeta=new Dictionary<string,Tuple<double,double>>(StringComparer.OrdinalIgnoreCase);
            var scaledDims=new Dictionary<double,List<Tuple<ObjectId,Chain>>>();
            var nodeTests=new List<object>();
            foreach(var d in j.dimensions){
                step(d.key);
                var objectId=Dimension(doc,j,d,donors);
                if(j.verifySharedNodes && d.points.Length>2 && (d.role=="opening" || d.role=="axes"))
                    nodeTests.Add(ProbeDimension(db,objectId,d));
                if(d.scale>0 && Math.Abs(d.scale-100.0)>0.01){
                    double keyScale=Math.Round(d.scale,2);
                    if(!scaledDims.ContainsKey(keyScale))scaledDims[keyScale]=new List<Tuple<ObjectId,Chain>>();
                    scaledDims[keyScale].Add(Tuple.Create(objectId,d));
                }else{
                    SpaceShortValues(db,objectId,d);
                }
                var dh=objectId.Handle.ToString();made.Add(d.key,dh);createdDimHandles.Add(d.key,dh);createdDimMeta[dh]=Tuple.Create(d.scale>0?d.scale:100.0,d.fixedExtLen);
            }
            if(j.verifySharedNodes)
                File.WriteAllText(Path.Combine(dir,"node-tests.json"),Json().Serialize(nodeTests));
            foreach(var kv in scaledDims){
                step("dimension scale 1:"+kv.Key);
                var scaleIds=kv.Value.Select(x=>x.Item1).ToArray();
                using(var sel=SelectionSet.FromObjectIds(scaleIds))
                    doc.Editor.Command("TChScale",kv.Key,sel,"","");
                using(var tx=db.TransactionManager.StartTransaction()){
                    foreach(var item in kv.Value){
                        var e=Ent(tx,item.Item1,true);
                        double curScale;
                        if(!PlanTextProperties.TryGetNumber(e.AcadObject,"Scale",out curScale) || Math.Abs(curScale-kv.Key)>0.1){
                            try{PlanTextProperties.SetProperty(e.AcadObject,"Scale",kv.Key);}catch{}
                        }
                        var d=item.Item2;
                        var pts=d.points.Select(Pt).ToArray();
                        int segN=pts.Length-1;
                        var dimDir=(pts[segN]-pts[0]).GetNormal();
                        var normal=new Vector3d(-dimDir.Y,dimDir.X,0);
                        var oldG=Gr(e);
                        var targetG0=pts[0]+normal*d.offset;
                        if(oldG.Length>=1 && oldG[0].DistanceTo(targetG0)>0.5){
                            var shift=targetG0-oldG[0];
                            Grip(e,0,targetG0);
                            var newG=Gr(e);
                            for(int ti=segN+3;ti<Math.Min(oldG.Length,newG.Length)&&ti<2*segN+3;ti++){
                                if(newG[ti].DistanceTo(oldG[ti])<0.5) Grip(e,ti,oldG[ti]+shift);
                            }
                        }
                        e.RecordGraphicsModified(true);
                    }
                    tx.Commit();
                }
                foreach(var item in kv.Value) SpaceShortValues(db,item.Item1,item.Item2);
            }
            if(createdDimHandles.Count>0){
                step("dimension typography");
                var layouts = j.dimensions.Where(c => c.visibleExtensionStartMM.HasValue).Select(chain =>
                    new VisibleExtensionLayout { handle=made[chain.key], stations=chain.points,
                        baselineDistance=Math.Abs(chain.offset), visibleStart=chain.visibleExtensionStartMM.Value }).ToArray();
                CorrectDimensionGlyphs(db, createdDimHandles.Values.ToArray(), dir, createdDimMeta, layouts);
            }
            // Scaling a copied short chain can reapply a donor's displaced end label.
            foreach(var chain in j.dimensions.Where(c=>c.role=="local" && c.textAlongMM==null && (c.oppositeText==null || c.oppositeText.Length==0))){
                using(var tx=db.TransactionManager.StartTransaction()){
                    var ent=Ent(tx,Id(db,createdDimHandles[chain.key]),true);
                    var g=Gr(ent);int n=chain.points.Length-1;
                    var localDirection=(g[n+2]-g[2]).GetNormal();
                    for(int i=0;i<n;i++){
                        var mid=g[i+2]+(g[i+3]-g[i+2])*.5;
                        var text=g[n+3+i];double dx=(mid-text).DotProduct(localDirection);
                        if(Math.Abs(dx)>.05)Grip(ent,n+3+i,text+localDirection*dx);
                    }
                    tx.Commit();
                }
            }
            foreach(var chain in j.dimensions.Where(c=>c.textAlongMM!=null))
                ShiftMeasuredText(db, Id(db,createdDimHandles[chain.key]), chain);
            step("slope arrows and axes");AddLines(db,j);AdditionalGeometry(db,j);AddOutdoorSymbols(db,j.acBlocks);
            var depthSeeds=LoadAllConstructionTemplateSeeds(db,j);
            try{
                ApplyConstructionDepthModel(db,j,depthSeeds);
                AdditionalGeometry(db,j,true);
                using(var tx=db.TransactionManager.StartTransaction()){
                    foreach(var id in donors.Values)Ent(tx,id,true).Erase();
                    foreach(var r in j.retire){var e=Ent(tx,Id(db,r.h),true);if(e.GetRXClass().Name!=r.type)throw new InvalidDataException("source type "+r.h);e.Erase();}tx.Commit();}
                if(j.columnReplacements.Length>0){step("native columns");HashSet<ObjectId> _ac,_rc;ReplaceColumns(doc,j.columnReplacements,dir,out _ac,out _rc);}
                foreach(var d in j.datums){step("level "+d.value);made["datum-"+d.value]=Mark(db,doc,d).Handle.ToString();}
                InsertNativeFlights(doc,j,step);
                foreach(var s in j.stairJobs){
                    step("stair "+s.handle);
                    Dictionary<string,string> fields;
                    var stairId = Id(db,s.handle);
                    T20DoubleFlight.ReadOrApply(doc,stairId,true,s.rise,s.first,s.second,s.going,s.well,s.flight,s.landing,s.floor,s.hand,out fields);
                    if(s.stairTarget!=null) {
                        using(var tx=db.TransactionManager.StartTransaction()) {
                            var stair=Ent(tx,stairId,true);
                            if(stair.GetRXClass().Name!="TDbRectStair")throw new InvalidDataException("楼梯类型已变化");
                            var gp=Gr(stair);
                            if(gp.Length<11 || Math.Abs(gp[0].Y-gp[1].Y)>.01 || Math.Abs(gp[6].Y-gp[10].Y)<1)
                                throw new InvalidDataException("楼梯局部坐标无法确认");
                            // T20 can retain the second flight's source width after a
                            // successful panel edit. Measure both inner edges independently.
                            if(s.well>2*s.flight && Math.Abs(gp[0].X-gp[1].X)>1 &&
                               Math.Abs(gp[4].Y-gp[5].Y)<.01 && Math.Abs(gp[1].X-gp[0].X-s.well)<.01){
                                double left=gp[0].X+s.flight, right=gp[1].X-s.flight;
                                if(gp[0].X<gp[4].X && gp[4].X<gp[5].X && gp[5].X<gp[1].X &&
                                   Math.Abs(gp[5].X-right)<.01 && Math.Abs(gp[4].X-left)>.01){
                                    var saved=gp[4];
                                    Grip(stair,4,new Point3d(left,saved.Y,saved.Z));
                                    stair.RecordGraphicsModified(true);
                                    var read=Gr(stair);
                                    if(read.Length<11 || Math.Abs(read[4].X-left)>.01 ||
                                       Math.Abs(read[5].X-right)>.01 || read[0].DistanceTo(gp[0])>.01 ||
                                       read[1].DistanceTo(gp[1])>.01)
                                        throw new InvalidDataException("双跑梯梯井夹点与两跑净宽不符 "+s.handle);
                                    step("checked flight inner edge "+s.handle);
                                }
                            }
                            var b=stair.GeometricExtents;
                            if((gp[10].Y>gp[6].Y)!=s.accessNorth)
                                stair.TransformBy(Matrix3d.Rotation(Math.PI,Vector3d.ZAxis,b.MinPoint+(b.MaxPoint-b.MinPoint)*.5));
                            b=stair.GeometricExtents;
                            var low=Pt(s.stairTarget[0]); var high=Pt(s.stairTarget[1]);
                            stair.TransformBy(Matrix3d.Displacement(new Vector3d(low.X-b.MinPoint.X,low.Y-b.MinPoint.Y,0)));
                            stair.RecordGraphicsModified(true);
                            b=stair.GeometricExtents;
                            if(Math.Abs(b.MaxPoint.X-high.X)>.1 || Math.Abs(b.MaxPoint.Y-high.Y)>.1)
                                throw new InvalidDataException("原生平台或梯段进深与计算不符 "+s.handle);
                            tx.Commit();
                        }
                        var attempts=new List<object>();
                        for(int attempt=0;attempt<=2;attempt++){
                            string path=Path.Combine(dir,"list-stair-"+s.handle+"-"+attempt+".txt");
                            var prec=db.Luprec;
                            try { db.Luprec=8; ListProperties(doc,stairId,path); }
                            finally { db.Luprec=prec; }
                            var log=File.ReadAllText(path);
                            var value=System.Text.RegularExpressions.Regex.Match(log,@"楼梯高[ \t]*[:：][ \t]*([\d.]+)");
                            if(!value.Success){attempts.Add(new{attempt,missing=true});break;}
                            double measured=double.Parse(value.Groups[1].Value,System.Globalization.CultureInfo.InvariantCulture);
                            var one=System.Text.RegularExpressions.Regex.Match(log,@"一跑步数[ \t]*[:：][ \t]*(\d+)");
                            var two=System.Text.RegularExpressions.Regex.Match(log,@"二跑步数[ \t]*[:：][ \t]*(\d+)");
                            bool split=one.Success&&two.Success&&int.Parse(one.Groups[1].Value)==s.first&&int.Parse(two.Groups[1].Value)==s.second;
                            bool totalMatches=split&&Math.Abs(measured-s.rise)<=.001;
                            var riserField=System.Text.RegularExpressions.Regex.Match(log,@"踏步高[ \t]*[:：][ \t]*([\d.]+)");
                            double riser=riserField.Success?double.Parse(riserField.Groups[1].Value,System.Globalization.CultureInfo.InvariantCulture):0;
                            int count=s.first+s.second;
                            bool readable=one.Success && two.Success && measured>0 && riser>0 && count>0;
                            bool matches=readable && totalMatches && Math.Abs(riser*count-measured)<=.01
                                && Math.Abs(riser-s.rise/count)<=.001;
                            bool precisionNotice=!matches && split && s.first>0 && s.second>0 && riser>0 &&
                                System.Text.RegularExpressions.Regex.IsMatch(value.Groups[1].Value,@"^\d+\.\d{8,}$") &&
                                System.Text.RegularExpressions.Regex.IsMatch(riserField.Groups[1].Value,@"^\d+\.\d{8,}$") &&
                                Math.Abs(measured-s.rise)<=.100000001 &&
                                Math.Abs(measured-count*riser)<1e-7 &&
                                Math.Abs(riser*100-Math.Round(riser*100))<1e-7 &&
                                Math.Abs(riser-s.rise/(double)count)<=.005000001;
                            attempts.Add(new{attempt,method=attempt==0?"apply":attempt==1?"restore-total":"restore-riser",
                                             measured,expected=s.rise,matches,split,first=one.Groups[1].Value,second=two.Groups[1].Value,
                                             riser,precisionNotice,deltaMM=Math.Round(measured-s.rise,8)});
                            if(matches||precisionNotice||attempt==2||!readable)break;
                            try { T20DoubleFlight.RestoreRise(doc,stairId,s.rise,s.first,s.second,attempt==1,s.going,s.well,s.flight,s.landing); }
                            catch(InvalidOperationException failure) {
                                attempts.Add(new{attempt=attempt+1,cancelled=true,reason=failure.Message});
                                break;
                            }
                        }
                        File.WriteAllText(Path.Combine(dir,"stair-write-"+s.handle+".json"),Json().Serialize(new{job=s,fields=fields,attempts,command="TObjEdit",targetClass="TDbRectStair"}));
                    }
                }
                foreach(var panel in j.panels){step(panel.name);var pd=j.pageDetails.FirstOrDefault(p=>p.name==panel.name);if(pd!=null)PaperSheet(doc,j,panel,pd);else Sheet(doc,j,panel,made);}
                ApplyConstructionDepthPaper(doc,j,depthSeeds);
            }finally{
                CleanupTemplateSeeds(db,depthSeeds);
            }
            if(j.panels.Length>0){
                foreach(var dflt in new[]{"布局1","Layout1"}){if(LayoutManager.Current.GetLayoutId(dflt)!=ObjectId.Null)LayoutManager.Current.DeleteLayout(dflt);}
                LayoutManager.Current.CurrentLayout="Model";
                using(var view=doc.Editor.GetCurrentView()){var c=j.panels[0].center;view.CenterPoint=new Point2d(c[0],c[1]);view.Height=26700;view.Width=40500;doc.Editor.SetCurrentView(view);}
            }
            using(var tx=db.TransactionManager.StartTransaction()){
                foreach(var addition in j.paperNoteAdditions ?? new PaperNoteAddition[0]){
                    var l=(Layout)tx.GetObject(LayoutManager.Current.GetLayoutId(addition.layout),OpenMode.ForRead);
                    var paper=(BlockTableRecord)tx.GetObject(l.BlockTableRecordId,OpenMode.ForWrite);
                    var styles=(TextStyleTable)tx.GetObject(db.TextStyleTableId,OpenMode.ForRead);
                    for(int i=0;i<addition.lines.Length;i++)
                        PaperText(db,tx,paper,styles["FY_HZ"],addition.lines[i],addition.position[0],addition.position[1]-8*i,4);
                }
                foreach(var move in j.referenceGroupMoves ?? new ReferenceGroupMove[0]){
                    if(String.IsNullOrEmpty(move.layer) || move.displacement.Length!=2)throw new InvalidDataException("Reference group move");
                    foreach(var h in move.handles){
                        var e=Ent(tx,Id(db,h),true);
                        if(e.Layer!=move.layer)throw new InvalidDataException("Reference group layer "+h);
                        if(move.quarterTurn){
                        if(!(e is BlockReference)||move.layer!="A-表格"||move.handles.Length!=1)
                            throw new InvalidDataException("Only complete original schedules can turn");
                        var ext=e.GeometricExtents;
                        e.TransformBy(Matrix3d.Rotation(Math.PI/2,Vector3d.ZAxis,
                            ext.MinPoint+(ext.MaxPoint-ext.MinPoint)*.5));
                    }
                    e.TransformBy(Matrix3d.Displacement(new Vector3d(move.displacement[0],move.displacement[1],0)));
                    }
                }
                tx.Commit();
            }
            LayoutDimensionChains(db, j.dimensionChainLayouts);
            PlaceDimensionText(db, j.shortValuePlacements, createdDimHandles, j.dimensionChainLayouts);
            if(checkedPairs.Count>0) CompactCoincidentLines(db,checkedPairs,dir);
            GroupFurniture(db,j.furnitureSets,dir);
            step("save");doc.Editor.Regen();db.SaveAs(Path.Combine(dir,"candidate.dwg"),DwgVersion.Current);
            File.WriteAllText(Path.Combine(dir,"written.json"),Json().Serialize(made));
            currentStage=st;
        }catch{currentStage=st;throw;}
    }

    [CommandMethod("SOURCEPLANWRITE")]public static void Write(){
        string dir=Folder(),stage="input";try{
            WriteIn(App.DocumentManager.MdiActiveDocument,dir,out stage);
            File.WriteAllText(Path.Combine(dir,"done"),"OK");
        }catch(System.Exception e){File.WriteAllText(Path.Combine(dir,"problem.txt"),stage+" "+e.ToString());}
    }
}


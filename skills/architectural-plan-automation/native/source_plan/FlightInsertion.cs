using System;
using System.Collections.Generic;
using System.Linq;
using System.IO;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;

public class FlightInsertion {
    public string kind, cut, hand, level, key;
    public double[] origin;
    public double[][] bounds;
    public bool turnAtOrigin;
    public double rise, inner, outer, startAngle, sweep, going, landing, well, width;
    public int count, first, second;
    public string[] members;
}

public static partial class T20DoubleFlight {
    public static ObjectId CreateArc(Document doc, FlightInsertion a) {
        if(!(a.inner>0 && a.outer>a.inner && a.rise>0 && a.count>=2 && a.sweep>0 && a.sweep<=360))
            throw new InvalidDataException("圆弧梯段参数越界");
        var db=doc.Database;
        var ids=new HashSet<ObjectId>();
        ObjectEventHandler added=(sender,args)=>{
            if(args.DBObject.GetRXClass().Name=="TDbArcStair")ids.Add(args.DBObject.ObjectId);
        };
        var point=new Point3d(a.origin[0],a.origin[1],0);
        db.ObjectAppended+=added;
        try {doc.Editor.Command("TAStair",point,"");}
        finally {db.ObjectAppended-=added;}
        var id=ids.Single(i=>!i.IsNull&&!i.IsErased);
        EditNative(doc,id,delegate(IntPtr h) {
            Select(h,5062,"内圆定位");
            int turn=a.hand=="顺时针"?5052:5053;
            var caption=Caption(Field(h,turn,"Button"));
            if(caption.Trim()!=a.hand)throw new InvalidDataException("圆弧梯方向");
            Select(h,turn,caption);
            Select(h,5031,"需要 3D");
            Select(h,5032,"需要 2D");
            SetNumber(h,5040,a.inner);
            SetNumber(h,5027,a.outer-a.inner);
            SetNumber(h,5054,a.startAngle);
            SetNumber(h,5055,a.sweep);
            SetNumber(h,5026,a.rise);
            SetNumber(h,5030,a.count);
            Select(h,new Dictionary<string,int>{{"上剖断",5134},{"下剖断",5034},{"无剖断",5033},{"双剖断",5035}}[a.cut],a.cut);
            CheckNumber(h,5040,a.inner,.01);
            CheckNumber(h,5041,a.outer,.01);
            CheckNumber(h,5054,a.startAngle,.01);
            CheckNumber(h,5055,a.sweep,.01);
            CheckNumber(h,5026,a.rise,.01);
            CheckNumber(h,5030,a.count,0);
            CheckNumber(h,5029,a.rise/a.count,.011);
        },true,"圆弧梯段");
        return id;
    }
}

public partial class SourcePlan {
    static void InsertNativeFlights(Document doc,Job job,Action<string> step,HashSet<ObjectId> roots=null) {
        var db=doc.Database;
        foreach(var a in job.nativeFlights??new FlightInsertion[0]){
            step("create "+a.kind+" "+a.key);
            if(a.kind!="TAStair" && a.kind!="TRStair")throw new InvalidDataException("梯段类型");
            var arc=a.kind=="TAStair";
            var target=arc?T20DoubleFlight.CreateArc(doc,a):T20DoubleFlight.Create(doc,
                Pt(a.origin),a.rise,a.first,a.second,a.going,a.well,a.width,a.landing,a.level,a.hand);
            using(var sel=Autodesk.AutoCAD.EditorInput.SelectionSet.FromObjectIds(new[]{target}))
                doc.Editor.Command("TChScale",100,sel,"","");
            using(var tx=db.TransactionManager.StartTransaction()){
                var stair=Ent(tx,target,true);
                if(stair.GetRXClass().Name!=(arc?"TDbArcStair":"TDbRectStair"))throw new InvalidDataException("梯段类型不符");
                var g=Gr(stair);
                if(g.Length<5 || g[0].DistanceTo(Pt(a.origin))>.1 || (arc &&
                    (Math.Abs(g[1].DistanceTo(g[0])-a.inner)>.1 || Math.Abs(g[2].DistanceTo(g[0])-a.outer)>.1 ||
                     Math.Abs(g[3].Z-g[0].Z-a.rise)>.2)))throw new InvalidDataException("原生梯段位置或高度不符 "+a.key);
                if(!arc && a.bounds!=null){
                    if(a.turnAtOrigin){
                        stair.TransformBy(Matrix3d.Rotation(Math.PI,Vector3d.ZAxis,g[0]));
                        stair.RecordGraphicsModified(true);
                    }
                    var ext=stair.GeometricExtents;
                    var start=Pt(a.bounds[0]);var end=Pt(a.bounds[1]);
                    if(ext.MinPoint.X<start.X-.1 || ext.MinPoint.Y<start.Y-.1 ||
                       ext.MaxPoint.X>end.X+.1 || ext.MaxPoint.Y>end.Y+.1)
                        throw new InvalidDataException("原生楼梯超出已核梯间 "+a.key);
                }
                stair.Layer="A-楼梯";stair.ColorIndex=256;
                if(a.members==null || a.members.Length<4)throw new InvalidDataException("未绑定源梯线");
                foreach(var x in a.members){
                    var old=Ent(tx,Id(db,x),true);
                    if(old.Layer!="A-楼梯" || !(old is Line || old is Arc || old is Polyline))
                        throw new InvalidDataException("源梯线类型或用途不符 "+x);
                    if(roots!=null && !roots.Remove(old.ObjectId))throw new InvalidDataException("未核销的楼梯源线 "+x);
                    old.Erase();
                }
                tx.Commit();
            }
            if(roots!=null && !roots.Add(target))throw new InvalidDataException("重复楼梯 "+a.key);
            step("native "+a.key+" "+target.Handle);
        }
    }
}

using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using Autodesk.AutoCAD.DatabaseServices;

// NC06 / NC07: only an assigned, unassociated model-space stair edge can
// replace another whole straight edge with identical visible properties.
public sealed class CoincidentPair {
    public string keep {get;set;}
    public string drop {get;set;}
    public string originalLayer {get;set;}
    public string targetLayer {get;set;}
    public double[][] ends {get;set;}
    public string outcome {get;set;}
}
public partial class SourcePlan {
    static bool SameEdge(Database db,Transaction tx,CoincidentPair p,string layer) {
        var a=Ent(tx,Id(db,p.keep),false) as Line;
        var b=Ent(tx,Id(db,p.drop),false) as Line;
        if(a==null||b==null||a.ObjectId==b.ObjectId||a.Length<0.01)return false;
        foreach(var e in new[]{a,b}){
            if(e.OwnerId!=Model(db)||e.GetRXClass().Name!="AcDbLine"||e.Layer!=layer||
               !e.Visible||e.Thickness!=0||e.XData!=null||!e.ExtensionDictionary.IsNull||
               e.GetPersistentReactorIds().Count!=0)return false;
            var l=(LayerTableRecord)tx.GetObject(e.LayerId,OpenMode.ForRead);
            if(l.IsLocked||l.IsOff||l.IsFrozen||!l.IsPlottable||l.IsDependent)return false;
        }
        if(!a.Color.Equals(b.Color)||a.LineWeight!=b.LineWeight||a.LinetypeId!=b.LinetypeId||
           a.LinetypeScale!=b.LinetypeScale||!a.Transparency.Equals(b.Transparency)||
           a.MaterialId!=b.MaterialId||a.PlotStyleNameId!=b.PlotStyleNameId||
           !a.Normal.Equals(b.Normal))return false;
        // Keep direction as well as endpoints: reversed pattern origins can matter.
        var x=p.ends[0];var y=p.ends[1];
        return a.StartPoint.DistanceTo(b.StartPoint)<1e-6&&a.EndPoint.DistanceTo(b.EndPoint)<1e-6&&
            a.StartPoint.DistanceTo(new Autodesk.AutoCAD.Geometry.Point3d(x[0],x[1],x[2]))<1e-6&&
            a.EndPoint.DistanceTo(new Autodesk.AutoCAD.Geometry.Point3d(y[0],y[1],y[2]))<1e-6;
    }
    static List<CoincidentPair> CheckCoincidentLines(Database db,Job job){
        var pairs=(job.coincidentLines??new CoincidentPair[0]).ToList();
        if(pairs.Count==0)return pairs;
        var set=new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach(var p in pairs){
            p.outcome="retained-source";
            if(job.sourceSHA256!=job.rootSourceSHA256||String.IsNullOrEmpty(job.rootSourceSHA256)||
               p.targetLayer!="A-楼梯"||!set.Add(p.keep)||!set.Add(p.drop)||
               new[]{p.keep,p.drop}.Any(h=>job.layers.Count(i=>i.h==h&&i.type=="AcDbLine"&&i.layer==p.targetLayer)!=1||
                (job.sourceChanges??new SourceChange[0]).Any(i=>String.Equals(i.handle,h,StringComparison.OrdinalIgnoreCase))))continue;
            try{
                using(var tx=db.TransactionManager.StartTransaction()){
                    if(SameEdge(db,tx,p,p.originalLayer))p.outcome="eligible";
                }
            }catch(System.Exception ex){p.outcome="retained-source "+ex.Message;}
        }
        return pairs;
    }
    static void CompactCoincidentLines(Database db,List<CoincidentPair> pairs,string dir){
        foreach(var p in pairs.Where(z=>z.outcome=="eligible")){
            p.outcome="retained-final";
            try{
                using(var tx=db.TransactionManager.StartTransaction()){
                    if(!SameEdge(db,tx,p,p.targetLayer))continue;
                    Ent(tx,Id(db,p.drop),true).Erase();
                    var saved=Ent(tx,Id(db,p.keep),false) as Line;
                    if(saved==null||saved.IsErased||!saved.Visible)continue;
                    tx.Commit();
                    p.outcome="compacted";
                }
            }catch(System.Exception ex){p.outcome="retained-final "+ex.Message;}
        }
        File.WriteAllText(Path.Combine(dir,"coincident-lines.json"),Json().Serialize(pairs));
    }
}

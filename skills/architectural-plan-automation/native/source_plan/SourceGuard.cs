using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using Autodesk.AutoCAD.DatabaseServices;

public class SourceChange {
    public string handle {get;set;}
    public string type {get;set;}
    public string operation {get;set;}
    public string purpose {get;set;}
    public string floor {get;set;}
    public string reason {get;set;}
    public string evidence {get;set;}
    public bool approved {get;set;}
    public string group {get;set;}
}
public partial class SourcePlan {
    static void CheckSourceRemoval(Database db, string root, string source, SourceChange[] changes,
        Item[] retire, NativeStairInput[] flights, ColumnReplacement[] columns, string[] openings) {
        // Daily and frozen jobs predate the root-source contract.
        if (root == null && changes == null) return;
        var ops = new Dictionary<string,string>(StringComparer.OrdinalIgnoreCase);
        foreach(var r in retire??new Item[0])ops.Add(r.h,"retire");
        foreach(var s in flights??new NativeStairInput[0])
            foreach(var h in s.originalLines??new string[0])ops.Add(h,"stairs");
        foreach(var c in columns??new ColumnReplacement[0])
            if(!String.IsNullOrEmpty(c.handle)&&(c.retireSource??true))ops.Add(c.handle,"column");
        foreach(var h in openings??new string[0])ops.Add(h,"opening");
        if(ops.Count==0)return;
        if(root==null || root!=source || !System.Text.RegularExpressions.Regex.IsMatch(root,@"\A[A-Fa-f0-9]{64}\z"))
            throw new InvalidDataException("Missing original DWG identity");
        var auth=(changes??new SourceChange[0]).ToDictionary(x=>x.handle,StringComparer.OrdinalIgnoreCase);
        using(var tx=db.TransactionManager.StartTransaction()){
            foreach(var pair in ops){
                SourceChange a;
                var e=Ent(tx,Id(db,pair.Key),false);
                string t=e.GetRXClass().Name;
                if(e.OwnerId!=Model(db)|| !auth.TryGetValue(pair.Key,out a) || !a.approved || a.operation!=pair.Value ||
                   a.type!=t || String.IsNullOrWhiteSpace(a.reason)||String.IsNullOrWhiteSpace(a.floor)||String.IsNullOrWhiteSpace(a.evidence))
                    throw new InvalidDataException("Unapproved source removal "+pair.Key);
                bool ok=false;
                if(pair.Value=="retire"){
                    ok = (a.purpose=="oldDimension" && new[]{"TDbDimension2","AcDbAlignedDimension","AcDbRotatedDimension"}.Contains(t))
                      || (a.purpose=="roomArea" && e.Layer.Contains("面积") && new[]{"AcDbText","AcDbMText","TDbText"}.Contains(t))
                      || (a.purpose=="frame" && new[]{"A-图框","图框","TITLE"}.Contains(e.Layer) && new[]{"AcDbLine","AcDbPolyline","AcDbBlockReference"}.Contains(t))
                      || (a.purpose=="fill" && t=="AcDbHatch" && new[]{"A-填充","填充","HATCH"}.Contains(e.Layer));
                } else if(pair.Value=="opening") ok=t=="TDbOpening"&&a.purpose=="openingRevision";
                else if(!String.IsNullOrWhiteSpace(a.group)){
                    bool line=t=="AcDbLine"||t=="AcDbPolyline";
                    ok=pair.Value=="stairs" ? line&&a.purpose=="stairOutline" :
                        (line||t=="AcDbBlockReference")&&a.purpose=="columnOutline";
                }
                if(!ok)throw new InvalidDataException("Protected source object "+pair.Key);
            }
        }
    }
}

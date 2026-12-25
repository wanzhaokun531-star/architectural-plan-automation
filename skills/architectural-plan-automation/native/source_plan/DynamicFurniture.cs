using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Autodesk.AutoCAD.DatabaseServices;

// Y09: isolate the authoring record and the static descendants as one dependency graph.
// Keep the original insert, its transform and its public dynamic parameters.
public partial class SourcePlan {
    // Wblock round-trips real stretch distances with sub-nanometre rounding.
    // Visibility, flip states and all non-floating parameter types stay exact.
    static bool SameFurnitureProp(object a,object b) {
        return Object.Equals(a,b)||(a is double && b is double && Math.Abs((double)a-(double)b)<=1e-9);
    }
    static Dictionary<string,object> FurnitureProps(BlockReference br) {
        var result=new Dictionary<string,object>();
        using(var props=br.DynamicBlockReferencePropertyCollection)
        foreach(DynamicBlockReferenceProperty p in props) {
            if(p.ReadOnly) continue;
            if(!(p.Value is double || p.Value is short || p.Value is int || p.Value is string ||
                 p.Value is Autodesk.AutoCAD.Geometry.Point3d || p.Value is Autodesk.AutoCAD.Geometry.Point2d))
                throw new InvalidDataException("Unsupported property "+p.PropertyName);
            result.Add(p.PropertyName,p.Value);
        }
        return result;
    }
    static void GatherFurniture(Transaction tx,ObjectId id,HashSet<ObjectId> graph,bool root) {
        if(!graph.Add(id))return;
        var def=(BlockTableRecord)tx.GetObject(id,OpenMode.ForRead);
        if(def.IsFromExternalReference || def.IsLayout || (!root && (def.IsAnonymous||def.IsDynamicBlock)))
            throw new InvalidDataException("Unsupported dependency "+def.Name);
        foreach(ObjectId m in def) {
            var e=tx.GetObject(m,OpenMode.ForRead) as Entity;
            if(e==null || !(e is Curve || e is BlockReference || e is Hatch || e is Solid ||
                 e.GetRXClass().Name.StartsWith("AcDbBlock")))
                throw new InvalidDataException("Mixed member "+m.Handle);
            var child=e as BlockReference;
            if(child!=null){
                if(child.IsDynamicBlock || child.AttributeCollection.Count!=0)
                    throw new InvalidDataException("Unresolved nested insert "+e.Handle);
                GatherFurniture(tx,child.BlockTableRecord,graph,false);
            }
        }
    }
    static ObjectId PrivateFurnitureFamily(Database db,Transaction tx,ObjectId src,List<object> mapping) {
        var graph=new HashSet<ObjectId>();
        GatherFurniture(tx,src,graph,true);
        var dest=(BlockTable)tx.GetObject(db.BlockTableId,OpenMode.ForRead);
        using(var temp=new Database(true,true))
        using(var outward=new IdMapping())
        using(var inward=new IdMapping()){
            db.WblockCloneObjects(new ObjectIdCollection(new[]{src}),temp.BlockTableId,outward,DuplicateRecordCloning.Ignore,false);
            using(var t=temp.TransactionManager.StartTransaction()){
                foreach(var id in graph){
                    var def=(BlockTableRecord)t.GetObject(outward[id].Value,OpenMode.ForWrite);
                    string name=def.Name+"$Y09"+src.Handle;
                    if(dest.Has(name))throw new InvalidDataException("Occupied isolated name "+name);
                    def.Name=name;
                    foreach(ObjectId m in def){
                        var e=(Entity)t.GetObject(m,OpenMode.ForRead);
                        if(!e.Visible || !(e is Curve||e is Hatch||e is Solid||e is BlockReference))continue;
                        if(e.Layer!="0"||e.ColorIndex!=256){
                            e.UpgradeOpen();e.Layer="0";e.ColorIndex=256;
                        }
                    }
                }
                t.Commit();
            }
            temp.WblockCloneObjects(new ObjectIdCollection(new[]{outward[src].Value}),db.BlockTableId,inward,DuplicateRecordCloning.Ignore,false);
            foreach(var id in graph){
                var dst=inward[outward[id].Value].Value;
                var source=(BlockTableRecord)tx.GetObject(id,OpenMode.ForRead);
                var target=(BlockTableRecord)tx.GetObject(dst,OpenMode.ForRead);
                if(dst==id||source.Cast<ObjectId>().Count()!=target.Cast<ObjectId>().Count())
                    throw new InvalidDataException("Furniture topology changed");
                foreach(ObjectId m in source){
                    var other=inward[outward[m].Value].Value;
                    if(tx.GetObject(other,OpenMode.ForRead).OwnerId!=dst)
                        throw new InvalidDataException("Invalid member mapping");
                    mapping.Add(new{source=m.Handle.ToString(),target=other.Handle.ToString()});
                }
            }
            return inward[outward[src].Value].Value;
        }
    }
    static bool NeedsY09(Transaction tx,ObjectId definition,int depth) {
        if(depth>10)return false;
        var def=(BlockTableRecord)tx.GetObject(definition,OpenMode.ForRead);
        foreach(ObjectId id in def) {
            var e=tx.GetObject(id,OpenMode.ForRead) as Entity;
            if(e==null||!e.Visible||!(e is Curve||e is Hatch||e is Solid||e is BlockReference))continue;
            if(e.Layer!="0"||e.ColorIndex!=256)return true;
            if(e is BlockReference&&NeedsY09(tx,((BlockReference)e).BlockTableRecord,depth+1))return true;
        }
        return false;
    }
    static List<object> DynamicFurniture(Database db,List<ObjectId> normal) {
        var report=new List<object>();
        foreach(var id in normal){
            using(var tx=db.TransactionManager.StartTransaction()){
                var br=tx.GetObject(id,OpenMode.ForRead) as BlockReference;
                if(br==null||!br.IsDynamicBlock || br.DynamicBlockTableRecord.IsNull)continue;
                var source=br.DynamicBlockTableRecord;
                var original=(BlockTableRecord)tx.GetObject(source,OpenMode.ForRead);
                if(original.Name.Contains("$Y09")) continue;
                var family=new HashSet<ObjectId>(original.GetAnonymousBlockIds().Cast<ObjectId>()){source};
                var members=new List<ObjectId>();
                var protectedRefs=new List<string>();
                foreach(var def in family){
                    var record=(BlockTableRecord)tx.GetObject(def,OpenMode.ForRead);
                    foreach(ObjectId refId in record.GetBlockReferenceIds(true,true)){
                        if(normal.Contains(refId))members.Add(refId);
                        else protectedRefs.Add(refId.Handle.ToString());
                    }
                }
                if(members.Count==0||members[0]!=id)continue;
                var mapping=new List<object>();
                var results=new List<object>();
                try {
                    var all=members.Select(k=>(BlockReference)tx.GetObject(k,OpenMode.ForRead)).ToList();
                    if(all.Any(r=>r.AttributeCollection.Count!=0||!r.IsDynamicBlock||r.DynamicBlockTableRecord!=source))
                        throw new InvalidDataException("Family identity or attributes require review");
                    var tables=all.Select(FurnitureProps).ToList();
                    if(!all.Any(r=>NeedsY09(tx,r.BlockTableRecord,0)))continue;
                    if(tables.Any(t=>t.Count==0))continue;
                    var privateId=PrivateFurnitureFamily(db,tx,source,mapping);
                    var isolated=(BlockTableRecord)tx.GetObject(privateId,OpenMode.ForRead);
                    if(!isolated.IsDynamicBlock)throw new InvalidDataException("Missing authoring data");
                    foreach(var root in all){
                        var props=tables[all.IndexOf(root)];
                        var bounds=root.GeometricExtents;
                        var before=root.Name;
                        var transform=root.BlockTransform;
                        root.UpgradeOpen();
                        root.BlockTableRecord=privateId;
                        if(!root.IsDynamicBlock||root.DynamicBlockTableRecord!=privateId)
                            throw new InvalidDataException("Private insert not dynamic");
                        // Rebuild evaluated geometry before reapplying visibility and stretch parameters.
                        root.ResetBlock();
                        for(int pass=0;pass<2;pass++)
                        using(var collection=root.DynamicBlockReferencePropertyCollection)
                        foreach(DynamicBlockReferenceProperty p in collection)
                            if(!p.ReadOnly&&!SameFurnitureProp(p.Value,props[p.PropertyName]))p.Value=props[p.PropertyName];
                        var check=FurnitureProps(root);
                        if(check.Count!=props.Count||check.Any(p=>!SameFurnitureProp(p.Value,props[p.Key])))
                            throw new InvalidDataException("Changed dynamic properties "+root.Handle);
                        if(!root.BlockTransform.IsEqualTo(transform))
                            throw new InvalidDataException("Changed transform "+root.Handle);
                        var ext=root.GeometricExtents;
                        var drift=Math.Max(ext.MinPoint.DistanceTo(bounds.MinPoint),ext.MaxPoint.DistanceTo(bounds.MaxPoint));
                        if(drift>.01)throw new InvalidDataException("Extents drift "+drift+" at "+root.Handle);
                        if(NeedsY09(tx,root.BlockTableRecord,0))
                            throw new InvalidDataException("Active definition still has layer overrides "+root.Handle);
                        results.Add(new{handle=root.Handle.ToString(),before,after=root.Name,
                            properties=check.ToDictionary(p=>p.Key,p=>Convert.ToString(p.Value,System.Globalization.CultureInfo.InvariantCulture))});
                    }
                    var name=isolated.Name;
                    tx.Commit();
                    report.Add(new{family=source.Handle.ToString(),name,protectedRefs,mapping,results,applied=true});
                }catch(System.Exception ex){
                    report.Add(new{family=source.Handle.ToString(),protectedRefs,targets=members.Select(i=>i.Handle.ToString()).ToArray(),applied=false,reason=ex.Message});
                }
            }
        }
        return report;
    }
}

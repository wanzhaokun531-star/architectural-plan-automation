using System;
using System.Linq;
using System.Collections.Generic;
using System.IO;
using Autodesk.AutoCAD.DatabaseServices;
public partial class SourcePlan {
    static void Furniture(Database db,Job j,string dir) {
        var normal=j.layers.Where(x=>x.layer=="A-家具"||x.layer=="A-洁具、厨具").Select(x=>Id(db,x.h)).ToList();
        var protectedDefs=new HashSet<ObjectId>();var targetDefs=new HashSet<ObjectId>();
        var dynamicFamilies=DynamicFurniture(db,normal);
        using(var tx=db.TransactionManager.StartTransaction()){
            var table=(BlockTable)tx.GetObject(db.BlockTableId,OpenMode.ForRead);
            Action<ObjectId,HashSet<ObjectId>> visit=null;
            visit=(id,seen)=>{
                var br=tx.GetObject(id,OpenMode.ForRead) as BlockReference;if(br==null)return;
                var def=br.BlockTableRecord;if(!seen.Add(def))return;
                var block=(BlockTableRecord)tx.GetObject(def,OpenMode.ForRead);
                if(block.IsFromExternalReference)return;
                foreach(ObjectId member in block)visit(member,seen);
            };
            foreach(ObjectId id in table){
                var block=(BlockTableRecord)tx.GetObject(id,OpenMode.ForRead);if(!block.IsLayout)continue;
                foreach(ObjectId ent in block)visit(ent,normal.Contains(ent)?targetDefs:protectedDefs);
            }
            int updated=0;var shared=new List<string>();
            var copies=new Dictionary<ObjectId,ObjectId>();
            // Never edit a shared definition through a layout, dynamic family or xref.
            Func<ObjectId,bool> eligible=null;
            eligible=id=>{
                var block=(BlockTableRecord)tx.GetObject(id,OpenMode.ForRead);
                if(block.IsFromExternalReference||(block.IsAnonymous&&!block.Name.StartsWith("*U"))||block.IsDynamicBlock||block.IsLayout)return false;
                foreach(ObjectId member in block){
                    var e=tx.GetObject(member,OpenMode.ForRead) as Entity;
                    var child=e as BlockReference;
                    if(child!=null && (child.IsDynamicBlock||!eligible(child.BlockTableRecord)))return false;
                    if(e==null||e.GetRXClass().Name.StartsWith("TDb"))return false;
                }
                return true;
            };
            foreach(var id in normal){
                var root=tx.GetObject(id,OpenMode.ForRead) as BlockReference;
                if(root!=null && (root.IsDynamicBlock||!eligible(root.BlockTableRecord))){
                    shared.Add(root.Name);visit(id,protectedDefs);
                }
            }
            Action<BlockReference> inherit=null;
            inherit=br=>{
                var id=br.BlockTableRecord;
                ObjectId mapped;
                if(!copies.TryGetValue(id,out mapped)){
                    var src=(BlockTableRecord)tx.GetObject(id,OpenMode.ForRead);
                    var dst=src;
                    if(protectedDefs.Contains(id)){
                        string name=src.IsAnonymous?"*U":src.Name+"$Y09";
                        if(!src.IsAnonymous&&table.Has(name))throw new InvalidDataException("Existing protected furniture alias "+name);
                        if(!table.IsWriteEnabled)table.UpgradeOpen();
                        dst=new BlockTableRecord{Name=name,Origin=src.Origin,Units=src.Units,BlockScaling=src.BlockScaling,Explodable=src.Explodable};
                        table.Add(dst);tx.AddNewlyCreatedDBObject(dst,true);
                        var members=new ObjectIdCollection();
                        foreach(ObjectId m in src)members.Add(m);
                        using(var map=new IdMapping())
                        if(members.Count>0)db.DeepCloneObjects(members,dst.ObjectId,map,false);
                        if(dst.Cast<ObjectId>().Count()!=members.Count)throw new InvalidDataException("Furniture clone member count");
                    }
                    mapped=dst.ObjectId;copies[id]=mapped;
                    foreach(ObjectId member in dst){
                        var entity=(Entity)tx.GetObject(member,OpenMode.ForRead);
                        if(!(entity is Curve||entity is Solid||entity is Hatch||entity is BlockReference)||!entity.Visible)continue;
                        if(entity.Layer!="0"||entity.ColorIndex!=256){
                            if(!entity.IsWriteEnabled)entity.UpgradeOpen();
                            entity.Layer="0";entity.ColorIndex=256;updated++;
                        }
                        if(entity is BlockReference)inherit((BlockReference)entity);
                    }
                }
                if(mapped!=id){
                    if(!br.IsWriteEnabled)br.UpgradeOpen();
                    br.BlockTableRecord=mapped;
                }
            };
            foreach(var id in normal){
                var br=tx.GetObject(id,OpenMode.ForRead) as BlockReference;
                if(br!=null&&!shared.Contains(br.Name))inherit(br);
            }
            tx.Commit();File.WriteAllText(Path.Combine(dir,"furniture.json"),Json().Serialize(new{objects=normal.Count,definitions=targetDefs.Count,updated,isolated=copies.Count(x=>x.Key!=x.Value),shared,dynamicFamilies}));
        }
    }
}

using System;
using System.Linq;
using System.Collections.Generic;
using System.IO;
using Autodesk.AutoCAD.DatabaseServices;
public partial class SourcePlan {
    static void Furniture(Database db,Job j,string dir) {
        var normal=j.layers.Where(x=>x.layer=="A-家具"||x.layer=="A-洁具、厨具").Select(x=>Id(db,x.h)).ToList();
        var protectedDefs=new HashSet<ObjectId>();var targetDefs=new HashSet<ObjectId>();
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
            foreach(var id in targetDefs){
                var block=(BlockTableRecord)tx.GetObject(id,OpenMode.ForRead);
                if(protectedDefs.Contains(id)||block.IsFromExternalReference){shared.Add(block.Name);continue;}
                foreach(ObjectId member in block){var entity=tx.GetObject(member,OpenMode.ForRead) as Entity;if(entity==null||entity is AttributeDefinition)continue;
                    if(entity.Layer=="0"&&entity.ColorIndex==256)continue;
                    entity.UpgradeOpen();entity.Layer="0";entity.ColorIndex=256;updated++;
                }
            }
            tx.Commit();File.WriteAllText(Path.Combine(dir,"furniture.json"),Json().Serialize(new{objects=normal.Count,definitions=targetDefs.Count,updated,shared}));
        }
    }
}

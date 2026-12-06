using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Geometry;
public partial class SourcePlan{
    static ObjectId Piece(Database db,ObjectId prototype,Point3d[] pts,double offset,string layer){
        using(var tx=db.TransactionManager.StartTransaction()){
            var space=(BlockTableRecord)tx.GetObject(Model(db),OpenMode.ForWrite);
            var p=Ent(tx,prototype,false);var proto=Gr(p);int n=pts.Length-1;
            if(proto.Length!=2*n+3&&proto.Length!=2*n+6)throw new InvalidDataException("native dimension topology");
            var e=(Entity)p.Clone();var id=Append(db,tx,e);var dir=(pts[n]-pts[0]).GetNormal();var prev=(proto[n+2]-proto[2]).GetNormal();
            var ap=Math.Atan2(dir.Y,dir.X)-Math.Atan2(prev.Y,prev.X);e.TransformBy(Matrix3d.Rotation(ap,Vector3d.ZAxis,proto[2]));
            e.TransformBy(Matrix3d.Displacement(pts[0]-Gr(e)[2]));e.Layer=layer;e.ColorIndex=256;e.Visible=true;
            var g=Gr(e);var normal=new Vector3d(-dir.Y,dir.X,0);
            for(int i=0;i<=n;i++)if((pts[i]-g[i+2]).DotProduct(dir)<-1e-7)Grip(e,i+2,pts[i]);
            for(int i=n;i>=0;i--)if((pts[i]-g[i+2]).DotProduct(dir)>=-1e-7)Grip(e,i+2,pts[i]);
            Grip(e,0,pts[0]+normal*offset);
            var origNormal=new Vector3d(-prev.Y,prev.X,0);double txt=(proto[n+3]-proto[0]).DotProduct(origNormal);
            for(int i=0;i<n;i++){var middle=pts[i]+(pts[i+1]-pts[i])*.5;Grip(e,n+3+i,middle+normal*(offset+txt));}
            tx.Commit();return id;
        }
    }
    static void SpaceShortValues(Database db, ObjectId id, Chain chain){
        if(chain.oppositeText==null || chain.oppositeText.Length==0)return;
        using(var tx=db.TransactionManager.StartTransaction()){
            var entity=Ent(tx,id,true);
            int n=chain.points.Length-1;
            var grips=Gr(entity);
            var direction=(grips[n+2]-grips[2]).GetNormal();
            var normal=new Vector3d(-direction.Y,direction.X,0);
            foreach(int segment in chain.oppositeText){
                int i=n+3+segment;
                double distance=(grips[i]-grips[0]).DotProduct(normal);
                if(Math.Abs(distance)<10)throw new InvalidDataException("Unexpected native value position "+chain.key);
                var opposite=grips[i]-normal*(2*distance);
                Grip(entity,i,opposite);
            }
            tx.Commit();
        }
    }
    static ObjectId Dimension(Document doc,Job j,Chain d,Dictionary<string,ObjectId> donors){
        var db=doc.Database;var pts=d.points.Select(Pt).ToArray();int n=pts.Length-1;
        var lyr=(d.role=="total"||d.role=="axes")?"A-AXIS":"PUB_DIM";
        ObjectId current;
        if(j.donors.ContainsKey(n.ToString())){
            current=Piece(db,donors[j.donors[n.ToString()]],pts,d.offset,lyr);
        }else{
            var availSizes=new List<int>();
            foreach(var dk in j.donors.Keys){int sz;if(int.TryParse(dk,out sz)&&sz>0&&sz<=n)availSizes.Add(sz);}
            availSizes.Sort();
            var dp=new int[n+1];var choice=new int[n+1];
            for(int k=1;k<=n;k++){
                dp[k]=int.MaxValue/2;
                foreach(int sz in availSizes){
                    if(sz<=k && dp[k-sz]+1<dp[k]){dp[k]=dp[k-sz]+1;choice[k]=sz;}
                }
            }
            if(choice[n]<=0)throw new InvalidDataException("cannot partition dimension segments "+d.key+" n="+n);
            var chunkSizes=new List<int>();
            for(int rem=n;rem>0;rem-=choice[rem])chunkSizes.Add(choice[rem]);
            chunkSizes.Reverse();
            var pieces=new List<ObjectId>();
            int pos=0;
            foreach(int sz in chunkSizes){
                var subPts=new Point3d[sz+1];
                Array.Copy(pts,pos,subPts,0,sz+1);
                pieces.Add(Piece(db,donors[j.donors[sz.ToString()]],subPts,d.offset,lyr));
                pos+=sz;
            }
            current=pieces[0];
            foreach(var next in pieces.Skip(1)){
                var before=Whole(db);
                using(var s1=SelectionSet.FromObjectIds(new[]{current}))
                using(var s2=SelectionSet.FromObjectIds(new[]{next}))
                    doc.Editor.Command("TMergeDim",s1,s2,"");
                var after=Whole(db);var matches=after.Where(x=>!before.Contains(x)||x==current||x==next).ToArray();
                if(matches.Length!=1||before.Count-after.Count!=1)throw new InvalidDataException("whole native dimension merge "+d.key+" candidates="+matches.Length+" count delta="+(before.Count-after.Count));
                current=matches[0];
            }
        }
        return current;
    }
}

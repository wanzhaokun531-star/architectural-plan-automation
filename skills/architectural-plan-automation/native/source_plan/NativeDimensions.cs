using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.EditorInput;
using Autodesk.AutoCAD.Geometry;
public sealed class DimensionChainLayout
{
    public string handle { get; set; }
    public double[][] stations { get; set; }
    public double[] baselineFrom { get; set; }
    public double[] baselineTo { get; set; }
    public ShortValuePlacement[] text { get; set; }
}

public partial class SourcePlan{
    // Development verification only. Exercise the real T20 grips on a disposable clone.
    static double[] NativeLengths(Entity entity)
    {
        var lengths = new List<double>();
        using (var parts = new DBObjectCollection()) {
            try {
                entity.Explode(parts);
                foreach (DBObject part in parts) {
                    var dimension = part as Dimension;
                    if (dimension != null) lengths.Add(dimension.Measurement);
                }
            } finally {
                foreach (DBObject part in parts) part.Dispose();
            }
        }
        return lengths.ToArray();
    }

    static object ProbeDimension(Database db, ObjectId id, Chain chain)
    {
        using (var tx = db.TransactionManager.StartTransaction()) {
            var original = Ent(tx, id, false);
            var entity = (Entity)original.Clone();
            Append(db, tx, entity);
            var start = Gr(entity);
            var before = NativeLengths(entity);
            var results = new List<object>();
            if (before.Length != chain.points.Length - 1)
                throw new InvalidDataException("Native segment count " + chain.key);
            for (int i = 1; i < before.Length; i++) {
                var p = start[i+2];
                var delta = Math.Min(10.0, Math.Min(before[i-1],before[i]) / 5);
                Grip(entity, i+2, p + (start[i+3]-p).GetNormal()*delta);
                var moved = NativeLengths(entity);
                Grip(entity, i+2, p);
                var restored = NativeLengths(entity);
                bool valid = moved.Length == before.Length && restored.Length == before.Length;
                for (int n = 0; valid && n < before.Length; n++) {
                    double diff = n == i-1 ? delta : (n == i ? -delta : 0);
                    valid = Math.Abs(moved[n]-before[n]-diff) < .01 &&
                        Math.Abs(restored[n]-before[n]) < .01;
                }
                var after = Gr(entity);
                valid = valid && Enumerable.Range(0, before.Length+1).All(n =>
                    after[n+2].DistanceTo(start[n+2]) < .01);
                results.Add(new { node=i, delta, moved, restored, valid });
            }
            tx.Abort();
            return new { chain.key, handle=id.Handle.ToString(), before, results };
        }
    }

    static Point3d LayoutPoint(double[] coordinates)
    {
        if (coordinates == null || coordinates.Length != 2 ||
            coordinates.Any(value => double.IsNaN(value) || double.IsInfinity(value)))
            throw new InvalidDataException("Expected a finite XY coordinate for native dimension layout");
        return Pt(coordinates);
    }

    static void LayoutDimensionChains(Database db, DimensionChainLayout[] layouts)
    {
        if (layouts == null || layouts.Length == 0) return;
        using (var tx = db.TransactionManager.StartTransaction())
        {
            var seen = new HashSet<ObjectId>();
            foreach (var layout in layouts)
            {
                if (layout == null || layout.stations == null || layout.stations.Length < 2 ||
                    layout.text == null || layout.text.Length != layout.stations.Length - 1)
                    throw new InvalidDataException("Dimension layout requires all measured stations and text grips");
                var id = Id(db, layout.handle);
                if (!seen.Add(id)) throw new InvalidDataException("Repeated dimension layout " + layout.handle);
                var entity = Ent(tx, id, true);
                if (entity.GetRXClass().Name != "TDbDimension2")
                    throw new InvalidDataException("Expected native dimension chain " + layout.handle);
                var grips = Gr(entity);
                int segments = layout.text.Length;
                var stations = layout.stations.Select(LayoutPoint).ToArray();
                if ((grips.Length != 2 * segments + 3 && grips.Length != 2 * segments + 6) ||
                    stations.Where((point, i) => point.DistanceTo(grips[i + 2]) > .025).Any() ||
                    LayoutPoint(layout.baselineFrom).DistanceTo(grips[0]) > .025)
                    throw new InvalidDataException("Measured dimension topology or baseline changed " + layout.handle);

                var direction = (stations[segments] - stations[0]).GetNormal();
                var normal = new Vector3d(-direction.Y, direction.X, 0);
                var baseline = LayoutPoint(layout.baselineTo);
                var shift = baseline - grips[0];
                if (Math.Abs(shift.DotProduct(direction)) > .025 ||
                    (baseline - stations[0]).DotProduct(normal) *
                    (grips[0] - stations[0]).DotProduct(normal) <= 0)
                    throw new InvalidDataException("Dimension baseline must stay on its original side " + layout.handle);
                var targets = new Point3d[segments];
                for (int i = 0; i < segments; i++)
                {
                    var text = layout.text[i];
                    if (text == null || text.index != segments + 3 + i ||
                        LayoutPoint(text.from).DistanceTo(grips[text.index]) > .025)
                        throw new InvalidDataException("Measured text grip changed " + layout.handle);
                    targets[i] = LayoutPoint(text.to);
                    if ((targets[i] - stations[i]).DotProduct(direction) <= 0 ||
                        (stations[i + 1] - targets[i]).DotProduct(direction) <= 0)
                        throw new InvalidDataException("Dimension text must stay between its own stations " + layout.handle);
                }

                Grip(entity, 0, baseline);
                for (int i = 0; i < segments; i++)
                {
                    int index = segments + 3 + i;
                    if (Gr(entity)[index].DistanceTo(targets[i]) > .005)
                        Grip(entity, index, targets[i]);
                }
                var after = Gr(entity);
                if (after.Length != grips.Length || after[0].DistanceTo(baseline) > .025 ||
                    after[1].DistanceTo(grips[1] + shift) > .025 ||
                    stations.Where((point, i) => point.DistanceTo(after[i + 2]) > .025).Any() ||
                    targets.Where((point, i) => point.DistanceTo(after[segments + 3 + i]) > .025).Any())
                    throw new InvalidDataException("Native dimension layout changed stations or missed its target " + layout.handle);
                entity.RecordGraphicsModified(true);
            }
            tx.Commit();
        }
    }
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
            var origNormal=new Vector3d(-prev.Y,prev.X,0);double txt=Math.Abs((proto[n+3]-proto[0]).DotProduct(origNormal));
            for(int i=0;i<n;i++){var middle=pts[i]+(pts[i+1]-pts[i])*.5;Grip(e,n+3+i,middle+normal*(offset+txt));}
            tx.Commit();return id;
        }
    }
    static void ShiftMeasuredText(Database db, ObjectId id, Chain chain)
    {
        var shifts=chain.textAlongMM;
        if(shifts==null)return;
        int n=chain.points.Length-1;
        var offsets=chain.textNormalMM;
        bool stagger=chain.clearWitnessRow && chain.fromSegmentCenter && chain.role=="opening" &&
            chain.offset==-2600 && chain.visibleExtensionStartMM==1800 && (chain.scale==0||chain.scale==100);
        if(offsets!=null && (offsets.Length!=n || offsets.Any(v=>Double.IsInfinity(v)||Double.IsNaN(v)||Math.Abs(v)<1||(Math.Abs(v)>650 && !(stagger && v==1040)))))
            throw new InvalidDataException("Invalid dimension normal offsets "+chain.key);
        if(shifts.Length!=n)throw new InvalidDataException("Dimension text shift count "+chain.key);
        using(var tx=db.TransactionManager.StartTransaction()){
            var entity=Ent(tx,id,true);
            var initial=Gr(entity);
            if(initial.Length!=2*n+3 && initial.Length!=2*n+6)
                throw new InvalidDataException("Unexpected dimension grip count "+chain.key);
            var dir=(initial[n+2]-initial[2]).GetNormal();
            var normal=new Vector3d(-dir.Y,dir.X,0);
            if(Math.Abs(dir.X)>Math.Abs(dir.Y)?normal.Y<0:normal.X>0)normal=-normal;
            var targets=(Point3d[])initial.Clone();
            for(int i=0;i<n;i++){
                if(initial[i+2].DistanceTo(Pt(chain.points[i]))>.025 ||
                   initial[i+3].DistanceTo(Pt(chain.points[i+1]))>.025)
                    throw new InvalidDataException("Wrong dimension station "+chain.key);
                if(shifts[i]==0 && offsets==null && !chain.fromSegmentCenter)continue;
                int index=n+3+i;
                var target=initial[index]+dir*shifts[i];
                if(offsets!=null)
                    target+=normal*(offsets[i]-(initial[index]-initial[0]).DotProduct(normal));
                double reach=0;
                if(chain.fromSegmentCenter){
                    double scale=chain.scale>0?chain.scale:100;
                    if(offsets==null || Math.Abs(offsets[i])<1.5*scale)
                        throw new InvalidDataException("Missing same-side offset "+chain.key);
                    double span=(initial[i+3]-initial[i+2]).DotProduct(dir);
                    if(span<=0)throw new InvalidDataException("Unordered dimension "+chain.key);
                    double along=(initial[i+2]-initial[0]).DotProduct(dir)+span*.5+shifts[i];
                    target=initial[0]+dir*along+normal*offsets[i];
                    if(span<=15*scale)reach=5*scale;
                    if(i>0 && (target-targets[index-1]).DotProduct(dir)<=0)
                        throw new InvalidDataException("Dimension order changed "+chain.key);
                }
                targets[index]=target;
                if(Double.IsNaN(shifts[i]) || Double.IsInfinity(shifts[i]) ||
                   (target-initial[i+2]).DotProduct(dir)<=-reach || (initial[i+3]-target).DotProduct(dir)<=-reach)
                    throw new InvalidDataException("Dimension label outside segment "+chain.key);
                Grip(entity,index,target);
            }
            var after=Gr(entity);
            if(after.Length!=initial.Length)throw new InvalidDataException("Dimension topology changed "+chain.key);
            for(int i=0;i<2*n+3;i++){
                var target=targets[i];
                if(after[i].DistanceTo(target)>.025)throw new InvalidDataException("Dimension shift mismatch "+chain.key);
            }
            entity.RecordGraphicsModified(true);
            tx.Commit();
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

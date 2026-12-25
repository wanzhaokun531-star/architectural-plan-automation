using System;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;

public partial class SourcePlan
{
    static void PlaceLowerLeft(Entity e, Point3d anchor)
    {
        e.TransformBy(Matrix3d.Displacement(anchor-e.GeometricExtents.MinPoint));
        if (e.GeometricExtents.MinPoint.DistanceTo(anchor)>.05)
            throw new InvalidDataException("原生图名组定位不符");
    }

    static void EnsureSongStyle(Database db, Transaction tx)
    {
        var styles=(TextStyleTable)tx.GetObject(db.TextStyleTableId,OpenMode.ForRead);
        if(styles.Has("-宋体")){
            var current=(TextStyleTableRecord)tx.GetObject(styles["-宋体"],OpenMode.ForRead);
            var face=current.Font;
            if((face.TypeFace!="宋体" && face.TypeFace!="SimSun") || face.Bold || face.Italic ||
               Math.Abs(current.ObliquingAngle)>.001 || current.IsVertical)
                throw new InvalidDataException("原图同名 -宋体 定义冲突，保留共享样式并核查");
            return;
        }
        if(!styles.IsWriteEnabled) styles.UpgradeOpen();
        var rec=new TextStyleTableRecord();
        rec.Name="-宋体";
        styles.Add(rec);
        tx.AddNewlyCreatedDBObject(rec,true);
        rec.Font=new Autodesk.AutoCAD.GraphicsInterface.FontDescriptor("宋体",false,false,134,0);
        rec.XScale=1;rec.TextSize=0;
    }
    static void ConfigureTitle(Entity e, string title, string scale, double units, Point3d anchor)
    {
        if (e.GetRXClass().Name!="TDbDrawingName" || String.IsNullOrWhiteSpace(title) ||
            !Regex.IsMatch(scale??"", @"^1:[1-9]\d*$") || !(units>0) || Double.IsInfinity(units))
            throw new InvalidDataException("缺少原生图名、有效名称、比例或单位");
        TrySetNativeText(e,"NameText",title);
        TrySetNativeText(e,"ScaleText",scale);
        TrySetNativeText(e,"ShowScale","是");
        e.Layer="DIM_SYMB";e.ColorIndex=256;
        TrySetNativeText(e,"DimStyle","国标");
        TrySetNativeText(e,"SpaceCoef","0.60");
        TrySetNativeText(e,"TextColor","7");
        TrySetNativeText(e,"NameStyle","-宋体");
        TrySetNativeText(e,"ScaleStyle","-宋体");
        TrySetNativeText(e,"NameHeight","5.0");
        TrySetNativeText(e,"ScaleHeight","3.5");
        TrySetNativeText(e,"Scale",units.ToString(System.Globalization.CultureInfo.InvariantCulture));
        PlaceLowerLeft(e,anchor);
        var h=ReadSheetTitleHeights(e,title,scale);
        // T20 exposes nominal paper heights separately from SimSun DBText cap heights.
        var api=e.AcadObject;
        Func<string,string> prop=k=>Convert.ToString(api.GetType().InvokeMember(k,System.Reflection.BindingFlags.GetProperty,null,api,null),System.Globalization.CultureInfo.InvariantCulture);
        Func<string,double> number=k=>Double.Parse(prop(k),System.Globalization.CultureInfo.InvariantCulture);
        if (prop("DimStyle")!="国标" || prop("NameStyle")!="-宋体" || prop("ScaleStyle")!="-宋体" ||
            prop("ShowScale")!="是" || number("TextColor")!=7 || Math.Abs(number("SpaceCoef")-.6)>.001 ||
            Math.Abs(number("Scale")-units)>.001 || Math.Abs(number("NameHeight")-5)>.001 ||
            Math.Abs(number("ScaleHeight")-3.5)>.001 || Math.Abs(h[0]/h[1]-5.0/3.5)>.01)
            throw new InvalidDataException("图名和比例字高实测不符 "+e.Handle);
    }

    static Entity CopyNativeSheetTitle(Database db, Transaction tx, BlockTableRecord paper, string handle,
                                string title, string scale, Point3d anchor, double units)
    {
        if (String.IsNullOrWhiteSpace(handle))
            throw new InvalidDataException("缺 TDbDrawingName 原型，须绑定原生图名");
        var seed=Ent(tx,Id(db,handle),false);
        if (seed.OwnerId!=Model(db) || seed.GetRXClass().Name!="TDbDrawingName")
            throw new InvalidDataException("原型不是模型空间天正图名 "+handle);
        var copy=(Entity)seed.Clone();
        paper.AppendEntity(copy);
        tx.AddNewlyCreatedDBObject(copy,true);
        ConfigureTitle(copy,title,scale,units,anchor);
        return copy;
    }

    static void WriteTitleGroup(Database db,Transaction tx,BlockTableRecord paper,DepthPaperSheetSpec s)
    {
        EnsureSongStyle(db,tx);
        var at=s.titleAt;
        if (at==null || at.Length<2) throw new InvalidDataException("缺图名组定位");
        var anchor=new Point3d(at[0],at[1],0);
        var title=CopyNativeSheetTitle(db,tx,paper,s.titleSourceHandle,s.drawingTitle,s.drawingScale,anchor,1);
        var x=(title.GeometricExtents.MaxPoint.X+anchor.X)/2;
        if(s.insertTitleGroup){
            if(!s.mirrorToModelSpace || !(s.titleCenterX>0) || s.areaLines==null || s.areaLines.Length==0)
                throw new InvalidDataException("原生图名缺少居中或面积依据");
            anchor=new Point3d(anchor.X+s.titleCenterX-x,anchor.Y,0);
            PlaceLowerLeft(title,anchor);
            x=s.titleCenterX;
        }
        double top=anchor.Y-2.5;
        double units=s.titleModelUnitsPerPaperMM;
        BlockTableRecord ms=null;
        Point3d origin=Point3d.Origin;
        if(s.mirrorToModelSpace){
            if(s.modelOrigin==null || s.modelOrigin.Length<2 || !(units>0) || Double.IsInfinity(units))
                throw new InvalidDataException("缺少模型图名组图幅基准或比例");
            origin=Pt(s.modelOrigin);
            ms=(BlockTableRecord)tx.GetObject(Model(db),OpenMode.ForWrite);
            var atModel=origin+(anchor-Point3d.Origin)*units;
            if(s.insertTitleGroup)
                CopyNativeSheetTitle(db,tx,ms,s.titleSourceHandle,s.drawingTitle,s.drawingScale,atModel,units);
            else
                ConfigureTitle(Ent(tx,Id(db,s.titleSourceHandle),true),s.drawingTitle,s.drawingScale,units,atModel);
        }
        foreach(var line in s.areaLines??new string[0]){
            if(String.IsNullOrWhiteSpace(line)) throw new InvalidDataException("空白面积行");
            if(String.IsNullOrWhiteSpace(s.areaSourceHandle)) throw new InvalidDataException("缺 TDbText 面积文字原型");
            var seed=Ent(tx,Id(db,s.areaSourceHandle),false);
            if(seed.OwnerId!=Model(db) || seed.GetRXClass().Name!="TDbText")
                throw new InvalidDataException("面积原型不是天正原生文字");
            var e=(Entity)seed.Clone();
            paper.AppendEntity(e);tx.AddNewlyCreatedDBObject(e,true);
            e.Layer="PUB_TEXT";e.ColorIndex=256;
            var text=NormalizeSuperscriptM2(line).Replace("m²","㎡").Replace("㎡","m^U2^U");
            TrySetNativeText(e,"Text",text);
            TrySetNativeText(e,"TextStyle","FY_HZ");
            TrySetNativeText(e,"Height","4");
            TrySetNativeText(e,"Scale","1");
            TrySetNativeText(e,"Rotation","0");
            var size=e.GeometricExtents.MaxPoint-e.GeometricExtents.MinPoint;
            var min=new Point3d(x-size.X/2,top-size.Y,0);
            PlaceLowerLeft(e,min);
            top=e.GeometricExtents.MinPoint.Y-2.0;
            if(ms!=null){
                var cp=(Entity)e.Clone();ms.AppendEntity(cp);tx.AddNewlyCreatedDBObject(cp,true);
                cp.TransformBy(Matrix3d.Scaling(units,Point3d.Origin));
                cp.TransformBy(Matrix3d.Displacement(origin-Point3d.Origin));
                if(Math.Abs((cp.GeometricExtents.MinPoint.X+cp.GeometricExtents.MaxPoint.X)/2-origin.X-x*units)>.1)
                    throw new InvalidDataException("模型面积中心与图名不一致");
            }
        }
        if(s.insertTitleGroup){
            // All copies and removals are in the sheet transaction. Shared definitions stay intact.
            Ent(tx,Id(db,s.areaSourceHandle),true).Erase();
            Ent(tx,Id(db,s.titleSourceHandle),true).Erase();
        }
    }
}
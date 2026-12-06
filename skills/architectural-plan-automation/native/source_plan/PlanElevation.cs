using System;
using System.IO;
using System.Text;
using System.Globalization;
using System.Runtime.InteropServices;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.EditorInput;

public static class PlanFloorElevation
{
    delegate bool Visit(IntPtr h,IntPtr arg);
    [DllImport("kernel32")] static extern uint GetCurrentThreadId();
    [DllImport("user32")] static extern bool EnumThreadWindows(uint id,Visit proc,IntPtr arg);
    [DllImport("user32")] static extern bool EnumChildWindows(IntPtr h,Visit proc,IntPtr arg);
    [DllImport("user32",CharSet=CharSet.Unicode)] static extern int GetWindowText(IntPtr h,StringBuilder value,int n);
    [DllImport("user32",CharSet=CharSet.Unicode)] static extern int GetClassName(IntPtr h,StringBuilder value,int n);
    [DllImport("user32",CharSet=CharSet.Unicode)] static extern IntPtr SendMessage(IntPtr h,uint m,IntPtr w,string l);
    [DllImport("user32")] static extern IntPtr SendMessage(IntPtr h,uint m,IntPtr w,IntPtr l);
    static string Read(IntPtr field,bool cls)
    {
        var b=new StringBuilder(128);
        if(cls)GetClassName(field,b,b.Capacity);else GetWindowText(field,b,b.Capacity);
        return b.ToString();
    }
    static bool SetDelta(string amount,bool positive)
    {
        IntPtr edit=IntPtr.Zero,inc=IntPtr.Zero,dec=IntPtr.Zero;
        EnumThreadWindows(GetCurrentThreadId(),delegate(IntPtr p,IntPtr arg){
            if(Read(p,true)!="#32770")return true;
            bool units=false,caption=false;IntPtr e=IntPtr.Zero,i=IntPtr.Zero,d=IntPtr.Zero;
            EnumChildWindows(p,delegate(IntPtr w,IntPtr ctx){
                var t=Read(w,false);var cls=Read(w,true);
                if(t=="(m)"||t=="（m）")units=true;
                if(t.Contains("变化值"))caption=true;
                if(cls=="Edit")e=w;
                if(cls=="Button"&&t.Contains("增加"))i=w;
                if(cls=="Button"&&t.Contains("减少"))d=w;
                return true;
            },IntPtr.Zero);
            if(units&&caption&&e!=IntPtr.Zero&&i!=IntPtr.Zero&&d!=IntPtr.Zero){edit=e;inc=i;dec=d;return false;}
            return true;
        },IntPtr.Zero);
        if(edit==IntPtr.Zero)return false;
        IntPtr radio=positive?inc:dec;
        if(SendMessage(radio,0xf0,IntPtr.Zero,IntPtr.Zero).ToInt32()!=1)SendMessage(radio,0xf5,IntPtr.Zero,IntPtr.Zero);
        SendMessage(edit,12,IntPtr.Zero,amount);
        return Read(edit,false)==amount && SendMessage(radio,0xf0,IntPtr.Zero,IntPtr.Zero).ToInt32()==1;
    }
    static string Label(Entity e,int depth)
    {
        if(depth>4)return "";
        var t=e as DBText;if(t!=null)return t.TextString;
        var m=e as MText;if(m!=null)return m.Text;
        if(e is Curve||e is Hatch||e is Solid||e is Face)return "";
        string value="";
        using(var kids=new DBObjectCollection()){
            e.Explode(kids);
            foreach(DBObject ob in kids)using(ob){var child=ob as Entity;if(child!=null&&value=="")value=Label(child,depth+1);}
        }
        return value;
    }
    public static string Text(Database db,ObjectId id)
    {
        using(var tx=db.TransactionManager.StartTransaction()) return Label((Entity)tx.GetObject(id,OpenMode.ForRead),0).Replace("%%P","±");
    }
    public static void Assign(Document doc,ObjectId id,double target)
    {
        var before=Text(doc.Database,id);
        var old=double.Parse(before.Replace("±","+"),CultureInfo.InvariantCulture);
        if(Math.Abs(old-target)<.0001)return;
        double delta=target-old;bool hit=false;
        PromptSelectionOptionsEventHandler observe=delegate {if(!hit) hit=SetDelta(Math.Abs(delta).ToString("0.000",CultureInfo.InvariantCulture),delta>=0);};
        doc.Editor.PromptingForSelection+=observe;
        try{doc.Editor.Command("TChangeValElev",id,"","");}
        finally{doc.Editor.PromptingForSelection-=observe;}
        var after=Text(doc.Database,id);
        if(!hit || Math.Abs(double.Parse(after.Replace("±","+"),CultureInfo.InvariantCulture)-target)>.0001)
            throw new InvalidDataException("Native elevation readback "+target+" / "+before+" / "+after+" / "+hit);
    }
}


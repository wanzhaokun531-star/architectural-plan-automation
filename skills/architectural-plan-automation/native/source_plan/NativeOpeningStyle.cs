using System;
using System.IO;
using System.Text;
using System.Linq;
using System.Reflection;
using System.Collections.Generic;
using System.Globalization;
using System.Runtime.InteropServices;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Runtime;
using App=Autodesk.AutoCAD.ApplicationServices.Core.Application;
internal static class PlanOpeningFont {
 delegate bool Visit(IntPtr h,IntPtr l);
 [DllImport("kernel32")]static extern uint GetCurrentThreadId();
 [DllImport("user32")]static extern bool EnumThreadWindows(uint id,Visit f,IntPtr l);
 [DllImport("user32")]static extern bool EnumChildWindows(IntPtr h,Visit f,IntPtr l);
 [DllImport("user32")]static extern bool IsWindowVisible(IntPtr h);
 [DllImport("user32")]static extern int GetDlgCtrlID(IntPtr h);
 [DllImport("user32")]static extern IntPtr GetDlgItem(IntPtr h,int id);
 [DllImport("user32")]static extern IntPtr GetParent(IntPtr h);
 [DllImport("user32",CharSet=CharSet.Unicode)]static extern int GetWindowText(IntPtr h,StringBuilder text,int n);
 [DllImport("user32",CharSet=CharSet.Unicode)]static extern int GetClassName(IntPtr h,StringBuilder text,int n);
 [DllImport("user32",CharSet=CharSet.Unicode)]static extern IntPtr SendMessage(IntPtr h,uint m,IntPtr w,IntPtr l);
 [DllImport("user32",CharSet=CharSet.Unicode)]static extern IntPtr SendMessage(IntPtr h,uint m,IntPtr w,StringBuilder l);
 [DllImport("user32",CharSet=CharSet.Unicode)]static extern IntPtr SendMessage(IntPtr h,uint m,IntPtr w,string l);
 static string Name(IntPtr h,bool cls=false){var buf=new StringBuilder(512);if(cls)GetClassName(h,buf,512);else GetWindowText(h,buf,512);return buf.ToString();}

 public static void Normalize(Document doc){
  bool observed=false,applied=false;string issue=null;
   using(var timer=new System.Windows.Forms.Timer()){timer.Interval=250;timer.Tick+=(a,e)=>{
    IntPtr panel=IntPtr.Zero;EnumThreadWindows(GetCurrentThreadId(),(h,l)=>{if(IsWindowVisible(h)&&Name(h,true)=="#32770"&&Name(h).Contains("文字样式"))panel=h;return true;},IntPtr.Zero);
    if(panel==IntPtr.Zero||observed)return;observed=true;
    try{
     var list=GetDlgItem(panel,1039);int index=(int)SendMessage(list,0x158,(IntPtr)(-1),"_TCH_WINDOW");
     if(index<0)throw new InvalidDataException("active project style not listed");
     SendMessage(list,0x14E,(IntPtr)index,IntPtr.Zero);SendMessage(panel,0x111,(IntPtr)((1<<16)|1039),list);

     if(Name(list)!="_TCH_WINDOW"||Name(GetDlgItem(panel,1030)).TrimEnd('：',':')!="字宽方向"||Name(GetDlgItem(panel,1031)).TrimEnd('：',':')!="字高方向")throw new InvalidDataException("selected style or dimensions of western text unavailable");
     var w=GetDlgItem(panel,1022);var h=GetDlgItem(panel,1023);
     double width=double.Parse(Name(w),CultureInfo.InvariantCulture),height=double.Parse(Name(h),CultureInfo.InvariantCulture),main=double.Parse(Name(GetDlgItem(panel,1017)),CultureInfo.InvariantCulture);
     if(width<=0||height<=0||main<=0)throw new InvalidDataException("unexpected native ratios "+width+" "+height+" "+main);
     // Derive 3.0 paper glyph ratio from the active native nominal height instead of hardcoding 3.5.
     string factor=(SourcePlan.PhysicalGlyphScale>0?height*SourcePlan.PhysicalGlyphScale:(3.0/main)).ToString("R",CultureInfo.InvariantCulture);
     SendMessage(h,12,IntPtr.Zero,factor);SendMessage(panel,0x111,(IntPtr)((0x300<<16)|1023),h);SendMessage(panel,0x111,(IntPtr)((0x200<<16)|1023),h);
     SendMessage(w,12,IntPtr.Zero,factor);SendMessage(panel,0x111,(IntPtr)((0x300<<16)|1022),w);SendMessage(panel,0x111,(IntPtr)((0x200<<16)|1022),w);
     if(Name(w)!=Name(h))throw new InvalidDataException("native width ratio refused");
     applied=true;SendMessage(panel,0x111,(IntPtr)1,GetDlgItem(panel,1));
    }catch(System.Exception ex){issue=ex.Message;SendMessage(panel,0x111,(IntPtr)2,GetDlgItem(panel,2));}};
    timer.Start();try{doc.Editor.Command("TStyleEx");}finally{timer.Stop();}}
  if(!observed||!applied)throw new InvalidOperationException(issue??"TStyleEx style dialog missing");
 }
}

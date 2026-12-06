using System;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using Autodesk.AutoCAD.DatabaseServices;

internal static class PlanTextProperties
{
    internal const double DimensionWidth = 0.7;
    internal const double CaptionHeight = 2.5;
    internal const string CaptionStyle = "_TCH_WINDOW";
    internal const string CaptionLayer = "A-WINDOW-TEXT";

    internal static object Value(object opening, string name)
    {
        return opening.GetType().InvokeMember(name, BindingFlags.GetProperty, null, opening, null);
    }

    internal static bool TryGetValue(object comObj, string name, out object value)
    {
        value = null;
        if (comObj == null) return false;
        try
        {
            value = Value(comObj, name);
            return true;
        }
        catch (MissingMemberException) { return false; }
        catch (TargetInvocationException) { return false; }
        catch (COMException) { return false; }
        catch (ArgumentException) { return false; }
    }

    internal static bool TryGetString(object comObj, string name, out string value)
    {
        value = null;
        object raw;
        if (!TryGetValue(comObj, name, out raw) || raw == null) return false;
        value = Convert.ToString(raw, CultureInfo.InvariantCulture);
        return true;
    }

    internal static double Number(object opening, string name)
    {
        return Convert.ToDouble(Value(opening, name), CultureInfo.InvariantCulture);
    }

    internal static bool TryGetNumber(object comObj, string name, out double value)
    {
        value = 0.0;
        object raw;
        if (!TryGetValue(comObj, name, out raw) || raw == null) return false;
        try
        {
            value = Convert.ToDouble(raw, CultureInfo.InvariantCulture);
            return true;
        }
        catch (FormatException) { return false; }
        catch (InvalidCastException) { return false; }
    }

    internal static void SetProperty(object comObj, string name, object value)
    {
        comObj.GetType().InvokeMember(name, BindingFlags.SetProperty, null, comObj, new object[] { value });
    }

    internal static void SetCaptionStyleAndLayer(object opening)
    {
        string current;
        if (TryGetString(opening, "TextStyle", out current) && !string.Equals(current, CaptionStyle, StringComparison.OrdinalIgnoreCase))
        {
            SetProperty(opening, "TextStyle", CaptionStyle);
            string after;
            if (!TryGetString(opening, "TextStyle", out after) || !string.Equals(after, CaptionStyle, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Native opening TextStyle did not persist: " + after);
        }
        if (TryGetString(opening, "TextLayer", out current) && !string.Equals(current, CaptionLayer, StringComparison.OrdinalIgnoreCase))
        {
            SetProperty(opening, "TextLayer", CaptionLayer);
            string after;
            if (!TryGetString(opening, "TextLayer", out after) || !string.Equals(after, CaptionLayer, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("Native opening TextLayer did not persist: " + after);
        }
    }

    internal static void SetCaptionHeight(object opening)
    {
        if (Math.Abs(Number(opening, "TextHeight") - CaptionHeight) < 0.000001) return;
        opening.GetType().InvokeMember("TextHeight", BindingFlags.SetProperty, null, opening, new object[] { CaptionHeight });
        if (Math.Abs(Number(opening, "TextHeight") - CaptionHeight) > 0.000001)
            throw new InvalidDataException("Native opening TextHeight did not persist");
    }
}

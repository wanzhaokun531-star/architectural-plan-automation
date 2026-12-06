using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Text;
using System.Web.Script.Serialization;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Runtime;
using CoreApp = Autodesk.AutoCAD.ApplicationServices.Core.Application;

public partial class SourcePlan
{
    static string _sessionDir;
    static System.Windows.Forms.Timer _sessionTimer;
    static bool _sessionBusy;
    static string _stepId;
    static string _stepOp;
    static string _stepDir;
    static Document _prevDoc;
    static Document _workDoc;
    static string _stepError;

    static void WriteAtomicText(string path, string content)
    {
        var tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        File.WriteAllText(tmp, content, new UTF8Encoding(false));
        if (File.Exists(path)) File.Delete(path);
        File.Move(tmp, path);
    }

    static void WriteStepDone(string stepDir, string id, string error)
    {
        if (string.IsNullOrEmpty(stepDir)) return;
        var payload = new JavaScriptSerializer().Serialize(new { id = id ?? "", ok = string.IsNullOrEmpty(error), error = error ?? "" });
        WriteAtomicText(Path.Combine(stepDir, "step.done.json"), payload);
    }

    [CommandMethod("SOURCEPLANSESSION", CommandFlags.Session)]
    public static void StartSession()
    {
        _sessionDir = File.ReadAllText(Path.Combine(Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location), "job.txt")).Trim();
        _sessionBusy = false;
        _stepId = null;
        _stepOp = null;
        _stepDir = null;
        _prevDoc = null;
        _workDoc = null;
        _stepError = null;
        _activeStepDir = null;
        if (_sessionTimer != null)
        {
            _sessionTimer.Stop();
            _sessionTimer.Dispose();
            _sessionTimer = null;
        }
        _sessionTimer = new System.Windows.Forms.Timer();
        _sessionTimer.Interval = 50;
        _sessionTimer.Tick += (sender, args) =>
        {
            if (_sessionBusy) return;
            try
            {
                var mgr = CoreApp.DocumentManager;
                if (mgr == null || mgr.MdiActiveDocument == null || mgr.Count == 0) return;
                var cmdActive = Convert.ToInt32(CoreApp.GetSystemVariable("CMDACTIVE"), CultureInfo.InvariantCulture);
                if (cmdActive != 0) return;
                var stepFile = Path.Combine(_sessionDir, "queue", "step.json");
                if (!File.Exists(stepFile)) return;
                var activeFile = Path.Combine(_sessionDir, "queue", "step.active.json");
                if (File.Exists(activeFile)) File.Delete(activeFile);
                File.Move(stepFile, activeFile);
                var payload = Json().Deserialize<Dictionary<string, object>>(File.ReadAllText(activeFile, Encoding.UTF8));
                _stepId = Convert.ToString(payload["id"], CultureInfo.InvariantCulture);
                _stepOp = Convert.ToString(payload["op"], CultureInfo.InvariantCulture);
                _stepDir = Convert.ToString(payload["dir"], CultureInfo.InvariantCulture);
                _sessionBusy = true;
                string cmd = _stepOp == "quit" ? "_SOURCEPLAN_SESSION_QUIT\n" : "_SOURCEPLAN_STEP_BEGIN\n";
                mgr.MdiActiveDocument.SendStringToExecute(cmd, true, false, false);
            }
            catch (System.Exception error)
            {
                if (_sessionTimer != null) _sessionTimer.Stop();
                File.WriteAllText(Path.Combine(_sessionDir, "problem.txt"), error.ToString());
                _sessionBusy = false;
            }
        };
        _sessionTimer.Start();
        WriteAtomicText(Path.Combine(_sessionDir, "session-ready.json"), "{\"ready\":true}");
    }

    [CommandMethod("SOURCEPLAN_STEP_BEGIN", CommandFlags.Session)]
    public static void StepBegin()
    {
        try
        {
            _stepError = null;
            var mgr = CoreApp.DocumentManager;
            _prevDoc = mgr.MdiActiveDocument;
            var doc = mgr.Open(Path.Combine(_stepDir, "work.dwg"), false);
            _workDoc = doc;
            mgr.MdiActiveDocument = doc;
            _activeStepDir = _stepDir;
            string cmd;
            if (_stepOp == "survey") cmd = "_SOURCEPLAN_SURVEY_EXEC\n";
            else if (_stepOp == "write") cmd = "_SOURCEPLAN_WRITE_EXEC\n";
            else if (_stepOp == "captions") cmd = "_SOURCEPLAN_CAPTIONS_EXEC\n";
            else if (_stepOp == "repair") cmd = "_SOURCEPLAN_REPAIR_EXEC\n";
            else throw new InvalidOperationException("Unsupported SourcePlan step op: " + _stepOp);
            doc.SendStringToExecute(cmd, true, false, false);
        }
        catch (System.Exception error)
        {
            try { if (_workDoc != null) _workDoc.CloseAndDiscard(); } catch { }
            try { if (_prevDoc != null) CoreApp.DocumentManager.MdiActiveDocument = _prevDoc; } catch { }
            _workDoc = null;
            _prevDoc = null;
            _activeStepDir = null;
            WriteStepDone(_stepDir, _stepId, error.ToString());
            _sessionBusy = false;
        }
    }

    static void FinishExec()
    {
        var active = _workDoc ?? CoreApp.DocumentManager.MdiActiveDocument;
        if (active != null) active.SendStringToExecute("_SOURCEPLAN_STEP_END\n", true, false, false);
    }

    [CommandMethod("SOURCEPLAN_SURVEY_EXEC")]
    public static void SurveyExec()
    {
        try { SurveyIn(CoreApp.DocumentManager.MdiActiveDocument, _stepDir); }
        catch (System.Exception error) { _stepError = error.ToString(); }
        finally { FinishExec(); }
    }

    [CommandMethod("SOURCEPLAN_WRITE_EXEC")]
    public static void WriteExec()
    {
        string stage = "input";
        try { WriteIn(CoreApp.DocumentManager.MdiActiveDocument, _stepDir, out stage); }
        catch (System.Exception error) { _stepError = stage + " " + error.ToString(); }
        finally { FinishExec(); }
    }

    [CommandMethod("SOURCEPLAN_CAPTIONS_EXEC")]
    public static void CaptionsExec()
    {
        try { FinishOwnCaptionsIn(CoreApp.DocumentManager.MdiActiveDocument, _stepDir); }
        catch (System.Exception error) { _stepError = error.ToString(); }
        finally { FinishExec(); }
    }

    [CommandMethod("SOURCEPLAN_REPAIR_EXEC")]
    public static void RepairExec()
    {
        try { RepairPersistedAnnotations(CoreApp.DocumentManager.MdiActiveDocument, _stepDir); }
        catch (System.Exception error) { _stepError = error.ToString(); }
        finally { FinishExec(); }
    }

    [CommandMethod("SOURCEPLAN_STEP_END", CommandFlags.Session)]
    public static void StepEnd()
    {
        try
        {
            if (_workDoc != null) _workDoc.CloseAndDiscard();
        }
        catch (System.Exception error)
        {
            if (string.IsNullOrEmpty(_stepError)) _stepError = error.ToString();
        }
        finally
        {
            try { if (_prevDoc != null) CoreApp.DocumentManager.MdiActiveDocument = _prevDoc; } catch { }
            _workDoc = null;
            _prevDoc = null;
            _activeStepDir = null;
            WriteStepDone(_stepDir, _stepId, _stepError);
            _stepError = null;
            _sessionBusy = false;
        }
    }

    [CommandMethod("SOURCEPLAN_SESSION_QUIT", CommandFlags.Session)]
    public static void SessionQuit()
    {
        try
        {
            if (_sessionTimer != null)
            {
                _sessionTimer.Stop();
                _sessionTimer.Dispose();
                _sessionTimer = null;
            }
            WriteStepDone(_stepDir, _stepId, null);
            WriteAtomicText(Path.Combine(_sessionDir, "done"), "OK");
            var doc = CoreApp.DocumentManager.MdiActiveDocument;
            if (doc != null) doc.SendStringToExecute("_.QUIT\n_Y\n", true, false, false);
        }
        catch (System.Exception error)
        {
            File.WriteAllText(Path.Combine(_sessionDir, "problem.txt"), error.ToString());
        }
        finally
        {
            _sessionBusy = false;
        }
    }
}

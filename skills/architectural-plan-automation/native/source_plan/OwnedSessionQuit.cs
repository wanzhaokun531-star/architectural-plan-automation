using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Text;
using System.Web.Script.Serialization;
using Autodesk.AutoCAD.ApplicationServices;
using Autodesk.AutoCAD.PlottingServices;
using App = Autodesk.AutoCAD.ApplicationServices.Core.Application;

// Shared by the writer and independent reader. A forms timer can fire while a
// closed MDI document is being torn down. Consume the request once, then wait
// for AutoCAD's own idle callback before queueing a single native QUIT.
internal sealed class OwnedSessionQuit
{
    private readonly Document bootstrap;
    private readonly string session, folder, request, marker;
    private readonly System.Windows.Forms.Timer timer;
    private readonly Stopwatch clock = Stopwatch.StartNew();
    private readonly JavaScriptSerializer json = new JavaScriptSerializer();
    private long stableMS, lastCheck = -1;
    private int gaps;
    private int samples, pid;
    private bool checking, dispatched;
    private string lastState, nonce;
    private const int StableMs = 3000;

    internal OwnedSessionQuit(Document original, string directory, string stepDirectory, string id,
                              string doneFile, System.Windows.Forms.Timer sessionTimer)
    {
        bootstrap = original;
        session = directory;
        folder = stepDirectory;
        request = id;
        marker = doneFile;
        timer = sessionTimer;
    }

    private static bool SamePath(string a, string b)
    {
        return String.Equals(Path.GetFullPath(a), Path.GetFullPath(b), StringComparison.OrdinalIgnoreCase);
    }

    internal void Schedule()
    {
        if (bootstrap == null || String.IsNullOrEmpty(request) || !SamePath(folder, Path.Combine(session, "quit")))
            throw new InvalidDataException("Missing session document or invalid quit request");
        nonce = Authenticate(session, out pid);
        App.Idle += CheckIdle;
    }

    private static string Authenticate(string directory, out int processId)
    {
        var owner = new JavaScriptSerializer().Deserialize<Dictionary<string, object>>(
            File.ReadAllText(Path.Combine(directory, "isolation-host-receipt.json"), Encoding.UTF8));
        string token = Convert.ToString(owner["nonce"]);
        using (var self = Process.GetCurrentProcess())
        {
            processId = self.Id;
            if (String.IsNullOrEmpty(token) || Convert.ToInt32(owner["processId"]) != processId ||
                Convert.ToInt64(owner["creationFileTime"]) != self.StartTime.ToUniversalTime().ToFileTimeUtc() ||
                !SamePath(Convert.ToString(owner["session"]), directory) ||
                Convert.ToString(owner["desktopName"]) != "CodexS1_" + token)
                throw new InvalidDataException("Owned process identity mismatch");
        }
        return token;
    }

    // The launcher and step queue have distinct ready/quit protocols. Publish
    // each from the managed worker, without deriving native evidence from a PID poll.
    internal static void SignalReady(string directory)
    {
        int processId;
        string token = Authenticate(directory, out processId);
        Write(Path.Combine(directory, "quiet-ready.json"), new JavaScriptSerializer().Serialize(new {
            session = directory, nonce = token, processId = processId, phase = "session-ready"
        }));
    }

    private static void Write(string path, string content)
    {
        string tmp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        File.WriteAllText(tmp, content, new UTF8Encoding(false));
        File.Move(tmp, path);
    }

    private void Stop()
    {
        App.Idle -= CheckIdle;
        timer.Stop();
        timer.Dispose();
    }

    private string State()
    {
        var manager = App.DocumentManager;
        if (manager.Count != 1 || manager.MdiActiveDocument != bootstrap) return "document";
        if (Convert.ToInt32(App.GetSystemVariable("CMDACTIVE"), CultureInfo.InvariantCulture) != 0) return "command";
        if (!bootstrap.Editor.IsQuiescent) return "editor";
        if (bootstrap.Database.TransactionManager.NumberOfActiveTransactions != 0) return "transaction";
        if (PlotFactory.ProcessPlotState != ProcessPlotState.NotPlotting) return "plot";
        if ((Convert.ToInt32(App.GetSystemVariable("DBMOD"), CultureInfo.InvariantCulture) & 1) != 0) return "unsaved";
        return "idle";
    }

    private void CheckIdle(object sender, EventArgs args)
    {
        long now = clock.ElapsedMilliseconds;
        if (checking || dispatched || (lastCheck >= 0 && now - lastCheck < 100)) return;
        checking = true;
        try
        {
            string state = State();
            if (state != lastState)
            {
                File.AppendAllText(Path.Combine(folder, "idle.log"), now + " " + state + Environment.NewLine);
                lastState = state;
            }
            // A long gap supplies no evidence. Count only observed idle intervals,
            // and require three fresh checks after any gap. Busy resets all credit.
            if (state != "idle") { stableMS=0; samples=0; lastCheck=-1; return; }
            if (lastCheck>=0){
                long delta=now-lastCheck;
                if(delta>1000){ samples=0; gaps++; }
                else stableMS+=delta;
            }
            lastCheck=now;
            if (++samples<3 || stableMS<StableMs) return;

            dispatched = true;
            Stop();
            // Do not activate or save another document, or queue a second
            // Session command. The controller still verifies process exit.
            App.BeginQuit += OnBeginQuit;
            App.QuitWillStart += OnQuitWillStart;
            bootstrap.SendStringToExecute("_.QUIT\n", false, false, false);
            Write(Path.Combine(folder, "step.done.json"), json.Serialize(new {
                id = request, ok = true, error = "", phase = "queued", processId = pid,
                stableMS = stableMS, idleSamples = samples, idleGaps = gaps, waitMS = now,
                dbmod = Convert.ToInt32(App.GetSystemVariable("DBMOD"), CultureInfo.InvariantCulture)
            }));
            Write(Path.Combine(session, marker), "OK");
        }
        catch (System.Exception ex)
        {
            if (!dispatched) Stop();
            File.WriteAllText(Path.Combine(session, "problem.txt"), ex.ToString());
        }
        finally { checking = false; }
    }

    private void OnQuitWillStart(object sender, EventArgs args)
    {
        App.QuitWillStart -= OnQuitWillStart;
        try
        {
            Write(Path.Combine(session, "native.quit.done"), json.Serialize(new {
                session = session, nonce = nonce, processId = pid, id = request,
                phase = "QuitWillStart", elapsedMS = clock.ElapsedMilliseconds
            }));
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    private void OnBeginQuit(object sender, EventArgs args)
    {
        App.BeginQuit -= OnBeginQuit;
        try
        {
            Write(Path.Combine(folder, "native-begin.json"), json.Serialize(new {
                id = request, processId = pid, phase = "BeginQuit", elapsedMS = clock.ElapsedMilliseconds
            }));
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }
}

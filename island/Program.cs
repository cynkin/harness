using System.Diagnostics;
using System.Windows;
using System.Windows.Threading;

namespace Cuse.Island;

internal static class Program
{
    [STAThread]
    private static void Main(string[] args)
    {
        if (args is ["--preview", var state, ..])
        {
            Preview.Run(new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown }, state, args);
            return;
        }
        var name = $"cuse-island-{Process.GetCurrentProcess().SessionId}";
        if (args is ["--probe", var file])
        {
            Probe.Start(file);
            name += "-probe";
        }
        // One for the person's session. One that is just closing is waited for.
        using var alone = new Mutex(false, @"Local\" + name);
        try { if (!alone.WaitOne(TimeSpan.FromSeconds(3))) return; }
        catch (AbandonedMutexException) { }         // the one before was ended: this one takes its place

        var app = new Application { ShutdownMode = ShutdownMode.OnExplicitShutdown };
        var window = new IslandWindow();
        window.Prepare();
        if (!new Hub(name, said => app.Dispatcher.BeginInvoke(DispatcherPriority.Send, () => window.Hear(said))).Open()) return;
        Probe.Log("ready");
        app.Run();
    }
}

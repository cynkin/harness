using System.Diagnostics;
using System.Globalization;
using System.IO;

namespace Cuse.Island;

/// <summary>`cuse-island --probe FILE` (scripts/measure_island.py): times, never words, are written to FILE. Such an
/// island has a pipe name of its own, so no cuse that runs tasks ever talks to it.</summary>
internal static class Probe
{
    private static StreamWriter? _file;

    public static bool On => _file is not null;

    public static void Start(string file) => _file = new StreamWriter(file) { AutoFlush = true };

    /// <summary>`what` happened now, on the clock that Python's time.perf_counter() reads.</summary>
    public static void Log(string what)
    {
        if (_file is null) return;
        var at = (double)Stopwatch.GetTimestamp() / Stopwatch.Frequency;
        lock (_file) _file.WriteLine(what + " " + at.ToString("F6", CultureInfo.InvariantCulture));
    }
}

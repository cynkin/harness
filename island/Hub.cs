using System.Collections.Concurrent;
using System.IO;
using System.IO.Pipes;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text.Json;

namespace Cuse.Island;

/// <summary>What a cuse said: T is "task", "gone", "refused", "hands" or "key", or "left" when its end of the pipe closed.</summary>
internal sealed record Heard(Cuse? From, string T, string Id = "", string Title = "", string State = "", string Now = "", string Why = "")
{
    public string Source { get; init; } = "cli";
    public string Command { get; init; } = "";
    public DateTime CommandSince { get; init; }
    public bool Held { get; init; }
    public bool Headless { get; init; }
    public int Ran { get; init; }
    public int Mods { get; init; }          // "key": the interrupt key, as RegisterHotKey takes it; Title is its name
    public int Vk { get; init; }
}

/// <summary>A cuse process at the other end of the pipe. What is said to it goes out on a thread of its own, so a
/// slow cuse never holds the window up.</summary>
internal sealed class Cuse
{
    private readonly BlockingCollection<byte[]> _out = [];
    private readonly NamedPipeServerStream _pipe;

    public Cuse(NamedPipeServerStream pipe)
    {
        _pipe = pipe;
        new Thread(Write) { IsBackground = true, Name = "write", Priority = ThreadPriority.AboveNormal }.Start();
        Say("hello");                   // it means nothing: the first word that does is then as fast as the later ones
    }

    public void Say(string t, string id = "", string text = "")
    {
        var line = JsonSerializer.SerializeToUtf8Bytes(new Dictionary<string, string> { ["t"] = t, ["id"] = id, ["text"] = text });
        try { _out.Add([.. line, (byte)'\n']); }
        catch (InvalidOperationException) { }       // it has left
    }

    public void Close() => _out.CompleteAdding();

    private void Write()
    {
        try
        {
            foreach (var line in _out.GetConsumingEnumerable())
            {
                _pipe.Write(line);
                Probe.Log("told");
            }
        }
        catch (Exception e) when (e is IOException or ObjectDisposedException) { }
    }
}

/// <summary>The pipe that every cuse of the person's session connects to.</summary>
internal sealed class Hub(string name, Action<Heard> heard)
{
    private const int MessageMost = 1 << 20;

    /// <summary>False when another program has the pipe's name.</summary>
    public bool Open()
    {
        NamedPipeServerStream first;
        try { first = Make(PipeOptions.FirstPipeInstance); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { return false; }
        new Thread(() => Listen(first)) { IsBackground = true, Name = "listen" }.Start();
        return true;
    }

    /// <summary>Only this person's programs on this PC may open it. Windows keeps out those in an app container by itself.</summary>
    private NamedPipeServerStream Make(PipeOptions also = PipeOptions.None)
    {
        var who = new PipeSecurity();
        who.SetAccessRuleProtection(isProtected: true, preserveInheritance: false);
        who.AddAccessRule(new PipeAccessRule(new SecurityIdentifier(WellKnownSidType.NetworkSid, null), PipeAccessRights.FullControl, AccessControlType.Deny));
        who.AddAccessRule(new PipeAccessRule(WindowsIdentity.GetCurrent().User!, PipeAccessRights.FullControl, AccessControlType.Allow));
        return NamedPipeServerStreamAcl.Create(name, PipeDirection.InOut, NamedPipeServerStream.MaxAllowedServerInstances,
            PipeTransmissionMode.Message, PipeOptions.Asynchronous | also, 65536, 65536, who);
    }

    private void Listen(NamedPipeServerStream pipe)
    {
        while (true)
        {
            try
            {
                pipe.WaitForConnection();
                var here = pipe;
                new Thread(() => Read(here)) { IsBackground = true, Name = "read" }.Start();
            }
            catch (IOException) { pipe.Dispose(); }     // it left before it was there
            pipe = Make();
        }
    }

    private void Read(NamedPipeServerStream pipe)
    {
        var cuse = new Cuse(pipe);
        var buffer = new byte[65536];
        var message = new MemoryStream();
        try
        {
            for (int got; (got = pipe.Read(buffer)) > 0 && message.Length < MessageMost;)
            {
                message.Write(buffer, 0, got);
                if (!pipe.IsMessageComplete) continue;
                if (Parse(cuse, message.ToArray()) is { } said) heard(said);
                message.SetLength(0);
            }
        }
        catch (Exception e) when (e is IOException or ObjectDisposedException) { }
        cuse.Close();
        pipe.Dispose();
        heard(new Heard(cuse, "left"));
    }

    private static Heard? Parse(Cuse from, byte[] raw)
    {
        try
        {
            using var json = JsonDocument.Parse(raw);
            var root = json.RootElement;
            string Get(string key) => root.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString()! : "";
            bool Is(string key) => root.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.True;
            int Number(string key) => root.TryGetProperty(key, out var v) && v.ValueKind == JsonValueKind.Number && v.TryGetInt32(out var n) ? n : 0;
            var (command, since) = ("", 0L);
            if (root.TryGetProperty("command", out var c) && c.ValueKind == JsonValueKind.Object)
                (command, since) = (c.GetProperty("text").GetString() ?? "", c.GetProperty("since").GetInt64());
            return new Heard(from, Get("t"), Get("id"), Get("t") == "key" ? Get("name") : Get("title"), Get("state"), Get("now"), Get("why"))
            {
                Source = Get("from"), Held = Is("held"), Headless = Is("headless"), Command = command,
                CommandSince = DateTimeOffset.FromUnixTimeSeconds(since).LocalDateTime,
                Ran = Number("ran"), Mods = Number("mods"), Vk = Number("vk"),
            };
        }
        catch (Exception e) when (e is JsonException or InvalidOperationException or KeyNotFoundException or FormatException or ArgumentOutOfRangeException) { return null; }
    }
}

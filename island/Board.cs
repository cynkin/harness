namespace Cuse.Island;

/// <summary>A task of some cuse, as it last said, and what the island knows of it.</summary>
internal sealed class Shown(Cuse? from, string id)
{
    public readonly Cuse? From = from;
    public readonly string Id = id;
    public string Title = "", State = "working", Now = "", Why = "", Source = "cli", Command = "";
    public int Ran;
    public bool Held, Headless;             // Held: that cuse has confirmed the interrupt
    public DateTime CommandSince, SentAt;
    public string Sent = "";                // the change it is reading
    public bool CarriesOn;                  // handed back without a change, until it says what it does
    public string Stop = "";                // the command the person stopped: "", "stopping" or "stopped"
    public bool Ended, Lost;                // kept in the box only because it was picked there

    public bool Over => Ended || Lost;
}

/// <summary>How the pill's mark looks.</summary>
internal enum MarkIs { None, Busy, Still, Needs, Bad, Outline }

/// <summary>What the pill says, in its order from left to right.</summary>
internal sealed record PillWords(MarkIs Mark, string Main, string Secs = "", string Meta = "", bool Whole = false, int More = 0, string Key = "", string After = "")
{
    /// <summary>In full, for a screen reader.</summary>
    public string All => Main + (Secs == "" ? "" : Look.Dot + Secs) + (Meta == "" ? "" : Look.Dot + Meta);
}

/// <summary>The tasks, and what is to be shown of them. No window, no pipe: only what was said and what it comes to.</summary>
internal sealed class Board
{
    public readonly List<Shown> Tasks = [];
    public bool Held, HasKey = true;        // Held: the person has the PC. HasKey: the interrupt key is the island's
    public string NotSent = "", Draft = ""; // why the last change ("ended", "unseen") or hand-back ("back") was not taken; the text kept while the box is closed
    private readonly List<(Cuse? To, string Id, string Text)> _sent = [];      // changes no cuse has answered yet
    private string _unsent = "";            // the words of those that were not taken, until the person has them back
    private DateTime _unsentUntil;
    public DateTime KeyTakenSince;
    public string KeyName = Look.Key;       // the interrupt key, as the person reads it
    private (PillWords Words, DateTime Until, bool Bad)? _end;

    public IEnumerable<Shown> Alive => Tasks.Where(t => !t.Over);
    public IEnumerable<Cuse> Cuses => Alive.Select(t => t.From).OfType<Cuse>().Distinct();

    /// <summary>The person's words came back, and they have not seen them: the island stays for them, with no task too.</summary>
    public bool KeepsWords => _unsent != "" && DateTime.Now < _unsentUntil;

    /// <summary>A change is on its way to `task`.</summary>
    public void Sent(Shown task, string text) => _sent.Add((task.From, task.Id, text));

    /// <summary>What belongs in the box now that it opens: words that were not taken, and the draft.</summary>
    public string TakeWords()
    {
        var words = _unsent == "" || Draft == "" ? _unsent + Draft : _unsent + "\n" + Draft;
        (_unsent, Draft) = ("", "");
        return words;
    }

    private void ComeBack(Predicate<(Cuse? To, string Id, string Text)> which, string why)
    {
        foreach (var (_, _, text) in _sent.FindAll(which))
        {
            _unsent += (_unsent == "" ? "" : "\n") + text;
            (NotSent, _unsentUntil) = (why, DateTime.Now.AddSeconds(Look.KeepWordsFor));
        }
        _sent.RemoveAll(which);
    }

    /// <summary>What a cuse said. False when it changes nothing here.</summary>
    public bool Hear(Heard said)
    {
        var task = Tasks.Find(t => t.From == said.From && t.Id == said.Id && !t.Over);
        switch (said.T)
        {
            case "task" when said.Id != "":
                if (task is null)
                {
                    Tasks.Add(task = new Shown(said.From, said.Id));
                    _end = null;
                }
                if (!said.Held && said.State is "reading" or "needs_you" && _sent.FindIndex(s => s.To == said.From && s.Id == said.Id) is var taken and >= 0)
                    _sent.RemoveAt(taken);
                if (said.State != "reading" && task.State == "reading") task.Sent = "";
                if (said.State == "reading" && task.State != "reading") task.SentAt = DateTime.Now;
                if (said.Now != "") task.CarriesOn = false;
                if (task.Stop == "stopping" && said.Command == "") task.Stop = "stopped";
                else if (said.Command != "")
                {
                    if (said.Command != task.Command) task.Stop = "";
                    (task.Command, task.CommandSince) = (said.Command, said.CommandSince);
                }
                else if (task.Stop == "") task.Command = "";
                (task.Title, task.State, task.Now, task.Held, task.Why, task.Ran) = (said.Title, said.State, said.Now, said.Held, said.Why, said.Ran);
                (task.Source, task.Headless) = (said.Source, said.Headless);
                return true;
            case "gone" when task is not null:
                task.Ended = true;
                End(task);
                ComeBack(s => s.To == said.From && s.Id == said.Id, "ended");       // it went before it read them
                return true;
            case "left":
                foreach (var lost in Tasks.Where(t => t.From == said.From && !t.Over).ToList())
                {
                    lost.Lost = true;
                    End(lost);
                }
                ComeBack(s => s.To == said.From, "ended");
                return true;
            case "refused":
                Held = true;
                if (said.Id != "") ComeBack(s => s.To == said.From && s.Id == said.Id, said.Why == "ended" ? "ended" : "unseen");
                else if (NotSent == "") NotSent = "back";
                return true;
            default:
                return said.T == "hands";
        }
    }

    private void End(Shown task)
    {
        var others = Alive.Any();
        var (words, seconds) = task switch
        {
            { Lost: true } => (new PillWords(MarkIs.Outline, Look.Lost, Meta: task.Title), Look.FailedFor),
            { State: "failed" } => (new PillWords(MarkIs.Bad, Look.Stopped, Meta: task.Why == "" ? Look.NoReason : task.Why, Whole: true), Look.FailedFor),
            { State: "stopped" } => (new PillWords(MarkIs.None, Look.Stopped, Meta: task.Title), others ? Look.ShortFor : Look.StoppedFor),
            _ => (new PillWords(MarkIs.None, Look.Done, Look.Time(task.Ran), task.Title), others ? Look.ShortFor : Look.DoneFor),
        };
        _end = (words, DateTime.Now.AddSeconds(seconds), task.Lost || task.State == "failed");
    }

    /// <summary>The tasks that ended while the box showed them, taken away now that it is closed.</summary>
    public void Sweep()
    {
        Tasks.RemoveAll(t => t.Over);
        if (Tasks.Count > 0) return;
        Held = false;
        if (!KeepsWords) (NotSent, Draft, _unsent) = ("", "", "");
    }

    /// <summary>When the end now shown is to go; null when none is.</summary>
    public DateTime? EndUntil => _end?.Until;

    public void EndOver() => _end = null;

    /// <summary>The task the pill is about: the box writes to it at first.</summary>
    public Shown? First()
    {
        Shown? Best(Func<Shown, bool> which) => Alive.Where(which).OrderBy(t => t.Headless).ThenByDescending(Tasks.IndexOf).FirstOrDefault();
        return Best(t => t.State == "needs_you") ?? Best(t => t.State == "reading") ?? Best(_ => true);
    }

    /// <summary>What the pill says now; null when there is nothing to show.</summary>
    public PillWords? Pill(bool narrow)
    {
        var task = First();
        var more = Alive.Count() - 1;
        var key = HasKey ? KeyName : Look.Click;
        if (task is { State: "needs_you" })
            return new(MarkIs.Needs, Look.NeedsYou, Meta: task.Source == "cli" ? Look.InTerminal : Look.InWindow, Whole: true, More: more, Key: key);
        if (NotSent != "" && (task is not null || KeepsWords))
            return new(MarkIs.Bad, NotSent == "back" ? Look.NotBack : Look.NotSent, Key: key, After: HasKey ? Look.SeeWhy : "");
        if (task is { State: "reading" })
        {
            var s = (int)(DateTime.Now - task.SentAt).TotalSeconds;
            return new(MarkIs.Busy, Look.Reading, s >= Look.CountFrom ? Look.Time(s) : "", task.Sent, Key: key);
        }
        if (_end is { } end && (end.Bad || task is null || !Held)) return end.Words;
        if (task is null) return null;
        if (Held)
            return new(MarkIs.Still, Look.Paused, Meta: Draft != "" ? Look.Kept : "", Key: key, After: Draft != "" || !HasKey ? "" : Look.TypeOrBack);
        if (!HasKey && (DateTime.Now - KeyTakenSince).TotalSeconds < Look.KeyTakenFor) return new(MarkIs.Busy, KeyName.Length <= Look.KeyNameShort ? Look.KeyTaken + KeyName : KeyName + Look.KeyTakenShort, Key: key);
        var main = task.Now != "" ? task.Now : task.CarriesOn ? Look.CarryingOn : Look.Working;
        return new(MarkIs.Busy, main, Meta: narrow ? "" : task.Title, More: more, Key: key);
    }
}

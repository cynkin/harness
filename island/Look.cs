using System.Windows;
using System.Windows.Media;
using Microsoft.Win32;

namespace Cuse.Island;

/// <summary>Every size, colour, time and word of the island (docs/designs/island-ui.md). Sizes are device-independent pixels.</summary>
internal static class Look
{
    // The window, which never changes its size, and where it stands.
    public const double WindowWidth = 592, WindowHeight = 500, TopGap = 6, SideGap = 16, Narrow = 1400;

    // The pill: `[13] mark [9] main · meta +n [13] (Alt X) [5]`, inside its line.
    public const double PillHeight = 34, PillMost = 530, PillLeft = 13, PillRight = 5, PillRightNoKey = 15;
    public const double PillText = 15, PillLine = 22, PillMark = 9, PillMarkGap = 9, MainMost = 236, MetaMost = 208, WholeMost = 346, MoreGap = 8;
    public const double CapHeight = 22, CapCorner = 11, CapPad = 9, CapGap = 13, AfterLeft = 8, AfterRight = 9;

    // The box.
    public const double BoxWidth = 560, BoxCorner = 16, InputLeft = 36, InputRight = 16, InputTop = 12, GlyphLeft = 16, InputTopFirst = 6;
    public const double InputText = 14, InputLine = 22, InputLines = 8, ThumbWidth = 6, NoteBelow = 12;
    public const double Text = 13, TextLine = 20, Small = 12, SmallLine = 16, Mark = 8, MarkGap = 8, MarkCorner = 1;
    public const double RowHeight = 28, RowCorner = 6, RowsTop = 6, RowsSide = 8, RowPad = 8, RowPadMany = 28, RowMark = 10, RowGap = 12, NowMost = 208, HeadHeight = 24;
    public const int RowsMost = 4;
    public const double CommandHeight = 40, FootHeight = 48, FootLeft = 16, FootRight = 12, ButtonHeight = 28, ButtonGap = 4, KeyGap = 8, KeyHeight = 18, KeyCorner = 4, KeyPad = 5;

    public static readonly FontFamily Font = new(new Uri("pack://application:,,,/"), "./fonts/#JetBrains Mono, Cascadia Mono, Consolas");

    // Springs: stiffness and damping, unit mass.
    public static readonly (double K, double C) Snappy = (400, 30), Bouncy = (300, 20);
    public const double InFrom = 8, InScale = 0.92;

    // Times, in seconds.
    public const double Fade = 0.12, FadeBack = 0.3, FullFor = 1.5, Breath = 2.4, BreathLow = 0.65;
    public const double DoneFor = 4, FailedFor = 8, StoppedFor = 2.5, ShortFor = 1.5, LeaveAfter = 5, NobodyFor = 30;
    public const double KeyAgain = 5, KeyTakenFor = 6, KeepWordsFor = 120, KeyNameMost = 30, KeyNameShort = 6, StuckAfter = 1, CountFrom = 2, FollowEvery = 1;
    public const double UnderPointer = 0.12, UnderPointerContrast = 0.4, PointerPad = 4;
    public const int TextMost = 20000, InputLinesLeast = 1;

    // Words of the pill.
    public const string Working = "Working", Paused = "Paused for you", Kept = "Your text is kept", TypeOrBack = "Type or hand back";
    public const string Reading = "Reading your change", CarryingOn = "Carrying on", NotSent = "Your change was not sent", NotBack = "Not handed back", SeeWhy = "See why";
    public const string NeedsYou = "Needs you", InWindow = "Answer in the cuse window", InTerminal = "Answer in the terminal";
    public const string Done = "Done", Stopped = "Stopped", NoReason = "See the task for the reason", Lost = "Lost touch with cuse";
    public const string Key = "Alt X", KeyTaken = "Another program uses ", KeyTakenShort = " in use", Click = "Click to type", Dot = " · ";

    // Words of the box.
    public const string Glyph = "›", Placeholder = "What should cuse do differently?", SendTo = "Send to", Next = "Next", Tab = "Tab";
    public const string Pausing = "Pausing", PausedBox = "Paused", NotYet = "Not paused yet";
    public const string Keep = "Keep the PC", Close = "Close", Esc = "Esc", HandBack = "Hand back", Send = "Send and hand back", Enter = "Enter";
    public const string Prompt = "$", StopCommand = "Stop command", Stopping = "Stopping", AltS = "Alt S", CommandStopped = "stopped", CommandRunning = "running ";
    public const string RowNeedsWindow = "Needs you in the cuse window", RowNeedsTerminal = "Needs you in the terminal", RowEnded = "Ended", RowLost = "Lost touch";
    public const string NoteStuck = "cuse has not answered yet. It may still finish the action it is on.";
    public const string NoteEnded = "This task has ended. Copy your text if you need it, then press Esc.";
    public const string NoteEndedMany = "This task has ended. Pick another with Tab, or press Esc.";
    public const string NoteLost = "Lost touch with cuse, so nothing can be sent. Copy your text if you need it, then press Esc.";
    public const string NoteNotSent = "Not sent: cuse could not confirm that you typed it. Type a letter, then send it again.";
    public const string NoteNotBack = "Not handed back: cuse could not confirm that you pressed it. Press Enter again.";
    public const string NoteTooLate = "Not sent: that task had ended. Pick another with Tab, or press Esc.";
    public const string NoteTextOnly = "Only text can go in this box.";
    public static string NoteTooLong(int n) => FormattableString.Invariant($"Too long to send: {n:N0} characters, and the most is {TextMost:N0}.");
    public static string Of(int n, int all) => $"{SendTo}{Dot}{n} of {all}";

    // Words for screen readers.
    public const string WindowName = "cuse island", InputName = "Change for cuse";
    public const string InputHelp = "Enter sends it and hands the PC back. Escape closes the box and you keep the PC.";
    public const string SayPaused = "Paused. You have the PC.", SayNeeds = "cuse needs you. ", SaySent = "Sent. cuse is reading your change.";

    /// <summary>9s, 1m 7s, 2h 5m.</summary>
    public static string Time(int s) =>
        s < 60 ? $"{s}s" : s < 3600 ? $"{s / 60}m" + (s % 60 > 0 ? $" {s % 60}s" : "") : $"{s / 3600}h" + (s % 3600 / 60 > 0 ? $" {s % 3600 / 60}m" : "");

    // Colours, by name: each is a resource of the window, so that a change of Windows' theme reaches all that is drawn.
    private static readonly string[] Names =
        ["Bg", "Hover", "Select", "Line", "LineStrong", "Text", "Text2", "Text3", "Violet", "Focus", "Needs", "Bad", "Primary", "PrimaryHover", "OnPrimary", "KeyOnPrimary", "Selection"];
    private static readonly int[] Dark =
        [0x0C0A0E, 0x151119, 0x1A181B, 0x282629, 0x4E4B4C, 0xF6F1EC, 0xB3A8B1, 0x9C919A, 0xA98BFF, 0xC9B6FF, 0xF0B44C, 0xFF6B6B, 0xEBE3EF, 0xE0D4F1, 0x0C0A0E, 0x39353B, 0x3D3455];
    private static readonly int[] Light =
        [0xFBF7F2, 0xF3EDE6, 0xEFEAE6, 0xE0DCD9, 0xB9B3B3, 0x1E1320, 0x5F4F5B, 0x6B5A67, 0x6D3FD6, 0x6D3FD6, 0x8A5300, 0xC22A2A, 0x291939, 0x341F53, 0xFBF7F2, 0xD1CBCD, 0xD9CCF4];

    /// <summary>"dark", "light" or "contrast" for a preview; "" is as Windows' apps are.</summary>
    public static string Forced = "";

    public static bool Contrast => SystemParameters.HighContrast || Forced == "contrast";
    public static bool Still => !SystemParameters.ClientAreaAnimation;
    public static double Edge => Contrast ? 2 : 1;

    public static ResourceDictionary Colours()
    {
        var all = new ResourceDictionary();
        var light = Forced == "light" || Forced == ""
            && Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1) is 1;
        for (var i = 0; i < Names.Length; i++) all[Names[i]] = Solid((light ? Light : Dark)[i]);
        all["Off"] = 0.5;               // a button that is off
        if (!Contrast) return all;
        foreach (var name in Names) all[name] = SystemColors.WindowTextBrush;
        foreach (var name in new[] { "Bg", "Hover", "Select" }) all[name] = SystemColors.WindowBrush;
        foreach (var name in new[] { "Primary", "PrimaryHover", "Selection", "Focus" }) all[name] = SystemColors.HighlightBrush;
        foreach (var name in new[] { "OnPrimary", "KeyOnPrimary" }) all[name] = SystemColors.HighlightTextBrush;
        all["Off"] = 1.0;
        return all;
    }

    private static SolidColorBrush Solid(int rgb)
    {
        var brush = new SolidColorBrush(Color.FromRgb((byte)(rgb >> 16), (byte)(rgb >> 8), (byte)rgb));
        brush.Freeze();
        return brush;
    }
}

using System.Globalization;
using System.IO;
using System.Windows;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace Cuse.Island;

/// <summary>`cuse-island --preview STATE [--theme dark|light|contrast] [--tasks N] [--pick N] [--text short|long|scroll|over] [--long]
/// [--command] [--nokey] [--key NAME] [--wide PIXELS] [--tall PIXELS] [--shot FILE [--scale 1.5]]`: a state of docs/designs/island-ui.md with sample words, for a
/// look at it. It takes no hotkey, no keyboard and no pipe. With --shot it is drawn into a picture and never on the screen.</summary>
internal static class Preview
{
    private static readonly (string Title, string Now)[] Samples =
    [
        ("Compare the prices of three phones and tell me which to buy", "Opening amazon.in"), ("Rename the holiday photos", "Moving a file"),
        ("Fix the failing build", "Running a command"), ("Collect the electricity bills into one sheet", "Reading bill-november.pdf"),
        ("Book the Saturday train", "Filling a form"), ("Back up the notes folder", "Looking in a folder"),
    ];
    private const string LongTitle = "Go through every invoice in the shared folder, match each one to its bank payment and list the ones that nobody has paid yet, newest first";
    private const string LongNow = "Reading quarterly-reconciliation-2026-final-v7-with-comments.xlsx";
    private const string LongText = "Only look at the 256 GB versions, and leave out anything that ships after Saturday. If two phones cost about the same, take "
        + "the one with the longer warranty. Put the three prices in one short table with the shop name beside each, and do not add anything to the cart. "
        + "When a shop shows a bank offer, write the price without it and note the offer in its own column, because I may pay with a different card this time.";

    public static void Run(Application app, string state, string[] args)
    {
        string Value(string name, string other) => Array.IndexOf(args, name) is var i and >= 0 && i + 1 < args.Length ? args[i + 1] : other;
        bool Has(string name) => args.Contains(name);
        Look.Forced = Value("--theme", "");
        var text = Value("--text", "") switch { "short" => "Only the 256 GB versions", "long" => LongText, "scroll" => LongText + "\n\n" + LongText, "over" => string.Concat(Enumerable.Repeat("x ", 11705)), _ => "" };
        var pick = int.Parse(Value("--pick", "1")) - 1;
        var window = new IslandWindow();
        var scale = double.Parse(Value("--scale", "1.5"), CultureInfo.InvariantCulture);
        if (Has("--shot")) Scale((FrameworkElement)window.Content, scale);
        window.Stage(board =>
        {
            board.HasKey = !Has("--nokey");
            board.KeyName = Value("--key", Look.Key);
            board.KeyTakenSince = Has("--nokey-first") ? DateTime.Now.AddHours(1) : DateTime.MinValue;
            board.Held = state is "paused" or "notsent" or "notback" || state.StartsWith("open");
            board.NotSent = state switch { "notsent" => "unseen", "notback" => "back", _ => "" };
            board.Draft = state == "paused" ? text : "";
            var count = int.Parse(Value("--tasks", "1"));
            for (var i = count - 1; i >= 0; i--)        // the pill shows the one started last
            {
                var one = i == pick;
                var task = new Shown(null, one && state == "open-stuck" ? "stuck" : $"{i}")
                {
                    Title = Has("--long") && i == 0 ? LongTitle : Samples[i].Title, Now = Has("--long") && i == 0 ? LongNow : Samples[i].Now,
                    Held = state is not ("open-pausing" or "open-stuck"), Source = state == "needs-cli" ? "cli" : "app", Sent = one ? "picked" : "",
                };
                if (Has("--command") && one) (task.Command, task.CommandSince) = (Has("--long") ? "npm run build --workspace=storefront --configuration=production --verbose" : "npm run build", DateTime.Now.AddSeconds(-134));
                if (one && state is "needs" or "needs-cli" or "open-needs") task.State = "needs_you";
                if (state == "reading") (task.State, task.SentAt, task.Sent) = ("reading", DateTime.Now.AddSeconds(-4), "only the 256 GB versions");
                if (state.StartsWith("open")) board.Tasks.Insert(0, task);
                else board.Tasks.Add(task);
                if (one) (task.Ended, task.Lost) = (state == "open-ended", state == "open-lost");
                if (state is not ("done" or "failed" or "stopped" or "lost")) continue;
                (task.State, task.Ran, task.Why) = (state, 67, "The model could not be reached");
                board.Hear(new Heard(null, state == "lost" ? "left" : "gone", task.Id));
            }
        }, state.StartsWith("open"), text, state == "open-notsent" ? Look.NoteNotSent : "", double.Parse(Value("--wide", "1920")), double.Parse(Value("--tall", "1080")));

        if (Has("--shot"))
        {
            Shoot((FrameworkElement)window.Content, Value("--shot", ""), scale);
            return;
        }
        window.ShowPreview();
        app.Run();
    }

    private static void Scale(FrameworkElement all, double scale)
    {
        TextOptions.SetTextFormattingMode(all, scale < 1.5 ? TextFormattingMode.Display : TextFormattingMode.Ideal);
        Make.Scaled(scale);
        VisualTreeHelper.SetRootDpi(all, new DpiScale(scale, scale));
    }

    private static void Shoot(FrameworkElement all, string file, double scale)
    {
        var size = new Size(Look.WindowWidth, Look.WindowHeight);
        all.Measure(size);
        all.Arrange(new Rect(size));
        all.UpdateLayout();
        all.Dispatcher.Invoke(() => { }, System.Windows.Threading.DispatcherPriority.ApplicationIdle);
        var picture = new RenderTargetBitmap((int)(size.Width * scale), (int)(size.Height * scale), 96 * scale, 96 * scale, PixelFormats.Pbgra32);
        var back = new DrawingVisual();
        using (var dc = back.RenderOpen()) dc.DrawRectangle(new SolidColorBrush(Look.Forced == "light" ? Color.FromRgb(0xDE, 0xE1, 0xE6) : Color.FromRgb(0x20, 0x21, 0x24)), null, new Rect(size));
        picture.Render(back);
        picture.Render(all);
        var png = new PngBitmapEncoder();
        png.Frames.Add(BitmapFrame.Create(picture));
        using var stream = File.Create(file);
        png.Save(stream);
    }
}

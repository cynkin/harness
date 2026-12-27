using System.Windows;
using System.Windows.Automation;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Shapes;

namespace Cuse.Island;

/// <summary>Small things that the pill and the box are both made of.</summary>
internal static class Make
{
    /// <summary>WPF sets a line of text lower in its line box than the design does: all text goes up by this, whole pixels.</summary>
    public static readonly TranslateTransform Up = new();

    public static void Scaled(double scale) => Up.Y = -Math.Round(1.2 * scale) / scale;

    public static TextBlock Words(double size, double line, string colour, string text = "")
    {
        var block = new TextBlock
        {
            Text = text, FontSize = size, LineHeight = line, LineStackingStrategy = LineStackingStrategy.BlockLineHeight,
            TextTrimming = TextTrimming.CharacterEllipsis, VerticalAlignment = VerticalAlignment.Center, RenderTransform = Up,
        };
        block.SetResourceReference(TextBlock.ForegroundProperty, colour);
        return block;
    }

    /// <summary>A key, or a word that stands for one, in its line.</summary>
    public static Border Key(TextBlock words, double height, double corner, double pad, string line = "LineStrong")
    {
        var key = new Border
        {
            Child = words, Height = height, CornerRadius = new(corner), Padding = new(pad, 0, pad, 0), BorderThickness = new(1),
            VerticalAlignment = VerticalAlignment.Center,
        };
        key.SetResourceReference(Border.BorderBrushProperty, line);
        return key;
    }

    public static Border Key(string words, string colour = "Text3", string line = "LineStrong") =>
        Key(Words(Look.Small, Look.SmallLine, colour, words), Look.KeyHeight, Look.KeyCorner, Look.KeyPad, line);

    public static Rectangle Mark(double size) => new()
        { Width = size, Height = size, RadiusX = Look.MarkCorner, RadiusY = Look.MarkCorner, VerticalAlignment = VerticalAlignment.Center };

    /// <summary>The mark's colour, and its slow breath while cuse works.</summary>
    public static void Set(Rectangle mark, MarkIs what, bool breathes)
    {
        mark.Visibility = what == MarkIs.None ? Visibility.Collapsed : Visibility.Visible;
        var colour = what switch { MarkIs.Busy => "Violet", MarkIs.Needs => "Needs", MarkIs.Bad => "Bad", _ => "Text3" };
        if (what == MarkIs.Outline)
        {
            mark.Fill = null;
            mark.StrokeThickness = 1.5;
            mark.SetResourceReference(Shape.StrokeProperty, colour);
        }
        else
        {
            mark.Stroke = null;
            mark.SetResourceReference(Shape.FillProperty, colour);
        }
        breathes &= what == MarkIs.Busy && !Look.Still;
        if (breathes == (mark.Tag is true)) return;
        mark.Tag = breathes;
        if (!breathes)
        {
            mark.BeginAnimation(UIElement.OpacityProperty, null);
            return;
        }
        var breath = new DoubleAnimation(1, Look.BreathLow, TimeSpan.FromSeconds(Look.Breath / 2))
            { AutoReverse = true, RepeatBehavior = RepeatBehavior.Forever, EasingFunction = new SineEase { EasingMode = EasingMode.EaseInOut } };
        Timeline.SetDesiredFrameRate(breath, 20);
        mark.BeginAnimation(UIElement.OpacityProperty, breath);
    }
}

/// <summary>The pill's one line.</summary>
internal sealed class PillView : StackPanel
{
    private readonly Rectangle _mark = Make.Mark(Look.PillMark);
    private readonly TextBlock _main = Make.Words(Look.PillText, Look.PillLine, "Text"), _secs = Make.Words(Look.PillText, Look.PillLine, "Text2");
    private readonly TextBlock _meta = Make.Words(Look.PillText, Look.PillLine, "Text2"), _more = Make.Words(Look.PillText, Look.PillLine, "Text2");
    private readonly TextBlock _capWords = Make.Words(Look.Text, Look.TextLine, "Text2"), _after = Make.Words(Look.Text, Look.TextLine, "Text2");
    private readonly Border _cap;
    private double _slot;               // the activity's width: it does not get narrower while cuse works

    public PillView()
    {
        Orientation = Orientation.Horizontal;
        _cap = Make.Key(_capWords, Look.CapHeight, Look.CapCorner, Look.CapPad);
        _mark.Margin = new(0, 0, Look.PillMarkGap, 0);
        _more.Margin = new(Look.MoreGap, 0, 0, 0);
        _cap.Margin = new(Look.CapGap, 0, 0, 0);
        _after.Margin = new(Look.AfterLeft, 0, Look.AfterRight, 0);
        foreach (var part in new UIElement[] { _mark, _main, _secs, _meta, _more, _cap, _after }) Children.Add(part);
    }

    /// <summary>These words, and the width the pill needs for them, its line included: at most `most`.</summary>
    public double Set(PillWords words, double most)
    {
        var edge = Look.Edge;
        Height = Look.PillHeight - 2 * edge;
        Margin = new(edge, edge, 0, 0);
        var works = words.Mark == MarkIs.Busy && words.Secs == "" && words.Main != Look.Reading;
        if (!works) _slot = 0;
        Make.Set(_mark, words.Mark, breathes: true);
        var left = most - 2 * edge - Look.PillLeft - (words.Key == "" ? Look.PillRightNoKey : Look.PillRight) - (words.Mark == MarkIs.None ? 0 : Look.PillMark + Look.PillMarkGap);
        _mark.Margin = new(Look.PillLeft, 0, Look.PillMarkGap, 0);
        _capWords.Text = words.Key;
        _cap.Visibility = words.Key == "" ? Visibility.Collapsed : Visibility.Visible;
        if (words.Key != "") left -= Wide(_cap);
        left -= Say(_secs, words.Secs == "" ? "" : Look.Dot + words.Secs) + Say(_more, words.More > 0 ? $"+{words.More}" : "") + Say(_after, words.After);
        // What does not fit gives way: the meta first, then the main words.
        var main = Math.Max(_slot, Say(_main, words.Main, Math.Min(Look.MainMost, left)));
        var meta = Say(_meta, words.Meta == "" ? "" : Look.Dot + words.Meta, Math.Min(words.Whole ? Look.WholeMost : Look.MetaMost, left - main));
        if (works) _slot = main;
        _main.Width = main;
        _meta.Width = meta;
        _main.Margin = new(words.Mark == MarkIs.None ? Look.PillLeft : 0, 0, 0, 0);
        AutomationProperties.SetName(this, words.All);
        return most - left + main + meta;
    }

    /// <summary>`text`, cut to fit `most`: by letters here, for WPF's own cut leaves its room empty after it. Returns its width.</summary>
    private static double Say(TextBlock block, string text, double most = double.PositiveInfinity)
    {
        block.Width = double.NaN;
        block.Text = text;
        block.Visibility = Visibility.Visible;
        var wide = text == "" ? 0 : Wide(block);
        if (wide > most)
        {
            var (fits, tooMany) = (0, text.Length);
            while (tooMany - fits > 1)
            {
                var half = (fits + tooMany) / 2;
                block.Text = Cut(text, half);
                if (Wide(block) <= most) fits = half; else tooMany = half;
            }
            block.Text = fits > Look.Dot.Length ? Cut(text, fits) : "";
            wide = block.Text == "" ? 0 : Wide(block);
        }
        if (block.Text == "") block.Visibility = Visibility.Collapsed;
        return wide;
    }

    private static string Cut(string text, int letters)
    {
        if (letters > 0 && char.IsHighSurrogate(text[letters - 1])) letters--;
        return text[..letters].TrimEnd() + "…";
    }

    private static double Wide(UIElement part)
    {
        part.Measure(new(double.PositiveInfinity, double.PositiveInfinity));
        return Math.Ceiling(part.DesiredSize.Width) + 1;        // 1: rounded to pixels, it must not come out too narrow
    }
}

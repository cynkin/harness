using System.Windows;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Shapes;

namespace Cuse.Island;

/// <summary>What the box shows besides the text.</summary>
internal sealed record BoxWords(Shown? Picked, IReadOnlyList<Shown> Tasks, bool Stuck, string Note, bool Warns);

/// <summary>Something a screen reader finds by its name.</summary>
internal sealed class Named(AutomationControlType kind) : ContentControl
{
    protected override AutomationPeer OnCreateAutomationPeer() => new Peer(this, kind);

    private sealed class Peer(FrameworkElement of, AutomationControlType kind) : FrameworkElementAutomationPeer(of)
    {
        protected override AutomationControlType GetAutomationControlTypeCore() => kind;
        protected override bool IsControlElementCore() => true;
    }
}

/// <summary>The text field. A screen reader reads it through its Text pattern; it has no Value pattern, through which any
/// program could put words into it.</summary>
internal sealed class Field : TextBox
{
    protected override AutomationPeer OnCreateAutomationPeer() => new Peer(this);

    private sealed class Peer(TextBox of) : TextBoxAutomationPeer(of)
    {
        public override object? GetPattern(PatternInterface pattern) => pattern == PatternInterface.Value ? null : base.GetPattern(pattern);
    }
}

/// <summary>The box: the text, a note, whom it goes to, a running command, and the two ways out.</summary>
internal sealed class BoxView : StackPanel
{
    public readonly TextBox Input;
    public readonly Button Keep, Send, Stop;
    public readonly TranslateTransform FieldShift = new();
    public event Action<Shown>? Picked;

    private readonly TextBlock _placeholder = Make.Words(Look.InputText, Look.InputLine, "Text3", Look.Placeholder);
    private readonly TextBlock _note = Make.Words(Look.Small, Look.SmallLine, "Bad"), _head = Make.Words(Look.Small, Look.SmallLine, "Text3");
    private readonly TextBlock _command = Make.Words(Look.Text, Look.TextLine, "Text"), _commandState = Make.Words(Look.Small, Look.SmallLine, "Text2");
    private readonly TextBlock _who = Make.Words(Look.Text, Look.TextLine, "Text2");
    private readonly TextBlock _keepWords = Button13(Look.Keep), _sendWords = Button13(Look.HandBack), _stopWords = Button13(Look.StopCommand);
    private readonly Border _stopKey = Make.Key(Look.AltS);
    private readonly Rectangle _whoMark = Make.Mark(Look.Mark);
    private readonly Border _commandRow, _rowsLine;
    private readonly StackPanel _rows = new() { Margin = new(Look.RowsSide, Look.RowsTop, Look.RowsSide, Look.RowsTop) };
    private string _rowsSay = "";
    private readonly StackPanel _whoRow = new() { Orientation = Orientation.Horizontal };
    private readonly DockPanel _headRow;

    /// <summary>A button's words: its colour and weight are the button's.</summary>
    private static TextBlock Button13(string text) => new()
    {
        Text = text, FontSize = Look.Text, LineHeight = Look.TextLine, LineStackingStrategy = LineStackingStrategy.BlockLineHeight,
        VerticalAlignment = VerticalAlignment.Center, RenderTransform = Make.Up,
    };

    public BoxView(ResourceDictionary parts)
    {
        var glyph = Make.Words(Look.InputText, Look.InputLine, "Violet", Look.Glyph);
        (glyph.FontWeight, glyph.VerticalAlignment, glyph.HorizontalAlignment) = (FontWeights.SemiBold, VerticalAlignment.Top, HorizontalAlignment.Left);
        glyph.Margin = new(Look.GlyphLeft, Look.InputTop, 0, 0);
        (_placeholder.Margin, _placeholder.VerticalAlignment, _placeholder.IsHitTestVisible) = (new(Look.InputLeft, Look.InputTop, Look.InputRight, 0), VerticalAlignment.Top, false);
        Input = new Field
        {
            Style = (Style)parts["Input"], AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, FontSize = Look.InputText, Padding = new(0),
            MaxHeight = Look.InputLines * Look.InputLine, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, BorderThickness = new(0),
            Margin = new(Look.InputLeft - 2, Look.InputTop, Look.InputRight - 2, Look.InputTop),        // WPF keeps 2 on each side of the text
        };
        Input.RenderTransform = Make.Up;
        TextBlock.SetLineHeight(Input, Look.InputLine);
        TextBlock.SetLineStackingStrategy(Input, LineStackingStrategy.BlockLineHeight);
        AutomationProperties.SetName(Input, Look.InputName);
        AutomationProperties.SetHelpText(Input, Look.InputHelp);
        Input.TextChanged += (_, _) => _placeholder.Visibility = Input.Text == "" ? Visibility.Visible : Visibility.Collapsed;
        var field = new Grid { RenderTransform = FieldShift };
        foreach (var part in new UIElement[] { glyph, _placeholder, Input }) field.Children.Add(part);

        (_note.TextWrapping, _note.TextTrimming, _note.Margin) = (TextWrapping.Wrap, TextTrimming.None, new(Look.InputLeft, 0, Look.InputRight, Look.NoteBelow));
        AutomationProperties.SetLiveSetting(_note, AutomationLiveSetting.Polite);

        var next = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right };
        var nextWords = Make.Words(Look.Small, Look.SmallLine, "Text3", Look.Next);
        nextWords.Margin = new(0, 0, Look.KeyGap, 0);
        next.Children.Add(nextWords);
        next.Children.Add(Make.Key(Look.Tab));
        _headRow = new DockPanel { Height = Look.HeadHeight, Margin = new(Look.RowPad, 0, Look.RowPad, 0) };
        _headRow.Children.Add(_head);
        _headRow.Children.Add(next);
        AutomationProperties.SetName(_rows, Look.SendTo);

        Stop = Press((Style)parts["Outline"], _stopWords, _stopKey, Look.StopCommand, Look.AltS);
        var prompt = Make.Words(Look.Text, Look.TextLine, "Text2", Look.Prompt);
        prompt.Margin = new(0, 0, Look.KeyGap, 0);
        _commandState.Margin = new(0, 0, Look.KeyGap, 0);
        var line = new Grid { ColumnDefinitions = { Auto(), new() { Width = new(1, GridUnitType.Star) }, Auto() } };
        var left = new Row(_command, _commandState);
        Put(line, prompt, 0);
        Put(line, left, 1);
        Put(line, Stop, 2);
        _commandRow = Line(line, Look.CommandHeight);

        Keep = Press((Style)parts["Quiet"], _keepWords, Make.Key(Look.Esc), Look.Keep, Look.Esc);
        Send = Press((Style)parts["Primary"], _sendWords, Make.Key(Look.Enter, "KeyOnPrimary", "KeyOnPrimary"), Look.HandBack, Look.Enter);
        _whoMark.Margin = new(0, 0, Look.MarkGap, 0);
        _whoRow.Children.Add(_whoMark);
        _whoRow.Children.Add(_who);
        var foot = new Grid { ColumnDefinitions = { new() { Width = new(1, GridUnitType.Star) }, Auto(), Auto() } };
        Put(foot, _whoRow, 0);
        Put(foot, Keep, 1);
        Put(foot, Send, 2);

        _rowsLine = Line(_rows, double.NaN, 0, 0);
        foreach (var part in new UIElement[] { field, _note, _rowsLine, _commandRow, Line(foot, Look.FootHeight) }) Children.Add(part);
    }

    private static ColumnDefinition Auto() => new() { Width = GridLength.Auto };

    private static void Put(Grid grid, UIElement part, int column)
    {
        Grid.SetColumn(part, column);
        grid.Children.Add(part);
    }

    private static Border Line(UIElement child, double height, double left = Look.FootLeft, double right = Look.FootRight)
    {
        var row = new Border { Child = child, Height = height, BorderThickness = new(0, 1, 0, 0), Padding = new(left, 0, right, 0) };
        row.SetResourceReference(Border.BorderBrushProperty, "Line");
        return row;
    }

    private static Button Press(Style style, TextBlock words, Border key, string name, string keyName)
    {
        key.Margin = new(Look.KeyGap, 0, 0, 0);
        var button = new Button { Style = style, Content = new StackPanel { Orientation = Orientation.Horizontal, Children = { words, key } } };
        AutomationProperties.SetName(button, name);
        AutomationProperties.SetAcceleratorKey(button, keyName);
        return button;
    }

    /// <summary>All but the text, which is the person's. Returns the box's height, `most` or less: on a low screen the
    /// text shows fewer lines and scrolls.</summary>
    public double Set(BoxWords now, double width, double most)
    {
        var edge = Look.Edge;
        Width = width - 2 * edge;
        Margin = new(edge, edge, 0, 0);
        var (picked, many) = (now.Picked, now.Tasks.Count > 1);
        var tooLong = Input.Text.Length > Look.TextMost;
        var over = picked is null || picked.Over;

        var (note, warns) = tooLong ? (Look.NoteTooLong(Input.Text.Length), false) : picked switch
        {
            { Lost: true } => (Look.NoteLost, false),
            { Ended: true } => (many ? Look.NoteEndedMany : Look.NoteEnded, false),
            null when !many => (Look.NoteEnded, false),
            _ => now.Note != "" ? (now.Note, now.Warns) : now.Stuck ? (Look.NoteStuck, true) : ("", false),
        };
        if (_note.Text != note)
        {
            _note.Text = note;
            if (note != "") UIElementAutomationPeer.FromElement(_note)?.RaiseAutomationEvent(AutomationEvents.LiveRegionChanged);
        }
        _note.SetResourceReference(TextBlock.ForegroundProperty, warns ? "Text2" : "Bad");
        _note.Visibility = note == "" ? Visibility.Collapsed : Visibility.Visible;

        Rows(now.Tasks, picked, many);
        _rowsLine.Visibility = now.Tasks.Count == 0 ? Visibility.Collapsed : Visibility.Visible;

        _commandRow.Visibility = picked is { Command: not "", Over: false } ? Visibility.Visible : Visibility.Collapsed;
        if (picked is { Command: not "" })
        {
            _command.Text = picked.Command;
            _commandState.Text = Look.Dot + (picked.Stop == "stopped" ? Look.CommandStopped
                : Look.CommandRunning + Look.Time(Math.Max(0, (int)(DateTime.Now - picked.CommandSince).TotalSeconds)));
            _stopWords.Text = picked.Stop == "stopping" ? Look.Stopping : Look.StopCommand;
            _stopKey.Visibility = picked.Stop == "" ? Visibility.Visible : Visibility.Collapsed;
            Stop.Padding = new(12, 0, picked.Stop == "" ? 8 : 12, 0);
            Stop.IsEnabled = picked.Stop == "";
            Stop.Visibility = picked.Stop == "stopped" ? Visibility.Collapsed : Visibility.Visible;
        }

        var close = picked is null || picked.Lost || picked.Ended && !many;
        _whoRow.Visibility = close ? Visibility.Collapsed : Visibility.Visible;
        Make.Set(_whoMark, over || picked!.Held ? MarkIs.Still : MarkIs.Busy, breathes: false);
        _who.Text = over || picked!.Held ? Look.PausedBox : now.Stuck ? Look.NotYet : Look.Pausing;
        _keepWords.Text = close ? Look.Close : Look.Keep;
        _sendWords.Text = Input.Text.Trim() == "" ? Look.HandBack : Look.Send;
        AutomationProperties.SetName(Keep, _keepWords.Text);
        AutomationProperties.SetName(Send, _sendWords.Text);
        Send.IsEnabled = !over && !tooLong;

        LayOut(width);
        var others = DesiredSize.Height + edge - Input.DesiredSize.Height + Look.InputTop * 2;
        var lines = Math.Clamp(Math.Floor((most - others) / Look.InputLine), Look.InputLinesLeast, Look.InputLines) * Look.InputLine;
        if (lines != Input.MaxHeight)
        {
            Input.MaxHeight = lines;
            LayOut(width);
        }
        return DesiredSize.Height + edge;
    }

    /// <summary>The size as it is now. Measure alone would give the old one after a change deep inside, such as a new line of text.</summary>
    private void LayOut(double width)
    {
        Measure(new(width, double.PositiveInfinity));
        UpdateLayout();
    }

    private void Rows(IReadOnlyList<Shown> tasks, Shown? picked, bool many)
    {
        var says = string.Join('\n', tasks.Select(t => $"{t == picked} {t.Id} {t.Title} {t.Lost} {t.Ended} {t.State} {t.Now}")) + Look.Contrast;
        if (says == _rowsSay) return;           // the same rows: nothing to make for a letter typed
        _rowsSay = says;
        _rows.Children.Clear();
        var at = picked is null ? 0 : Math.Max(0, tasks.ToList().IndexOf(picked));
        if (many)
        {
            _head.Text = tasks.Count > Look.RowsMost ? Look.Of(at + 1, tasks.Count) : Look.SendTo;
            _rows.Children.Add(_headRow);
        }
        var from = Math.Max(0, Math.Min(at - Look.RowsMost + 1, tasks.Count - Look.RowsMost));
        foreach (var task in tasks.Skip(from).Take(Look.RowsMost)) _rows.Children.Add(OneRow(task, task == picked, many));
    }

    private UIElement OneRow(Shown task, bool picked, bool many)
    {
        var (words, colour) = task switch
        {
            { Lost: true } => (Look.RowLost, "Text3"),
            { Ended: true } => (Look.RowEnded, "Bad"),
            { State: "needs_you" } => (task.Source == "cli" ? Look.RowNeedsTerminal : Look.RowNeedsWindow, "Needs"),
            _ => (task.Now == "" ? Look.Working : task.Now, "Text3"),
        };
        var title = Make.Words(Look.Text, Look.TextLine, picked ? "Text" : "Text2", task.Title);
        var now = Make.Words(Look.Small, Look.SmallLine, colour, words);
        (now.MaxWidth, now.Margin) = (Look.NowMost, new(Look.RowGap, 0, 0, 0));
        var line = new Grid { ColumnDefinitions = { new() { Width = new(1, GridUnitType.Star) }, Auto() }, Margin = new(many ? Look.RowPadMany : Look.RowPad, 0, Look.RowPad, 0) };
        Put(line, title, 0);
        Put(line, now, 1);
        var row = new Grid { Height = Look.RowHeight };
        if (many && picked)
        {
            var back = new Border { CornerRadius = new(Look.RowCorner), BorderThickness = new(Look.Contrast ? 2 : 0) };
            back.SetResourceReference(Border.BackgroundProperty, "Select");
            back.SetResourceReference(Border.BorderBrushProperty, "Focus");
            var mark = Make.Mark(Look.Mark);
            Make.Set(mark, MarkIs.Busy, breathes: false);
            (mark.HorizontalAlignment, mark.Margin) = (HorizontalAlignment.Left, new(Look.RowMark, 0, 0, 0));
            row.Children.Add(back);
            row.Children.Add(mark);
        }
        row.Children.Add(line);
        var item = new Named(AutomationControlType.ListItem) { Content = row, Focusable = false, Cursor = many ? Cursors.Hand : null, Background = Brushes.Transparent };
        AutomationProperties.SetName(item, task.Title + ", " + words);
        if (many) item.MouseLeftButtonDown += (_, _) => Picked?.Invoke(task);
        return item;
    }

    /// <summary>Two texts side by side, of which the first gives way.</summary>
    private sealed class Row : Panel
    {
        public Row(UIElement first, UIElement second)
        {
            Children.Add(first);
            Children.Add(second);
        }

        protected override Size MeasureOverride(Size room)
        {
            Children[1].Measure(room);
            Children[0].Measure(new(Math.Max(0, room.Width - Children[1].DesiredSize.Width), room.Height));
            return new(Children[0].DesiredSize.Width + Children[1].DesiredSize.Width, Math.Max(Children[0].DesiredSize.Height, Children[1].DesiredSize.Height));
        }

        protected override Size ArrangeOverride(Size room)
        {
            var first = Children[0].DesiredSize.Width;
            Children[0].Arrange(new(0, 0, first, room.Height));
            Children[1].Arrange(new(first, 0, Children[1].DesiredSize.Width, room.Height));
            return room;
        }
    }
}

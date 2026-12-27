using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Automation;
using System.Windows.Automation.Peers;
using System.Windows.Controls;
using System.Windows.Documents;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;

namespace Cuse.Island;

/// <summary>The island's window: the pill, and the box in the same place. It is made and laid out once and never changes its
/// size, so the interrupt key (Alt+X until a cuse says another) only shows the box and takes the keyboard. It never waits for a cuse.</summary>
internal sealed class IslandWindow : Window
{
    private const int KeyId = 1;

    private readonly Board _board = new();
    private readonly PillView _pill = new();
    private readonly BoxView _box;
    private readonly Surface _surface;
    private readonly TextBlock _live = new() { Opacity = 0, IsHitTestVisible = false, Width = 1, Height = 1 };
    private readonly DispatcherTimer _tick, _leave, _keyAgain;
    private readonly Native.WinEvent _frontChanged;             // kept: Windows calls it

    private IntPtr _handle, _before;    // this window; the one that had the keyboard before the box
    private Shown? _picked;             // whom the box writes to
    private PillWords? _drawn;
    private string _note = "", _said = "";
    private bool _noteWarns, _open, _altDown, _under, _away, _preview;
    private DateTime _openedAt, _fullUntil, _leftAt, _followed;
    private long _ticks;

    private bool Stuck => _open && _picked is { Held: false, Over: false } && (DateTime.Now - _openedAt).TotalSeconds >= Look.StuckAfter;
    private double _scale, _tall = Look.WindowHeight;           // _tall: how high the box may get
    private double _room = Look.BoxWidth + 2 * Look.SideGap;    // the width of the monitor's work area

    public IslandWindow()
    {
        Title = Look.WindowName;
        WindowStyle = WindowStyle.None;
        ResizeMode = ResizeMode.NoResize;
        AllowsTransparency = true;
        Background = Brushes.Transparent;
        ShowInTaskbar = false;
        ShowActivated = false;
        Topmost = true;
        (Width, Height) = (Look.WindowWidth, Look.WindowHeight);
        FontFamily = Look.Font;
        UseLayoutRounding = SnapsToDevicePixels = true;
        TextOptions.SetTextRenderingMode(this, TextRenderingMode.Grayscale);
        Typography.SetStandardLigatures(this, false);
        Typography.SetContextualLigatures(this, false);
        Typography.SetContextualAlternates(this, false);

        var parts = (ResourceDictionary)Application.LoadComponent(new Uri("/cuse-island;component/Parts.xaml", UriKind.Relative));
        Resources.MergedDictionaries.Add(parts);
        Resources.MergedDictionaries.Add(Look.Colours());
        _box = new BoxView(parts);
        _surface = new Surface(_pill, _box, _box.FieldShift) { Opacity = 0 };
        Show(box: false);
        AutomationProperties.SetLiveSetting(_live, AutomationLiveSetting.Polite);
        Content = new Canvas { Children = { _surface, _live } };

        PreviewKeyDown += OnKey;
        PreviewKeyUp += (_, e) => { if (e.Key is Key.LeftAlt or Key.RightAlt || e.SystemKey is Key.LeftAlt or Key.RightAlt) _altDown = false; };
        PreviewTextInput += OnText;
        _box.Input.GotKeyboardFocus += (_, _) => Probe.Log("focused");
        _box.Input.TextChanged += (_, _) => OnTyped();
        _box.Input.SizeChanged += (_, _) => Fit();
        PreviewMouseLeftButtonUp += (_, e) => { if (_open && !new Rect(_box.Send.RenderSize).Contains(e.GetPosition(_box.Send))) Hold(); };
        DataObject.AddPastingHandler(_box.Input, OnPaste);
        _box.Send.Click += (_, _) => Send();
        _box.Keep.Click += (_, _) => Keep(giveBack: true);
        _box.Stop.Click += (_, _) => StopCommand();
        _box.Picked += Pick;
        _surface.MouseLeftButtonDown += (_, e) => { if (!_open) { Open(); e.Handled = true; } };    // only while the key is another program's
        _surface.MouseEnter += (_, _) => { if (!_open) _surface.SetResourceReference(Surface.FillProperty, "Hover"); };
        _surface.MouseLeave += (_, _) => _surface.SetResourceReference(Surface.FillProperty, "Bg");
        Deactivated += (_, _) =>
        {
            _altDown = false;
            if (_open && _box.Input.Text.Trim() == "") Keep(giveBack: false);
        };
        Closing += (_, e) => { e.Cancel = true; Keep(giveBack: true); };        // Alt+F4 is Esc

        _frontChanged = (_, _, _, _, _, _, _) => { if (_drawn is not null || _open) Native.KeepOnTop(_handle); };
        _tick = new DispatcherTimer(DispatcherPriority.Background) { Interval = TimeSpan.FromMilliseconds(50) };
        _tick.Tick += (_, _) => Tick();
        _leave = Once(Look.NobodyFor, Application.Current.Shutdown);
        _keyAgain = Once(Look.KeyAgain, TakeKey);
        _leave.Start();
    }

    private static DispatcherTimer Once(double seconds, Action then)
    {
        var timer = new DispatcherTimer { Interval = TimeSpan.FromSeconds(seconds) };
        timer.Tick += (_, _) => { timer.Stop(); then(); };
        return timer;
    }

    // ---- at the start

    /// <summary>All of it made, laid out and drawn once, where nobody sees it, so that the first Alt+X is as fast as the
    /// later ones. It takes no keyboard.</summary>
    public void Prepare()
    {
        MakeWindow(captured: false);
        Native.Place(_handle, -32000, -32000);
        Show();
        _board.Tasks.Add(_picked = new Shown(null, "") { Title = Look.Working, Command = Look.Working });
        _box.Input.Text = Look.Placeholder;
        Show(box: true);
        _surface.Whole();
        _surface.Go(Look.BoxWidth, DrawBox(), Look.Snappy, open: true);
        _box.Input.Text += Look.Glyph;
        DrawPill();
        Dispatcher.Invoke(() => { }, DispatcherPriority.ApplicationIdle);
        Asleep(false);
        Asleep(true);
        _box.Input.Clear();
        _box.Input.IsUndoEnabled = false;       // what was put in is not to be brought back
        _box.Input.IsUndoEnabled = true;
        (_picked, _drawn, _surface.Opacity) = (null, null, 0);
        _board.Tasks.Clear();
        Show(box: false);
        _surface.Go(Look.PillHeight, Look.PillHeight, Look.Snappy, open: false);
        Follow();
        Native.OnFrontChange(_frontChanged);
    }

    private void MakeWindow(bool captured)
    {
        _handle = new WindowInteropHelper(this).EnsureHandle();
        Native.Style(_handle, Native.WS_EX_TOOLWINDOW | Native.WS_EX_NOACTIVATE | Native.WS_EX_TRANSPARENT, 0);
        if (!captured && !Native.SetWindowDisplayAffinity(_handle, Native.WDA_EXCLUDEFROMCAPTURE)) Probe.Log("in-captures");
        HwndSource.FromHwnd(_handle)!.AddHook(OnMessage);
    }

    private void Asleep(bool asleep)
    {
        var through = _board.HasKey ? Native.WS_EX_TRANSPARENT : 0;     // with no key, a click on the pill opens the box
        if (asleep) Native.Style(_handle, Native.WS_EX_NOACTIVATE | through, Native.WS_EX_TRANSPARENT & ~through);
        else Native.Style(_handle, 0, Native.WS_EX_NOACTIVATE | Native.WS_EX_TRANSPARENT);
    }

    /// <summary>At the top centre of the monitor that holds the window in front.</summary>
    private void Follow()
    {
        var front = Native.GetForegroundWindow();
        for (var twice = 0; twice < 2; twice++)         // the move itself may change the scaling
        {
            var work = Native.WorkArea(front == _handle ? _handle : front);
            var scale = VisualTreeHelper.GetDpi(this).DpiScaleX;
            _room = (work.Right - work.Left) / scale;
            _tall = Math.Min(Look.WindowHeight, (work.Bottom - work.Top) / scale - Look.TopGap);
            TextOptions.SetTextFormattingMode(this, scale < 1.5 ? TextFormattingMode.Display : TextFormattingMode.Ideal);
            if (scale != _scale) (_scale, _drawn) = (scale, null);      // laid out again before it is seen
            Make.Scaled(scale);
            Native.Place(_handle, (int)Math.Round((work.Left + work.Right - Look.WindowWidth * scale) / 2), (int)(work.Top + Math.Round(Look.TopGap * scale)));
        }
    }

    private IntPtr OnMessage(IntPtr window, int message, IntPtr w, IntPtr l, ref bool handled)
    {
        switch (message)
        {
            case Native.WM_HOTKEY:
                Probe.Log("key");
                _altDown = (_mods & Native.MOD_ALT) != 0;
                Open();
                handled = true;
                break;
            case Native.WM_SYSCOMMAND when ((int)w & 0xFFF0) == Native.SC_KEYMENU:
                handled = true;                 // the Alt of Alt+X let go: no menu mode, which would eat the next key
                break;
            case Native.WM_MOUSEACTIVATE when !_open:
                handled = true;
                return Native.MA_NOACTIVATE;
            case Native.WM_SETTINGCHANGE or Native.WM_SYSCOLORCHANGE:
                Dispatcher.BeginInvoke(() =>
                {
                    Resources.MergedDictionaries[1] = Look.Colours();
                    _drawn = null;
                    Draw();
                });
                break;
        }
        return IntPtr.Zero;
    }

    // ---- the box

    private void Open()
    {
        if (!_board.Alive.Any() && !_board.KeepsWords && !_open) return;
        Hold();                                 // first: it is only queued here, and cuse's keys stop while the box opens
        var front = Native.GetForegroundWindow();
        if (front != _handle) _before = front;
        var opens = !_open;
        if (opens)
        {
            _box.Input.Text = _board.TakeWords();       // whatever a program put in the closed box goes
            (_open, _openedAt) = (true, DateTime.Now);
            Asleep(false);
            _picked = _board.First();
            Show(box: true);
            _surface.Whole();
        }
        Native.BringForward(_handle);
        _box.Input.Focus();
        // Alt let go before the box had the keyboard sends no key-up here. Asked after the letters already on their way.
        Dispatcher.BeginInvoke(DispatcherPriority.Background, () => _altDown &= Native.IsDown(Native.VK_MENU));
        if (!opens) return;
        _box.Input.CaretIndex = _box.Input.Text.Length;
        SayNotSent();
        _surface.Go(BoxWidth, DrawBox(), Look.Snappy, open: true);
        Announce(Look.SayPaused);
        if (Probe.On) Dispatcher.BeginInvoke(DispatcherPriority.Background, SayWhereSendIs);
    }

    private void SayNotSent()
    {
        (_note, _noteWarns) = (_board.NotSent switch { "" => "", "ended" => Look.NoteTooLate, "back" => Look.NoteNotBack, _ => Look.NoteNotSent }, false);
        _board.NotSent = "";
    }

    /// <summary>The person has the PC: every cuse is told at once. Said again after a press in the box that sends nothing:
    /// it uses that press up, so that it cannot vouch for a change of a program's (cuse/island.py, take).</summary>
    private void Hold(Cuse? but = null)
    {
        _board.Held = true;
        foreach (var cuse in _board.Cuses.Where(c => c != but)) cuse.Say("interrupt");
    }

    /// <summary>The words go to the picked task, and every task goes on.</summary>
    private void Send()
    {
        var text = _box.Input.Text.Trim();
        if (!_open) return;
        if (_picked is null || _picked.Over || _box.Input.Text.Length > Look.TextMost)
        {
            Hold();
            return;
        }
        Probe.Log("enter");
        if (text != "")
        {
            _board.Sent(_picked, text);
            _picked.From?.Say("change", _picked.Id, text);
        }
        foreach (var cuse in _board.Cuses.Where(c => text == "" || c != _picked.From)) cuse.Say("resume");
        foreach (var task in _board.Alive)
        {
            (task.Held, task.Now, task.CarriesOn) = (false, "", true);
            if (task != _picked || text == "" || task.State == "needs_you") continue;
            (task.State, task.SentAt, task.Sent) = ("reading", DateTime.Now, string.Join(' ', text.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries)));
        }
        _board.Held = false;
        Close(giveBack: true);
        if (text != "") Announce(Look.SaySent);
    }

    /// <summary>Esc: the box closes, the person keeps the PC and the text stays.</summary>
    private void Keep(bool giveBack)
    {
        if (!_open) return;
        var text = _box.Input.Text.Trim() == "" ? "" : _box.Input.Text;
        Close(giveBack, text);
    }

    private void Close(bool giveBack, string draft = "")
    {
        _board.Draft = draft;
        (_open, _note) = (false, "");
        Asleep(true);
        if (giveBack && Native.GetForegroundWindow() == _handle)
            Native.BringForward(Native.IsWindow(_before) ? _before : Native.GetShellWindow());
        _box.Input.Clear();
        _board.Sweep();
        _picked = null;
        Show(box: false);
        _fullUntil = DateTime.Now.AddSeconds(Look.FullFor);
        _drawn = null;
        TakeKey();
        Draw(Look.Snappy);
        Leaving();
    }

    private void StopCommand()
    {
        if (_picked is not { Command: not "", Stop: "", Over: false }) return;
        _picked.Stop = "stopping";
        _picked.From?.Say("stop_command", _picked.Id);
        _box.Input.Focus();
        Draw();
    }

    private void Pick(Shown task)
    {
        _picked = task;
        _note = "";
        _box.Input.Focus();
        Draw();
    }

    // ---- keys

    private void OnKey(object sender, KeyEventArgs e)
    {
        if (!_open) return;
        var shift = Keyboard.Modifiers.HasFlag(ModifierKeys.Shift);
        var inText = _box.Input.IsKeyboardFocused;
        if (e.ImeProcessedKey == Key.Enter || e.Key == Key.Enter && (inText ? shift : !_box.Send.IsKeyboardFocused)) Hold();   // an Enter that sends nothing
        if (e.Key == Key.ImeProcessed) return;              // an input method is composing: the key is its own
        switch (e.Key)
        {
            case Key.Enter when inText && !shift: Send(); break;
            case Key.Escape: Keep(giveBack: true); break;
            case Key.Tab when inText && _board.Tasks.Count > 1:
                var all = _board.Tasks;
                Pick(all[(Math.Max(0, all.IndexOf(_picked!)) + (shift ? all.Count - 1 : 1)) % all.Count]);
                break;
            case Key.Tab when inText:
                (shift ? _box.Send : _box.Stop.IsVisible && _box.Stop.IsEnabled ? _box.Stop : _box.Keep).Focus();
                break;
            case Key.F6:
                var stops = new Control[] { _box.Input, _box.Stop, _box.Keep, _box.Send }.Where(c => c.IsVisible && c.IsEnabled).ToList();
                stops[(stops.FindIndex(c => c.IsKeyboardFocused) + (shift ? stops.Count - 1 : 1)) % stops.Count].Focus();
                break;
            case Key.System when e.SystemKey == Key.S && !_altDown: StopCommand(); break;
            default: return;
        }
        e.Handled = true;
    }

    /// <summary>The Alt of Alt+X may still be down when the first letters come: until it is let go they are text, not menu keys.</summary>
    private void OnText(object sender, TextCompositionEventArgs e)
    {
        if (!_open || !_altDown || e.SystemText is not { Length: > 0 } letter || char.IsControl(letter[0])) return;
        _box.Input.SelectedText = letter;
        _box.Input.CaretIndex = _box.Input.SelectionStart + letter.Length;
        e.Handled = true;
    }

    private void OnTyped()
    {
        Probe.Log("typed");
        if (!_open) return;
        _note = "";
        Fit();
    }

    /// <summary>A new line has its room in the same frame as its letter: WPF lays the text out after TextChanged, and
    /// says the new size before it draws.</summary>
    private void Fit()
    {
        if (!_open) return;
        var high = DrawBox();
        if (Math.Abs(high - _surface.High) > 0.5) _surface.Jump(BoxWidth, high);
    }

    private void OnPaste(object sender, DataObjectPastingEventArgs e)
    {
        if (e.DataObject.GetDataPresent(DataFormats.UnicodeText, true)) return;
        e.CancelCommand();
        (_note, _noteWarns) = (Look.NoteTextOnly, true);
        Draw();
    }

    // ---- what the cuses say

    public void Hear(Heard said)
    {
        if (said.T == "key") { NewKey(said); return; }
        var (held, needed, notSent, kept) = (_board.Held, _board.First()?.State == "needs_you", _board.NotSent, _board.KeepsWords);
        if (!_board.Hear(said)) return;
        if (said.T == "task" && held && !said.Held) said.From!.Say("interrupt");        // it starts while the person has the PC
        if (said.T == "hands" && !held) Hold(but: said.From);                           // their hands, seen by that cuse
        if (said.T == "refused") Hold(but: said.From);      // that cuse still holds: so do the others
        if (_board.KeepsWords && !kept || _board.NotSent != notSent)
        {
            Announce((_board.NotSent == "back" ? Look.NotBack : Look.NotSent) + ".");
            if (_open && _box.Input.Text == "")             // else the pill says it once the box closes: both texts are kept
            {
                _box.Input.Text = _board.TakeWords();
                SayNotSent();
            }
        }
        if (!_open) _board.Sweep();
        if (!needed && _board.First() is { State: "needs_you" } asks)
            Announce(Look.SayNeeds + (asks.Source == "cli" ? Look.InTerminal : Look.InWindow) + ".");
        TakeKey();
        Draw();
        Leaving();
    }

    private void Leaving()
    {
        if (_open || _board.Alive.Any() || _board.KeepsWords || _drawn is not null) _leave.Stop();
        else if (!_leave.IsEnabled)
        {
            _leave.Interval = TimeSpan.FromSeconds(Look.LeaveAfter);
            _leave.Start();
        }
    }

    /// <summary>The interrupt key is the island's only while a task lives, or words wait that no task took. Another program's: tried again, and a click opens the box.</summary>
    private void TakeKey()
    {
        if (_preview) return;
        if (!_board.Alive.Any() && !_board.KeepsWords)
        {
            if (_registered) Native.UnregisterHotKey(_handle, KeyId);
            _registered = false;
            return;
        }
        if (_registered || _keyAgain.IsEnabled) return;
        _registered = Native.RegisterHotKey(_handle, KeyId, _mods | Native.MOD_NOREPEAT, _vk);
        Probe.Log(_registered ? "has-key" : "no-key");
        if (!_registered && _board.HasKey) _board.KeyTakenSince = DateTime.Now;
        _board.HasKey = _registered;
        if (!_open) Asleep(true);
        if (!_registered) _keyAgain.Start();
        Draw();
    }

    private bool _registered;
    private uint _mods = Native.MOD_ALT, _vk = Native.VK_X;

    /// <summary>The person picked another interrupt key ([desktop] handover_key). Never a bare key: it would be taken from every program.</summary>
    private void NewKey(Heard said)
    {
        var (mods, vk) = ((uint)said.Mods, (uint)said.Vk);
        if (mods is 0 or > Native.MOD_ALL || vk is 0 or > 0xFE || said.Title is "" or { Length: > (int)Look.KeyNameMost }) return;
        if ((mods, vk) == (_mods, _vk)) return;
        if (_registered) Native.UnregisterHotKey(_handle, KeyId);
        _registered = false;
        _keyAgain.Stop();
        (_mods, _vk, _board.KeyName) = (mods, vk, said.Title);
        TakeKey();
        Draw();
    }

    // ---- drawing

    private double BoxWidth => Math.Min(Look.BoxWidth, _room - 2 * Look.SideGap);

    /// <summary>Which of the two is seen. Both stay laid out: a hidden field could not take the keyboard.</summary>
    private void Show(bool box)
    {
        (_box.Opacity, _box.IsHitTestVisible, _box.Input.IsReadOnly) = (box ? 1 : 0, box, !box);
        _pill.Opacity = box ? 0 : 1;
    }

    private double DrawBox() => _box.Set(new(_picked, _board.Tasks, Stuck, _note, _noteWarns), BoxWidth, _tall);

    private void Draw((double K, double C)? spring = null)
    {
        if (_open)
        {
            _surface.Go(BoxWidth, DrawBox(), Look.Snappy, open: true);
            _tick.Start();
            return;
        }
        DrawPill(spring);
    }

    private void DrawPill((double K, double C)? spring = null)
    {
        var words = _board.Pill(narrow: _room < Look.Narrow);
        if (words == _drawn) return;
        var (was, wasWords) = (_drawn, _drawn?.Main);
        _drawn = words;
        if (words is null)
        {
            _surface.FadeTo(0);
            _tick.Stop();
            return;
        }
        var width = _pill.Set(words, Math.Min(Look.PillMost, _room - 2 * Look.SideGap));
        if (words.Main != wasWords && words.Mark != MarkIs.Busy) _fullUntil = DateTime.Now.AddSeconds(Look.FullFor);   // a new state is seen whole first
        if (was is null && spring is null)
        {
            _surface.Jump(width, Look.PillHeight);
            _surface.ComeIn(1);
            _under = false;
        }
        _surface.Go(width, Look.PillHeight, spring ?? Look.Bouncy, open: false);
        if (words.Key == "" && was?.Key != "") Announce(words.Main is Look.Done or Look.Lost ? words.Main + "." : words.All.Replace(Look.Dot, ". "));
        if (_handle != IntPtr.Zero) Native.KeepOnTop(_handle);
        _tick.Start();
    }

    /// <summary>Twenty times a second while something shows: a window over it, and the pointer; now and then, the clocks and the monitor.</summary>
    private void Tick()
    {
        if (_preview) return;
        if (Native.IsCovered(_handle)) Native.KeepOnTop(_handle);
        if (!_open) Pointer();
        if (++_ticks % 5 != 0) return;
        if (_board.EndUntil is { } end && DateTime.Now >= end) _board.EndOver();
        if (_open) DrawOpenAgain();
        else
        {
            if (!_board.Alive.Any())            // the time of the kept words may be over
            {
                _board.Sweep();
                TakeKey();
            }
            DrawPill();
            if ((DateTime.Now - _followed).TotalSeconds >= Look.FollowEvery) FollowFront();
        }
        Leaving();
    }

    private string _shownOpen = "";

    /// <summary>The open box, when a clock in it has moved on.</summary>
    private void DrawOpenAgain()
    {
        var clock = $"{Stuck} {(_picked is { Command: not "", Stop: "" } p ? (int)(DateTime.Now - p.CommandSince).TotalSeconds : 0)}";
        if (clock == _shownOpen) return;
        _shownOpen = clock;
        Draw();
    }

    /// <summary>The pill fades under the pointer, the person's or cuse's, so that what lies under it can be read.</summary>
    private void Pointer()
    {
        if (_drawn is null || !_board.HasKey || _away || !Native.GetCursorPos(out var at)) return;
        var place = _surface.Place;
        place.Inflate(Look.PointerPad, Look.PointerPad);
        if (place.Contains(PointFromScreen(new(at.X, at.Y)))) _leftAt = DateTime.Now;
        var under = (DateTime.Now - _leftAt).TotalSeconds < Look.FadeBack && DateTime.Now > _fullUntil;
        if (under == _under) return;
        _under = under;
        _surface.FadeTo(!under ? 1 : Look.Contrast ? Look.UnderPointerContrast : Look.UnderPointer);
    }

    private void FollowFront()
    {
        _followed = DateTime.Now;
        var front = Native.GetForegroundWindow();
        if (_away || front == IntPtr.Zero || front == _handle || Native.SameMonitor(front, _handle)) return;
        _away = true;
        _surface.FadeTo(0, () =>
        {
            _away = _under = false;
            if (!_open)
            {
                Follow();
                Draw(Look.Snappy);
            }
            _surface.FadeTo(_open || _drawn is not null ? 1 : 0);
        });
    }

    private void Announce(string words)
    {
        if (words == _said && _live.Text == words) return;
        AutomationProperties.SetName(_live, _live.Text = _said = words);
        UIElementAutomationPeer.CreatePeerForElement(_live)?.RaiseAutomationEvent(AutomationEvents.LiveRegionChanged);
    }

    /// <summary>For scripts/measure_island.py, which clicks it.</summary>
    private void SayWhereSendIs()
    {
        var at = _box.Send.PointToScreen(new(_box.Send.ActualWidth / 2, _box.Send.ActualHeight / 2));
        Probe.Log($"send-at {(int)at.X},{(int)at.Y}");
    }

    // ---- previews (Preview.cs)

    /// <summary>A state with sample words, with no hotkey and no pipe. Drawn whole.</summary>
    public void Stage(Action<Board> tasks, bool open, string text, string note, double room, double tall)
    {
        (_preview, _room, _tall) = (true, room, Math.Min(Look.WindowHeight, tall - Look.TopGap));
        tasks(_board);
        _picked = _board.Tasks.Find(t => t.Sent == "picked") ?? _board.First() ?? _board.Tasks.FirstOrDefault();
        if (open) _box.Input.Text = text;
        (_open, _note) = (open, note);
        _openedAt = _picked?.Id == "stuck" ? DateTime.MinValue : DateTime.Now;
        Show(box: open);
        _surface.Whole();
        if (open) _surface.Jump(BoxWidth, DrawBox());
        else if (_board.Pill(room < Look.Narrow) is { } words) _surface.Jump(_pill.Set(words, Math.Min(Look.PillMost, room - 2 * Look.SideGap)), Look.PillHeight);
        _surface.Go(_surface.Place.Width, _surface.Place.Height, Look.Snappy, open);
        _box.Input.ScrollToEnd();
    }

    /// <summary>On the screen, never with the keyboard, and in captures.</summary>
    public void ShowPreview()
    {
        MakeWindow(captured: true);
        Show();
        Follow();
        _leave.Interval = TimeSpan.FromSeconds(Look.NobodyFor);
    }
}

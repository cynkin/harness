using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Animation;

namespace Cuse.Island;

/// <summary>The one rounded shape, which is the pill and grows into the box. What is on it is laid out once, hangs on its
/// left edge and is cut by it, so a move only changes the shape.</summary>
internal sealed class Surface : Canvas
{
    public static readonly DependencyProperty FillProperty = DependencyProperty.Register(nameof(Fill), typeof(Brush), typeof(Surface),
        new FrameworkPropertyMetadata(null, FrameworkPropertyMetadataOptions.AffectsRender));
    public static readonly DependencyProperty EdgeProperty = DependencyProperty.Register(nameof(Edge), typeof(Brush), typeof(Surface),
        new FrameworkPropertyMetadata(null, FrameworkPropertyMetadataOptions.AffectsRender));

    public Brush? Fill { get => (Brush?)GetValue(FillProperty); set => SetValue(FillProperty, value); }
    public Brush? Edge { get => (Brush?)GetValue(EdgeProperty); set => SetValue(EdgeProperty, value); }

    private struct Spring
    {
        public double X, V, To;

        public void Step(double dt, (double K, double C) s)
        {
            V += (-s.K * (X - To) - s.C * V) * dt;
            X += V * dt;
        }

        public readonly bool Rests(double near, double slow) => Math.Abs(X - To) <= near && Math.Abs(V) <= slow;
        public void Jump(double to) => (X, V, To) = (to, 0, to);
    }

    private readonly RectangleGeometry _outer = new(), _inner = new();
    private readonly TranslateTransform _move = new(), _field;
    private readonly ScaleTransform _scale = new();
    private readonly Canvas _content = new();
    private Spring _w, _h, _in;
    private (double K, double C) _kind = Look.Bouncy;
    private bool _moving, _open;
    private TimeSpan _last;

    /// <summary>`field`: how far the box's text line is from its place, while the box opens.</summary>
    public Surface(UIElement pill, UIElement box, TranslateTransform field)
    {
        _field = field;
        SetResourceReference(FillProperty, "Bg");
        SetResourceReference(EdgeProperty, "LineStrong");
        RenderTransform = new TransformGroup { Children = { _scale, _move } };
        _content.Children.Add(pill);
        _content.Children.Add(box);
        _content.Clip = _inner;
        Children.Add(_content);
        _w.Jump(Look.PillHeight);
        _h.Jump(Look.PillHeight);
        Shape();
    }

    /// <summary>Where it is, in the window.</summary>
    public Rect Place => new(_move.X, _move.Y, _w.X, _h.X);

    /// <summary>The height it has or is going to.</summary>
    public double High => _h.To;

    /// <summary>To a size, on a spring; at once when Windows' animations are off.</summary>
    public void Go(double width, double height, (double K, double C) spring, bool open)
    {
        (_kind, _open, _w.To, _h.To) = (spring, open, width, height);
        if (Look.Still) Jump(width, height);
        Move();
    }

    /// <summary>To a size in this frame.</summary>
    public void Jump(double width, double height)
    {
        _w.Jump(width);
        _h.Jump(height);
        Shape();
    }

    /// <summary>It comes in: faded, from a little higher and smaller.</summary>
    public void ComeIn(double opacity)
    {
        _in.X = Look.Still ? 1 : 0;
        (_in.V, _in.To) = (0, 1);
        FadeTo(opacity);
        Move();
    }

    /// <summary>It is there, whole, in the next frame.</summary>
    public void Whole()
    {
        _in.Jump(1);
        BeginAnimation(OpacityProperty, null);
        Opacity = 1;
        Shape();
    }

    public void FadeTo(double opacity, Action? then = null)
    {
        var fade = new DoubleAnimation(opacity, TimeSpan.FromSeconds(Look.Fade)) { EasingFunction = new QuadraticEase { EasingMode = EasingMode.EaseOut } };
        if (then is not null) fade.Completed += (_, _) => then();
        BeginAnimation(OpacityProperty, fade);
    }

    private void Move()
    {
        Shape();                        // the first frame is this one, not the next
        if (_moving) return;
        (_moving, _last) = (true, TimeSpan.Zero);
        CompositionTarget.Rendering += Frame;
    }

    private void Frame(object? sender, EventArgs e)
    {
        var now = ((RenderingEventArgs)e).RenderingTime;
        if (now == _last) return;
        var dt = _last == TimeSpan.Zero ? 1.0 / 60 : Math.Min(0.05, (now - _last).TotalSeconds);
        _last = now;
        const double step = 1.0 / 960;
        for (; dt > 0; dt -= step)
        {
            var d = Math.Min(dt, step);
            _w.Step(d, _kind);
            _h.Step(d, _kind);
            _in.Step(d, Look.Bouncy);
        }
        if (_w.Rests(0.1, 1) && _h.Rests(0.1, 1) && _in.Rests(0.001, 0.01))
        {
            _w.Jump(_w.To);
            _h.Jump(_h.To);
            _in.Jump(_in.To);
            _moving = false;
            CompositionTarget.Rendering -= Frame;
        }
        Shape();
    }

    private void Shape()
    {
        var pixel = 1 / VisualTreeHelper.GetDpi(this).DpiScaleX;
        double Whole(double x) => Math.Round(x / pixel) * pixel;
        double w = Whole(Math.Max(Look.PillHeight, _w.X)), h = Whole(Math.Max(Look.PillHeight, _h.X)), edge = Look.Edge;
        var grown = Math.Clamp((h - Look.PillHeight) / Math.Max(1, (_open ? _h.To : 3 * Look.PillHeight) - Look.PillHeight), 0, 1);
        var corner = Look.PillHeight / 2 + (Look.BoxCorner - Look.PillHeight / 2) * grown;
        _outer.Rect = new Rect(edge / 2, edge / 2, w - edge, h - edge);
        _outer.RadiusX = _outer.RadiusY = corner - edge / 2;
        _inner.Rect = new Rect(edge, edge, w - 2 * edge, h - 2 * edge);
        _inner.RadiusX = _inner.RadiusY = corner - edge;
        _field.Y = _open ? Whole((Look.InputTopFirst - Look.InputTop) * (1 - grown)) : 0;
        (_scale.CenterX, _scale.ScaleX) = (w / 2, Look.InScale + (1 - Look.InScale) * _in.X);
        _scale.ScaleY = _scale.ScaleX;
        (_move.X, _move.Y) = (Whole((Look.WindowWidth - w) / 2), Look.InFrom * (_in.X - 1));
    }

    protected override void OnRender(DrawingContext dc) => dc.DrawGeometry(Fill, new Pen(Edge, Look.Edge), _outer);
}

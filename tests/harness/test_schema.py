from cuse import schema


def test_a_clean_file_has_no_problems():
    text = 'mode = "ask"\ntoolsets = ["core", "files"]\n[limits]\nsteps = 40\n[models.driver]\nchain = ["deepseek:x"]\neffort = "low"\n'
    assert schema.check(text) == []


def test_typos_types_and_choices_are_named():
    text = ('mode = "yolo"\nmemroy = true\ntoolsets = ["core", "wbe"]\n[limits]\nsteps = "many"\nstpes = 3\n'
            '[sandbox]\nshell = "maybe"\n[desktop]\nhandover_key = "pause"\n[models.driver]\nchain = ["nocolon"]\n')
    got = "\n".join(schema.check(text))
    for words in ("`mode` must be one of", "`memroy` is not a setting", "`wbe` is not a tool set",
                  "[limits] `steps` must be a whole number", "[limits] `stpes` is not a limit",
                  "[sandbox] `shell` must be one of", "[desktop] `handover_key`", "`nocolon` is not"):
        assert words in got, words


def test_broken_toml_is_one_problem():
    assert schema.check("a = = b")[0].startswith("the file is not valid TOML")


def test_the_removed_device_daemon_in_an_old_file_is_named_and_does_nothing(tmp_path):
    """internal notes, D7: a cuse.toml that turned it on still loads, and a run starts without it."""
    from types import SimpleNamespace
    from cuse import config, limits, loop
    from cuse.session import Session
    from cuse.types import Context, Tool, ToolResult
    text = '[desktop]\nhandover = "off"\ndaemon = "on"\n[limits]\n"device.idle" = 60\n"device.start_wait" = 5.0\n"apps.other_window_grace" = 4.0\n'
    p = tmp_path / "cuse.toml"
    p.write_text(text, encoding="utf-8")
    problems = schema.check(text)
    assert len(problems) == 4 and all("ignored" in x for x in problems) and "`daemon`" in problems[0]
    cfg = config.load(p)
    assert "device.idle" not in limits.CATALOG
    ctx = Context(goal="g", session=Session.new("g", root=tmp_path / "sessions"), workdir=tmp_path, config=cfg)
    tools = {"app_read": Tool(name="app_read", description="r", parameters={}, run=lambda a, c: ToolResult("x"), toolset="app")}
    run = loop.Run(ctx, tools, driver=SimpleNamespace(chat=lambda *a, **k: None), checker=None, strong=None, helper=None)
    assert run.tools["app_read"] is tools["app_read"]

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

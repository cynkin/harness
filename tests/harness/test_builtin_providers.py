"""A cuse.toml written before Jev existed still offers the jev provider (23 Nov)."""
from cuse import config


def test_an_old_cuse_toml_still_has_jev(tmp_path):
    f = tmp_path / "cuse.toml"
    f.write_text('[providers.deepseek]\nkind = "openai"\nurl = "https://api.deepseek.com"\n', encoding="utf-8")
    cfg = config.load(f)
    assert cfg.providers["jev"]["kind"] == "jev" and "deepseek" in cfg.providers


def test_the_files_own_entry_wins(tmp_path):
    f = tmp_path / "cuse.toml"
    f.write_text('[providers.jev]\nkind = "jev"\nurl = "https://example.test"\n', encoding="utf-8")
    assert config.load(f).providers["jev"]["url"] == "https://example.test"

"""The honeypot's setup as files in the repository: written from the target, read back, stripped for the exploiter."""
from app.project import honeypot_setup

WP = {"name": "WordPress 4.7", "setup": "set -e\napt-get install -y php", "start": "php -S 0.0.0.0:8080 -t wp",
      "ready": "curl -sf http://localhost:8080/", "contract": "admin may post"}


def test_a_target_is_written_as_files_and_read_back(tmp_path):
    honeypot_setup.write(tmp_path, WP)
    d = tmp_path / ".loopsmith" / "honeypot"
    assert (d / "setup.sh").read_text() == "set -e\napt-get install -y php\n"
    assert (d / "contract.md").read_text() == "admin may post\n"
    assert honeypot_setup.read(tmp_path) == WP


def test_an_empty_command_leaves_no_file_and_a_new_target_replaces_the_old(tmp_path):
    honeypot_setup.write(tmp_path, WP)
    honeypot_setup.write(tmp_path, {"name": "", "setup": "", "start": "serve", "ready": "", "contract": ""})
    assert sorted(f.name for f in honeypot_setup.folder(tmp_path).iterdir()) == ["honeypot.json", "start.sh"]
    assert honeypot_setup.read(tmp_path) == {"name": "", "setup": "", "start": "serve", "ready": "", "contract": ""}


def test_no_target_removes_the_folder_and_nothing_reads_as_none(tmp_path):
    assert honeypot_setup.read(tmp_path) == {}
    honeypot_setup.write(tmp_path, WP)
    honeypot_setup.write(tmp_path, {})
    assert not honeypot_setup.folder(tmp_path).exists() and honeypot_setup.read(tmp_path) == {}


def test_a_damaged_name_file_still_reads_the_commands(tmp_path):
    honeypot_setup.write(tmp_path, WP)
    (honeypot_setup.folder(tmp_path) / "honeypot.json").write_text("{broken")
    assert honeypot_setup.read(tmp_path) == {**WP, "name": ""}


def test_strip_removes_only_the_honeypot(tmp_path):
    honeypot_setup.write(tmp_path, WP)
    (tmp_path / ".loopsmith" / "other.json").write_text("{}")
    honeypot_setup.strip(tmp_path)
    assert not honeypot_setup.folder(tmp_path).exists() and (tmp_path / ".loopsmith" / "other.json").exists()

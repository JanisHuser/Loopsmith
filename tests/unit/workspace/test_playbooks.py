"""The project's playbooks: profiles and the provisioned image's tag."""
import pytest

from app.workspace import playbooks

BOOK = "- hosts: localhost\n  connection: local\n  tasks: []\n"


def write(ws, *kinds, text=BOOK):
    for k in kinds:
        path = playbooks.playbook_paths(ws)[k]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text + k)


def test_apply_command_applies_the_playbooks_in_order():
    assert playbooks.apply_command(("base", "prod")).endswith("ansible/base.yml ansible/prod.yml")
    # the sandbox's own python3 is the target: pip tasks install where the app runs, not into Debian's Python
    assert 'ANSIBLE_PYTHON_INTERPRETER="$(command -v python3)"' in playbooks.apply_command(("base",))
    with pytest.raises(ValueError):
        playbooks.apply_command(("staging",))


def test_profiles_use_only_the_playbooks_that_exist(tmp_path):
    assert playbooks.kinds_for(tmp_path, "dev") == [] and not playbooks.has_profile(tmp_path, "prod")
    write(tmp_path, "base", "dev")
    assert playbooks.kinds_for(tmp_path, "dev") == ["base", "dev"]
    assert playbooks.kinds_for(tmp_path, "prod") == ["base"] and not playbooks.has_profile(tmp_path, "prod")
    write(tmp_path, "prod")
    assert playbooks.has_profile(tmp_path, "prod")


def test_the_image_tag_follows_the_playbooks_and_the_base_image(tmp_path):
    assert playbooks.env_tag("P1", "dev", tmp_path, "img:1") == ""
    write(tmp_path, "base", "dev", "prod")
    dev = playbooks.env_tag("P1", "dev", tmp_path, "img:1")
    assert dev.startswith("loopsmith-env/p1:dev-") and len(dev.rsplit("-", 1)[1]) == 12
    assert playbooks.env_tag("P1", "dev", tmp_path, "img:1") == dev
    assert playbooks.env_tag("P1", "dev", tmp_path, "img:2") != dev
    prod = playbooks.env_tag("P1", "prod", tmp_path, "img:1")
    write(tmp_path, "prod", text=BOOK + "# changed\n")
    assert playbooks.env_tag("P1", "dev", tmp_path, "img:1") == dev  # prod.yml is not part of dev
    assert playbooks.env_tag("P1", "prod", tmp_path, "img:1") != prod

import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

from agent_autonomy_metrics.privacy import (
    SaltMissing,
    load_salt,
    normalize_text,
    owner_name_from_remote,
    repository_identity,
)
from tests.helpers import FIXED_SALT, TempDirTestCase

names = st.from_regex(r"\A[A-Za-z0-9_][A-Za-z0-9_.-]{0,15}\Z").filter(lambda n: n not in (".", "..")
                                                                    and not n.endswith(".git"))


class KeyedHashTest(unittest.TestCase):
    @given(st.text(), st.sampled_from([" ", "  ", "\t", "\n"]))
    def test_whitespace_does_not_change_a_hash(self, text, space):
        variant = space + space.join(text.split()) + space
        self.assertEqual(FIXED_SALT.hash_text(text), FIXED_SALT.hash_text(variant))

    @given(st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126)))
    def test_ascii_case_does_not_change_a_hash(self, text):
        variant = text.swapcase()
        self.assertEqual(FIXED_SALT.hash_text(text), FIXED_SALT.hash_text(variant))

    @given(st.text(min_size=1))
    def test_a_hash_never_contains_the_text(self, text):
        digest = FIXED_SALT.hash_text(text)
        self.assertRegex(digest, r"^[0-9a-f]{16}$")
        if len(normalize_text(text)) >= 4:
            self.assertNotIn(normalize_text(text), digest)

    @given(st.text())
    def test_a_different_salt_gives_a_different_hash(self, text):
        from agent_autonomy_metrics.privacy import Salt
        self.assertNotEqual(FIXED_SALT.hash_text(text), Salt(bytes(32)).hash_text(text))

    def test_epoch_names_the_salt_without_revealing_it(self):
        self.assertRegex(FIXED_SALT.epoch, r"^[0-9a-f]{8}$")
        self.assertNotIn(FIXED_SALT.epoch, FIXED_SALT.secret.hex())
        self.assertNotIn(FIXED_SALT.secret.hex(), repr(FIXED_SALT))


class RepositoryIdentityTest(unittest.TestCase):
    @given(names, names, st.sampled_from([
        "https://github.com/{o}/{n}.git", "git@github.com:{o}/{n}.git", "ssh://git@example.com:22/{o}/{n}",
        "https://user:secret-token@git.example.com/{o}/{n}", "git@gitlab.example:{o}/{n}/"]))
    def test_remotes_reduce_to_owner_and_name(self, owner, name, template):
        self.assertEqual(f"{owner}/{name}", owner_name_from_remote(template.format(o=owner, n=name)))

    def test_local_and_single_segment_remotes_are_not_owner_names(self):
        name = "j" + "doe"
        for remote in ("/ho" + "me/" + name + "/secret.git", "file:///Us" + "ers/" + name + "/app.git",
                       "C:/Us" + "ers/" + name + "/repo", "C:\\Us" + "ers\\" + name + "\\repo",
                       "../" + name + "/repo", "https://git.example/repo.git", "https://git.example/a/b/c.git",
                       "ext::ssh -i key host %S/a/b", ""):
            with self.subTest(remote=remote):
                self.assertIsNone(owner_name_from_remote(remote))
                self.assertTrue(repository_identity(FIXED_SALT, cwd="relative/x", remote_url=remote).startswith("h:"))

    @given(st.sampled_from(["/nonexistent-aam/home/user/src/app", "C:\\Users\\user\\src\\app",
                            "relative/user/x"]))
    def test_without_a_remote_the_path_becomes_a_keyed_hash(self, path):
        identity = repository_identity(FIXED_SALT, cwd=path, remote_url=None)
        self.assertRegex(identity, r"^h:[0-9a-f]{16}$")
        self.assertNotIn("user", identity)


class RepositoryFromCheckoutTest(TempDirTestCase):
    def test_reads_the_origin_remote_of_a_checkout(self):
        repo = self.tmp / "checkout"
        (repo / ".git").mkdir(parents=True)
        (repo / ".git" / "config").write_text(
            '[remote "upstream"]\n\turl = https://example.com/other/thing\n'
            '[remote "origin"]\n\turl = git@github.com:example-org/example-repo.git\n', encoding="utf-8")
        (repo / "sub").mkdir()
        self.assertEqual("example-org/example-repo", repository_identity(FIXED_SALT, cwd=str(repo / "sub")))

    def test_reads_a_worktree_through_its_gitdir_file(self):
        main = self.tmp / "main"
        (main / ".git" / "worktrees" / "wt").mkdir(parents=True)
        (main / ".git" / "config").write_text('[remote "origin"]\n\turl = https://example.com/example-org/r\n',
                                              encoding="utf-8")
        (main / ".git" / "worktrees" / "wt" / "commondir").write_text("../..\n", encoding="utf-8")
        wt = self.tmp / "wt"
        wt.mkdir()
        (wt / ".git").write_text(f"gitdir: {main / '.git' / 'worktrees' / 'wt'}\n", encoding="utf-8")
        self.assertEqual("example-org/r", repository_identity(FIXED_SALT, cwd=str(wt)))

    def test_a_missing_directory_is_hashed(self):
        self.assertTrue(repository_identity(FIXED_SALT, cwd=str(self.tmp / "gone")).startswith("h:"))


class SaltLifecycleTest(TempDirTestCase):
    def test_member_host_refuses_to_generate_a_salt(self):
        config = self.make_config()
        with self.assertRaisesRegex(SaltMissing, "copy the salt file from the central host"):
            load_salt(config, create=True)
        self.assertFalse((config.state_dir / "salt").exists())

    def test_isolated_and_central_hosts_generate_once_and_reuse(self):
        pull = [{"host_label": "workstation-b", "ssh_target": "b.example", "remote_destination_dir": "out",
                 "expected_sources": []}]
        for config in (self.make_config(isolated=True, state_dir=str(self.tmp / "s1")),
                       self.make_config(pull=pull, state_dir=str(self.tmp / "s2"))):
            first = load_salt(config, create=True)
            self.assertEqual(first, load_salt(config, create=False))
            self.assertFalse(str(first.secret.hex()) in str(Path(config.destination_dir)))

    def test_a_salt_copied_with_a_bom_or_as_utf16_still_reads(self):
        config = self.make_config()
        config.state_dir.mkdir(parents=True)
        for data in (b"\xef\xbb\xbf" + FIXED_SALT.secret.hex().encode() + b"\r\n",
                     (FIXED_SALT.secret.hex() + "\r\n").encode("utf-16")):
            (config.state_dir / "salt").write_bytes(data)
            self.assertEqual(FIXED_SALT, load_salt(config, create=False))
        (config.state_dir / "salt").write_bytes(b"\x00garbage")
        with self.assertRaisesRegex(SaltMissing, "Copy it again"):
            load_salt(config, create=False)

    def test_member_host_uses_the_copied_salt(self):
        config = self.make_config()
        self.write_salt(config)
        self.assertEqual(FIXED_SALT, load_salt(config, create=True))

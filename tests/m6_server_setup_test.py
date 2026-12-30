"""No network or changes to an actual Python environment, even with --cpu/--cuda."""
from contextlib import redirect_stdout
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
SPEC = spec_from_file_location("m6_install", BASE / "scripts" / "m6-install.py")
setup = module_from_spec(SPEC)
SPEC.loader.exec_module(setup)


class TestSetup(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(prefix="M6 开箱 ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        local = self.root / ".venv-m6"
        self.start(patch.multiple(setup, ROOT=self.root, LOCAL=local, PY=local/"Scripts"/"python.exe",
                                  MARKER=local/".chiqi-play"))
        self.messages = StringIO()
        output = redirect_stdout(self.messages)
        output.__enter__()
        self.addCleanup(output.__exit__, None, None, None)

    def start(self, mock):
        self.addCleanup(mock.stop)
        return mock.start()

    def test_project_environment_is_reused_without_an_install(self):
        with (patch.object(setup, "node_check", return_value=True),
              patch.object(setup, "check_assets", return_value=True),
              patch.object(setup, "check_packages", return_value=True),
              patch.object(setup, "install") as install,
              patch("builtins.input") as prompt):
            for name in [".venv-m3", ".venv-m6"]:
                with patch.object(sys, "prefix", str(self.root/name)):
                    for args in ([], ["--check"], ["--cpu"], ["--cuda"]):
                        self.assertEqual(setup.setup(args), 0)
            install.assert_not_called()
            prompt.assert_not_called()
            self.assertFalse(setup.LOCAL.exists())

    def test_check_or_cancel_cannot_download(self):
        with (patch.object(setup, "node_check", return_value=True),
              patch.object(setup, "check_assets", return_value=True),
              patch.object(setup, "check_packages", return_value=False),
              patch.object(setup, "install") as install,
              patch("builtins.input", side_effect=["", "0", "3", "?", "1", "2"])):
            self.assertEqual(setup.setup(["--check"]), 1)
            self.assertEqual(setup.setup(["--guide"]), 0)
            for _ in range(4):
                self.assertEqual(setup.setup([]), 0)
            install.assert_not_called()
            self.assertFalse(setup.LOCAL.exists())
            for mode in ("cpu", "cuda"):
                setup.setup([])
                install.assert_called_with(mode)

    def test_missing_node_and_missing_assets(self):
        with (patch.object(setup, "check_packages", return_value=False),
              patch.object(setup.shutil, "which", return_value=None),
              patch.object(setup, "install") as install):
            self.assertEqual(setup.setup(["--cpu"]), 1)
            self.assertIn("Node.js", self.messages.getvalue())
            self.assertIn("吃棋.html", self.messages.getvalue())
            install.assert_not_called()

    def test_missing_packages_are_named_without_import_or_download(self):
        for modules, message in (({"numpy"}, "缺少 NumPy。"), ({"torch"}, "缺少 PyTorch。"),
                                 ({"torch", "numpy"}, "缺少 NumPy、PyTorch。")):
            with patch.object(setup, "find_spec", side_effect=lambda m: None if m in modules else object()):
                self.assertFalse(setup.check_packages())
                self.assertIn(message, self.messages.getvalue())

    def test_initial_check_points_to_the_initial_models(self):
        with (patch.object(setup, "node_check", return_value=True),
              patch.object(setup, "check_assets", return_value=True) as assets,
              patch.object(setup, "check_packages", return_value=True)):
            self.assertEqual(setup.setup(["--check"], kind="initial"), 0)
            assets.assert_called_once_with("initial")
            self.assertIn("吃棋人机.cmd --kind initial", self.messages.getvalue())

    @unittest.skipUnless(os.name == "nt", "Windows-only installer")
    def test_offline_wheels_are_explicit_and_use_no_index(self):
        wheels=self.root/"离线依赖"
        with self.assertRaisesRegex(ValueError,"不存在"):
            setup.install("cpu",wheels)
        self.assertFalse(setup.LOCAL.exists())
        wheels.mkdir()
        setup.PY.parent.mkdir(parents=True)
        setup.PY.touch()
        setup.MARKER.touch()
        with (patch.object(subprocess,"run") as run,patch.object(subprocess,"call",return_value=0),
              patch.object(subprocess,"check_output",return_value="13")):
            self.assertEqual(setup.install("cpu",wheels),0)
            calls=[args[0] for args,_ in run.call_args_list if "install" in args[0]]
            self.assertEqual(len(calls),1)
            self.assertIn("--no-index",calls[0])
            self.assertNotIn("--index-url",calls[0])
            self.assertIn(str(wheels),calls[0])
            self.assertEqual(calls[0][-2:],["numpy==2.5.4","torch==2.11.0+cpu"])

    @unittest.skipUnless(os.name == "nt", "Windows-only installer")
    def test_uses_only_project_python_and_approved_index(self):
        def fake_run(cmd, **kwargs):
            if "venv" in cmd:
                setup.PY.parent.mkdir(parents=True)
                setup.PY.touch()
            elif "ensurepip" in cmd:
                self.assertEqual(cmd[0], str(setup.PY))
            else:
                self.assertEqual(cmd[0], str(setup.PY))
                self.assertIn("--isolated", cmd)
                self.assertIn("--require-virtualenv", cmd)
                self.assertEqual(kwargs["env"]["PIP_CONFIG_FILE"], os.devnull)
            self.assertTrue(kwargs["check"])

        with (patch.object(subprocess, "run", side_effect=fake_run) as run,
              patch.object(subprocess, "call", return_value=0) as check,
              patch.object(subprocess, "check_output", side_effect=["13", "10"])):
            for mode, index, version in (("cpu", "cpu", "2.5.4"), ("cuda", "cu128", "2.2.6")):
                self.assertEqual(setup.install(mode), 0)
                self.assertTrue(setup.MARKER.is_file())
                calls = [args[0] for args, _ in run.call_args_list if "install" in args[0]]
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[0][-2:], ["https://pypi.org/simple", "numpy=="+version])
                self.assertEqual(calls[1][-2:], [setup.INDEX+index, "torch==2.11.0"])
                self.assertEqual(check.call_args.args[0][-2:], ["setup", "--check"])
                run.reset_mock()
            self.assertFalse((self.root/".venv-m3").exists())

    @unittest.skipUnless(os.name == "nt", "Windows-only installer")
    def test_unowned_environment_is_left_alone(self):
        setup.LOCAL.mkdir()
        with patch.object(subprocess, "run") as run:
            self.assertEqual(setup.install("cpu"), 2)
            self.assertFalse(setup.MARKER.exists())
            run.assert_not_called()

    @unittest.skipUnless(os.name == "nt", "Windows-only wrappers")
    def test_clean_windows_path_without_python(self):
        (self.root/"scripts").mkdir()
        for script in (BASE/"scripts").glob("m6-install*"):
            shutil.copyfile(script, self.root/"scripts"/script.name)
        # Use an empty temporary project and only built-in Windows commands on PATH.
        env = dict(os.environ, PATH=str(Path(os.environ["SystemRoot"])/"System32"))
        for name in ("安装人机环境.cmd", "吃棋人机.cmd", "试玩四档候选.cmd"):
            shutil.copyfile(BASE/name, self.root/name)
            result = subprocess.run(["cmd.exe", "/d", "/c", name, "--check"], timeout=15,
                                    cwd=self.root, env=env, stdin=subprocess.DEVNULL, capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertEqual(result.stderr, b"")
            self.assertIn("建议使用 Python 3.13", result.stdout.decode("utf-8"))
            self.assertFalse(setup.LOCAL.exists())


if __name__ == "__main__":
    unittest.main()

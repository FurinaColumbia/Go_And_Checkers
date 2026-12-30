"""Independently exercise a clean 160-hand install without real training or GPU."""
from copy import deepcopy
from argparse import Namespace
from hashlib import sha256
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from ai.m3 import store
from ai.m6 import cli, registry, release, state


class Portable160(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix="chiqi-160-pack-")
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.patch=patch.object(store,"ROOT",self.root/"runs")
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.base=release.BUNDLE
        self.update=self.root/"update"
        models=self.update/"models"
        models.mkdir(parents=True)
        table=release.read(self.base/"models"/"roster.json")
        table["label"]=registry.ACTIVE
        table["seed"]=deepcopy(table["candidates"])
        files={}
        for t,old in table["seed"].items():
            # Registry tests need only a uniquely identified payload. Loading
            # actual tensor shapes is covered by the separate game tests.
            entry=registry.save_file(models,t,old["step"]+1,t.encode(),old["parameters"],"test",True)
            table["candidates"][t]=entry
            files["models/"+entry["sha256"]+".pt"]=entry["sha256"]
        raw=store.encode(table).encode()
        (models/"roster.json").write_bytes(raw)
        files["models/roster.json"]=sha256(raw).hexdigest()
        manifest=dict(format=release.DELTA_FORMAT,label=registry.ACTIVE,
                      parent=release.digest((self.base/"manifest.json").read_bytes()),files=files)
        (self.update/"manifest.json").write_bytes(store.encode(manifest).encode())
        self.table=table

    def test_separate_labels_no_overwrite(self):
        with patch.object(release,"UPDATE",self.update):
            current=registry.frozen(registry.load_roster(registry.ACTIVE,"candidates"))
            self.assertEqual(current,self.table["candidates"])
            self.assertEqual(current,registry.frozen(registry.training_seed(registry.ACTIVE)))
            self.assertEqual(registry.frozen(registry.load_roster(registry.ACTIVE)),self.table["champions"])
            self.assertEqual(registry.frozen(registry.load_roster(registry.DEFAULT,"candidates")),self.table["seed"])
            self.assertTrue(release.deploy("my-fork"))
            self.assertEqual(registry.frozen(registry.training_seed("my-fork")),current)
            self.assertFalse(release.deploy(registry.ACTIVE))
            self.assertFalse((store.directory(registry.ACTIVE)/"academy.sqlite").exists())

    def test_bad_parent_or_damaged_weight_cannot_install(self):
        entry=self.table["candidates"]["Sol"]
        file=self.update/"models"/(entry["sha256"]+".pt")
        before=file.read_bytes()
        file.write_bytes(b"damaged")
        with self.assertRaisesRegex(ValueError,"校验失败"):
            release.deploy(registry.ACTIVE,update=self.update)
        self.assertFalse(store.directory(registry.ACTIVE).exists())
        file.write_bytes(before)
        path=self.update/"manifest.json"
        manifest=release.read(path)
        path.write_bytes(store.encode(dict(manifest,parent="0"*64)).encode())
        with self.assertRaisesRegex(ValueError,"基础包"):
            release.validate_update(self.update)
        manifest["files"]["../outside.txt"]="0"*64
        path.write_bytes(store.encode(manifest).encode())
        with self.assertRaisesRegex(ValueError,"摘要"):
            release.validate_update(self.update)

    def test_training_cli_defaults_resume_and_overrides(self):
        with patch.object(cli,"command") as dispatch:
            for argv in (["start"],["resume"],["status"],["pause"],["verify"],["report"]):
                with patch.object(sys,"argv",["cli",*argv]):
                    cli.main()
                    args=dispatch.call_args.args[0]
                    self.assertEqual(args.label,"M6-160")
                    if args.mode=="start":
                        self.assertEqual((args.max_turns,args.rules),(160,"rescue"))
                    else:
                        self.assertFalse(hasattr(args,"max_turns"))
            with patch.object(sys,"argv",["cli","start","--label","Other","--rules","classic","--max-turns","200"]):
                cli.main()
                args=dispatch.call_args.args[0]
                self.assertEqual((args.label,args.max_turns,args.rules),("Other",200,"classic"))
        self.assertNotEqual(state.fingerprint(state.initial_config()),state.fingerprint())

    def test_fresh_verify_does_not_require_a_local_database(self):
        for label,module in ((registry.ACTIVE,"archive160"),(registry.DEFAULT,"archive")):
            with patch("ai.m6."+module+".verify") as check:
                cli.command(Namespace(mode="verify",label=label,live=False))
                check.assert_called_once_with()
            with self.assertRaisesRegex(ValueError,"训练记录"):
                cli.command(Namespace(mode="verify",label=label,live=True))
        with self.assertRaisesRegex(ValueError,"初始化"):
            registry.rollback("Nothing","Luna")
        self.assertFalse(store.directory("Nothing").exists())

    def test_unproven_promotion_is_not_deployable(self):
        q=self.table["candidates"]["Luna"]
        q["experimental"]=False
        self.table["champions"]["Luna"]=q
        raw=store.encode(self.table).encode()
        (self.update/"models"/"roster.json").write_bytes(raw)
        page=self.update/"manifest.json"
        manifest=release.read(page)
        manifest["files"]["models/roster.json"]=sha256(raw).hexdigest()
        page.write_bytes(store.encode(manifest).encode())
        with self.assertRaisesRegex(ValueError,"晋级记录"):
            release.validate_update(self.update)


if __name__=="__main__":
    unittest.main()

#!/usr/bin/env python3
"""Offline tests: a build replaces output/ whole or not at all, and the
finished files are read back by the grammar of each client (2.3.1)."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_rules as br  # noqa: E402
import validate_output as vo  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


class Case(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "output"
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, logging.NOTSET)

    def build(self, domains: int = 20, cidrs: int = 40, **options) -> None:
        def region_data(region, refs):
            n = br.REGIONS.index(region)
            return ([f"d{i}.{region.lower()}-example.com" for i in range(domains)] + [f"shared-{n % 2}.example.net"],
                    br.sort_cidrs([f"10.{n}.{i}.0/24" for i in range(cidrs)] + [f"2001:db8:{n:x}::/48"]))

        with patch.object(br, "fetch_region", region_data), \
                patch.object(br, "pin_upstreams", lambda: dict.fromkeys(br.UPSTREAMS, "a" * 40)):
            br.build(self.root, **options)

    def snapshot(self) -> dict[str, bytes]:
        return {p.relative_to(self.root).as_posix(): p.read_bytes() for p in self.root.rglob("*") if p.is_file()}


class Replace(Case):
    def test_a_build_that_fails_changes_nothing(self) -> None:
        self.build()
        before = self.snapshot()
        for name in ("write_meta", "write_checksums", "write_quanx"):
            broken = patch.object(br, name, side_effect=OSError("disk full"))
            if name == "write_quanx":
                broken = patch.dict(br.FORMATS, {"quantumult-x": (br.write_quanx, lambda *a: 1 / 0)})
            with self.subTest(fails=name), broken, self.assertRaises((OSError, ZeroDivisionError)):
                self.build(21)
            self.assertEqual(self.snapshot(), before)

    def test_files_that_do_not_read_back_are_not_published(self) -> None:
        self.build()
        before = self.snapshot()

        def old_singbox(out_dir, name, *args):
            path = br.write_singbox(out_dir, name, *args)
            path.write_text(json.dumps({**json.loads(path.read_text()), "metadata": {}}))
            return path

        with patch.dict(br.FORMATS, {"sing-box": (old_singbox,)}):
            with self.assertRaisesRegex(br.BuildRefusedError, "sing-box cannot read it"):
                self.build(21)
        self.assertEqual(self.snapshot(), before)

    def test_a_rename_that_fails_puts_the_last_build_back(self) -> None:
        self.build()
        before = self.snapshot()
        rename = Path.rename

        def fail(path, target):
            if path.name == "output.new":
                raise OSError("busy")
            return rename(path, target)

        with patch.object(Path, "rename", fail), self.assertRaises(OSError):
            self.build(21)
        self.assertEqual(self.snapshot(), before)

    def test_a_build_cut_off_between_the_renames(self) -> None:
        self.build()
        before = self.snapshot()
        self.out.rename(self.root / "output.old")
        (self.root / "output.new").mkdir()
        with patch.object(br, "MAX_SHRINK", 0.0), self.assertRaises(br.ShrinkGuardError):
            self.build(5)  # compared with the build found in output.old
        self.assertEqual(self.snapshot(), before)

    def test_keep_output(self) -> None:
        self.build()
        (self.out / "mine.txt").write_text("x")
        self.build(21, keep_output=True)
        self.assertTrue((self.out / "mine.txt").exists())
        self.build(22)
        self.assertFalse((self.out / "mine.txt").exists())


class LastBuild(Case):
    def test_unreadable_counts_are_not_a_first_build(self) -> None:
        self.build()
        for text in ("", "{", "{}", '{"regions": {"CN": {}}}'):
            with self.subTest(meta=text):
                (self.out / "meta.json").write_text(text)
                before = self.snapshot()
                with self.assertRaisesRegex(br.ShrinkGuardError, "cannot be read"):
                    self.build()
                self.assertEqual(self.snapshot(), before)
        self.build(allow_shrink=True)
        self.assertEqual(vo.check_contents(self.out), [])


class Upstreams(unittest.TestCase):
    def test_every_file_comes_from_the_pinned_commit(self) -> None:
        asked = []
        refs = {"domains": "d" * 40, "ipv4": "4" * 40, "ipv6": "6" * 40}
        with patch.object(br, "fetch_text", lambda url: asked.append(url) or []):
            br.fetch_region("MO", refs)
        base = "https://raw.githubusercontent.com/harryheros"
        self.assertEqual(asked, [f"{base}/domainnova/{'d' * 40}/dist/domains_mo.txt",
                                 f"{base}/ipnova/{'4' * 40}/output/plain/MO.txt",
                                 f"{base}/ipnova/{'6' * 40}/country/ipv6/MO.txt"])

    def test_pinning(self) -> None:
        def ls_remote(cmd, **kwargs):
            sha = {"main": "b", "data": "c"}[cmd[-1].rsplit("/", 1)[1]] * 40
            return subprocess.CompletedProcess(cmd, 0, stdout=f"{sha}\t{cmd[-1]}\n")

        with patch.object(subprocess, "run", side_effect=ls_remote) as run:
            self.assertEqual(br.pin_upstreams(), {"domains": "b" * 40, "ipv4": "b" * 40, "ipv6": "c" * 40})
        self.assertEqual(run.call_count, 3)

    def test_no_answer_stops_the_build(self) -> None:
        for error in (FileNotFoundError("git"), subprocess.CalledProcessError(128, "git")):
            with self.subTest(error=error), patch.object(subprocess, "run", side_effect=error), \
                    patch.object(br.time, "sleep"), self.assertRaises(br.UpstreamError):
                br.pin_upstreams()


class ReadBack(Case):
    def setUp(self) -> None:
        super().setUp()
        self.build()

    def spoil(self, name: str, old: str, new: str) -> str:
        """The errors after one change, with checksums made for it."""
        path = self.out / name
        text = path.read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, 1), encoding="utf-8")
        br.write_checksums(self.out)
        errors = "\n".join(vo.check_contents(self.out))
        path.write_text(text, encoding="utf-8")
        br.write_checksums(self.out)
        return errors

    def test_a_good_build_passes(self) -> None:
        self.assertEqual(vo.check_contents(self.out), [])
        self.assertEqual(len((self.out / "checksums.txt").read_text().splitlines()), 243)

    def test_a_rule_lost_in_one_file(self) -> None:
        self.assertIn("surge/regions/mo-ip.list: CIDRs differ from the other files of mo: 10.3.7.0/24",
                      self.spoil("surge/regions/mo-ip.list", "IP-CIDR,10.3.7.0/24,no-resolve\n", ""))

    def test_a_rule_changed_in_one_file(self) -> None:
        # Same count, so only the comparison of the sets can see it.
        errors = self.spoil("loon/global.list", "DOMAIN-SUFFIX,d3.hk-example.com,Global", "DOMAIN-SUFFIX,d3.hk-examp1e.com,Global")
        self.assertIn("loon/global.list: domains differ", errors)
        self.assertIn("d3.hk-examp1e.com", errors)

    def test_what_a_client_would_misread(self) -> None:
        for name, old, new, error in (
                ("clash-mihomo/china-domain.yaml", "  - +.d1.", "  - d1.", "is not a rule"),
                ("stash/china-domain.list", "+.d1.", "d1.", "is not a rule"),
                ("surge/china.list", "IP-CIDR6,", "IP-CIDR,", "is not a rule"),
                ("quantumult-x/china.conf", "ip6-cidr, ", "ip-cidr, ", "is not a rule"),
                ("shadowrocket/regions/hk.conf", ",HK", ",JP", "has policy JP, not HK"),
                ("surge/china.list", "example.com\n", "example.com,China\n", "is not a rule"),
                ("clash-mihomo/china.yaml", "payload:\n", "", "no payload"),
                ("surge/china.list", "10.0.1.0/24", "10.0.1.9/24", "not a CIDR of its kind"),
                ("sing-box/china.json", '"version": 2,', '"version": 2, "note": 1,', "cannot read it: ['note']")):
            with self.subTest(file=name, new=new):
                self.assertIn(error, self.spoil(name, old, new))

    def test_global_is_the_six_regions(self) -> None:
        # The same rule gone from global in every client's files.
        for path in self.out.rglob("global*"):
            text = path.read_text(encoding="utf-8")
            path.write_text("\n".join(x for x in text.splitlines() if "10.5.7.0/24" not in x) + "\n", encoding="utf-8")
        br.write_checksums(self.out)
        errors = "\n".join(vo.check_contents(self.out))
        self.assertIn("global is not its six regions: 10.5.7.0/24", errors)
        self.assertIn("meta.json says", errors)

    def test_checksums_name_every_file_once(self) -> None:
        path = self.out / "checksums.txt"
        lines = path.read_text().splitlines()
        path.write_text("\n".join(lines[1:] + [lines[1]]) + "\n")
        errors = vo.check_contents(self.out)
        self.assertEqual([e.split(":")[0] for e in errors], ["CHECKSUM_TWICE", "CHECKSUM_LEFT_OUT"])

    def test_missing_and_left_over_files(self) -> None:
        (self.out / "loon" / "china.list").unlink()
        (self.out / "loon" / "direct").mkdir()
        (self.out / "loon" / "direct" / "cn.list").write_text("x")
        errors = "\n".join(vo.check_contents(self.out))
        self.assertIn("MISSING: loon/china.list", errors)
        self.assertIn("NOT_PUBLISHED: loon/direct/cn.list", errors)


class Workflow(unittest.TestCase):
    def test_every_test_runs(self) -> None:
        wf = (ROOT / ".github" / "workflows" / "update.yml").read_text(encoding="utf-8")
        for path in (ROOT / "sources" / "scripts").glob("test_*"):
            self.assertIn(path.name, wf)


if __name__ == "__main__":
    unittest.main(verbosity=2)

#!/usr/bin/env python3
"""validate_output.py — read the finished rule files back.

Every file is read by the grammar of its client, written down here a second
time and not imported from build_rules.py, so that a mistake in a writer is
not repeated by its check:

  - no missing file, and none that is not a published one
  - every line is a rule its client reads, with the policy name of its set
  - all clients get the same domains and CIDRs for a rule set; the -domain and
    -ip variants are the two halves of the combined one
  - china is regions/cn, and global is the six other regions together
  - the counts are those of meta.json
  - checksums.txt names every file once, with the right checksum

build_rules.py runs check_contents() before it replaces output/.
"""

from __future__ import annotations

import functools
import hashlib
import ipaddress
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
OUT_DIR = ROOT / "output"
REGIONS = ["cn", "hk", "tw", "mo", "jp", "kr", "sg"]

MIN_RULES = {
    "china": 3000,
    "china-domain": 3000,
    "china-ip": 10,
    "global": 500,
    "global-domain": 500,
    "global-ip": 10,
    "cn": 3000, "hk": 50, "tw": 50, "mo": 10, "jp": 50, "kr": 50, "sg": 50,
}

FMT_EXTS = {
    "clash-mihomo": [".list", ".yaml"],
    "stash": [".list", ".yaml"],
    "surge": [".list"],
    "sing-box": [".json"],
    "shadowrocket": [".conf"],
    "quantumult-x": [".conf"],
    "loon": [".list"],
}


DOMAIN = r"(?P<domain>[a-z0-9-]+(?:\.[a-z0-9-]+)+)"
V4 = r"(?P<v4>[0-9.]+/\d+)"
V6 = r"(?P<v6>[0-9a-f:.]+/\d+)"
CLASSICAL = (rf"DOMAIN-SUFFIX,{DOMAIN}", rf"IP-CIDR,{V4},no-resolve", rf"IP-CIDR6,{V6},no-resolve")
WITH_POLICY = (rf"DOMAIN-SUFFIX,{DOMAIN},(?P<policy>\w+)", rf"IP-CIDR,{V4},(?P<policy>\w+),no-resolve",
               rf"IP-CIDR6,{V6},(?P<policy>\w+),no-resolve")
QUANX = (rf"host-suffix, {DOMAIN}, (?P<policy>\w+)", rf"ip-cidr, {V4}, (?P<policy>\w+)",
         rf"ip6-cidr, {V6}, (?P<policy>\w+)")
# Clash and Stash read the split variants with behavior: domain and ipcidr. In
# a domain provider a bare name matches only itself; "+." adds what is under it.
PROVIDER = {"": CLASSICAL, "-domain": (rf"\+\.{DOMAIN}",), "-ip": (V4, V6)}


def split_name(name: str) -> tuple[str, str]:
    """china-domain -> (china, -domain); china -> (china, "")."""
    base, dash, variant = name.partition("-")
    return base, dash + variant


@functools.cache
def grammar(fmt: str, variant: str) -> tuple[re.Pattern[str], ...]:
    if fmt in {"clash-mihomo", "stash"}:
        lines = PROVIDER[variant]
    else:
        lines = {"surge": CLASSICAL, "quantumult-x": QUANX}.get(fmt, WITH_POLICY)
    return tuple(re.compile(line) for line in lines)


@functools.cache
def cidr_family(cidr: str) -> str:
    try:
        return f"v{ipaddress.ip_network(cidr).version}"
    except ValueError:
        return ""


def read_rules(path: Path, fmt: str, policy: str) -> tuple[set[str], set[str], list[str]]:
    """(domains, CIDRs, what is wrong) of one rule file."""
    domains: list[str] = []
    cidrs: list[tuple[str, str]] = []  # (family the line says, CIDR)
    errors: list[str] = []
    text = path.read_text(encoding="utf-8")
    if fmt == "sing-box":
        try:
            data = json.loads(text)
            rules = data["rules"]
            # sing-box refuses a file with a key it does not know.
            unknown = (set(data) - {"version", "rules"}) | {
                key for rule in rules for key in set(rule) - {"domain_suffix", "ip_cidr"}}
            if unknown or data["version"] != 2 or len(rules) > 1:
                errors.append(f"sing-box cannot read it: {sorted(unknown) or 'version or rules'}")
            for rule in rules:
                domains += rule.get("domain_suffix", [])
                cidrs += [(cidr_family(c), c) for c in rule.get("ip_cidr", [])]
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            errors.append(f"not a rule-set: {type(exc).__name__}: {exc}")
    else:
        patterns = grammar(fmt, split_name(path.stem)[1])
        lines = text.splitlines()
        if path.suffix == ".yaml":
            if lines.count("payload:") != 1:
                errors.append("no payload")
            indent = "  - "
        else:
            indent = ""
        for number, line in enumerate(lines, 1):
            if not line.strip() or line.startswith("#") or (indent and line == "payload:"):
                continue
            m = next((m for p in patterns if (m := p.fullmatch(line.removeprefix(indent)))), None)
            if m is None or not line.startswith(indent):
                errors.append(f"line {number} is not a rule: {line[:80]!r}")
                continue
            got = m.groupdict()
            if got.get("policy", policy) != policy:
                errors.append(f"line {number} has policy {got['policy']}, not {policy}")
            if got.get("domain"):
                domains.append(got["domain"])
            else:
                family = "v4" if got.get("v4") else "v6"
                cidrs.append((family, got[family]))
    wrong = [c for family, c in cidrs if not family or cidr_family(c) != family]
    if wrong:
        errors.append(f"not a CIDR of its kind: {', '.join(wrong[:3])}")
    if len(set(domains)) != len(domains) or len(set(cidrs)) != len(cidrs):
        errors.append("a rule comes twice")
    return set(domains), {c for _, c in cidrs}, errors


def some(items: set[str]) -> str:
    return ", ".join(sorted(items)[:3]) + (f" and {len(items) - 3} more" if len(items) > 3 else "")


def check_contents(out: Path, extra_files: bool = False) -> list[str]:
    """Everything about a finished output directory but the minimum sizes."""
    errors: list[str] = []
    try:
        meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
        names, counts = meta["policy_names"], meta["regions"]
        policies = {"china": names["china"], "global": names["global"]}
        policies.update({r: names["regions"][r.upper()] for r in REGIONS})
        want = {base: counts[{"china": "CN"}.get(base, base.upper())] for base in policies}
        want = {base: (w["domains"], w["cidrs"] + w["cidrs6"]) for base, w in want.items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return [f"meta.json: {type(exc).__name__}: {exc}"]

    sets: dict[str, tuple[set[str], set[str]]] = {}
    published = set()
    for base, policy in policies.items():
        folder = "" if base in {"china", "global"} else "regions/"
        for name in expected_names(base):
            variant = split_name(name)[1]
            for fmt, exts in FMT_EXTS.items():
                for ext in exts:
                    shown = f"{fmt}/{folder}{name}{ext}"
                    published.add(shown)
                    path = out / shown
                    if not path.is_file():
                        errors.append(f"MISSING: {shown}")
                        continue
                    domains, cidrs, wrong = read_rules(path, fmt, policy)
                    errors += [f"{shown}: {w}" for w in wrong[:5]]
                    full = sets.setdefault(base, (domains, cidrs))  # the first file read is a combined one
                    for kind, got, right in (("domains", domains, full[0] if variant != "-ip" else set()),
                                             ("CIDRs", cidrs, full[1] if variant != "-domain" else set())):
                        if got != right:
                            errors.append(f"{shown}: {kind} differ from the other files of {base}: "
                                          f"{some(got ^ right)}")
    for base, (domains, cidrs) in sets.items():
        if (len(domains), len(cidrs)) != want[base]:
            errors.append(f"{base}: {len(domains)} domains and {len(cidrs)} CIDRs, meta.json says "
                          f"{want[base][0]} and {want[base][1]}")
    if len(sets) == len(policies):
        if sets["china"] != sets["cn"]:
            errors.append("china is not regions/cn")
        others = [sets[r] for r in REGIONS if r != "cn"]
        regional, cidrs = set().union(*(d for d, _ in others)), set().union(*(c for _, c in others))
        # In global, a name under another listed name is left out.
        lost = {d for d in regional if not above(d) & sets["global"][0]}
        if lost or sets["global"][0] - regional:
            errors.append(f"global is not its six regions: {some(lost | (sets['global'][0] - regional))}")
        if cidrs != sets["global"][1]:
            errors.append(f"global is not its six regions: {some(cidrs ^ sets['global'][1])}")
    if not extra_files:
        found = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
        errors += [f"NOT_PUBLISHED: {f}" for f in sorted(found - published - {"meta.json", "checksums.txt"})]
    validate_checksums(errors, out)
    return errors


def above(name: str) -> set[str]:
    labels = name.split(".")
    return {".".join(labels[i:]) for i in range(len(labels))}


def count_rule_lines(path: Path) -> int:
    if path.suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        total = 0
        for rule in data.get("rules", []):
            total += len(rule.get("domain_suffix", []))
            total += len(rule.get("ip_cidr", []))
        return total
    if path.suffix == ".yaml":
        return sum(1 for line in path.read_text(encoding="utf-8").splitlines()
                   if line.strip().startswith("- "))
    return sum(1 for line in path.read_text(encoding="utf-8").splitlines()
               if line.strip() and not line.startswith("#"))


def expected_names(base: str) -> list[str]:
    return [base, f"{base}-domain", f"{base}-ip"]


def validate_file_set(errors: list[str]) -> None:
    for base in ["china", "global"]:
        for name in expected_names(base):
            min_rules = MIN_RULES[name]
            for fmt, exts in FMT_EXTS.items():
                for ext in exts:
                    path = OUT_DIR / fmt / f"{name}{ext}"
                    if not path.exists():
                        continue  # reported by check_contents()
                    count = count_rule_lines(path)
                    if count < min_rules:
                        errors.append(f"TOO_SMALL: output/{fmt}/{name}{ext} ({count}, expected >= {min_rules})")

    for region in REGIONS:
        for name in expected_names(region):
            base = region if not name.endswith(("-domain", "-ip")) else name.rsplit("-", 1)[0]
            min_rules = MIN_RULES.get(base, 10)
            if name.endswith("-ip"):
                min_rules = 1
            for fmt, exts in FMT_EXTS.items():
                for ext in exts:
                    path = OUT_DIR / fmt / "regions" / f"{name}{ext}"
                    if not path.exists():
                        continue
                    count = count_rule_lines(path)
                    if count < min_rules:
                        errors.append(f"TOO_SMALL: output/{fmt}/regions/{name}{ext} ({count}, expected >= {min_rules})")


def validate_checksums(errors: list[str], out: Path | None = None) -> None:
    out = out or OUT_DIR
    ck_path = out / "checksums.txt"
    if not ck_path.exists():
        errors.append("MISSING: output/checksums.txt")
        return
    seen: list[str] = []
    for line in ck_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            sha, rel = line.split("  ", 1)
        except ValueError:
            errors.append(f"BAD_CHECKSUM_LINE: {line}")
            continue
        seen.append(rel)
        path = out / rel
        if not path.is_file():
            errors.append(f"CHECKSUM_MISSING_FILE: {rel}")
            continue
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != sha:
            errors.append(f"CHECKSUM_MISMATCH: {rel}")
    errors += [f"CHECKSUM_TWICE: {rel}" for rel in sorted({r for r in seen if seen.count(r) > 1})]
    files = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    errors += [f"CHECKSUM_LEFT_OUT: {rel}" for rel in sorted(files - set(seen) - {"checksums.txt", "meta.json"})]


def validate_meta(errors: list[str]) -> None:
    meta_path = OUT_DIR / "meta.json"
    if not meta_path.exists():
        errors.append("MISSING: output/meta.json")
        return
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    if meta.get("schema_version") != "2.1":
        errors.append("META_SCHEMA_NOT_2_1")
    for fmt in FMT_EXTS:
        if fmt not in meta.get("formats", []):
            errors.append(f"META_MISSING_FORMAT: {fmt}")


def validate_policy_names(errors: list[str]) -> None:
    bad_token = "RuleNova-"
    for path in OUT_DIR.rglob("*"):
        if not path.is_file() or path.name == "checksums.txt":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if bad_token in text:
            errors.append(f"LONG_POLICY_NAME_FOUND: {path.relative_to(OUT_DIR)}")


def main() -> int:
    print("RuleNova output validation")
    print(f"  Output dir: {OUT_DIR}")
    errors = check_contents(OUT_DIR)
    validate_file_set(errors)
    validate_meta(errors)
    validate_policy_names(errors)
    if errors:
        print(f"\n❌ {len(errors)} error(s):")
        for error in errors:
            print(f"  {error}")
        return 1
    print("\n✅ All checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())

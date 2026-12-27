#!/usr/bin/env python3
"""Build RuleNova outputs.

RuleNova keeps routing decisions abstract:

- China / Global are policy names, not hard-coded DIRECT or PROXY actions.
- Clash/Mihomo/Stash, Surge and sing-box outputs stay provider-friendly.
- Shadowrocket, Quantumult X and Loon outputs include short policy names because
  those clients commonly expect a policy column inside imported rules.

The build always recreates output/ unless --keep-output is passed, so stale
variants such as old direct/proxy folders cannot survive accidentally. It
writes to output.new/, reads every file back (validate_output.py) and only
then replaces output/, so a build that fails leaves the last one as it was.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import http.client
import ipaddress
import json
import logging
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import validate_output  # noqa: E402

__version__ = "2.3.1"

logging.basicConfig(level=logging.INFO, format="%(message)s")
LOG = logging.getLogger("rulenova")

# What each region is built from: repository, branch, file. IPv6 comes from
# IPNova's global dataset (registry data, history-free data branch).
UPSTREAMS = {
    "domains": ("domainnova", "main", "dist/domains_{region}.txt"),
    "ipv4": ("ipnova", "main", "output/plain/{REGION}.txt"),
    "ipv6": ("ipnova", "data", "country/ipv6/{REGION}.txt"),
}
BRANCHES = {kind: branch for kind, (_, branch, _) in UPSTREAMS.items()}


def upstream_url(kind: str, region: str, ref: str) -> str:
    repo, _, file = UPSTREAMS[kind]
    file = file.format(region=region.lower(), REGION=region)
    return f"https://raw.githubusercontent.com/harryheros/{repo}/{ref}/{file}"


REGIONS = ("CN", "HK", "TW", "MO", "JP", "KR", "SG")
GLOBAL_REGIONS = ("HK", "TW", "MO", "JP", "KR", "SG")

REGION_NAMES = {
    "CN": "China Mainland",
    "HK": "Hong Kong",
    "TW": "Taiwan",
    "MO": "Macau",
    "JP": "Japan",
    "KR": "South Korea",
    "SG": "Singapore",
}

POLICY_CHINA = "China"
POLICY_GLOBAL = "Global"

REGION_POLICY = {
    "CN": POLICY_CHINA,
    "HK": "HK",
    "TW": "TW",
    "MO": "MO",
    "JP": "JP",
    "KR": "KR",
    "SG": "SG",
}

VARIANTS = ("combined", "domain", "ip")
DOMAIN_RE = re.compile(
    r"^(?=.{1,253}$)(?!-)(?:[a-z0-9-]{1,63}\.)+[a-z0-9-]{2,63}$"
)

# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def header(label: str, fmt: str, generated_at: str, *, policy: str | None = None,
           variant: str = "combined") -> str:
    policy_line = f"# Policy   : {policy}\n" if policy else ""
    return (
        f"# RuleNova — {label}\n"
        f"# Variant  : {variant}\n"
        f"# Format   : {fmt}\n"
        f"{policy_line}"
        f"# Generated: {generated_at}\n"
        f"# Source   : https://github.com/harryheros/rulenova\n"
        "#\n"
    )


def unique_sorted(items: list[str]) -> list[str]:
    return sorted(dict.fromkeys(item.strip() for item in items if item and item.strip()))


def is_v6(cidr: str) -> bool:
    return ":" in cidr


def sort_cidrs(items: list[str]) -> list[str]:
    """IPv4 first (as before, string order), then IPv6 in address order."""
    items = list(dict.fromkeys(items))
    v4 = sorted(c for c in items if not is_v6(c))
    v6 = sorted((c for c in items if is_v6(c)), key=ipaddress.ip_network)
    return v4 + v6


def drop_covered(domains: list[str]) -> list[str]:
    """Remove domains whose parent is in the same list.

    Every rule set matches by domain suffix, so with "taobao.com" listed,
    "2car.taobao.com" in the same list never changes a routing decision —
    it only makes the file larger (about 11% of the CN list in Oct 2026).
    Only the SAME list is considered: a subdomain listed for a different
    region than its parent (asia.ccb.com in HK, ccb.com in CN) is a real
    exception and is kept.
    """
    present = set(domains)
    out = []
    for d in domains:
        labels = d.split(".")
        if any(".".join(labels[i:]) in present for i in range(1, len(labels) - 1)):
            continue
        out.append(d)
    return out


def strip_comment(line: str) -> str:
    # Keep it conservative: source files are one rule per line; inline comments are
    # not expected, but this makes local test fixtures safer.
    return line.split("#", 1)[0].strip()


def clean_domain(line: str) -> str | None:
    value = strip_comment(line).lower().strip("'\"")
    if not value:
        return None

    parts = [part.strip() for part in value.split(",")]
    rule_type = parts[0].upper()
    if rule_type in {"DOMAIN-SUFFIX", "HOST-SUFFIX", "HOST"} and len(parts) >= 2:
        value = parts[1]
    elif "," in value:
        return None

    value = value.lstrip(".").rstrip(".")
    if not DOMAIN_RE.fullmatch(value):
        return None
    return value


def clean_cidr(line: str) -> str | None:
    value = strip_comment(line).strip("'\"")
    if not value:
        return None

    parts = [part.strip() for part in value.split(",")]
    rule_type = parts[0].upper()
    if rule_type in {"IP-CIDR", "IP-CIDR6", "IP6-CIDR"} and len(parts) >= 2:
        value = parts[1]
    elif "," in value:
        return None

    try:
        return str(ipaddress.ip_network(value, strict=False))
    except ValueError:
        return None


FETCH_ATTEMPTS = 3


def fetch_text(url: str) -> list[str]:
    """Download a text file; retries transient errors (not 4xx) with backoff."""
    LOG.info("  Fetching %s", url)
    req = urllib.request.Request(
        url, headers={"User-Agent": "rulenova (+https://github.com/harryheros/rulenova)"})
    for attempt in range(1, FETCH_ATTEMPTS + 1):
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                text = resp.read().decode("utf-8")
            return [line for line in (strip_comment(x) for x in text.splitlines()) if line]
        except urllib.error.HTTPError as exc:
            if 400 <= exc.code < 500 and exc.code != 429:
                raise
            last = exc
        except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
            last = exc
        if attempt < FETCH_ATTEMPTS:
            LOG.info("  retry %d/%d after: %s", attempt, FETCH_ATTEMPTS - 1, last)
            time.sleep(5 * attempt)
    raise last


class BuildRefusedError(RuntimeError):
    """The build stops, and output/ stays as it was."""


class UpstreamError(BuildRefusedError):
    """Something a region is built from could not be had."""


def pin_upstreams() -> dict[str, str]:
    """The commit each upstream branch is at now.

    A build reads all its files from these commits. A branch URL can answer
    with a copy up to five minutes old, file by file, so a build started
    right after IPNova's or DomainNova's could mix two of their versions, or
    miss the new one. The commits are recorded in meta.json.
    """
    commits: dict[tuple[str, str], str] = {}
    for repo, branch, _ in UPSTREAMS.values():
        if (repo, branch) in commits:
            continue
        url = f"https://github.com/harryheros/{repo}"
        for attempt in range(1, FETCH_ATTEMPTS + 1):
            try:
                got = subprocess.run(["git", "ls-remote", "--exit-code", url, f"refs/heads/{branch}"],
                                     capture_output=True, text=True, timeout=60, check=True).stdout.split()
                break
            except (OSError, subprocess.SubprocessError) as exc:
                if attempt == FETCH_ATTEMPTS:
                    raise UpstreamError(f"cannot read the {branch} branch of {url}: {exc}") from exc
                time.sleep(5 * attempt)
        if not re.fullmatch(r"[0-9a-f]{40,64}", got[0]):
            raise UpstreamError(f"no commit for the {branch} branch of {url}")
        commits[repo, branch] = got[0]
    return {kind: commits[repo, branch] for kind, (repo, branch, _) in UPSTREAMS.items()}


def fetch_region(region: str, refs: dict[str, str] = BRANCHES) -> tuple[list[str], list[str]]:
    """Fetch one region's domains and CIDRs; refs: the commit or branch of each.

    A download that fails stops the build, --allow-shrink or not: until 2.3.0
    it counted as an empty list, which only the comparison with the last
    build could catch. Cleansing drop rates above 20% emit a WARNING so silent
    upstream format changes surface during CI rather than after rules are
    already published.
    """
    raw: dict[str, list[str]] = {}
    failed = []
    for kind in UPSTREAMS:
        try:
            raw[kind] = fetch_text(upstream_url(kind, region, refs[kind]))
        except Exception as exc:
            failed.append(f"{region} {kind}: {exc}")
    if failed:
        raise UpstreamError("download failed: " + "; ".join(failed))
    raw_domains, raw_cidrs, raw_cidrs6 = raw["domains"], raw["ipv4"], raw["ipv6"]

    domains = unique_sorted([d for d in map(clean_domain, raw_domains) if d])
    cidrs4 = [c for c in map(clean_cidr, raw_cidrs) if c and not is_v6(c)]
    cidrs6 = [c for c in map(clean_cidr, raw_cidrs6) if c and is_v6(c)]
    cidrs = sort_cidrs(cidrs4 + cidrs6)

    # Surface silent drops — if cleansing rejects >20% of upstream items,
    # upstream format likely changed and the rule set is degrading.
    # (Measured before drop_covered: removing redundant subdomains is not loss.)
    _warn_drop_rate(region, "domains", len(raw_domains), len(domains))
    before = len(domains)
    domains = drop_covered(domains)
    if before != len(domains):
        LOG.info("  [%s] %d subdomains already covered by a listed parent removed",
                 region, before - len(domains))
    _warn_drop_rate(region, "cidrs", len(raw_cidrs), len(set(cidrs4)))
    _warn_drop_rate(region, "ipv6 cidrs", len(raw_cidrs6), len(set(cidrs6)))

    return domains, cidrs


def _warn_drop_rate(region: str, kind: str, raw: int, kept: int) -> None:
    if raw == 0:
        return
    dropped = raw - kept
    rate = dropped / raw
    if rate > 0.20:
        LOG.warning(
            "  [%s] %s: kept %d/%d (dropped %.0f%%) — upstream format may have changed",
            region, kind, kept, raw, rate * 100,
        )


def ip_rule(cidr: str) -> str:
    """IP-CIDR / IP-CIDR6 keyword used by Clash, Surge, Shadowrocket and Loon."""
    return "IP-CIDR6" if is_v6(cidr) else "IP-CIDR"


def write_text(path: Path, lines: list[str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path

# ---------------------------------------------------------------------------
# Writers: Clash/Mihomo/Stash provider-friendly outputs
# ---------------------------------------------------------------------------


def clash_payload(domains: list[str], cidrs: list[str], variant: str) -> list[str]:
    if variant == "domain":
        # behavior: domain matches a bare name exactly; "+." is the name and
        # everything under it. Bare until 2.3.0: taobao.com matched, but not
        # www.taobao.com.
        return [f"+.{d}" for d in domains]
    if variant == "ip":
        return cidrs
    return [f"DOMAIN-SUFFIX,{d}" for d in domains] + [f"{ip_rule(c)},{c},no-resolve" for c in cidrs]


def write_clash_text(out_dir: Path, name: str, label: str, policy: str,
                     domains: list[str], cidrs: list[str], generated_at: str,
                     variant: str = "combined") -> Path:
    del policy
    lines = [header(label, "Clash/Mihomo/Stash text", generated_at, variant=variant)]
    lines.extend(clash_payload(domains, cidrs, variant))
    return write_text(out_dir / f"{name}.list", lines)


def write_clash_yaml(out_dir: Path, name: str, label: str, policy: str,
                     domains: list[str], cidrs: list[str], generated_at: str,
                     variant: str = "combined") -> Path:
    del policy
    payload = clash_payload(domains, cidrs, variant)
    lines = [
        f"# RuleNova — {label}",
        f"# Variant: {variant}",
        "# Format: Clash/Mihomo/Stash YAML rule-provider",
        f"# Generated: {generated_at}",
        "payload:",
    ]
    # Plain YAML scalars per Clash/Mihomo provider conventions
    # (https://wiki.metacubex.one/config/rule-providers/). Items contain only
    # safe characters (letters, digits, dots, slashes, commas, hyphens) so
    # quoting would be syntactically valid but visually inconsistent with
    # ecosystem norms and may confuse older parsers.
    lines.extend(f"  - {item}" for item in payload)
    return write_text(out_dir / f"{name}.yaml", lines)

# ---------------------------------------------------------------------------
# Writers: client-specific rule formats
# ---------------------------------------------------------------------------


def write_surge(out_dir: Path, name: str, label: str, policy: str,
                domains: list[str], cidrs: list[str], generated_at: str,
                variant: str = "combined") -> Path:
    """Surge RULE-SET output: no embedded policy column."""
    del policy
    lines = [header(label, "Surge RULE-SET", generated_at, variant=variant)]
    if variant in {"combined", "domain"}:
        lines.extend(f"DOMAIN-SUFFIX,{d}" for d in domains)
    if variant in {"combined", "ip"}:
        lines.extend(f"{ip_rule(c)},{c},no-resolve" for c in cidrs)
    return write_text(out_dir / f"{name}.list", lines)


def write_shadowrocket(out_dir: Path, name: str, label: str, policy: str,
                       domains: list[str], cidrs: list[str], generated_at: str,
                       variant: str = "combined") -> Path:
    lines = [header(label, "Shadowrocket", generated_at, policy=policy, variant=variant)]
    if variant in {"combined", "domain"}:
        lines.extend(f"DOMAIN-SUFFIX,{d},{policy}" for d in domains)
    if variant in {"combined", "ip"}:
        lines.extend(f"{ip_rule(c)},{c},{policy},no-resolve" for c in cidrs)
    return write_text(out_dir / f"{name}.conf", lines)


def write_quanx(out_dir: Path, name: str, label: str, policy: str,
                domains: list[str], cidrs: list[str], generated_at: str,
                variant: str = "combined") -> Path:
    lines = [header(label, "Quantumult X", generated_at, policy=policy, variant=variant)]
    if variant in {"combined", "domain"}:
        lines.extend(f"host-suffix, {d}, {policy}" for d in domains)
    if variant in {"combined", "ip"}:
        lines.extend(f"{'ip6-cidr' if is_v6(c) else 'ip-cidr'}, {c}, {policy}" for c in cidrs)
    return write_text(out_dir / f"{name}.conf", lines)


def write_loon(out_dir: Path, name: str, label: str, policy: str,
               domains: list[str], cidrs: list[str], generated_at: str,
               variant: str = "combined") -> Path:
    lines = [header(label, "Loon", generated_at, policy=policy, variant=variant)]
    if variant in {"combined", "domain"}:
        lines.extend(f"DOMAIN-SUFFIX,{d},{policy}" for d in domains)
    if variant in {"combined", "ip"}:
        lines.extend(f"{ip_rule(c)},{c},{policy},no-resolve" for c in cidrs)
    return write_text(out_dir / f"{name}.list", lines)


def write_singbox(out_dir: Path, name: str, label: str, policy: str,
                  domains: list[str], cidrs: list[str], generated_at: str,
                  variant: str = "combined") -> Path:
    """sing-box source rule-set. Only the keys sing-box knows: it refuses a
    file with any other, and until 2.3.0 a "metadata" key kept every one of
    these from loading. JSON has no comments, so label, time and policy are in
    meta.json only."""
    del label, policy, generated_at
    rule: dict[str, list[str]] = {}
    if variant in {"combined", "domain"} and domains:
        rule["domain_suffix"] = domains
    if variant in {"combined", "ip"} and cidrs:
        rule["ip_cidr"] = cidrs

    data = {"version": 2, "rules": [rule] if rule else []}
    path = out_dir / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


Writer = Callable[[Path, str, str, str, list[str], list[str], str, str], Path]
FORMATS: dict[str, tuple[Writer, ...]] = {
    "clash-mihomo": (write_clash_text, write_clash_yaml),
    "stash": (write_clash_text, write_clash_yaml),
    "surge": (write_surge,),
    "sing-box": (write_singbox,),
    "shadowrocket": (write_shadowrocket,),
    "quantumult-x": (write_quanx,),
    "loon": (write_loon,),
}

# ---------------------------------------------------------------------------
# Output orchestration
# ---------------------------------------------------------------------------


def variant_data(name: str, domains: list[str], cidrs: list[str]) -> list[tuple[str, str, list[str], list[str]]]:
    return [
        (name, "combined", domains, cidrs),
        (f"{name}-domain", "domain", domains, []),
        (f"{name}-ip", "ip", [], cidrs),
    ]


def write_ruleset(out_root: Path, name: str, label: str, policy: str,
                  domains: list[str], cidrs: list[str], generated_at: str,
                  subdir: str = "") -> None:
    for fmt, writers in FORMATS.items():
        fmt_dir = out_root / fmt / subdir if subdir else out_root / fmt
        for file_name, variant, ds, cs in variant_data(name, domains, cidrs):
            for writer in writers:
                path = writer(fmt_dir, file_name, label, policy, ds, cs, generated_at, variant)
                shown_dir = f"{fmt}/{subdir}" if subdir else fmt
                LOG.info("  [%s] %s", shown_dir, path.name)


def write_meta(out_dir: Path, stats: dict[str, dict[str, int]], generated_at: str,
               commits: dict[str, str]) -> None:
    meta = {
        "schema_version": "2.1",
        "project": "rulenova",
        "version": __version__,
        "generated_at": generated_at,
        "policy_names": {
            "china": POLICY_CHINA,
            "global": POLICY_GLOBAL,
            "regions": REGION_POLICY,
            "note": "Short abstract names are intentional. Users map them to DIRECT, PROXY, Auto, or a node group.",
        },
        "tiers": ["combined", "domain", "ip", "regions"],
        "regions": stats,
        "global_regions": list(GLOBAL_REGIONS),
        "formats": sorted(FORMATS.keys()),
        "upstream": {
            kind: {"repository": f"https://github.com/harryheros/{repo}", "branch": branch, "commit": commits[kind]}
            for kind, (repo, branch, _) in UPSTREAMS.items()
        },
    }
    out = out_dir / "meta.json"
    out.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    LOG.info("Wrote %s", out)


def write_checksums(out_dir: Path) -> None:
    lines: list[str] = []
    for path in sorted(out_dir.rglob("*")):
        if path.is_file() and path.name not in {"checksums.txt", "meta.json"}:
            rel = path.relative_to(out_dir).as_posix()
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            lines.append(f"{digest}  {rel}")
    ck_path = out_dir / "checksums.txt"
    ck_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    LOG.info("Wrote %s (%d files)", ck_path, len(lines))


# A region may lose at most this fraction of its domains or CIDRs compared
# with the previously published build before the build is refused.
MAX_SHRINK = 0.5


class ShrinkGuardError(BuildRefusedError):
    """Raised when fetched data collapsed compared with the last build."""


def load_previous_stats(out_root: Path) -> dict[str, dict[str, int]]:
    """The last build's counts; {} when there was none. A last build whose
    meta.json cannot be read is not a first build: comparing with nothing
    would switch the guard off."""
    meta_path = out_root / "meta.json"
    if not out_root.is_dir() or not any(out_root.iterdir()):
        return {}
    try:
        regions = json.loads(meta_path.read_text(encoding="utf-8"))["regions"]
        return {r: {k: int(v) for k, v in regions[r].items()} for r in REGIONS}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ShrinkGuardError(f"the last build's counts cannot be read from {meta_path}: "
                               f"{type(exc).__name__}: {exc}") from exc


def check_shrink(previous: dict[str, dict[str, int]],
                 current: dict[str, dict[str, int]],
                 max_shrink: float = MAX_SHRINK) -> list[str]:
    """Return human-readable problems where a region collapsed.

    v2.1 published whatever came back, so a truncated download of
    ipnova/domainnova shipped rule sets with the IP or domain half missing,
    as long as a handful of entries remained. This gate runs after fetching
    and before anything is written.
    """
    problems = []
    for region in REGIONS:
        prev = previous.get(region) or {}
        cur = current.get(region) or {}
        for kind in ("domains", "cidrs", "cidrs6"):
            before, now = int(prev.get(kind, 0) or 0), int(cur.get(kind, 0) or 0)
            if before > 0 and now < before * (1 - max_shrink):
                problems.append(f"{region} {kind}: {before} -> {now}")
    return problems


def replace_output(new: Path, out_root: Path, old: Path) -> None:
    """Put new in place of out_root; on failure out_root is as before."""
    if out_root.exists():
        out_root.rename(old)
    try:
        new.rename(out_root)
    except OSError:
        if old.exists():
            old.rename(out_root)
        raise
    shutil.rmtree(old, ignore_errors=True)


def build(repo_root: Path, *, keep_output: bool = False,
          allow_shrink: bool = False) -> None:
    out_root = repo_root / "output"
    stage, old = repo_root / "output.new", repo_root / "output.old"
    if old.exists() and not out_root.exists():
        old.rename(out_root)  # a build was cut off between the two renames
    for left_over in (stage, old):
        if left_over.exists():
            shutil.rmtree(left_over)
    generated_at = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    LOG.info("RuleNova %s build — %s", __version__, generated_at)
    LOG.info("Repo root: %s", repo_root)

    try:
        previous = load_previous_stats(out_root)
    except ShrinkGuardError as exc:
        if not allow_shrink:
            raise ShrinkGuardError(f"{exc}. Re-run with --allow-shrink to build without comparing.") from exc
        LOG.warning("%s (continuing: --allow-shrink)", exc)
        previous = {}

    commits = pin_upstreams()
    all_domains: dict[str, list[str]] = {}
    all_cidrs: dict[str, list[str]] = {}
    stats: dict[str, dict[str, int]] = {}

    for region in REGIONS:
        LOG.info("\n── %s (%s) ──", region, REGION_NAMES[region])
        domains, cidrs = fetch_region(region, commits)
        all_domains[region] = domains
        all_cidrs[region] = cidrs
        n6 = sum(1 for c in cidrs if is_v6(c))
        stats[region] = {"domains": len(domains), "cidrs": len(cidrs) - n6, "cidrs6": n6}
        LOG.info("  domains=%d, cidrs=%d, cidrs6=%d", len(domains), len(cidrs) - n6, n6)

    # Publish gate: compare with the last good build before writing anything.
    problems = check_shrink(previous, stats)
    if problems:
        msg = ("upstream data collapsed compared with the last published build "
               f"(> {MAX_SHRINK:.0%} drop): " + "; ".join(problems))
        if not allow_shrink:
            raise ShrinkGuardError(msg + ". Re-run with --allow-shrink if this is intended.")
        LOG.warning("%s (continuing: --allow-shrink)", msg)

    try:
        if keep_output and out_root.exists():
            shutil.copytree(out_root, stage)
        write_output(stage, all_domains, all_cidrs, stats, generated_at, commits)
        errors = validate_output.check_contents(stage, extra_files=keep_output)
        if errors:
            raise BuildRefusedError("the finished files are wrong: " + "; ".join(errors[:10]))
        replace_output(stage, out_root, old)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    LOG.info("\nBuild complete.")


def write_output(out_root: Path, all_domains: dict[str, list[str]], all_cidrs: dict[str, list[str]],
                 stats: dict[str, dict[str, int]], generated_at: str, commits: dict[str, str]) -> None:
    LOG.info("\n── Tier 1: China / Global ──")
    write_ruleset(out_root, "china", "China Mainland", POLICY_CHINA,
                  all_domains["CN"], all_cidrs["CN"], generated_at)

    global_domains = drop_covered(unique_sorted([d for r in GLOBAL_REGIONS for d in all_domains[r]]))
    global_cidrs = sort_cidrs([c for r in GLOBAL_REGIONS for c in all_cidrs[r]])
    g6 = sum(1 for c in global_cidrs if is_v6(c))
    stats["GLOBAL"] = {"domains": len(global_domains), "cidrs": len(global_cidrs) - g6, "cidrs6": g6}
    write_ruleset(out_root, "global", "Global: nearby regions (HK/TW/MO/JP/KR/SG)", POLICY_GLOBAL,
                  global_domains, global_cidrs, generated_at)

    LOG.info("\n── Tier 2: Per-region ──")
    for region in REGIONS:
        write_ruleset(out_root, region.lower(), REGION_NAMES[region], REGION_POLICY[region],
                      all_domains[region], all_cidrs[region], generated_at, subdir="regions")

    write_meta(out_root, stats, generated_at, commits)
    write_checksums(out_root)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build RuleNova rule outputs")
    parser.add_argument("--repo-root", type=Path, default=None)
    parser.add_argument("--keep-output", action="store_true", help="Do not delete output before writing new files")
    parser.add_argument("--allow-shrink", action="store_true",
                        help=f"Publish even if a region lost more than {MAX_SHRINK:.0%} of its entries")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    repo_root = args.repo_root or Path(__file__).resolve().parents[2]
    try:
        build(repo_root.resolve(), keep_output=args.keep_output,
              allow_shrink=args.allow_shrink)
    except BuildRefusedError as exc:
        LOG.error("Build refused, output/ left unchanged: %s", exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

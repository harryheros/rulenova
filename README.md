# RuleNova

> Region-based rule sets built from IPNova and DomainNova data, updated weekly.

[![Version](https://img.shields.io/badge/version-v2.3.1-blue.svg)](https://github.com/harryheros/rulenova/releases)
[![License](https://img.shields.io/badge/license-CC%20BY--NC--SA%204.0-blue.svg)](#license)
[![Weekly update](https://github.com/harryheros/rulenova/actions/workflows/update.yml/badge.svg)](https://github.com/harryheros/rulenova/actions/workflows/update.yml)

[Rule sets](#rule-sets) · [Policy mapping](#policy-mapping) · [URLs](#urls) · [Examples](#examples) · [Changelog](./CHANGELOG.md) · [License](#license)

Region-based routing rule sets for Clash / Mihomo, Stash, Surge, Shadowrocket, Quantumult X, Loon and sing-box: match traffic by the region a domain or IP address belongs to, and send each region to the exit you choose. Updated weekly.

```txt
rules decide what to match
policy groups decide how to route
```

RuleNova never hard-codes `DIRECT` or `PROXY`. Rules use short region policy names, such as `China`, `HK` or `JP`, which you map to any policy group.

## Rule sets

- `regions/{cn,hk,tw,mo,jp,kr,sg}`: one region each, also with `-domain` and `-ip` variants. Policies `China`, `HK`, `TW`, `MO`, `JP`, `KR`, `SG`.
- `china`: CN domains + CN IPv4 / IPv6. Policy `China`.
- `global`: HK, TW, MO, JP, KR and SG combined. Policy `Global`.
- `china-domain`, `global-domain`: domains only. The safest choice, and good for DNS-based setups.
- `china-ip`, `global-ip`: IPv4 + IPv6 CIDRs only.

The per-region sets are the building blocks; `china` and `global` are ready-made combinations of them. `global` covers only the six regions listed, not the whole world. Anything outside the covered regions falls through to your client's final rule (`MATCH` / `FINAL`).

If something is misrouted, disable the `*-ip` rule first and keep `*-domain`.

## Policy mapping

Map each policy to the exit that fits where you are:

```txt
Traffic for the region you are in:    DIRECT
Traffic for another covered region:   a node in or near that region (JP -> Japan node)
Everything else:                      your client's final rule
```

A common case is reaching services back home while abroad: map `China` to a node in or near China, and keep everything else as usual. The rule files stay the same when you travel; only the mapping changes.

**Rule order**: clients use the first rule that matches. A few subdomains belong to a different region than their parent (`asia.ccb.com` is HK, `ccb.com` is CN), so put **`global` before `china`**.

## URLs

```txt
https://raw.githubusercontent.com/harryheros/rulenova/main/output/<client>/<rule set>.<ext>
```

| Client | `<client>` | `<ext>` | Policy in file |
|---|---|---|---|
| Clash / Mihomo | `clash-mihomo` | `.list`, `.yaml` | No |
| Stash | `stash` | `.list`, `.yaml` | No |
| Surge | `surge` | `.list` | No |
| sing-box | `sing-box` | `.json` | No |
| Shadowrocket | `shadowrocket` | `.conf` | Yes |
| Quantumult X | `quantumult-x` | `.conf` | Yes |
| Loon | `loon` | `.list` | Yes |

Where the file has no policy, bind it in your config: `RULE-SET` in Clash / Mihomo and Surge, route rules in sing-box (the `.json` files are source rule-sets). In Quantumult X, `force-policy` overrides the policy in the file.

Example: `https://raw.githubusercontent.com/harryheros/rulenova/main/output/surge/china.list`

## Examples

**Clash / Mihomo**

```yaml
rule-providers:
  rulenova-global:
    type: http
    behavior: classical
    format: text
    url: https://raw.githubusercontent.com/harryheros/rulenova/main/output/clash-mihomo/global.list
    path: ./ruleset/rulenova/global.list
    interval: 86400
  rulenova-china:
    type: http
    behavior: classical
    format: text
    url: https://raw.githubusercontent.com/harryheros/rulenova/main/output/clash-mihomo/china.list
    path: ./ruleset/rulenova/china.list
    interval: 86400

rules:
  - RULE-SET,rulenova-global,Global
  - RULE-SET,rulenova-china,China
```

For the split variants use `behavior: domain` (`*-domain.list`, where `+.example.com` is the domain and everything under it) and `behavior: ipcidr` (`*-ip.list`, add `no-resolve` to the rule).

**Surge**

```txt
RULE-SET,https://raw.githubusercontent.com/harryheros/rulenova/main/output/surge/global.list,Global
RULE-SET,https://raw.githubusercontent.com/harryheros/rulenova/main/output/surge/china.list,China
```

**Quantumult X**

```txt
filter_remote=https://raw.githubusercontent.com/harryheros/rulenova/main/output/quantumult-x/global.conf, tag=RuleNova Global, enabled=true
filter_remote=https://raw.githubusercontent.com/harryheros/rulenova/main/output/quantumult-x/china.conf, tag=RuleNova China, enabled=true
```

**sing-box**

```json
{
  "route": {
    "rule_set": [
      { "type": "remote", "tag": "rulenova-china", "format": "source",
        "url": "https://raw.githubusercontent.com/harryheros/rulenova/main/output/sing-box/china.json" }
    ],
    "rules": [ { "rule_set": "rulenova-china", "outbound": "China" } ]
  }
}
```

The files need sing-box 1.10 or later. `China` here is the tag of an outbound you define, such as a `selector`, like the policy groups in the other clients.

## Extras

- **Icons**: 69 original policy-group icons in a glossy, bold-outlined style, on a glass tile or transparent — [`icons/`](icons/README.md).
- **Quantumult X tools**: GeoCheck (node location check) and RuleNova Parser (rule and module conversion) — [`extras/`](extras/README.md).

<img src="icons/preview-solid.png" alt="RuleNova icons" width="600">

## Updates and data

- Every Monday 06:00 UTC, after IPNova and DomainNova finish their weekly update.
- If a download fails, or any region loses more than half of its domains or CIDRs, the build is refused and the previous rules stay online.
- Every file is read back before it is published: all clients must get the same domains and CIDRs, in lines they can read. `output/meta.json` names the IPNova and DomainNova commits a build was made from.
- Domain and IP data from [IPNova](https://github.com/harryheros/ipnova) and [DomainNova](https://github.com/harryheros/domainnova), based on public registry and routing data.
- Rules reflect registration and routing data, not real-time traffic or exact service ownership.

Development: `python3 sources/scripts/build_rules.py --repo-root .`, then `validate_output.py`; tests are in `sources/scripts/`. Release history: [CHANGELOG.md](./CHANGELOG.md).

## License

[CC BY-NC-SA 4.0](https://creativecommons.org/licenses/by-nc-sa/4.0/): free for non-commercial use with attribution. For what counts as commercial use and how to get permission, see [COMMERCIAL_LICENSE.md](./COMMERCIAL_LICENSE.md).

Data powered by [IPNova](https://github.com/harryheros/ipnova) and [DomainNova](https://github.com/harryheros/domainnova).

Part of the [Nova family](https://github.com/harryheros).

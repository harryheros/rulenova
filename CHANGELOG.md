# RuleNova Changelog

Releases, newest first. The weekly rule updates are the
`chore(output)` commits.

## 2.3.1 (2026-12-26)

- **sing-box can load the files**: they carried a `metadata` key, and sing-box refuses a rule-set with a key it does not know, so none of the 27 files ever loaded. The key is gone; its contents are in `output/meta.json`.
- **Clash / Mihomo and Stash `*-domain` files match subdomains**: with `behavior: domain` a bare name matches only itself, so `taobao.com` was matched and `www.taobao.com` was not. Each name is now written `+.taobao.com`. The combined files (`behavior: classical`) were right all along.
- **Every file is read back before it is published**, by the grammar of its client: the same domains and CIDRs for every client, the right policy names, `china` equal to `regions/cn` and `global` to its six regions, the counts of `meta.json`, and a checksum for every file. Before, a rule missing from one file, or a file missing from `checksums.txt`, went unnoticed.
- **A build replaces `output/` whole or not at all**: it used to delete the old files first, so a full disk or an error left neither the old rules nor the new ones.
- **A failed download stops the build**. It counted as an empty list, which only the comparison with the last build could catch, and `allow_shrink` turns that off. The same goes for a last build whose `meta.json` cannot be read: it is no longer taken for a first build.
- **Pinned sources**: a build reads all its files from one commit of IPNova and DomainNova, recorded in `output/meta.json` (`upstream`). Branch URLs can lag a few minutes, file by file.
- The Surge, Shadowrocket, Quantumult X and Loon files, all URLs and all policy names are unchanged.
- New test: `sources/scripts/test_outputs.py`.

Documentation and icons since 2.3.0:

- Documentation: README now describes RuleNova as region-based routing, with the per-region sets as the main building blocks and `china` / `global` as combinations.
- Documentation: commercial licensing terms reworded as an explanation of "NonCommercial" in CC BY-NC-SA 4.0, not extra terms on top of it.
- Documentation: the Quantumult X parser describes `server_remote` resources by their Quantumult X name.
- Documentation: the sing-box example routes to an outbound named `China`, like the policy names in the other examples, instead of `direct`.
- Documentation: the changelog moved from the README to this file.
- Documentation: the README ends with the Nova family line, like the other projects.
- Documentation: the README opens with a navigation row, and the rule-set table became a list (the client table keeps only short cells).
- Icons: a new set of 69 icons in a glossy style with bold outlines, drawn to stay clear at small sizes, replaces the 16 icons of 2.3.0, each on a semi-transparent glass tile (`solid/`) and without background (`transparent/`). The old names (`blue-compass`, `amber-sun` and the others) are gone from `main`; URLs pinned to `@v2.3.0` keep serving them. See [icons/README.md](icons/README.md) for the names.
- Icons: the checks also refuse PNG metadata (image editors store the creation time and edit history in it) and corners that are not transparent, and compare the icon count stated in both READMEs with the real one.

## 2.3.0 (2026-11-16)

- First public release.
- IPv6 in every IP rule set, using each client's native IPv6 rule type.
- Version number recorded in `output/meta.json`.

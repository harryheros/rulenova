# RuleNova Changelog

Releases, newest first. The weekly rule updates are the
`chore(output)` commits.

## Unreleased

- Documentation: README now describes RuleNova as region-based routing, with the per-region sets as the main building blocks and `china` / `global` as combinations.
- Documentation: commercial licensing terms reworded as an explanation of "NonCommercial" in CC BY-NC-SA 4.0, not extra terms on top of it.
- Documentation: the Quantumult X parser describes `server_remote` resources by their Quantumult X name.
- Documentation: the sing-box example routes to an outbound named `China`, like the policy names in the other examples, instead of `direct`.
- Documentation: the changelog moved from the README to this file.
- Documentation: the README ends with the Nova toolkit line, like the other projects.
- Documentation: the README opens with a navigation row, and the rule-set table became a list (the client table keeps only short cells).
- Icons: a new set of 69 icons in a glossy style with bold outlines, drawn to stay clear at small sizes, replaces the 16 icons of 2.3.0, each on a semi-transparent glass tile (`solid/`) and without background (`transparent/`). The old names (`blue-compass`, `amber-sun` and the others) are gone from `main`; URLs pinned to `@v2.3.0` keep serving them. See [icons/README.md](icons/README.md) for the names.
- Icons: the checks also refuse PNG metadata (image editors store the creation time and edit history in it) and corners that are not transparent, and compare the icon count stated in both READMEs with the real one.
- No change to rule files, their URLs or policy names.

## 2.3.0 (2026-11-16)

- First public release.
- IPv6 in every IP rule set, using each client's native IPv6 rule type.
- Version number recorded in `output/meta.json`.

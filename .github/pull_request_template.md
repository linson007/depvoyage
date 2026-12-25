## Change and verification

Describe the user-visible change and the checks you ran.

## Documentation

- [ ] For major changes, add an entry to `CHANGELOG.md` with links to the updated guides and any migration steps.
- [ ] Update the README and relevant architecture or operations guides when behavior changes.
- [ ] Verify the [site build](https://github.com/linson007/depvoyage/blob/main/CONTRIBUTING.md#publish-documentation) or explain why documentation is unaffected.

- [ ] Check the homepage, generated reference and dashboard demo. For internal changes without guide edits, include the reason in a `Docs-impact:` commit trailer and retain it when squashing.
- [ ] Verify private and public dashboard changes at desktop and phone widths. Review any new local-only exclusions.

## Release

- [ ] Run `python3 scripts/release.py --next` before committing and check the package and Helm app versions.
- [ ] Confirm the commit is suitable for a public PyPI release when it reaches main.

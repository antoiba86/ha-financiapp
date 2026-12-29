# Source of this skill

Copied from `antoiba86/ha-home-keeper-games`, which copied `skills/ux-review/` from
https://github.com/crowecawcaw/ux-skills at commit `b772a0945bbe1918ccf919ea95a50ce5216f5f53`.

## How to use the skill in this repository

- **The running app.** Run `python dev.py` and open `http://127.0.0.1:8099`. Use invented data only.
- **The style inventory.** Use `tools/style-inventory.mjs`. This app is plain HTML with no shadow
  roots, so the Home Assistant variant is not needed. The tool needs Node and `playwright-core`.
  Install them outside this repository.
- **The brief.** The persona manages the money of a household and mostly uses the Home Assistant
  phone app. The surface type is `dashboard` or `list`. The tone words are calm, clear, functional.
- **Widths.** Review 320, 390 and 1200 px, in light and dark mode.
- **Subagents.** Ask the user before you start any.

## License

The upstream repository has no license file. The MIT license of this repository does not cover this
directory.

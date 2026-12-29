# Home Finance

A personal finance app for Home Assistant. It runs on your own Home Assistant, and your data stays there.

**Status:** early development. You can add accounts and test file uploads and downloads. The import of
bank extracts comes next.

## Install

You need Home Assistant OS on `amd64` or `aarch64`.

1. In Home Assistant, go to **Settings → Apps → App store**.
2. Open the menu, select **Repositories** and add `https://github.com/antoiba86/ha-financiapp`.
3. Install **Home Finance**, start it and turn on **Show in sidebar**.

The interface is in Spanish. More detail is in [DOCS.md](home_finance/DOCS.md).

## Develop

You need Python 3.14.

```shell
python3.14 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python dev.py    # http://127.0.0.1:8099
bash ci/check.sh           # lint, types and tests
bash ci/test-image.sh      # image test, needs Docker
```

Never add real bank data to this repository. Test data is invented.

## License

[MIT](LICENSE), except `.claude/skills/ux-review/`, which is third-party work. See its
[SOURCE.md](.claude/skills/ux-review/SOURCE.md).

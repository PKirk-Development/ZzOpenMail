# Contributing to ZzMail

Thanks for wanting to help. ZzMail is intentionally small, so a good change is easy to read and easy to review.

## Getting started

1. Fork the repository and clone your fork.
2. Create a virtual environment and install the dependencies:

   ```bash
   python -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. Make your change on a branch and open a pull request describing what it does and why.

## Ground rules

- **Never test against a mailbox you care about.** Use a throwaway Gmail account and a separate test repository. The script changes labels, archives mail, and commits `state.json`.
- **Never commit secrets or personal data.** That includes tokens, client secrets, and real `state.json` contents.
- Keep the script dependency light. Think twice before adding a package.
- Keep behavior safe by default: no sending mail, no permanent deletion, no broader OAuth scopes without a strong reason and a README update.
- Add or update tests for any behavior change, and run them before opening a pull request: `python -m unittest discover -s tests -t . -v`.
- Update the README when behavior or setup changes.

## Good first ideas

- Catch friendships that span runs (you write on Monday, they reply on Thursday) by checking the other direction for each new address instead of only the recent window.
- Grow the test suite. `tests/fake_gmail.py` is a minimal fake, so extending it (for example to honor date filters in queries) unlocks more tests.
- Make labels and the receipt pattern configurable from a file instead of constants.
- Support more than five accounts in the workflow without editing the `env` block.
- Skip the `state.json` commit when nothing changed.

## License

By contributing you agree that your contribution is released into the public domain under the project's [Unlicense](LICENSE).

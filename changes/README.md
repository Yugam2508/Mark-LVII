# What changed, one small file per pull request

Add one file here, named after your change (`phone-widgets.md`), with a bullet for each thing the owner will notice:

    - Home Screen widgets show what's next and your own choice of eight buttons
    - The phone app uses less battery

Write it for the person using Jarvis, not for a programmer. A change nobody will notice needs no file.

Don't touch `MARK_NUMBER`, `DATE` or `CHANGELOG` in `core/edition.py`. When the pull request is merged,
`.github/workflows/mark.yml` gives the file the next Mark, moves its text to the top of the changelog and
deletes the file (`python -m core.changes`). That way two pull requests never fight over the same lines.

# Releasing

There are three kinds of version. Only the last is made by hand.

| What | When | By |
|---|---|---|
| A **Mark** (one per change, `core/edition.py`) | after every merge that brings a `changes/` file | `.github/workflows/mark.yml` |
| A **phone build** (`android-<number>`), which the app installs by itself | after every merge that touches `android/` | `.github/workflows/android.yml` |
| A **full release** (`mark-<number>`): notes, phone app, installers, checksums | when things have settled | `.github/workflows/release.yml` |

PCs and the hub update from `main`, not from a full release. A release is a marked point to install from or go back to.

## Making a full release

1. Merge or park the open pull requests. `Python checks` must be green on `main`, and the Mark and phone builds finished.
2. Run **Installer check** and **Raspberry Pi hub** by hand on `main` (Actions, Run workflow). They install Jarvis for real.
3. Rewrite `docs/RELEASE_NOTES.md`: what's new since the last full release, what to do when updating, what hasn't been tried.
4. Actions, **Release**, Run workflow. It stops if a change has no Mark yet or the newest phone build is older than the code.
5. Open the release and download the phone app once.

`CHANGELOG.md` and `docs/WHAT_TO_SAY.md` are written from the code after each merge, never by hand.

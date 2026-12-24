# What is planned, and what is known to be missing

What is finished is in [CHANGELOG.md](../CHANGELOG.md); what still needs a try on real devices is in [UNTESTED.md](UNTESTED.md).

## Next

- **Built-in AC codes.** Until the brand is known, the AC's codes are pasted in once (HOME.md, "Adding the AC's codes").
- **The Raspberry Pi hub on real hardware.** The software is ready and tested in emulation (HUB.md).
- **Room nodes:** a small always-on microphone and speaker per room (HUB.md, "Hardware").
- **More apps on the phone** that Jarvis can work by himself.

## Known issues

- PyQt6 6.12 would not load on the G14 ("DLL load failed while importing QtWidgets:
  The specified procedure could not be found"), even with the latest Visual C++
  runtime and MiKTeX's Qt removed from PATH. 6.9 works; requirements are pinned
  below 6.10. Worth retrying newer versions later.
- The gaps nobody has tried yet are listed at the end of [MORE_TO_TRY.md](MORE_TO_TRY.md).

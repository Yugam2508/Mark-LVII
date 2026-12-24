# Privacy policy — JARVIS (personal fork of Mark LVII)

This is a personal assistant that runs on its owner's own computers. It has one
user: the owner. There is no JARVIS server, no account system, no analytics and no
advertising.

## What it accesses

When the owner connects Google, the app can read and act on that account's:

- **Gmail** — to list, read, draft, send and reply to email and mark it read
  (scope `gmail.modify`; it cannot permanently delete mail).
- **Google Calendar** — to list, search, create and delete events (`calendar.events`).
- **Google Tasks** — to manage the to-do list (`tasks`).
- **Google Drive** — to find and read the owner's files (`drive.readonly`), and to
  create Google Docs and add to the Docs it created itself (`drive.file`). It cannot
  change or delete files it did not create. With the same permission it keeps a
  "JARVIS Money" spreadsheet it creates itself (Google Sheets).

It does this when the owner asks, and — if the owner leaves "proactive alerts"
switched on — it also checks every few minutes for new important email, upcoming
events and to-dos that are due, so it can tell the owner about them. Sending an
email or deleting an event always needs a confirmation the owner presses on screen.

## Where the data goes

- Google sign-in tokens are stored only on the owner's computers, in
  `config/token_google.json`. Deleting that file, or removing access at
  <https://myaccount.google.com/permissions>, signs the app out.
- To answer a request, the relevant text (for example an email being read out, or
  an email it is suggesting a reply to) is sent to the AI model the owner has
  chosen — Google Gemini by default, or Anthropic's Claude (through the owner's own
  Claude account or API key) if configured — under that provider's own terms.
- When the owner asks for notes of a lecture or meeting, the sound is recorded to a file on that computer only and turned
  into text there, with a red bar on screen the whole time. The file is never synced or backed up, and is deleted once
  the notes are made unless the owner keeps it. The text is sent to the AI model above to write the notes, and stays in
  the owner's knowledge folder. On a computer without a speech model of its own, the live voice hears the room instead.
- If the owner sets up phone alerts, short notifications (for example "Email from
  Sarah: Project meeting?") and the replies to phone commands pass through the ntfy
  server the owner chose (ntfy.sh by default, or their own), on private topics.
- Files sent between the owner's phone and PC go straight over their own link (home Wi-Fi or Tailscale), through no
  other server. A file waiting on the phone is kept in the app's private storage and deleted once the PC has it.
- What the owner tells it about their life (the life profile) is kept in files in the
  owner's own OneDrive knowledge folder and in Jarvis's memory on their computers.
- What it knows about other people (promises, birthdays, gift ideas, loans, who to keep in touch with) is in
  Jarvis's memory once the sync has a passphrase and every computer in use has been updated, and travels only
  encrypted. Until then it is in files in that OneDrive folder and in no sync. The phone app keeps a copy in its
  private storage, with what was last said about these people; a locked phone gives none of it out.
  Notes of meetings stay in the knowledge folder. "Forget everything about ..." covers all of these.
- Jarvis's long-term memory (`memory/long_term.json`) and the word-for-word
  conversation log (`memory/conversations/`) stay on the owner's computers. Facts it
  learns from conversations by itself are marked as such and can be listed and
  forgotten by voice; "forget X" also removes X from the conversation log and stops
  it being learned again. Memory search runs locally (no text is sent to a search or
  embedding service; Ollama, if used, runs on the same computer).
- Marked practice papers, with their questions, the owner's answers and the mark scheme, are kept in
  `config/practice_papers/` on that computer only. They are in no sync and no backup, and can be deleted by asking.
- The text of files in the folders the owner chose to search is indexed in `config/documents.db` on that
  computer only. It is not synced or backed up. The passages that answer a question go to the AI model in
  use, like any other request; with a model on the owner's own computer they go nowhere.
- If the owner turns on device sync, memory travels between their computers through
  a folder or git repository they choose. With a sync passphrase, everything shared
  (memory, small memory files, conversation handoffs, settings and keys) is encrypted
  with it before it leaves the computer. Without a passphrase, memory and settings are
  copied in plain text, and a public repository is refused.
- Nothing is sold, shared with anyone else, or used for advertising.
- Google user data is used only to provide these features to the owner, in line
  with the [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy),
  including its Limited Use requirements.

## Contact

Open an issue on this repository: <https://github.com/Yugam2508/Mark-LVII/issues>

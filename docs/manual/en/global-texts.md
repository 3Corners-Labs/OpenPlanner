# Texts of the platform

The superuser can change every text of OpenPlanner for the whole platform, in every language,
and can add a translation with a `.po` file. You open the screen with **Platform → Advanced
settings → Texts**.

The order in which a text is chosen is:

1. a group's own text, set in [the group's message texts](group-settings.md);
2. the organisation's own text, set in [the organisation's texts](organisation-texts.md);
3. the platform's text, set on this screen;
4. the text shipped with OpenPlanner.

A text that you change here applies to every organisation that has no text of its own for it.

## The languages

The first page lists the languages with how many texts each has. A text counts as translated when
the language has a text for it, shipped or set here. Dutch is the source: every other language
is held to the Dutch texts.

## Changing a text

Open a language, choose a section (the first words of the keys, for example `booked` or
`admin.settings`) or search for a word in a key or a text. The texts are shown 25 to a page.
Change a text and choose **Save**; the change applies within about five seconds to new pages
and messages. Emails that were already sent do not change. Empty a field, or put the shipped
text back in it, to get the shipped text back. Save your changes before you go to the next page.

Below each field you see whether the text is the platform's own, which placeholders it uses and,
for a language other than Dutch, the Dutch text. A text must use **exactly** the placeholders of
the Dutch text, such as `{date}`: OpenPlanner fills them in, and a page cannot work without
them. A text has at most 2000 characters, and has a line break only where the Dutch text has one.
Texts are plain text: markup such as `<b>` is shown as written, not run.

Other texts than those of participants can be changed too, such as the buttons and the screens
of this portal. A change there applies to everybody who reads that language.

## Translating with a .po file

Choose **Download .po file** for a language. The file holds every text of the platform with the
text in effect as the translation and the Dutch text as a comment above it, so a translator can
work in Poedit or Weblate. Upload the translated file with **Upload and save**.

- Only translated lines are taken over. A line without a translation, and a key that the file
  leaves out, stays as it is.
- A text equal to the shipped text is not stored as a text of its own: it removes the platform
  text of that key, if there was one.
- One line that is not allowed (an unknown key, an empty text, a text that is too long or one
  that uses other placeholders) refuses the whole file: nothing is saved, and the message names
  the key.
- Downloading the file and uploading it again changes nothing.
- The largest file is a setting of the platform (**Advanced settings → Values**).

A change needs a recent sign-in. Every change is in the audit log with the language and the
names of the changed texts, not the texts themselves. Do not put personal data in a text: all
participants see the same text.

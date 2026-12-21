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

## Adding a language

Below the list you add a language. Enter its **language code** (the code a browser sends, such as
`de`, `fr` or `pt-br`) and, if you like, its **name in that language** as visitors should see it in
the language choice (`Deutsch`); left empty it takes the name from the language data of the
platform. OpenPlanner refuses a code it has no data for (month names, weekdays, dates).

A new language is **off**. It has no shipped texts, so write or import them first (the sections
below work for every language), then choose **Switch on**: from then on the language appears in
the language choice of the participant pages and the portal, in the organisations' text screens
and as the default language of an organisation. Everything not translated yet shows the Dutch
text, never a key. **Switch off** takes it away again and keeps the texts. A language that is off
can be deleted with its platform texts (organisation texts in that language stay stored and are
not shown). A language that an organisation uses as its default can be neither switched off nor
deleted until that organisation chooses another. Dutch and English are always on and cannot be
changed here.

How many languages may be added is a setting of the platform (**Advanced settings → Values**).
The widget's own language attribute and the language of the contact details fields stay Dutch or
English, and fall back to them for any other language.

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

## In the configuration document

The languages you added and the platform's texts are part of the configuration document
(**Advanced settings → Configuration package**), under `platform`: `languages` lists each language
with its code, its name in itself and whether it is on, and `texts` holds the texts per language
and key. The same rules as on this screen apply: a text keeps the placeholders of the Dutch text,
a language needs a code the platform has data for, and a language that an organisation has as
its default cannot be switched off or removed. A language is removed only once it is switched off, so switch it off in one document and remove
it in the next. A document can add a language and its texts at
once. Removing a language from a document in *replace* mode deletes its texts too, so read the
plan before you apply it. Only the superuser can change this part, with a recent sign-in, and an
organisation's own document never holds it.

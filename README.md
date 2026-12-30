# Chaptarr.bundle

A Plex metadata agent for audiobooks that gets everything from your own
[Chaptarr](https://github.com/Chaptarr/chaptarr).

Books are matched on the path of the file. Chaptarr already knows which book
each file is, so there is no guessing by title.

This isn't an official Chaptarr plugin.

![A book in Plex, with its details from Chaptarr](images/book.jpg)

## Before you start

- This is a legacy Plex agent. Plex has said that it will remove those, and its
  replacement doesn't support music libraries yet. Audiobooks have to be in a
  music library, so there is no other way to do this for now.
- Plex and Chaptarr both need to see the same files. The folder can have a
  different name in each.
- Plex needs to be able to reach Chaptarr directly, and not through a login page.

## Installing

1. Download `Chaptarr.bundle.zip` from the
   [releases](https://github.com/Rycochet/Chaptarr.bundle/releases), and extract the
   `Chaptarr.bundle` folder in it to the `Plug-ins` folder in
   [Plex's data folder](https://support.plex.tv/articles/202915258-where-is-the-plex-media-server-data-directory-located/).
2. In Plex, go to **Settings > Library** and turn on **Show legacy agents during
   library setup**.

   ![The setting to show legacy agents in Plex](images/legacy-agents.png)

3. Restart Plex.
4. Create a music library, or edit the one you have, and choose **Chaptarr** as
   the agent under **Advanced**.
5. Fill in the settings below.

**Use a new library if another agent has matched the old one.** Changing the
agent isn't enough: Plex keeps refreshing those items with the agent that first
matched them. Deleting a library doesn't touch the files, but Plex loses its
playlists, collections, listening progress and sharing.

## Settings

![The settings of the agent in Plex](images/settings.jpg)

| Setting | What it does |
|---|---|
| Chaptarr URL | Like `http://chaptarr:8789`. Add the URL base if you use one. |
| Chaptarr API key | From Settings > General in Chaptarr. Plex hides it on screen, but stores it as plain text in the agent's settings file. |
| Audiobooks folder in Plex / in Chaptarr | Only needed if the paths differ, like `/data/audiobooks` in Plex and `/audiobooks` in Chaptarr. Fill in both or neither, using plain ASCII characters. |
| Simplify book titles | Leaves out the subtitle, series part and "(Un)abridged". |
| Sort authors by last name | |
| Add the author as a Mood tag | |
| Keep existing genres | Only adds genres to items that have none. |
| Most genres to add | |
| Log every match and update | |

### Plex's own library settings

These are also under **Advanced**, but belong to Plex, so the agent can't change
their defaults:

- **Store track progress**: turn this on, or Plex won't remember where you
  stopped in a book.
- **Include related content from shared libraries**: turn this off, unless you
  want other people's libraries mixed in with your audiobooks.

## Where things end up

| Chaptarr | Plex |
|---|---|
| Author | Artist |
| Book | Album |
| Narrators | Styles |
| Series | Moods like `Series: Name`. The main one is also in the sort title |
| Publisher | Record label |

Series don't become collections, as Plex ignores those from an agent in a music
library.

Narrators are left out when Chaptarr knows several for a book, but not which one
your copy has.

## Files that Chaptarr doesn't know

These are left unmatched, so Plex shows what is in the tags of the file. Map them
in Chaptarr, then refresh them in Plex.

**Fix Match** in Plex also searches the audiobooks in Chaptarr by title. A match
that you pick by hand is kept, even if Chaptarr has the file as another book.

If you correct a file in Chaptarr that was matched as another book, then a refresh in Plex
is normally enough. If both books end up with the same details, use **Fix Match** on the
wrong one and pick the first result.

## Problems

Look in `com.plexapp.agents.chaptarr.log`, in the `PMS Plugin Logs` folder of
Plex's logs. It says if Chaptarr can't be reached, and lists files it doesn't know.

Take the API key out before sharing that log. Plex itself writes it there when
the settings are saved, and the agent can't prevent that.

## Tests

`python tests/test_chaptarr_client.py`, with Python 2.7 or 3.

## Contributing

Pull requests are welcome. They need to pass the build and tests, and be up to date
with `master`.

Everything that is merged to `master` is released automatically, with the last number of
the version going up by one. The first two numbers come from `Contents/Info.plist`. This
stays below version 1 until Chaptarr has reached it, but the versions are otherwise
separate.

## Licence

[GPL-3.0](LICENSE). The layout of the tags follows
[Audnexus.bundle](https://github.com/laxamentumtech/Audnexus.bundle).

# coding: utf-8
"""
Chaptarr agent: gets audiobook metadata for Plex from Chaptarr.

The match is made on the path of the file, as Chaptarr already knows which book
that is. See chaptarr_client.py for what can't be used in this Python.
"""
import time
import urllib

from chaptarr_client import (
    ChaptarrClient, ChaptarrError, book_sort_title, book_title, to_text)

VERSION = '0.9.1000'
NAME = 'Chaptarr'
LANGUAGES = [
    Locale.Language.English, Locale.Language.NoLanguage,
    'da', 'de', 'es', 'fr', 'it', 'ja', 'nl', 'no', 'pl', 'pt', 'sv',
]

# Stored IDs start with what they are for. Chaptarr numbers authors and books
# separately, but Plex treats items with the same ID as one, whatever they are.
AUTHOR = 'a'
BOOK = 'b'
# Then comes how the match was made. A match by path is checked again on every
# refresh, but one that was picked by hand has to stay as it is.
BY_PATH = 'p'
BY_HAND = 'm'

STATE = {'client': None, 'settings': None}
STATE_LOCK = Thread.Lock()

# Seconds between updates. After each one Plex asks itself for the new picture,
# and it stops answering when too many of those wait for each other.
UPDATE_GAP = 0.3
UPDATES = {'next': 0}
UPDATES_LOCK = Thread.Lock()


def Start():
    write_log('info', 'Chaptarr agent v' + VERSION)
    HTTP.CacheTime = 0
    Thread.Create(check_settings)


def ValidatePrefs():
    # Loading the files takes too long to keep the settings page waiting
    Thread.Create(check_settings)


def check_settings():
    """
        Loads the list of files, so mistakes in the settings show up in the
        log straight away, and the first match doesn't have to wait.
    """
    try:
        get_client().get_index(0)
    except ChaptarrError as error:
        write_log('error', error.message)


# Connecting to Chaptarr

def write_log(level, message):
    message = to_text(message).encode('utf-8')
    if level == 'error':
        Log.Error('%s', message)
    elif level == 'info':
        Log.Info('%s', message)
    elif Prefs['debug_logging']:
        Log.Debug('%s', message)


def base_url():
    url = (Prefs['chaptarr_url'] or '').strip().rstrip('/')
    if url and '://' not in url:
        url = 'http://' + url
    return url


def request(path):
    """
        Gets something from Chaptarr. The key is only ever sent as a header, so
        it doesn't end up in a log or in Plex's database as part of a URL.
    """
    url = base_url()
    key = (Prefs['chaptarr_api_key'] or '').strip()
    if not url or not key:
        raise ChaptarrError("Chaptarr's URL and API key aren't both filled in")
    try:
        # Following a redirect could send the key to somewhere else
        return HTTP.Request(
            url + path, headers={'X-Api-Key': key}, cacheTime=0, timeout=60,
            immediate=True, follow_redirects=False).content
    except Ex.HTTPError as error:
        if error.code == 401:
            raise ChaptarrError('Chaptarr refused the API key', 401)
        raise ChaptarrError(
            'Chaptarr answered with error %s for %s' % (error.code, path),
            error.code)
    except Ex.RedirectError:
        raise ChaptarrError(
            'The Chaptarr URL redirects to somewhere else. Use the address '
            "that goes straight to Chaptarr, and not through a login page")
    except Exception as error:
        raise ChaptarrError("Couldn't reach Chaptarr: %s" % error)


def get_client():
    """
        Gets the shared client, or a new one if the settings have changed.
    """
    settings = (
        base_url(), Prefs['chaptarr_api_key'],
        Prefs['plex_path'], Prefs['chaptarr_path'])
    STATE_LOCK.acquire()
    try:
        if STATE['client'] is None or STATE['settings'] != settings:
            STATE['client'] = ChaptarrClient(
                fetch=request,
                quote=quote,
                clock=time.time,
                lock=Thread.Lock(),
                log=write_log,
                plex_prefix=settings[2],
                chaptarr_prefix=settings[3])
            STATE['settings'] = settings
        return STATE['client']
    finally:
        STATE_LOCK.release()


def quote(text):
    return urllib.quote(to_text(text).encode('utf-8'), safe='')


# Shared by both agents

def media_paths(media):
    """
        Gets the paths of all files of an artist or album.
    """
    paths = []
    try:
        paths = [part.file for part in media.all_parts()]
    except AttributeError:
        pass
    try:
        if not paths and media.filename:
            paths = [urllib.unquote(str(media.filename))]
    except AttributeError:
        pass
    return [path for path in paths if path]


def split_id(value, kind):
    """
        Splits a stored ID into how it was matched and Chaptarr's own ID.
    """
    try:
        if value[:1] == kind:
            return value[1:2], int(value[2:])
    except ValueError:
        pass
    return '', None


def genre_limit():
    try:
        return int(Prefs['genre_limit'])
    except (TypeError, ValueError):
        return 0


def set_genres(metadata, genres):
    if not genres or (Prefs['keep_existing_genres'] and len(metadata.genres)):
        return
    metadata.genres.clear()
    for genre in genres:
        metadata.genres.add(genre)


def wait_for_turn():
    """
        Spreads out the updates, as Chaptarr can answer faster than Plex can
        handle the results.
    """
    UPDATES_LOCK.acquire()
    try:
        now = time.time()
        # Never wait long, even if the clock has been changed
        turn = min(max(now, UPDATES['next']), now + 10)
        UPDATES['next'] = turn + UPDATE_GAP
    finally:
        UPDATES_LOCK.release()
    if turn > now:
        Thread.Sleep(turn - now)


def set_poster(metadata, path):
    """
        Sets the poster. Chaptarr changes the end of the path when the picture
        changes, so it only has to be fetched when that isn't known yet.
    """
    if not path:
        return
    name = base_url() + path
    if name not in metadata.posters:
        try:
            metadata.posters[name] = Proxy.Media(request(path), sort_order=1)
        except ChaptarrError as error:
            write_log('error', 'No picture: ' + error.message)
            return
    metadata.posters.validate_keys([name])


class ChaptarrArtist(Agent.Artist):
    name = NAME
    languages = LANGUAGES
    primary_provider = True
    accepts_from = ['com.plexapp.agents.localmedia']

    def search(self, results, media, lang, manual):
        try:
            self.find(results, media, lang, manual)
        except ChaptarrError as error:
            write_log('error', error.message)

    def find(self, results, media, lang, manual):
        client = get_client()
        name = media.artist or media.title or ''
        found = client.find_author(media_paths(media), name)
        if found:
            details = client.author_details(found)
            write_log('debug', 'Author %d: %s' % (found, details['name']))
            results.Append(MetadataSearchResult(
                id=AUTHOR + BY_PATH + str(found), name=details['name'], lang=lang,
                score=100))
        elif not manual:
            write_log('info', 'Not in Chaptarr: ' + to_text(name))
        if manual and name:
            score = 90
            for author in client.search_authors(name):
                if author['id'] != found:
                    results.Append(MetadataSearchResult(
                        id=AUTHOR + BY_HAND + str(author['id']),
                        name=author['name'], lang=lang, score=score))
                    score = max(score - 5, 5)

    def update(self, metadata, media, lang, force):
        wait_for_turn()
        try:
            client = get_client()
            matched, author_id = split_id(metadata.id, AUTHOR)
            if matched != BY_HAND:
                author_id = client.find_author(
                    media_paths(media), media.title) or author_id
            if not author_id:
                return
            details = client.author_details(author_id, genre_limit())
        except ChaptarrError as error:
            # Nothing has been changed yet, so what Plex has stays as it is
            write_log('error', 'Author not updated: ' + error.message)
            return

        if details['name']:
            metadata.title = details['name']
            if Prefs['sort_author_by_last_name']:
                metadata.title_sort = details['sort_name']
            else:
                metadata.title_sort = details['name']
        if details['summary']:
            metadata.summary = details['summary']
        set_genres(metadata, details['genres'])
        set_poster(metadata, details['cover'])
        write_log('debug', 'Updated author: ' + details['name'])


class ChaptarrAlbum(Agent.Album):
    name = NAME
    languages = LANGUAGES
    primary_provider = True
    accepts_from = ['com.plexapp.agents.localmedia']

    def search(self, results, media, lang, manual):
        try:
            self.find(results, media, lang, manual)
        except ChaptarrError as error:
            write_log('error', error.message)

    def find(self, results, media, lang, manual):
        client = get_client()
        # The name is what was typed into the search box
        name = (manual and media.name) or media.album or media.title or ''
        paths = media_paths(media)
        found = client.find_book(paths)
        if found:
            details = client.book_details(found)
            write_log('debug', 'Book %d: %s' % (found, details['title']))
            if manual:
                self.add(results, lang, BY_PATH, found, 100, details['title'],
                         details['author'], ', '.join(details['narrators']))
            else:
                # Plex uses this as the title until the first update
                self.add(results, lang, BY_PATH, found, 100, book_title(
                    details, Prefs['simplify_title']), '', '')
        elif not manual:
            write_log('info', 'Not in Chaptarr: '
                      + to_text((paths or [name])[0]))
        if manual and name:
            score = 90
            for book in client.search_books(name):
                if book['id'] != found:
                    self.add(results, lang, BY_HAND, book['id'], score,
                             book['title'], book['author'], book['narrator'])
                    score = max(score - 5, 5)

    def add(self, results, lang, matched, book_id, score, title, author,
            narrator):
        description = title
        if author:
            description = description + ' by ' + author
        if narrator:
            description = description + ', read by ' + narrator
        results.Append(MetadataSearchResult(
            id=BOOK + matched + str(book_id), name=description, lang=lang,
            score=score))

    def update(self, metadata, media, lang, force):
        wait_for_turn()
        try:
            client = get_client()
            matched, book_id = split_id(metadata.id, BOOK)
            if matched != BY_HAND:
                book_id = client.find_book(media_paths(media)) or book_id
            if not book_id:
                return
            details = client.book_details(book_id, genre_limit())
        except ChaptarrError as error:
            # Nothing has been changed yet, so what Plex has stays as it is
            write_log('error', 'Book not updated: ' + error.message)
            return

        if details['title']:
            title = book_title(details, Prefs['simplify_title'])
            metadata.title = title
            metadata.title_sort = book_sort_title(details, title)
        if details['summary']:
            metadata.summary = details['summary']
        if details['publisher']:
            metadata.studio = details['publisher']
        if details['date']:
            metadata.originally_available_at = Datetime.ParseDate(
                details['date']).date()
        if details['rating']:
            metadata.rating = details['rating']
        set_genres(metadata, details['genres'])

        # Plex has no fields for these, so they go where Audnexus puts them
        metadata.styles.clear()
        for narrator in details['narrators']:
            metadata.styles.add(narrator)
        metadata.moods.clear()
        if Prefs['store_author_as_mood'] and details['author']:
            metadata.moods.add(details['author'])
        for series in details['all_series']:
            metadata.moods.add('Series: ' + series)

        set_poster(metadata, details['cover'])
        write_log('debug', 'Updated book: ' + details['title'])

# coding: utf-8
"""
Everything that talks to Chaptarr or understands its data.

Nothing in here uses Plex's plugin API: the agent passes in what is needed, so
this file can be tested on its own, or reused outside a plugin.

Plex runs this in a restricted Python 2.7. That rules out names and attributes
that start with an underscore, "with", "+=" on anything but plain names, and
builtins like any(), all(), sum() and hasattr(). The tests also run on Python 3.
"""
import json
import re

# How long the list of files is trusted for, in seconds
INDEX_MAX_AGE = 60 * 60
# A file that isn't in the list triggers a new one if it is older than this
INDEX_MISS_AGE = 5 * 60
# How long to wait after a failure before trying to load the list again
INDEX_RETRY_AGE = 60
# How many books to ask for the files of in one request
BATCH_SIZE = 100

# Every item in the library is one, so these say nothing
IGNORED_GENRES = ['audiobook', 'audiobooks']

# Series that only number the parts that a book was split into
SPLIT_SERIES = re.compile(r'(?i)\bsplit\b|\b\d-in-\d\b')
# Series that cover more than the one that a book really belongs to
WIDE_SERIES = re.compile(
    r'(?i)\buniverse\b|\bchronological\b|\b(publication|reading) order\b')
# Anything that isn't Latin letters, accents or normal punctuation
OTHER_ALPHABET = re.compile(u'[^\u0000-\u024f\u1e00-\u1eff\u2000-\u206f]')


class ChaptarrError(Exception):
    """
        Chaptarr couldn't be reached, or gave an answer that can't be used.
    """

    def __init__(self, message, code=None):
        Exception.__init__(self, message)
        self.message = message
        self.code = code


# Text helpers

def to_text(value):
    """
        Turns UTF-8 bytes into text, and leaves everything else as it is.
    """
    try:
        return value.decode('utf-8')
    except (AttributeError, UnicodeError):
        return value


def clean_html(value):
    """
        Turns the HTML that some descriptions contain into plain text.
    """
    if not value:
        return ''
    value = re.sub(r'(?i)<br\s*/?>|</p>|</li>', '\n', value)
    value = re.sub(r'(?i)<li[^>]*>', u'\u2022 ', value)
    value = re.sub(r'</?[A-Za-z][^<>]*>', '', value)
    for entity, char in [
        ('&nbsp;', ' '), ('&quot;', '"'), ('&#39;', "'"), ('&apos;', "'"),
        ('&lt;', '<'), ('&gt;', '>'), ('&amp;', '&'),
    ]:
        value = value.replace(entity, char)
    return re.sub(r'\n{3,}', '\n\n', value).strip()


def simplify_title(title):
    """
        Removes a trailing series part and "(Un)abridged" from a title.
    """
    simple = re.sub(r'(?i), book [\w\s-]+\s*$', '', title)
    simple = re.sub(r'(?i) *\(?\b(un)?abridged\)?\s*$', '', simple).strip()
    return simple or title


def split_series(value):
    """
        Splits "Name #4" into the name and the position in the series.
    """
    if not value:
        return '', ''
    match = re.match(r'^(.*?)\s*#\s*([^#]+)$', value.strip())
    if not match:
        return value.strip(), ''
    position = match.group(2).strip()
    # This can also list the parts of a split edition, like "7, 7 pt. 1/2"
    number = re.match(r'^\d+(\.\d+)?(-\d+(\.\d+)?)?[A-Za-z]?(?=,|\s|$)', position)
    if number:
        position = number.group(0)
    return match.group(1).strip(), position


def pick_series(book):
    """
        Finds the main series of a book and its position in that, and the names
        of all of its series. Chaptarr has them in order of position, with
        translations and split editions, and doesn't say which one matters.
    """
    title = book.get('title') or ''
    labels = book.get('seriesLabels') or []
    if not labels and book.get('seriesTitle'):
        labels = [book.get('seriesTitle')]
    found = [
        split_series(label) for label in labels
        if label and not SPLIT_SERIES.search(label)
    ]
    if not OTHER_ALPHABET.search(title):
        # Unless there is nothing else
        found = [
            item for item in found if not OTHER_ALPHABET.search(item[0])
        ] or found
    names = []
    best = ('', '')
    best_rank = 9
    for name, position in found:
        if not name:
            continue
        names.append(name)
        rank = 0
        if not position:
            rank = 2
        elif WIDE_SERIES.search(name):
            rank = 1
        if rank < best_rank:
            best = (name, position)
            best_rank = rank
    return best[0], best[1], unique(names)


def compare_name(value):
    """
        Reduces a name to what matters when checking if two are the same.
    """
    return re.sub(r'(?u)[\W_]+', '', to_text(value or '')).lower()


# Path helpers

def normalise_path(path):
    """
        Uses "/" in Windows paths. A "\\" is a normal character on Linux.
    """
    path = to_text(path or '').strip()
    if re.match(r'^([A-Za-z]:|\\\\)', path):
        path = path.replace('\\', '/')
    return path


def translate_path(path, plex_prefix, chaptarr_prefix):
    """
        Changes a path as Plex sees it to how Chaptarr sees the same file.
        Does nothing unless both prefixes are set.
    """
    path = normalise_path(path)
    if not plex_prefix or not chaptarr_prefix:
        return path
    old = normalise_path(plex_prefix).rstrip('/')
    new = normalise_path(chaptarr_prefix).rstrip('/')
    # Only whole folder names: "/data/audio" isn't part of "/data/audiobooks"
    if path == old or path.startswith(old + '/'):
        return new + path[len(old):]
    return path


# Field helpers

def pick_edition(book, editions):
    """
        Finds the edition that Chaptarr uses for a book.
    """
    wanted = book.get('foreignEditionId')
    for edition in editions:
        if wanted and edition.get('foreignEditionId') == wanted:
            return edition
    for edition in editions:
        if edition.get('monitored'):
            return edition
    return {}


def pick_narrators(book, edition):
    """
        Finds who reads this copy. The available narrators cover every edition
        of the book, so they only count when there is no choice between them.
    """
    for source in [book, edition]:
        names = source.get('narratorNames') or []
        if not names and source.get('narrator'):
            names = [source.get('narrator')]
        if names:
            return unique(names)
    names = unique(book.get('availableNarrators') or [])
    if len(names) == 1:
        return names
    return []


def pick_genres(genres, limit):
    """
        Removes repeats and pointless genres. No limit means all of them.
    """
    found = [
        genre for genre in unique(genres or [])
        if genre.lower() not in IGNORED_GENRES
    ]
    if limit:
        return found[:limit]
    return found


def unique(values):
    """
        Removes empty and repeated values, ignoring case, and keeps the order.
    """
    seen = []
    found = []
    for value in values:
        value = (value or '').strip()
        if value and value.lower() not in seen:
            seen.append(value.lower())
            found.append(value)
    return found


def cover_path(images, wanted_type):
    """
        Finds the API path of a picture that Chaptarr has stored.
        The normal picture links need a login, the API ones use the key.
    """
    for image in images or []:
        url = image.get('url') or ''
        if image.get('coverType') != wanted_type:
            continue
        match = re.search(r'/MediaCover/(Books/)?(\d+)/([^/?]+)(\?.*)?$', url)
        if match:
            kind = 'author'
            name = match.group(3)
            if match.group(1):
                kind = 'book'
            else:
                # The full size one isn't kept, and the link is to a small one
                name = name.replace('poster-250', 'poster-500')
            return '/api/v1/mediacover/%s/%s/%s%s' % (
                kind, match.group(2), name, match.group(4) or '')
    return None


class ChaptarrClient(object):
    """
        fetch: takes an API path, returns the body or raises ChaptarrError
        quote: makes text safe to use in a URL
        clock: returns the time in seconds
        lock: has acquire() and release()
        log: takes a level ("debug", "info", "error") and a message
    """

    def __init__(self, fetch, quote, clock, lock, log,
                 plex_prefix=None, chaptarr_prefix=None):
        self.fetch = fetch
        self.quote = quote
        self.clock = clock
        self.lock = lock
        self.log = log
        self.plex_prefix = plex_prefix
        self.chaptarr_prefix = chaptarr_prefix
        self.index = None
        self.loaded_at = 0
        self.failed_at = None
        self.failure = None
        if bool(plex_prefix) != bool(chaptarr_prefix):
            log('error', 'Only one of the two path settings is filled in, so '
                         'neither is used. Fill in both, or leave both empty.')

    def get(self, path):
        """
            Gets something from the API.
        """
        body = to_text(self.fetch(path))
        try:
            return json.loads(body)
        except (TypeError, ValueError):
            raise ChaptarrError(
                "The answer wasn't from Chaptarr's API. Check that the URL "
                "goes straight to Chaptarr, and not to a login page")

    # The list of files

    def get_index(self, max_age):
        """
            Gets the list of files, loading it if it is too old.
        """
        self.lock.acquire()
        try:
            now = self.clock()
            if self.index is not None and now - self.loaded_at <= max_age:
                return self.index
            if (self.failed_at is not None
                    and now - self.failed_at < INDEX_RETRY_AGE):
                if self.index is None:
                    raise self.failure
                return self.index
            try:
                self.index = self.load_index()
                self.loaded_at = self.clock()
                self.failed_at = None
            except ChaptarrError as error:
                self.failed_at = self.clock()
                self.failure = error
                if self.index is None:
                    raise
                self.log('error', 'Using the old list of files: '
                                  + error.message)
            return self.index
        finally:
            self.lock.release()

    def load_index(self):
        """
            Builds a list of every audiobook file. Asking Chaptarr for all
            books or authors at once is far too slow on a large library.
        """
        ids = self.get(
            '/api/v1/book/ids?mediaType=audiobook&downloaded=true'
            '&includeUnmonitored=true')
        index = {}
        for start in range(0, len(ids), BATCH_SIZE):
            for item in self.load_files(ids[start:start + BATCH_SIZE]):
                if item.get('path'):
                    index[normalise_path(item['path'])] = (
                        item['bookId'], item['authorId'])
        self.log('info', 'Chaptarr has %d files for %d audiobooks'
                 % (len(index), len(ids)))
        return index

    def load_files(self, ids):
        """
            Gets the files of some books. One book that was just deleted makes
            the whole request fail, so then it is split up to skip that one.
        """
        if not ids:
            return []
        query = '&'.join(['bookId=%d' % book_id for book_id in ids])
        try:
            return self.get('/api/v1/bookfile?' + query)
        except ChaptarrError as error:
            if error.code != 404:
                raise
            if len(ids) == 1:
                return []
            half = len(ids) // 2
            return self.load_files(ids[:half]) + self.load_files(ids[half:])

    def find_file(self, path):
        """
            Finds the book and author ID of a file, or None.
        """
        path = translate_path(path, self.plex_prefix, self.chaptarr_prefix)
        found = self.get_index(INDEX_MAX_AGE).get(path)
        if not found:
            found = self.get_index(INDEX_MISS_AGE).get(path)
        return found

    # Matching

    def find_book(self, paths):
        """
            Finds the ID of the book that the first known file belongs to.
        """
        for path in paths:
            found = self.find_file(path)
            if found:
                return found[0]
        return None

    def find_author(self, paths, name):
        """
            Finds the ID of the author of some files. If there are several, it
            is the one with the right name, or else the one with most files.
        """
        counts = {}
        for path in paths:
            found = self.find_file(path)
            if found:
                counts[found[1]] = counts.get(found[1], 0) + 1
        ids = sorted(counts.keys(), key=lambda key: (-counts[key], key))
        if not ids:
            return None
        if len(ids) > 1:
            wanted = compare_name(name)
            for author_id in ids:
                author = self.get('/api/v1/author/%d' % author_id)
                if compare_name(author.get('authorName')) == wanted:
                    return author_id
        return ids[0]

    def search_books(self, term):
        """
            Searches the audiobooks by title.
        """
        found = []
        result = self.get(
            '/api/v1/library/search?limit=20&term=' + self.quote(term))
        for book in result.get('books') or []:
            for copy in book.get('localAudiobookBooks') or []:
                found.append({
                    'id': copy['id'],
                    'title': copy.get('title') or book.get('title') or '',
                    'author': book.get('authorName') or '',
                    'narrator': copy.get('narrator') or '',
                })
        return found

    def search_authors(self, term):
        """
            Searches the authors by name.
        """
        result = self.get(
            '/api/v1/library/search?limit=20&term=' + self.quote(term))
        return [
            {
                'id': author['id'],
                'name': author.get('authorName') or author.get('name') or '',
            }
            for author in result.get('authors') or []
        ]

    # Details

    def book_details(self, book_id, genre_limit=0):
        """
            Gets everything Plex can use about a book.
        """
        book = self.get('/api/v1/book/%d' % book_id)
        edition = pick_edition(
            book, self.get('/api/v1/edition?bookId=%d' % book_id))
        author = book.get('author') or {}
        series, position, all_series = pick_series(book)
        rating = (book.get('ratings') or {}).get('value') or 0
        date = (book.get('releaseDate') or '')[:10]
        # An unknown date can be sent as the year 1
        if date < '1000':
            date = ''
        return {
            'title': (book.get('title') or '').strip(),
            'subtitle': (edition.get('subtitle') or '').strip(),
            'author': author.get('authorName') or '',
            'narrators': pick_narrators(book, edition),
            'series': series,
            'position': position,
            'all_series': all_series,
            'summary': clean_html(
                book.get('overview') or edition.get('overview')),
            'publisher': (edition.get('publisher') or '').strip(),
            'date': date,
            'rating': min(float(rating) * 2, 10.0),
            'genres': pick_genres(book.get('genres'), genre_limit),
            'cover': cover_path(book.get('images'), 'cover'),
        }

    def author_details(self, author_id, genre_limit=0):
        """
            Gets everything Plex can use about an author.
        """
        author = self.get('/api/v1/author/%d' % author_id)
        name = (author.get('authorName') or '').strip()
        return {
            'name': name,
            'sort_name': (author.get('authorNameLastFirst') or name).strip(),
            'summary': clean_html(author.get('overview')),
            'genres': pick_genres(author.get('genres'), genre_limit),
            'cover': cover_path(author.get('images'), 'poster'),
        }


# How a book is shown

def book_title(details, simplify):
    """
        Builds the title, with the subtitle unless it should be simple.
    """
    title = details['title']
    if simplify:
        return simplify_title(title)
    subtitle = details['subtitle']
    if subtitle and subtitle.lower() not in title.lower():
        return title + ': ' + subtitle
    return title


def book_sort_title(details, title):
    """
        Sorts books in a series together, and in the right order.
    """
    if details['series'] and details['position']:
        return '%s, Book %s - %s' % (
            details['series'], details['position'], title)
    return title

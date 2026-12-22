"""Where a shared paper link opens. Pure functions: nothing here touches the
network, and the server never fetches a shared address.

Three answers, all worked out from the link alone:

- a site anyone can read (arXiv, bioRxiv, ...: papers.direct_hosts) opens as it
  is;
- a DOI opens as https://doi-org.<proxy>/<doi>, the DOI resolver as EZproxy
  serves it;
- anything else goes to https://login.<proxy>/login?qurl=<address>, which signs
  the reader in when needed and moves on to the publisher.

So a redirect only ever goes to the library proxy or to a listed open-access
site, whatever was shared.

EZproxy serves a publisher under its own domain by turning the publisher's host
into one label: dots become hyphens and hyphens double hyphens, so
www.nature.com is www-nature-com.ezproxy.libraries.wright.edu. A link copied
from such a page, or one already wrapped in login?url=, is turned back into the
publisher's own first (to_proper), so sharing it again does not wrap it twice.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import SplitResult , parse_qs , parse_qsl , quote , unquote , urlencode , urlsplit

# Longer than any real article address; a longer one is refused, not cut.
URL_MAX = 4096
TITLE_MAX = 300

HOST_RE = re.compile( r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$" )
_NUMERIC_HOST_RE = re.compile( r"^[0-9.]+$" )
_URL_RE = re.compile( r"https?://[^\s<>\"“”]+" , re.IGNORECASE )
# An address typed without its scheme: "nature.com/articles/x".
_SCHEMELESS_RE = re.compile( r"^[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/\S*$" , re.IGNORECASE )
_DOI_RE = re.compile( r"10\.\d{4,9}/[-._;()/:a-z0-9]+" , re.IGNORECASE )
_WHOLE_DOI_RE = re.compile( r"^10\.\d{4,9}(?:\.\d+)*/\S+$" )
# What publishers put after a DOI in an article's path.
_DOI_TRAIL_RE = re.compile(
    r"/(?:figures?|tables?|abstract|full|html|epdf|pdf|fullpdf|references?|metrics|supplementary|suppl|media|_p)(?:/.*)?$" ,
    re.IGNORECASE ,
)
_DOI_DOT_SUFFIX_RE = re.compile( r"(?:\.full|\.abstract|\.pdf|\.short)+(?:\.pdf|\+html)?$" , re.IGNORECASE )
_PREPRINT_VERSION_RE = re.compile( r"v\d+$" , re.IGNORECASE )
_ARXIV_ID = r"(\d{4}\.\d{4,5}|[a-z][a-z.\-]+/\d{7})(?:v\d+)?"
_ARXIV_PATH_RE = re.compile( rf"^/(?:abs|pdf|html)/{_ARXIV_ID}(?:\.pdf)?/?$" , re.IGNORECASE )
_ARXIV_TEXT_RE = re.compile( rf"\barxiv:\s*{_ARXIV_ID}" , re.IGNORECASE )
_ARXIV_DOI_RE = re.compile( r"^10\.48550/arxiv\.(.+)$" , re.IGNORECASE )
# nature.com's article ids are the second half of the DOI.
_NATURE_PATH_RE = re.compile( r"^/articles/([a-z0-9][a-z0-9.\-]*?)(?:\.pdf)?/?$" , re.IGNORECASE )
_DOI_HOSTS = ( "doi.org" , "dx.doi.org" , "www.doi.org" )
_TRACKING = ( "fbclid" , "gclid" , "mc_cid" , "mc_eid" )


@dataclass( frozen=True )
class Link:
    """A paper's link, read. url is the publisher's own address, never the
    proxy's; doi is "" when the link does not say."""

    url: str
    doi: str = ""
    # The link is a DOI and nothing more, so it opens through the resolver.
    by_doi: bool = False


def _host( value: str ) -> str:
    """A host as it is compared and written: lower case, no trailing dot. ""
    for anything that is not a public name (an IP address, localhost)."""
    host = ( value or "" ).lower().rstrip( "." )
    if not host.isascii():
        try:
            host = host.encode( "idna" ).decode( "ascii" )
        except UnicodeError:
            return ""
    return host if HOST_RE.match( host ) and not _NUMERIC_HOST_RE.match( host ) else ""


def valid_domain( value: str ) -> bool:
    return value != "" and _host( value ) == value


def under( host: str , domain: str ) -> bool:
    """Whether host is domain or a site inside it."""
    return domain != "" and ( host == domain or host.endswith( "." + domain ) )


def _split( url: str ) -> SplitResult | None:
    """An http(s) address in parts, or None for anything else."""
    if len( url ) > URL_MAX or any( ord( char ) < 33 or ord( char ) == 127 for char in url ):
        return None
    try:
        parts = urlsplit( url )
        parts.port  # noqa: B018 - raises for a port that is not a number
    except ValueError:
        return None
    if parts.scheme.lower() not in ( "http" , "https" ) or not _host( parts.hostname or "" ):
        return None
    return parts


def _join( parts: SplitResult , host: str , scheme: str = "" ) -> str:
    """The address again, with nothing kept that a browser might read
    differently from us: no user name, every odd character escaped, and
    neither campaign tags nor a "scroll to this text" fragment."""
    port = f":{parts.port}" if parts.port and parts.port not in ( 80 , 443 ) else ""
    path = quote( parts.path or "/" , safe="/%:@!$&'()*+,;=~-._" )
    query = parts.query
    if query and any( name.lower().startswith( "utm_" ) or name.lower() in _TRACKING for name , _ in parse_qsl( query , keep_blank_values=True ) ):
        kept = [ pair for pair in parse_qsl( query , keep_blank_values=True ) if not pair[ 0 ].lower().startswith( "utm_" ) and pair[ 0 ].lower() not in _TRACKING ]
        query = urlencode( kept )
    query = quote( query , safe="/%:@!$&'()*+,;=~-._?[]" )
    fragment = "" if ":~:" in parts.fragment else quote( parts.fragment , safe="/%:@!$&'()*+,;=~-._?" )
    return f"{scheme or parts.scheme.lower()}://{host}{port}{path}" + ( f"?{query}" if query else "" ) + ( f"#{fragment}" if fragment else "" )


def _wrapped( parts: SplitResult ) -> str:
    """The address inside a login?url= or login?qurl= link, or ""."""
    if not parts.path.rstrip( "/" ).endswith( "/login" ):
        return ""
    if parts.query.startswith( "url=" ):
        # EZproxy's url= is usually not encoded: everything after it is the
        # address. Some links encode it all the same.
        inner = parts.query[ 4: ] + ( f"#{parts.fragment}" if parts.fragment else "" )
        return unquote( inner ) if inner.lower().startswith( ( "http%3a" , "https%3a" ) ) else inner
    found = parse_qs( parts.query ).get( "qurl" )
    return found[ 0 ] if found else ""


def to_proper( url: str , proxy_domain: str ) -> str:
    """The publisher's own address for a proxied one, any other unchanged, and
    "" for one that is not an address or is a page of the proxy's own. Knows
    our proxy and any other library's host with an "ezproxy" label."""
    # Each pass takes one wrapping off; nobody wraps a link five times.
    for _ in range( 5 ):
        parts = _split( url )
        if parts is None:
            return ""
        host = _host( parts.hostname or "" )
        labels = host.split( "." )
        at = next( ( index for index , label in enumerate( labels ) if label.startswith( "ezproxy" ) ) , -1 )
        if under( host , proxy_domain ):
            site = host[ : -len( proxy_domain ) ].rstrip( "." )
        elif at >= 0:
            site = ".".join( labels[ :at ] )
        else:
            return url
        inner = _wrapped( parts )
        if inner:
            url = inner
            continue
        if site in ( "" , "login" , "www" ):
            return ""
        real = site if "." in site else site.replace( "--" , "\0" ).replace( "-" , "." ).replace( "\0" , "-" )
        if not _host( real ):
            return ""
        # The proxy's own port means nothing at the publisher.
        url = _join( parts._replace( netloc=real ) , real , "https" )
    return ""


def _clean_doi( doi: str ) -> str:
    doi = _DOI_TRAIL_RE.sub( "" , doi )
    doi = _DOI_DOT_SUFFIX_RE.sub( "" , doi ).rstrip( "./;:," )
    # "(see 10.1000/xyz)": a bracket that opened before the DOI is not its own.
    while doi.endswith( ")" ) and doi.count( ")" ) > doi.count( "(" ):
        doi = doi[ :-1 ].rstrip( "./;:," )
    return doi


def _doi_of( parts: SplitResult , host: str ) -> str:
    """The DOI an article's address names, or ""."""
    if under( host , "arxiv.org" ):
        found = _ARXIV_PATH_RE.match( parts.path )
        return f"10.48550/arXiv.{found.group(1)}" if found else ""
    if under( host , "nature.com" ):
        found = _NATURE_PATH_RE.match( parts.path )
        return f"10.1038/{found.group(1)}" if found else ""
    found = _DOI_RE.search( unquote( parts.path ) ) or _DOI_RE.search( unquote( parts.query ) )
    if not found:
        return ""
    doi = found.group( 0 )
    if under( host , "biorxiv.org" ) or under( host , "medrxiv.org" ):
        doi = _PREPRINT_VERSION_RE.sub( "" , _clean_doi( doi ) )
    if host == "direct.mit.edu":
        # An article number and a slug follow the DOI there.
        doi = "/".join( doi.split( "/" )[ :2 ] )
    return _clean_doi( doi )


def doi_link( doi: str ) -> Link:
    """A DOI on its own. arXiv's say which arXiv page they are."""
    arxiv = _ARXIV_DOI_RE.match( doi )
    if arxiv and re.fullmatch( _ARXIV_ID , arxiv.group( 1 ) , re.IGNORECASE ):
        return Link( url=f"https://arxiv.org/abs/{arxiv.group(1)}" , doi=doi )
    return Link( url=f"https://doi.org/{_quote_doi(doi)}" , doi=doi , by_doi=True )


def _quote_doi( doi: str ) -> str:
    """A DOI in a path. Old ones hold <, > and #, which must be escaped."""
    return quote( doi , safe="/:;()-._~,+" )


def _trimmed( url: str ) -> str:
    """An address found inside a sentence, without the sentence's own
    punctuation."""
    url = url.rstrip( ".,;:!?'’*" )
    while url.endswith( ( ")" , "]" ) ):
        opener = "(" if url[ -1 ] == ")" else "["
        if url.count( url[ -1 ] ) <= url.count( opener ):
            break
        url = url[ :-1 ].rstrip( ".,;:!?'’*" )
    return url


def read_link( url: str , proxy_domain: str ) -> Link | None:
    """One address, read, or None when it is not one we can open."""
    url = to_proper( url , proxy_domain )
    parts = _split( url ) if url else None
    if parts is None:
        return None
    host = _host( parts.hostname or "" )
    if host in _DOI_HOSTS:
        doi = unquote( parts.path ).strip( "/" )
        return doi_link( doi ) if _WHOLE_DOI_RE.match( doi ) else None
    return Link( url=_join( parts , host ) , doi=_doi_of( parts , host ) )


def _read_text( text: str , proxy_domain: str ) -> Link | None:
    text = ( text or "" ).strip()
    if not text:
        return None
    for found in _URL_RE.finditer( text ):
        # The whole of the text is taken as it stands; inside a sentence, the
        # sentence's punctuation is not the address's.
        address = found.group( 0 ) if found.group( 0 ) == text else _trimmed( found.group( 0 ) )
        link = read_link( address , proxy_domain )
        if link is not None:
            return link
    bare = re.sub( r"^doi:\s*" , "" , text , flags=re.IGNORECASE )
    if _WHOLE_DOI_RE.match( bare ):
        return doi_link( bare.rstrip( ".,;" ) )
    if _SCHEMELESS_RE.match( text ):
        return read_link( "https://" + text , proxy_domain )
    # An address that could not be opened is not searched for a DOI.
    if "://" in text:
        return None
    arxiv = _ARXIV_TEXT_RE.search( text ) or re.fullmatch( _ARXIV_ID , text , re.IGNORECASE )
    if arxiv:
        return doi_link( f"10.48550/arXiv.{arxiv.group(1)}" )
    found = _DOI_RE.search( text )
    doi = _clean_doi( found.group( 0 ) ) if found else ""
    return doi_link( doi ) if doi else None


def find_url( url: str , text: str , title: str , proxy_domain: str ) -> Link | None:
    """The paper in what a phone shared. The three fields are the Web Share
    Target's; Android usually puts the address in text."""
    for value in ( url , text , title ):
        link = _read_text( ( value or "" )[ : URL_MAX * 2 ] , proxy_domain )
        if link is not None:
            return link
    return None


def shared_title( text: str , title: str ) -> str:
    """A title for the list out of what was shared beside the address: the
    title field, or the words around the address. "" when there is none."""
    for value in ( title , text ):
        words = " ".join( _URL_RE.sub( " " , value or "" ).split() ).strip( " -–—|:\"“”" )
        if len( words ) >= 8 and " " in words and not _DOI_RE.search( words ):
            return words[ :TITLE_MAX ]
    return ""


def split_hosts( value: str ) -> list[ str ]:
    """papers.direct_hosts as a list: "arxiv.org, ncbi.nlm.nih.gov/pmc"."""
    return [ entry.lower().strip( "/" ) for entry in re.split( r"[\s,]+" , value or "" ) if entry.strip( "/" ) ]


def is_direct( url: str , direct_hosts: str ) -> bool:
    """Whether anyone can read this site, so the proxy has nothing to add. An
    entry is a host (its subdomains count) with an optional path."""
    parts = _split( url )
    if parts is None or ( parts.port or 443 ) not in ( 80 , 443 ):
        return False
    host = _host( parts.hostname or "" )
    path = parts.path.lower().rstrip( "/" ) + "/"
    for entry in split_hosts( direct_hosts ):
        domain , _ , prefix = entry.partition( "/" )
        if under( host , domain ) and ( not prefix or path.startswith( f"/{prefix}/" ) ):
            return True
    return False


def open_url( link: Link , proxy_domain: str , direct_hosts: str ) -> str:
    """Where the link opens."""
    if link.by_doi:
        return f"https://doi-org.{proxy_domain}/{_quote_doi(link.doi)}"
    if is_direct( link.url , direct_hosts ):
        return "https://" + link.url.split( "://" , 1 )[ 1 ]
    return f"https://login.{proxy_domain}/login?qurl={quote(link.url,safe='')}"

"""Titles for saved papers, from their DOIs. doi.org answers with the paper's
details when asked for CSL JSON, by way of whichever agency registered the DOI.
Only the DOI is sent, and a redirect is followed only to those agencies: never
to the publisher, which is where doi.org sends a DOI it has no details for."""
from __future__ import annotations

import html
import json
import re
from typing import Any
from urllib.parse import quote , urljoin , urlsplit

from app.core import instances
from app.core.changes import Notifier
from app.core.config_live import Holder
from app.core.db import Store
from app.models import papers
from app.papers.fetch import FetchError , fetch
from app.papers.links import under

JOB_NAME = "papers"
JOB_INTERVAL_SECONDS = 60
# Per instance and run, so one long list cannot hold the job.
PER_RUN = 20
AGENCIES = ( "doi.org" , "crossref.org" , "datacite.org" , "crosscite.org" , "medra.org" )
MAX_REDIRECTS = 4


def title_in( body: bytes ) -> str:
    """The title in a CSL JSON answer, as plain text, or ""."""
    try:
        found: Any = json.loads( body )
    except ValueError:
        return ""
    title = found.get( "title" ) if isinstance( found , dict ) else None
    if isinstance( title , list ):
        title = title[ 0 ] if title else ""
    if not isinstance( title , str ):
        return ""
    # Some hold markup ("<i>In vivo</i>"), some of it escaped.
    return " ".join( re.sub( r"</?[a-zA-Z][^<>]*>" , "" , html.unescape( title ) ).split() )


def look_up( doi: str ) -> str:
    """The paper's title, or "" when nobody knows it. Raises FetchError when
    nobody could be asked."""
    url = "https://doi.org/" + quote( doi , safe="/:;()-._~,+" )
    for _ in range( MAX_REDIRECTS + 1 ):
        answer = fetch( "GET" , url , { "Accept": "application/vnd.citationstyles.csl+json" } )
        if answer.status in ( 301 , 302 , 303 , 307 , 308 ) and answer.location:
            url = urljoin( url , answer.location )
            parts = urlsplit( url )
            if parts.scheme != "https" or not any( under( parts.hostname or "" , agency ) for agency in AGENCIES ):
                return ""
            continue
        return title_in( answer.body ) if answer.status == 200 else ""
    return ""


def job( manager: instances.Manager , settings: Holder , notifier: Notifier ) -> tuple[ str , str ]:
    """Clears out deleted papers, then looks up missing titles. A lookup that
    fails is counted on the paper and tried again later, so it is in the note
    and not a failure of the job."""
    counts = { "removed": 0 , "titled": 0 , "missed": 0 }

    def visit( instance: instances.Instance , store: Store ) -> None:
        counts[ "removed" ] += papers.sweep_papers( store )
        if not settings.get().papers.lookup_titles:
            return
        named = 0
        for paper in papers.untitled( store , PER_RUN ):
            try:
                title = look_up( paper.doi )
            except FetchError:
                title = ""
            papers.set_title( store , paper.id , title )
            named += title != ""
            counts[ "missed" ] += title == ""
        counts[ "titled" ] += named
        if named:
            notifier.tell( instance.iid , "papers" )

    failures = manager.each( visit )
    note = f"{counts['titled']} titles found, {counts['missed']} not, removed {counts['removed']} papers"
    return note , "; ".join( f"{iid}: {error}" for iid , error in sorted( failures.items() ) )

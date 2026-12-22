"""Sending a paper to Paper Reference Manager Addons (PRMA), another app, with
the person's own API key for it. The key is kept sealed inside their user
record and never shown again. Its address is papers.prma_url, the owner's
setting, so nobody else can point the server, or a key, somewhere else.

PRMA answers at once and imports in the background, so what is known here is
that it took the paper, not that the paper is in the library. It fetches PDFs
with a library session of its own, which signing in to the library on a phone
does not renew; its answer says when that session has ended."""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import quote

from app.core import encryption , instances
from app.core.changes import Notifier
from app.core.config_live import Holder
from app.core.db import BUCKET_USERS , Record , Store
from app.models import papers , users
from app.models.users import User
from app.papers.fetch import FetchError , fetch

KEY_MAX = 500
# What PRMA says of its library session when a person has to do something.
NEEDS_SIGN_IN = ( "ended" , "none" )
MESSAGE_MAX = 300

JOB_NAME = "prma-lists"
JOB_INTERVAL_SECONDS = 60
# Papers per person and run, sent in one request.
PER_RUN = 50


class SendError( Exception ):
    """Why PRMA did not take it, in words for the person."""


def valid_key( key: str ) -> bool:
    """One header value's worth of printable characters."""
    return 0 < len( key ) <= KEY_MAX and all( 33 <= ord( character ) < 127 for character in key )


def set_key( store: Store , user_id: int , key: str ) -> None:
    """Keep this person's key, or forget it for ""."""
    sealed = encryption.xchacha_encrypt_string( encryption.subkey( store.root , encryption.PURPOSE_PRMA ) , key ) if key else ""

    def mutate( record: Record ) -> None:
        record[ "prma_key" ] = sealed

    store.update_value( BUCKET_USERS , user_id , mutate )


def _said( body: bytes ) -> dict[ str , Any ]:
    try:
        found = json.loads( body )
    except ValueError:
        return {}
    return found if isinstance( found , dict ) else {}


def _words( value: Any ) -> str:
    return " ".join( value.split() )[ :MESSAGE_MAX ] if isinstance( value , str ) else ""


def _ask( store: Store , user: User , method: str , url: str , payload: dict[ str , Any ] | None = None ) -> dict[ str , Any ]:
    """One call to PRMA with this person's key. Raises SendError."""
    if not user.prma_key:
        raise SendError( "Add your PRMA key on the Account screen first" )
    try:
        key = encryption.xchacha_decrypt_string( encryption.subkey( store.root , encryption.PURPOSE_PRMA ) , user.prma_key )
    except encryption.CipherTextError:
        raise SendError( "Your PRMA key could not be read: save it again on the Account screen" ) from None
    try:
        answer = fetch(
            method , url ,
            { "Authorization": f"Bearer {key}" , "Content-Type": "application/json" , "Accept": "application/json" } ,
            None if payload is None else json.dumps( payload ).encode() , timeout=15 ,
            # The owner's own setting, which may be a server on this machine.
            allow_private=True ,
        )
    except FetchError:
        raise SendError( "PRMA could not be reached. Try again in a minute." ) from None
    said = _said( answer.body )
    if answer.status == 401:
        raise SendError( "PRMA did not accept your key. Make a new one there and save it on the Account screen." )
    if answer.status == 429:
        raise SendError( "PRMA is busy. Try again in a minute." )
    if not 200 <= answer.status <= 299:
        reason = _words( said.get( "error" ) )
        raise SendError( f"PRMA refused it ({answer.status})" + ( f": {reason}" if reason else "" ) )
    # A 2xx that is not PRMA's own (a sign-in page in front of it) took nothing.
    if not said:
        raise SendError( "The answer was not PRMA's. Check papers.prma_url in Settings." )
    return said


def _advice( said: dict[ str , Any ] ) -> str:
    """What the person should do about PRMA's library session, or "". An older
    PRMA leaves these out."""
    return _words( said.get( "proxy_message" ) ) if said.get( "proxy_state" ) in NEEDS_SIGN_IN else ""


def send( store: Store , user: User , prma_url: str , paper: str ) -> str:
    """Ask PRMA to import one paper, by DOI or address. Answers what the
    person should know about it, "" for nothing. Raises SendError."""
    return _advice( _ask( store , user , "POST" , prma_url + "/api/import/urls" , { "urls": [ paper ] } ) )


def send_to_list( store: Store , user: User , prma_url: str , wanted: list[ str ] ) -> str:
    """The same onto the person's scratch list, several at once."""
    url = f"{prma_url}/api/lists/{quote( user.prma_list , safe='' )}/scratch"
    return _advice( _ask( store , user , "POST" , url , { "urls": wanted } ) )


def scratch_lists( store: Store , user: User , prma_url: str ) -> list[ tuple[ str , str ] ]:
    """The scratch lists papers can be sent to: (slug, name). Raises SendError."""
    rows = _ask( store , user , "GET" , prma_url + "/api/lists?limit=1000" ).get( "lists" )
    return [
        ( row[ "slug" ] , _words( row.get( "name" ) ) or row[ "slug" ] )
        for row in ( rows if isinstance( rows , list ) else [] )
        if isinstance( row , dict ) and isinstance( row.get( "slug" ) , str ) and row.get( "kind" ) == "scratch" and not row.get( "locked" )
    ]


def set_list( store: Store , user_id: int , slug: str , name: str ) -> None:
    """Pick the scratch list new papers go to, or none for ""."""

    def mutate( record: Record ) -> None:
        record[ "prma_list" ] , record[ "prma_list_name" ] , record[ "prma_list_note" ] = slug , name , ""

    store.update_value( BUCKET_USERS , user_id , mutate )
    papers.list_changed( store , user_id , slug != "" )


def job( manager: instances.Manager , settings: Holder , notifier: Notifier ) -> tuple[ str , str ]:
    """Sends new papers to the scratch list each person picked. A try that
    fails is noted on their Account screen and made again later, so it is in
    the job's note and not a failure of the job."""
    counts = { "sent": 0 , "waiting": 0 }

    def visit( instance: instances.Instance , store: Store ) -> None:
        prma_url = settings.get().papers.prma_url
        if not prma_url:
            return
        told = False
        for user in users.list_users( store ):
            if not user.prma_list or user.disabled:
                continue
            due = papers.due_for_list( store , user.id , PER_RUN )
            if not due:
                continue
            try:
                note , sent = send_to_list( store , user , prma_url , [ paper.doi or paper.url for paper in due ] ) , True
            except SendError as refused:
                note , sent = str( refused ) , False

            def mutate( record: Record , slug: str = user.prma_list , note: str = note ) -> None:
                # Not when another list was picked meanwhile.
                if record.get( "prma_list" ) == slug:
                    record[ "prma_list_note" ] = note

            store.update_value( BUCKET_USERS , user.id , mutate )
            for paper in due:
                papers.list_tried( store , paper.id , sent )
            counts[ "sent" if sent else "waiting" ] += len( due )
            told = True
        if told:
            notifier.tell( instance.iid , "papers" )

    failures = manager.each( visit )
    note = f"{counts['sent']} papers sent to PRMA scratch lists, {counts['waiting']} to try again"
    return note , "; ".join( f"{iid}: {error}" for iid , error in sorted( failures.items() ) )

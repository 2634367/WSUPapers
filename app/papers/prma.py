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

from app.core import encryption
from app.core.db import BUCKET_USERS , Record , Store
from app.models.users import User
from app.papers.fetch import FetchError , fetch

KEY_MAX = 500
# What PRMA says of its library session when a person has to do something.
NEEDS_SIGN_IN = ( "ended" , "none" )
MESSAGE_MAX = 300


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


def send( store: Store , user: User , prma_url: str , paper: str ) -> str:
    """Ask PRMA to import one paper, by DOI or address. Answers what the
    person should know about it, "" for nothing. Raises SendError."""
    if not user.prma_key:
        raise SendError( "Add your PRMA key on the Account screen first" )
    try:
        key = encryption.xchacha_decrypt_string( encryption.subkey( store.root , encryption.PURPOSE_PRMA ) , user.prma_key )
    except encryption.CipherTextError:
        raise SendError( "Your PRMA key could not be read: save it again on the Account screen" ) from None
    try:
        answer = fetch(
            "POST" , prma_url + "/api/import/urls" ,
            { "Authorization": f"Bearer {key}" , "Content-Type": "application/json" , "Accept": "application/json" } ,
            json.dumps( { "urls": [ paper ] } ).encode() , timeout=15 ,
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
    # An older PRMA leaves these out.
    return _words( said.get( "proxy_message" ) ) if said.get( "proxy_state" ) in NEEDS_SIGN_IN else ""

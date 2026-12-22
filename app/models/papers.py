"""Papers a person opened while signed in: their own list, newest first. Where
one opens is not stored but worked out each time from its address
(app/papers/links.py), so a change to the proxy's settings reaches old rows too.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime , timedelta

from app.core import encryption
from app.core.db import BUCKET_PAPERS , Record , Store
from app.models import RestoreGoneError , deleted_long_ago , from_iso , mark_deleted , to_iso , unmark_deleted , utc_now
from app.models import users
from app.models.user_data import register_user_data_records
from app.papers.links import TITLE_MAX , Link

# How often a title is looked up before the paper keeps what it has, and how
# long to wait after each failed try.
TITLE_TRIES = 3
TITLE_RETRY = timedelta( hours=1 )
# The same for sending a new paper to its person's PRMA scratch list.
LIST_TRIES = 48
LIST_RETRY = timedelta( hours=1 )


@dataclass
class Paper:
    id: str
    user_id: int
    # The publisher's own address, never the proxy's.
    url: str
    doi: str
    # Never empty: until a title is known it is the DOI or the address.
    title: str
    # The title is a real one from the DOI, so it is not looked up again.
    titled: bool
    title_tries: int
    title_tried_at: datetime | None
    times_opened: int
    created_at: datetime
    opened_at: datetime
    prma_sent_at: datetime | None = None
    # Waiting to go to the person's PRMA scratch list (app/papers/prma.py), and
    # when it went.
    list_due: bool = False
    list_tries: int = 0
    list_tried_at: datetime | None = None
    list_sent_at: datetime | None = None
    deleted_at: datetime | None = None
    deleted_by: int | None = None

    @property
    def deleted( self ) -> bool:
        return self.deleted_at is not None

    def to_record( self ) -> Record:
        return {
            "id": self.id ,
            "user_id": self.user_id ,
            "url": self.url ,
            "doi": self.doi ,
            "title": self.title ,
            "titled": self.titled ,
            "title_tries": self.title_tries ,
            "title_tried_at": to_iso( self.title_tried_at ) ,
            "times_opened": self.times_opened ,
            "created_at": to_iso( self.created_at ) ,
            "opened_at": to_iso( self.opened_at ) ,
            "prma_sent_at": to_iso( self.prma_sent_at ) ,
            "list_due": self.list_due ,
            "list_tries": self.list_tries ,
            "list_tried_at": to_iso( self.list_tried_at ) ,
            "list_sent_at": to_iso( self.list_sent_at ) ,
            "deleted_at": to_iso( self.deleted_at ) ,
            "deleted_by": self.deleted_by ,
        }

    @classmethod
    def from_record( cls , record: Record ) -> "Paper":
        return cls(
            id=record[ "id" ] ,
            user_id=record[ "user_id" ] ,
            url=record[ "url" ] ,
            doi=record.get( "doi" , "" ) ,
            title=record[ "title" ] ,
            titled=record.get( "titled" , False ) ,
            title_tries=record.get( "title_tries" , 0 ) ,
            title_tried_at=from_iso( record.get( "title_tried_at" ) ) ,
            times_opened=record.get( "times_opened" , 1 ) ,
            created_at=from_iso( record[ "created_at" ] ) ,
            opened_at=from_iso( record[ "opened_at" ] ) ,
            prma_sent_at=from_iso( record.get( "prma_sent_at" ) ) ,
            list_due=record.get( "list_due" , False ) ,
            list_tries=record.get( "list_tries" , 0 ) ,
            list_tried_at=from_iso( record.get( "list_tried_at" ) ) ,
            list_sent_at=from_iso( record.get( "list_sent_at" ) ) ,
            deleted_at=from_iso( record.get( "deleted_at" ) ) ,
            deleted_by=record.get( "deleted_by" ) ,
        )


def _key( url: str , doi: str ) -> str:
    """What makes two links the same paper: the DOI, or the address."""
    return "doi:" + doi.lower() if doi else url.split( "#" , 1 )[ 0 ].split( "://" , 1 )[ -1 ].rstrip( "/" )


def _placeholder( url: str , doi: str ) -> str:
    return ( doi or url.split( "://" , 1 )[ -1 ] )[ :TITLE_MAX ]


def save_paper( store: Store , user_id: int , link: Link , title: str = "" , to_list: bool = False ) -> Paper:
    """Note that this person opened a paper. One they already have moves to
    the top rather than being listed twice, and one they deleted comes back.
    to_list marks a paper new to them for their PRMA scratch list."""
    now = utc_now()
    wanted = _key( link.url , link.doi )
    with store.transaction() as transaction:
        matches = [
            Paper.from_record( record )
            for _ , record in transaction.all( BUCKET_PAPERS )
            if record[ "user_id" ] == user_id and _key( record[ "url" ] , record.get( "doi" , "" ) ) == wanted
        ]
        # A live one before a deleted one, then the latest.
        matches.sort( key=lambda each: ( not each.deleted , each.opened_at ) )
        if matches:
            paper = matches[ -1 ]
            paper.url = link.url
            paper.times_opened += 1
            paper.opened_at = now
            paper.deleted_at = paper.deleted_by = None
            if title and paper.title == _placeholder( paper.url , paper.doi ):
                paper.title = title
        else:
            paper = Paper(
                id=encryption.url_token( 12 ) ,
                user_id=user_id ,
                url=link.url ,
                doi=link.doi ,
                title=title or _placeholder( link.url , link.doi ) ,
                titled=False ,
                title_tries=0 ,
                title_tried_at=None ,
                times_opened=1 ,
                created_at=now ,
                opened_at=now ,
                list_due=to_list ,
            )
        transaction.put( BUCKET_PAPERS , paper.id , paper.to_record() )
    return paper


def get_paper( store: Store , paper_id: str ) -> Paper | None:
    """A paper, deleted or not."""
    record = store.get( BUCKET_PAPERS , paper_id )
    return None if record is None else Paper.from_record( record )


def list_papers( store: Store , user_id: int ) -> list[ Paper ]:
    """One person's papers, last opened first."""
    papers = [ Paper.from_record( record ) for _ , record in store.all( BUCKET_PAPERS ) if record[ "user_id" ] == user_id ]
    papers = [ paper for paper in papers if not paper.deleted ]
    papers.sort( key=lambda paper: paper.opened_at , reverse=True )
    return papers


def delete_paper( store: Store , paper_id: str , actor_id: int ) -> bool:
    """Mark it, for the usual undo window. False when there is none or it is
    already deleted."""
    found = False

    def mutate( record: Record ) -> None:
        nonlocal found
        found = record.get( "deleted_at" ) is None
        mark_deleted( record , actor_id )

    return store.update_value( BUCKET_PAPERS , paper_id , mutate ) is not None and found


def restore_paper( store: Store , paper_id: str , actor_id: int ) -> Paper:
    """Undo delete_paper. Raises a RestoreError when it may not happen."""
    with store.transaction() as transaction:
        record = transaction.get( BUCKET_PAPERS , paper_id )
        if record is None:
            raise RestoreGoneError()
        unmark_deleted( record , actor_id , False , users.owner_id_tx( transaction ) )
        transaction.put( BUCKET_PAPERS , paper_id , record )
    return Paper.from_record( record )


def mark_sent( store: Store , paper_id: str ) -> Paper | None:
    """Note that PRMA took it."""

    def mutate( record: Record ) -> None:
        record[ "prma_sent_at" ] = to_iso( utc_now() )

    record = store.update_value( BUCKET_PAPERS , paper_id , mutate )
    return None if record is None else Paper.from_record( record )


def due_for_list( store: Store , user_id: int , limit: int ) -> list[ Paper ]:
    """This person's papers to send to their PRMA scratch list now, oldest first."""
    now = utc_now()
    found = [ Paper.from_record( record ) for _ , record in store.all( BUCKET_PAPERS ) if record[ "user_id" ] == user_id and record.get( "list_due" ) ]
    found = [ paper for paper in found if not paper.deleted and ( paper.list_tried_at is None or now - paper.list_tried_at >= LIST_RETRY ) ]
    found.sort( key=lambda paper: paper.created_at )
    return found[ :limit ]


def list_tried( store: Store , paper_id: str , sent: bool ) -> None:
    """Note a try at sending it to the scratch list."""

    def mutate( record: Record ) -> None:
        now = to_iso( utc_now() )
        record[ "list_tries" ] = record.get( "list_tries" , 0 ) + 1
        record[ "list_tried_at" ] = now
        if sent:
            record[ "list_sent_at" ] = now
        record[ "list_due" ] = not sent and record[ "list_tries" ] < LIST_TRIES

    store.update_value( BUCKET_PAPERS , paper_id , mutate )


def list_changed( store: Store , user_id: int , on: bool ) -> None:
    """What waits for a scratch list goes to the newly picked one at once, or
    nowhere when it was switched off."""
    waiting = [ record[ "id" ] for _ , record in store.all( BUCKET_PAPERS ) if record[ "user_id" ] == user_id and record.get( "list_due" ) ]

    def mutate( record: Record ) -> None:
        record[ "list_due" ] , record[ "list_tries" ] , record[ "list_tried_at" ] = on , 0 , None

    for paper_id in waiting:
        store.update_value( BUCKET_PAPERS , paper_id , mutate )


def untitled( store: Store , limit: int ) -> list[ Paper ]:
    """The papers whose title is worth looking up now, newest first."""
    now = utc_now()
    found = []
    for _ , record in store.all( BUCKET_PAPERS ):
        paper = Paper.from_record( record )
        if paper.deleted or paper.titled or not paper.doi or paper.title_tries >= TITLE_TRIES:
            continue
        if paper.title_tried_at is not None and now - paper.title_tried_at < TITLE_RETRY:
            continue
        found.append( paper )
    found.sort( key=lambda paper: paper.opened_at , reverse=True )
    return found[ :limit ]


def set_title( store: Store , paper_id: str , title: str ) -> None:
    """What a lookup found, or "" for a try that found nothing."""

    def mutate( record: Record ) -> None:
        record[ "title_tries" ] = record.get( "title_tries" , 0 ) + 1
        record[ "title_tried_at" ] = to_iso( utc_now() )
        if title:
            record[ "title" ] = title[ :TITLE_MAX ]
            record[ "titled" ] = True

    store.update_value( BUCKET_PAPERS , paper_id , mutate )


def sweep_papers( store: Store ) -> int:
    """Drops papers past their undo window, and those whose account is gone."""
    accounts = { user.id for user in users.list_users( store ) }
    return store.delete_where( BUCKET_PAPERS , lambda _key , record: deleted_long_ago( record ) or record[ "user_id" ] not in accounts )


register_user_data_records( "papers" , BUCKET_PAPERS , name_field="title" , name_max=TITLE_MAX )

"""Opening papers through the library, and each person's list of them.

GET /go is where a phone shares a paper to. It needs no sign-in: the library
asks for one itself, and a redirect only ever goes to its proxy or to a listed
open-access site (app/papers/links.py). For someone signed in here it answers
the page instead, which saves the paper with a POST and then goes there itself,
because a GET changes nothing.
"""
from __future__ import annotations

from typing import Annotated , Awaitable , Callable , ClassVar , Literal

from msgspec import Meta
from starlette.requests import Request
from starlette.responses import RedirectResponse , Response

from app.apidocs import PATH , QUERY , SESSION_ONLY , Reply , route
from app.apidocs import Request as RequestType
from app.core.logs import KIND_ADMIN
from app.core.config import Config
from app.core.security import actor_from , in_control , scope_from
from app.core.static_files import StaticServer
from app.models import RestoreError , to_iso
from app.models import papers as models
from app.models import users
from app.papers import links , prma
from app.routes.admin import OkReply
from app.routes.helpers import DateTime , Dir , Page , Paged , Refused , get_config , get_store , match_rows , restore_refusal , sorted_page
from app.routes.logs import audit

NO_LINK = "no paper link found in that"
NO_SUCH_PAPER = "no such paper"
PRMA_OFF = "sending to PRMA is switched off (papers.prma_url)"


def _shared( request: Request ) -> tuple[ str , str , str ]:
    """The url, text and title a phone sent. An address put after url= as it
    is, without being encoded, runs to the end of the query: its own & signs
    would otherwise cut it short."""
    raw = request.url.query
    if raw.lower().startswith( ( "url=http://" , "url=https://" ) ):
        return raw[ 4: ] , "" , ""
    query = request.query_params
    return query.get( "url" , "" ) , query.get( "text" , "" ) , query.get( "title" , "" )


def _saves( request: Request ) -> bool:
    """Whether whoever is asking has a list to save to."""
    actor = actor_from( request )
    return actor is not None and not actor.viewing and not actor.is_viewer and not in_control( request )


def _open_url( cfg: Config , link: links.Link ) -> str:
    return links.open_url( link , cfg.papers.proxy_domain , cfg.papers.direct_hosts )


def go_page( static_server: StaticServer ) -> Callable[ [ Request ] , Awaitable[ Response ] ]:
    """/go: the redirect, or the page with the paste box when there is nothing
    to open or the paper is to be saved first."""

    async def go( request: Request ) -> Response:
        cfg = get_config( request )
        link = links.find_url( *_shared( request ) , cfg.papers.proxy_domain )
        response: Response
        if link is not None and ( request.query_params.get( "direct" ) == "1" or not _saves( request ) ):
            response = RedirectResponse( _open_url( cfg , link ) , status_code=302 )
        else:
            response = await static_server.serve_go_page( request )
        # Neither the proxy nor a publisher needs to know this address.
        response.headers[ "referrer-policy" ] = "no-referrer"
        return response

    return go


class Paper( Reply , kw_only=True ):
    """A paper on your list."""

    api_name: ClassVar[ str ] = "Paper"
    id: str
    title: Annotated[ str , Meta( description="The paper's title, or its DOI or address until one is known." ) ]
    url: Annotated[ str , Meta( description="The publisher's own address." ) ]
    doi: Annotated[ str , Meta( description="Empty when the address does not say." ) ]
    open_url: Annotated[ str , Meta( description="Where it opens: through the library proxy, or as it is for an open-access site." ) ]
    times_opened: int
    opened_at: Annotated[ DateTime , Meta( description="When it was last opened." ) ]
    created_at: DateTime
    prma_sent_at: Annotated[ DateTime | None , Meta( description="When it was last sent to PRMA, or null." ) ]
    list_sent_at: Annotated[ DateTime | None , Meta( description="When it was sent to your PRMA scratch list by itself, or null." ) ]


def _row( cfg: Config , paper: models.Paper ) -> Paper | None:
    """None for a record whose address does not read as one, which only an
    import from elsewhere could have brought: its link must not be shown."""
    link = links.read_link( paper.url , cfg.papers.proxy_domain )
    if link is None:
        return None
    return Paper(
        id=paper.id ,
        title=paper.title ,
        url=link.url ,
        doi=paper.doi ,
        open_url=_open_url( cfg , link ) ,
        times_opened=paper.times_opened ,
        opened_at=to_iso( paper.opened_at ) ,
        created_at=to_iso( paper.created_at ) ,
        prma_sent_at=to_iso( paper.prma_sent_at ) ,
        list_sent_at=to_iso( paper.list_sent_at ) ,
    )


def _row_or_404( request: Request , paper: models.Paper | None ) -> Paper:
    row = None if paper is None else _row( get_config( request ) , paper )
    if row is None:
        raise Refused( 404 , NO_SUCH_PAPER )
    return row


def _mine( request: Request , paper_id: str ) -> models.Paper:
    """The signed-in account's own, not deleted. Anything else is a 404, which
    does not say whether the id exists."""
    paper = models.get_paper( get_store( request ) , paper_id )
    if paper is None or paper.deleted or paper.user_id != actor_from( request ).user.id:
        raise Refused( 404 , NO_SUCH_PAPER )
    return paper


def _changed( request: Request ) -> None:
    request.app.state.changes.tell( scope_from( request ) or "" , "papers" )


class ListPapers( Page ):
    q: Annotated[ str , QUERY , Meta( description="Keep papers whose title, DOI or address contains this, in any case." ) ] = ""
    sort: Annotated[ Literal[ "title" , "opened_at" , "times_opened" ] , QUERY , Meta( description="Field to sort the whole list by. Default is last opened first." ) ] = ""  # type: ignore[assignment]
    dir: Dir = ""  # type: ignore[assignment]


class PapersReply( Paged ):
    papers: list[ Paper ]


@route(
    "GET /api/papers" , summary="List your papers" ,
    tag="Papers" ,
    description="The papers you opened while signed in, last opened first, a page at a time. next is the offset of the "
    "following page, or null on the last one." ,
    mcp="papers_list" , read_only=True ,  # feature:mcp
)
def list_papers( request: Request , body: ListPapers ) -> PapersReply:
    cfg = get_config( request )
    rows = [ _row( cfg , paper ) for paper in models.list_papers( get_store( request ) , actor_from( request ).user.id ) ]
    page = sorted_page( match_rows( [ row for row in rows if row is not None ] , body.q , "title" , "doi" , "url" ) , body.sort , body.dir , body )
    return PapersReply( papers=page.pop( "rows" ) , **page )


class SavePaper( RequestType ):
    url: Annotated[ str , Meta( max_length=20000 , description="A paper's address or DOI. A link through a library proxy is turned back into the publisher's own." ) ] = ""
    text: Annotated[ str , Meta( max_length=20000 , description="Text with the address or DOI somewhere in it, used when url has none." ) ] = ""
    title: Annotated[ str , Meta( max_length=20000 , description="A title to show until the paper's own is looked up." ) ] = ""


@route(
    "POST /api/papers" , summary="Save a paper" ,
    tag="Papers" ,
    description="Add a paper to your list and answer where it opens (open_url). One you already have moves to the top, "
    "and its times_opened goes up. A new one also goes to your PRMA scratch list, within a few minutes, when you picked one." ,
    mcp="papers_save" ,  # feature:mcp
)
def save_paper( request: Request , body: SavePaper ) -> Paper:
    cfg = get_config( request )
    link = links.find_url( body.url , body.text , body.title , cfg.papers.proxy_domain )
    if link is None:
        raise Refused( 400 , NO_LINK )
    user = actor_from( request ).user
    to_list = user.prma_list != "" and cfg.papers.prma_url != ""
    paper = models.save_paper( get_store( request ) , user.id , link , links.shared_title( body.text , body.title ) , to_list )
    _changed( request )
    return _row_or_404( request , paper )


class PaperIDPath( RequestType ):
    paper_id: Annotated[ str , PATH , Meta( description="The paper's id, from GET /api/papers (papers_list over MCP)." ) ]


@route(
    "POST /api/papers/{paper_id}/delete" , summary="Delete a paper from your list" ,
    bulk=True ,
    tag="Papers" ,
    description="Take a paper off your list. It can be restored for ten minutes; after that it is gone." ,
    mcp_note="papers_restore brings it back." ,  # feature:mcp
    mcp="papers_delete" , destructive=True ,  # feature:mcp
)
def delete_paper( request: Request , body: PaperIDPath ) -> OkReply:
    paper = _mine( request , body.paper_id )
    if not models.delete_paper( get_store( request ) , paper.id , actor_from( request ).user.id ):
        raise Refused( 404 , NO_SUCH_PAPER )
    _changed( request )
    return OkReply( ok=True )


@route(
    "POST /api/papers/{paper_id}/restore" , summary="Restore a deleted paper" ,
    bulk=True ,
    tag="Papers" , errors=( 409 , ) ,
    description="Put back a paper you deleted in the last ten minutes." ,
    mcp="papers_restore" ,  # feature:mcp
)
def restore_paper( request: Request , body: PaperIDPath ) -> Paper:
    store , user = get_store( request ) , actor_from( request ).user
    existing = models.get_paper( store , body.paper_id )
    if existing is None or existing.user_id != user.id:
        raise Refused( 404 , "it is not there to restore" )
    try:
        paper = models.restore_paper( store , body.paper_id , user.id )
    except RestoreError as refused:
        raise restore_refusal( refused ) from None
    _changed( request )
    return _row_or_404( request , paper )


class SentToPrma( Reply ):
    paper: Paper
    message: Annotated[ str , Meta( description="What to do so PRMA can fetch the PDF too. Empty when nothing is needed." ) ]


@route(
    "POST /api/papers/{paper_id}/prma" , summary="Send a paper to PRMA" ,
    bulk=True ,
    tag="Papers" , errors=( 409 , ) ,
    description="Ask Paper Reference Manager Addons to import one of your papers, with the PRMA key saved on your Account "
    "screen. It imports in the background, so this says it was sent, not that it is there. Sending one again is safe." ,
    mcp="papers_send_to_prma" ,  # feature:mcp
)
def send_to_prma( request: Request , body: PaperIDPath ) -> SentToPrma:
    cfg , store = get_config( request ) , get_store( request )
    paper = _mine( request , body.paper_id )
    if cfg.papers.prma_url == "":
        raise Refused( 409 , PRMA_OFF )
    row = _row_or_404( request , paper )
    try:
        message = prma.send( store , actor_from( request ).user , cfg.papers.prma_url , paper.doi or row.url )
    except prma.SendError as refused:
        raise Refused( 409 , str( refused ) ) from None
    sent = models.mark_sent( store , paper.id )
    _changed( request )
    return SentToPrma( paper=_row_or_404( request , sent ) , message=message )


class PrmaAccount( Reply ):
    url: Annotated[ str , Meta( description="PRMA's address (papers.prma_url). Empty when sending is switched off." ) ]
    has_key: Annotated[ bool , Meta( description="Whether you have saved a PRMA key. The key itself is never shown." ) ]
    list: Annotated[ str , Meta( description="The scratch list your new papers are sent to by themselves. Empty when that is off." ) ]
    list_name: Annotated[ str , Meta( description="That list's name when you picked it." ) ]
    list_note: Annotated[ str , Meta( description="What to know about the last papers sent there, such as why PRMA refused them. Empty when nothing is wrong." ) ]


def _prma_account( request: Request ) -> PrmaAccount:
    """Read again, not from the session, so a change just made is in it."""
    user = users.get_user( get_store( request ) , actor_from( request ).user.id )
    if user is None:
        raise Refused( 404 , "no such account" )
    return PrmaAccount(
        url=get_config( request ).papers.prma_url ,
        has_key=user.prma_key != "" ,
        list=user.prma_list ,
        list_name=user.prma_list_name ,
        list_note=user.prma_list_note ,
    )


@route(
    "GET /api/account/prma" , summary="Whether you can send papers to PRMA" ,
    tag="Papers" ,
    description="PRMA's address, whether you have saved a key for it, and the scratch list your new papers go to. The key is "
    "saved on the Account screen, in a browser." ,
    mcp="papers_prma_status" , read_only=True ,  # feature:mcp
)
def prma_account( request: Request ) -> PrmaAccount:
    return _prma_account( request )


class SetPrmaKey( RequestType ):
    key: Annotated[ str , Meta( max_length=prma.KEY_MAX , description="An API key made in PRMA. Empty forgets the one saved." ) ]


@route(
    "POST /api/account/prma" , summary="Save or forget your PRMA key" ,
    tag="Papers" , access=SESSION_ONLY ,
    description="The key is stored encrypted, used only to send papers to PRMA, and never shown again. Forgetting it also "
    "stops sending new papers to a scratch list." ,
)
def set_prma_key( request: Request , body: SetPrmaKey ) -> PrmaAccount:
    store , user = get_store( request ) , actor_from( request ).user
    key = body.key.strip()
    if key and not prma.valid_key( key ):
        raise Refused( 400 , "that does not look like an API key" , field="key" )
    prma.set_key( store , user.id , key )
    # A new key also gets what the old one could not send going again.
    prma.set_list( store , user.id , user.prma_list if key else "" , user.prma_list_name if key else "" )
    audit( request , KIND_ADMIN , "PRMA key saved" if key else "PRMA key removed" )
    return _prma_account( request )


class ScratchList( Reply ):
    api_name: ClassVar[ str ] = "ScratchList"
    slug: str
    name: str


class ScratchListsReply( Reply ):
    lists: list[ ScratchList ]


def _scratch_lists( request: Request ) -> list[ tuple[ str , str ] ]:
    prma_url = get_config( request ).papers.prma_url
    if prma_url == "":
        raise Refused( 409 , PRMA_OFF )
    try:
        return prma.scratch_lists( get_store( request ) , actor_from( request ).user , prma_url )
    except prma.SendError as refused:
        raise Refused( 409 , str( refused ) ) from None


@route(
    "GET /api/account/prma/lists" , summary="PRMA's scratch lists" ,
    tag="Papers" , errors=( 409 , ) ,
    description="The scratch lists your PRMA key can send papers to, asked of PRMA now. One is made in PRMA." ,
    mcp="papers_prma_lists" , read_only=True ,  # feature:mcp
)
def prma_lists( request: Request ) -> ScratchListsReply:
    return ScratchListsReply( lists=[ ScratchList( slug=slug , name=name ) for slug , name in _scratch_lists( request ) ] )


class SetPrmaList( RequestType ):
    slug: Annotated[ str , Meta( max_length=200 , description="A scratch list's slug, from GET /api/account/prma/lists (papers_prma_lists over MCP). Empty stops it." ) ]


@route(
    "POST /api/account/prma/list" , summary="Send new papers to a scratch list" ,
    tag="Papers" , errors=( 409 , ) ,
    description="From now on every paper new to your list is also sent to this PRMA scratch list, in the background within a "
    "few minutes. Papers already on your list are not." ,
    mcp="papers_set_prma_list" ,  # feature:mcp
)
def set_prma_list( request: Request , body: SetPrmaList ) -> PrmaAccount:
    name = ""
    if body.slug:
        name = dict( _scratch_lists( request ) ).get( body.slug , "" )
        if name == "":
            raise Refused( 409 , "PRMA has no scratch list by that name that takes papers" )
    prma.set_list( get_store( request ) , actor_from( request ).user.id , body.slug , name )
    return _prma_account( request )

"""New papers go to the PRMA scratch list each person picked: against a small
stand-in for PRMA on this machine, through the real routes and the real job."""
from __future__ import annotations

import json
import threading
from dataclasses import replace
from datetime import timedelta
from http.server import BaseHTTPRequestHandler , ThreadingHTTPServer
from typing import Any
from unittest import mock

from app.models import papers , users
from app.papers import prma
from app.tests.route_support import RoutesTestCase

LISTS = [
    { "slug": "main" , "name": "Main" , "kind": "list" , "locked": False } ,
    { "slug": "to read" , "name": "To read" , "kind": "scratch" , "locked": False } ,
    { "slug": "closed" , "name": "Closed" , "kind": "scratch" , "locked": True } ,
]
NATURE = "https://www.nature.com/articles/nature12373"


class PrmaListTests( RoutesTestCase ):
    def setUp( self ) -> None:
        super().setUp()
        self.asked: list[ tuple[ str , str , str , Any ] ] = []
        self.refuse = 0
        self.extra: dict[ str , Any ] = {}
        test = self

        class Handler( BaseHTTPRequestHandler ):
            def answer( self ) -> None:
                length = int( self.headers.get( "Content-Length" ) or 0 )
                body = json.loads( self.rfile.read( length ) ) if length else None
                test.asked.append( ( self.command , self.path , self.headers[ "Authorization" ] , body ) )
                status = test.refuse or ( 200 if self.command == "GET" else 202 )
                said = { "error": "gone" } if test.refuse else { "lists": LISTS } if self.command == "GET" else { "id": "job" , **test.extra }
                data = json.dumps( said ).encode()
                self.send_response( status )
                self.send_header( "Content-Length" , str( len( data ) ) )
                self.end_headers()
                self.wfile.write( data )

            do_GET = do_POST = answer

            def log_message( self , *_: Any ) -> None:
                pass

        server = ThreadingHTTPServer( ( "127.0.0.1" , 0 ) , Handler )
        threading.Thread( target=server.serve_forever , daemon=True ).start()
        self.addCleanup( server.server_close )
        self.addCleanup( server.shutdown )
        self.prma( f"http://127.0.0.1:{server.server_port}" )
        self.person = self.sign_in( self.user.id )

    def prma( self , url: str ) -> None:
        self.set_config( papers=replace( self.holder.get().papers , prma_url=url ) )

    def pick( self , slug: str = "to read" ) -> None:
        self.assertEqual( self.send( self.person , "/api/account/prma" , key="secret" )[ 0 ] , 200 )
        status , account = self.send( self.person , "/api/account/prma/list" , slug=slug )
        self.assertEqual( ( status , account[ "list" ] , account[ "list_name" ] ) , ( 200 , slug , "To read" ) )
        self.asked.clear()

    def save( self , url: str = NATURE ) -> dict[ str , Any ]:
        status , paper = self.send( self.person , "/api/papers" , url=url )
        self.assertEqual( status , 200 , paper )
        return paper

    def run_job( self ) -> str:
        note , failures = prma.job( self.manager , self.holder , mock.Mock() )
        self.assertEqual( failures , "" )
        return note

    def listed( self ) -> dict[ str , Any ]:
        return self.get( self.person , "/api/papers" )[ 1 ][ "papers" ][ 0 ]

    def account( self ) -> dict[ str , Any ]:
        return self.get( self.person , "/api/account/prma" )[ 1 ]

    def test_only_open_scratch_lists_are_offered( self ) -> None:
        self.assertEqual( self.get( self.person , "/api/account/prma/lists" )[ 0 ] , 409 )
        self.pick()
        self.assertEqual( self.get( self.person , "/api/account/prma/lists" ) , ( 200 , { "lists": [ { "slug": "to read" , "name": "To read" } ] } ) )
        for slug in ( "main" , "closed" , "missing" ):
            self.assertEqual( self.send( self.person , "/api/account/prma/list" , slug=slug )[ 0 ] , 409 )
        self.assertEqual( self.account()[ "list" ] , "to read" )

    def test_a_new_paper_is_sent_once( self ) -> None:
        self.save( "https://www.nature.com/articles/nature00001" )
        self.pick()
        self.save()
        self.save()
        self.run_job()
        self.run_job()
        self.assertEqual( len( self.asked ) , 1 )
        method , path , key , body = self.asked[ 0 ]
        self.assertEqual( ( method , path , key ) , ( "POST" , "/api/lists/to%20read/scratch" , "Bearer secret" ) )
        self.assertEqual( len( body[ "urls" ] ) , 1 )
        self.assertIn( "nature12373" , body[ "urls" ][ 0 ] )
        self.assertIsNotNone( self.listed()[ "list_sent_at" ] )
        self.assertIsNone( self.listed()[ "prma_sent_at" ] )
        # Opening it again later does not send it again.
        self.save()
        self.run_job()
        self.assertEqual( len( self.asked ) , 1 )

    def test_it_is_each_persons_own( self ) -> None:
        self.pick()
        other = self.sign_in( self.admin.id )
        self.assertEqual( self.send( other , "/api/papers" , url=NATURE )[ 0 ] , 200 )
        self.run_job()
        self.assertEqual( self.asked , [] )
        self.assertEqual( self.get( other , "/api/account/prma" )[ 1 ][ "list" ] , "" )

    def test_a_refusal_is_shown_and_tried_again( self ) -> None:
        self.pick()
        self.save()
        self.refuse = 410
        self.run_job()
        self.assertIn( "410" , self.account()[ "list_note" ] )
        self.assertIsNone( self.listed()[ "list_sent_at" ] )
        self.refuse = 0
        self.run_job()
        self.assertEqual( len( self.asked ) , 1 )
        with mock.patch.object( papers , "LIST_RETRY" , timedelta( 0 ) ):
            self.run_job()
        self.assertEqual( self.account()[ "list_note" ] , "" )
        self.assertIsNotNone( self.listed()[ "list_sent_at" ] )

    def test_picking_again_sends_what_waits_at_once( self ) -> None:
        self.pick()
        self.save()
        self.refuse = 410
        self.run_job()
        self.refuse = 0
        self.pick()
        self.run_job()
        self.assertIsNotNone( self.listed()[ "list_sent_at" ] )

    def test_it_gives_up_in_the_end( self ) -> None:
        self.pick()
        self.save()
        self.refuse = 500
        with mock.patch.object( papers , "LIST_RETRY" , timedelta( 0 ) ) , mock.patch.object( papers , "LIST_TRIES" , 2 ):
            for _ in range( 4 ):
                self.run_job()
        self.assertEqual( len( self.asked ) , 2 )

    def test_off_and_no_key_send_nothing( self ) -> None:
        self.pick()
        self.save()
        self.assertEqual( self.send( self.person , "/api/account/prma/list" , slug="" )[ 1 ][ "list" ] , "" )
        self.pick()
        self.run_job()
        self.assertEqual( self.asked , [] )
        self.send( self.person , "/api/account/prma" , key="" )
        self.assertEqual( ( self.account()[ "list" ] , self.account()[ "has_key" ] ) , ( "" , False ) )
        self.save( "https://www.nature.com/articles/nature00002" )
        self.run_job()
        self.assertEqual( self.asked , [] )

    def test_a_deleted_paper_is_not_sent( self ) -> None:
        self.pick()
        paper = self.save()
        self.send( self.person , f"/api/papers/{paper['id']}/delete" )
        self.run_job()
        self.assertEqual( self.asked , [] )

    def test_prmas_advice_is_kept( self ) -> None:
        self.pick()
        self.extra = { "proxy_state": "ended" , "proxy_message": "Sign in to the library again." }
        self.save()
        self.run_job()
        self.assertEqual( users.get_user( self.store , self.user.id ).prma_list_note , "Sign in to the library again." )
        self.assertIsNotNone( self.listed()[ "list_sent_at" ] )
